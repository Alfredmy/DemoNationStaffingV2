"""阶段 D · 项目终局：撤销 / 提前结束；Opp 复用检查。"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Optional

import pandas as pd

from .auth import current_account, current_role
from .budget import holidays_from_calendar
from .data_loader import clear_data_cache, load_all, load_project_list, normalize_opp_code
from .data_writer import now_stamp
from .write_gateway import write_staffing_bundle

_PROJECT_OCC = ("confirmed", "tentative")


def _to_date(v) -> date | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, date) and not isinstance(v, pd.Timestamp):
        return v
    try:
        return pd.Timestamp(v).date()
    except Exception:
        return None


OPP_FORMAT_MSG = "Opp. code 必须为 1 开头的 8 位数"
OPP_FORMAT_HINT = (
    "必须为 1 开头的 8 位数；不可与 Project List 已有 Opp 重复（含已结束/撤销）；"
    "请改用新 Opp 或到「修改项目」调整。"
)
_NEW_OPP_RE = re.compile(r"^1[0-9]{7}$")


def opp_format_ok(code: str) -> bool:
    """新建 Opp：必须是以 1 开头的 8 位数字。历史项目不走此检查。"""
    return bool(_NEW_OPP_RE.fullmatch(str(code or "").strip()))


def opp_format_error(code: str) -> str:
    """格式不符时返回提示；空值交给必填检查。"""
    s = str(code or "").strip()
    if not s or opp_format_ok(s):
        return ""
    return OPP_FORMAT_MSG


# 新建拦截文案（弹窗与校验共用；终局行后续可改为可修改，本次一律禁止复用）
def opp_exists_msg(code: str, *, partner: bool | None = None) -> str:
    """Opp 重复提示；partner=None 时按当前登录角色判断。"""
    c = str(code or "").strip() or "?"
    if partner is None:
        from .auth import require_admin
        partner = not require_admin()
    if partner:
        return f"Opp code {c} 已经存在，请联系管理员修改"
    return f"Opp code {c} 已经存在，请到【修改项目】处修改"


def resolve_opp_for_create(
    opp_code: str, *, partner: bool | None = None,
) -> tuple[str, str]:
    """
    新建 Opp 裁决。
    返回 (mode, message)：
      - ("ok", "") 无冲突
      - ("block", msg) Project List 已有该 Opp（含终局），禁止创建
    """
    key = normalize_opp_code(opp_code)
    if not key:
        return "ok", ""
    pl = load_project_list()
    if pl.empty:
        return "ok", ""
    hit = pl[pl["Opp_code"].map(normalize_opp_code).astype(str) == str(key)]
    if hit.empty:
        return "ok", ""
    return "block", opp_exists_msg(str(key), partner=partner)


def allocate_opp_for_create(
    opp_code: str, *, partner: bool | None = None,
) -> tuple[str, str]:
    """与 resolve 一致：已存在则 ("", msg)，否则 (key, "")。"""
    norm = normalize_opp_code(opp_code)
    # normalize 空值返回 pd.NA；勿用 `norm or ""`（bool(pd.NA) 抛 TypeError）
    if norm is None or pd.isna(norm):
        return "", ""
    key = str(norm).strip()
    fmt_err = opp_format_error(str(opp_code or "").strip() or key)
    if fmt_err:
        return "", fmt_err
    mode, msg = resolve_opp_for_create(key, partner=partner)
    if mode == "block":
        return "", msg
    return key, ""


def cancel_project(opp_code: str) -> tuple[bool, str]:
    """撤销项目：status=cancelled，释放本 Opp 全部项目占用。"""
    key = normalize_opp_code(opp_code)
    pl = load_project_list()
    mask = pl["Opp_code"].map(normalize_opp_code) == key
    if not mask.any():
        return False, f"未找到 Opp {opp_code}"
    who = current_account() or ""
    role = current_role() or ""
    name = str(pl.loc[mask].iloc[0].get("Engagement_Name") or "")

    if "status" not in pl.columns:
        pl["status"] = ""
    else:
        pl["status"] = pl["status"].astype(object)
    pl.loc[mask, "status"] = "cancelled"
    if "updated_by" in pl.columns:
        pl["updated_by"] = pl["updated_by"].astype(object)
        pl.loc[mask, "updated_by"] = who

    cal = load_all()["calendar"].copy()
    if not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])
    stamp = now_stamp()
    cal_mask = (
        (cal["Opp_code"].map(normalize_opp_code).astype(str) == str(key))
        & (cal["occupancy_type"].astype(str).str.lower().isin(_PROJECT_OCC))
    )
    cleared = cal.loc[cal_mask, ["StaffNo", "work_date", "staff_name"]].copy()
    cal = cal.loc[~cal_mask].copy()
    free_rows = []
    for _, r in cleared.iterrows():
        no, wd = str(r["StaffNo"]), pd.Timestamp(r["work_date"])
        exists = ((cal["StaffNo"].astype(str) == no) & (cal["work_date"] == wd)).any()
        if not exists:
            free_rows.append({
                "staff_name": r["staff_name"], "StaffNo": no, "work_date": wd,
                "day_type": "workday", "occupancy_type": None, "occupancy_ref": None,
                "Opp_code": None, "allocation_pct": None, "is_bookable": True,
                "last_updated": stamp,
            })
    if free_rows:
        cal = pd.concat([cal, pd.DataFrame(free_rows)], ignore_index=True)

    write_staffing_bundle(
        project_list=pl.loc[mask].copy(),
        staff_calendar=cal,  # 已清本 Opp；merge 只抽 touched 行（空=释放）
        touched_opps=[str(key)],
        expected_versions={},  # 强制 bump
        capacity_check=False,
        log={
            "operator": who, "role": role, "source": "ui", "action_type": "cancel",
            "opp_code": str(key), "target_table": "project_list", "target_key": str(key),
            "summary": f"撤销 · {name} · status→cancelled · 释放 {len(cleared)} 行",
            "level": "P1",
        },
    )
    clear_data_cache()
    return True, f"已撤销 Opp {key}，占用已释放（记录保留）。"


def early_finish_project(opp_code: str, actual_end: date) -> tuple[bool, str]:
    """提前结束：写 actual_end_date + status=finished，释放该日之后占用。"""
    key = normalize_opp_code(opp_code)
    ae = _to_date(actual_end)
    if not ae:
        return False, "请填写提前结束日期。"
    pl = load_project_list()
    mask = pl["Opp_code"].map(normalize_opp_code) == key
    if not mask.any():
        return False, f"未找到 Opp {opp_code}"
    row = pl.loc[mask].iloc[0]
    begin = _to_date(row.get("project_begin"))
    end = _to_date(row.get("project_end"))
    if begin and ae < begin:
        return False, "提前结束日期不能早于项目开始。"
    # 实际结束日不超过项目结束日（与 UI min(结束日期, 项目结束日期) 一致）
    if end and ae > end:
        ae = end

    who = current_account() or ""
    role = current_role() or ""
    name = str(row.get("Engagement_Name") or "")

    if "status" not in pl.columns:
        pl["status"] = ""
    else:
        pl["status"] = pl["status"].astype(object)
    if "actual_end_date" not in pl.columns:
        pl["actual_end_date"] = ""
    else:
        pl["actual_end_date"] = pl["actual_end_date"].astype(object)
    pl.loc[mask, "status"] = "finished"
    pl.loc[mask, "actual_end_date"] = ae.strftime("%Y/%m/%d")
    if "updated_by" in pl.columns:
        pl["updated_by"] = pl["updated_by"].astype(object)
        pl.loc[mask, "updated_by"] = who

    cal = load_all()["calendar"].copy()
    if not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])
    stamp = now_stamp()
    cut = pd.Timestamp(ae)
    cal_mask = (
        (cal["Opp_code"].map(normalize_opp_code).astype(str) == str(key))
        & (cal["occupancy_type"].astype(str).str.lower().isin(_PROJECT_OCC))
        & (cal["work_date"] > cut)
    )
    cleared = cal.loc[cal_mask, ["StaffNo", "work_date", "staff_name"]].copy()
    cal = cal.loc[~cal_mask].copy()
    free_rows = []
    for _, r in cleared.iterrows():
        no, wd = str(r["StaffNo"]), pd.Timestamp(r["work_date"])
        exists = ((cal["StaffNo"].astype(str) == no) & (cal["work_date"] == wd)).any()
        if not exists:
            free_rows.append({
                "staff_name": r["staff_name"], "StaffNo": no, "work_date": wd,
                "day_type": "workday", "occupancy_type": None, "occupancy_ref": None,
                "Opp_code": None, "allocation_pct": None, "is_bookable": True,
                "last_updated": stamp,
            })
    if free_rows:
        cal = pd.concat([cal, pd.DataFrame(free_rows)], ignore_index=True)

    write_staffing_bundle(
        project_list=pl.loc[mask].copy(),
        staff_calendar=cal,
        touched_opps=[str(key)],
        expected_versions={},
        capacity_check=False,
        log={
            "operator": who, "role": role, "source": "ui", "action_type": "early_finish",
            "opp_code": str(key), "target_table": "project_list", "target_key": str(key),
            "summary": (
                f"提前结束 · {name} · actual_end={ae.strftime('%Y/%m/%d')} · status→finished · 释放 {len(cleared)} 行"
            ),
            "level": "P1",
        },
    )
    clear_data_cache()
    return True, f"已提前结束 Opp {key}（{ae.strftime('%Y/%m/%d')}），后续占用已释放。"


def restore_project(opp_code: str) -> tuple[bool, str]:
    """终局恢复：status→in_progress，清空 actual_end_date；不改日历占用。

    仅处理 finished / cancelled / expired。恢复后须在修改页补人并通过至少一人闸才能保存。
    """
    key = normalize_opp_code(opp_code)
    pl = load_project_list()
    mask = pl["Opp_code"].map(normalize_opp_code) == key
    if not mask.any():
        return False, f"未找到 Opp {opp_code}"
    row = pl.loc[mask].iloc[0]
    st0 = str(row.get("status") or "").strip().lower()
    if st0 not in ("finished", "cancelled", "expired"):
        return False, f"当前 status={st0 or '—'}，无需恢复（仅 finished/cancelled/expired）。"

    who = current_account() or ""
    role = current_role() or ""
    name = str(row.get("Engagement_Name") or "")

    if "status" not in pl.columns:
        pl["status"] = ""
    else:
        pl["status"] = pl["status"].astype(object)
    pl.loc[mask, "status"] = "in_progress"
    if "actual_end_date" in pl.columns:
        pl["actual_end_date"] = pl["actual_end_date"].astype(object)
        pl.loc[mask, "actual_end_date"] = ""
    if "updated_by" in pl.columns:
        pl["updated_by"] = pl["updated_by"].astype(object)
        pl.loc[mask, "updated_by"] = who

    write_staffing_bundle(
        project_list=pl.loc[mask].copy(),
        touched_opps=[str(key)],
        expected_versions={},
        capacity_check=False,
        log={
            "operator": who, "role": role, "source": "ui", "action_type": "restore",
            "opp_code": str(key), "target_table": "project_list", "target_key": str(key),
            "summary": f"恢复 · {name} · {st0}→in_progress · 已清 actual_end_date",
            "level": "P1",
        },
    )
    clear_data_cache()
    return True, f"已恢复 Opp {key} 为进行中（in_progress）。请指定 EM 或 Member 后再点「下一步」/保存。"


def is_overdue_active(row) -> bool:
    """派生：当前日期 > project_end 且 status=active/in_progress。"""
    st = str(row.get("status") or "").strip().lower()
    if st in ("cancelled", "expired", "finished", "inactive"):
        return False
    end = _to_date(row.get("project_end"))
    if not end:
        return False
    return date.today() > end


_EXPIRE_SKIP_STATUS = frozenset({"cancelled", "finished", "expired"})


def list_stale_tentative_projects(*, as_of: date | None = None) -> pd.DataFrame:
    """待过期作废：occupancy_type=tentative 且 project_begin < as_of，且非终局。"""
    day = as_of or date.today()
    pl = load_project_list()
    if pl.empty:
        return pl.iloc[0:0].copy()

    occ = (
        pl["occupancy_type"].astype(str).str.strip().str.lower()
        if "occupancy_type" in pl.columns
        else pd.Series("", index=pl.index)
    )
    st = (
        pl["status"].astype(str).str.strip().str.lower()
        if "status" in pl.columns
        else pd.Series("", index=pl.index)
    )
    begins = pl["project_begin"].map(_to_date) if "project_begin" in pl.columns else pd.Series(
        [None] * len(pl), index=pl.index
    )
    mask = (
        (occ == "tentative")
        & begins.map(lambda d: bool(d and d < day))
        & ~st.isin(_EXPIRE_SKIP_STATUS)
    )
    cols = [
        c
        for c in (
            "Opp_code",
            "Engagement_Name",
            "project_begin",
            "project_end",
            "occupancy_type",
            "status",
            "EP",
            "EM",
        )
        if c in pl.columns
    ]
    out = pl.loc[mask, cols].copy()
    if "project_begin" in out.columns:
        out = out.sort_values("project_begin", ascending=True, na_position="last")
    return out.reset_index(drop=True)


def expire_stale_tentative_projects(
    *,
    as_of: date | None = None,
    operator: str | None = None,
    role: str | None = None,
) -> tuple[bool, str, list[str]]:
    """批量过期作废：status→expired，释放各 Opp 全部项目占用。返回 (ok, msg, expired_opp_codes)。"""
    day = as_of or date.today()
    candidates = list_stale_tentative_projects(as_of=day)
    if candidates.empty:
        return True, "没有需要清理的过期意向项目。", []

    keys: list[str] = []
    for c in candidates["Opp_code"].tolist():
        k = normalize_opp_code(c)
        if k is None:
            continue
        try:
            if pd.isna(k):
                continue
        except (TypeError, ValueError):
            pass
        s = str(k).strip()
        if s:
            keys.append(s)
    keys = list(dict.fromkeys(keys))
    if not keys:
        return True, "没有需要清理的过期意向项目。", []

    who = (operator if operator is not None else current_account()) or ""
    role0 = (role if role is not None else current_role()) or ""
    key_set = set(keys)

    pl = load_project_list()
    pl_mask = pl["Opp_code"].map(normalize_opp_code).astype(str).isin(key_set)
    if not pl_mask.any():
        return True, "没有需要清理的过期意向项目。", []

    if "status" not in pl.columns:
        pl["status"] = ""
    else:
        pl["status"] = pl["status"].astype(object)
    pl.loc[pl_mask, "status"] = "expired"
    if "updated_by" in pl.columns:
        pl["updated_by"] = pl["updated_by"].astype(object)
        pl.loc[pl_mask, "updated_by"] = who

    cal = load_all()["calendar"].copy()
    if not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])
    stamp = now_stamp()
    cal_mask = (
        cal["Opp_code"].map(normalize_opp_code).astype(str).isin(key_set)
        & (cal["occupancy_type"].astype(str).str.lower().isin(_PROJECT_OCC))
    )
    cleared = cal.loc[cal_mask, ["StaffNo", "work_date", "staff_name"]].copy()
    cal = cal.loc[~cal_mask].copy()
    free_rows = []
    for _, r in cleared.iterrows():
        no, wd = str(r["StaffNo"]), pd.Timestamp(r["work_date"])
        exists = ((cal["StaffNo"].astype(str) == no) & (cal["work_date"] == wd)).any()
        if not exists:
            free_rows.append({
                "staff_name": r["staff_name"], "StaffNo": no, "work_date": wd,
                "day_type": "workday", "occupancy_type": None, "occupancy_ref": None,
                "Opp_code": None, "allocation_pct": None, "is_bookable": True,
                "last_updated": stamp,
            })
    if free_rows:
        cal = pd.concat([cal, pd.DataFrame(free_rows)], ignore_index=True)

    names = (
        candidates["Engagement_Name"].astype(str).tolist()
        if "Engagement_Name" in candidates.columns
        else []
    )
    name_bit = "、".join(n for n in names[:5] if n and n.lower() != "nan")
    if len(keys) > 5:
        name_bit = (name_bit + "…") if name_bit else f"{len(keys)} 个"
    summary = (
        f"过期作废 · {len(keys)} 个 tentative（begin<{day.isoformat()}）"
        f" · status→expired · 释放 {len(cleared)} 行"
        + (f" · {name_bit}" if name_bit else "")
    )
    write_staffing_bundle(
        project_list=pl.loc[pl_mask].copy(),
        staff_calendar=cal,
        touched_opps=keys,
        expected_versions={},
        capacity_check=False,
        log={
            "operator": who, "role": role0, "source": "ui", "action_type": "expire",
            "opp_code": ",".join(keys[:20]), "target_table": "project_list",
            "target_key": ",".join(keys[:20]),
            "summary": summary,
            "level": "P1",
        },
    )
    clear_data_cache()
    return (
        True,
        f"已过期作废 {len(keys)} 个意向项目，释放占用 {len(cleared)} 行。",
        keys,
    )
