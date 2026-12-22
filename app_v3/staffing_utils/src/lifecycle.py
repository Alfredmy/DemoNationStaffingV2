"""阶段 D · 项目终局：撤销 / 提前结束；Opp 复用检查。"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

import pandas as pd

from .auth import current_account, current_role
from .budget import holidays_from_calendar
from .data_loader import clear_data_cache, load_all, load_project_list, normalize_opp_code
from .data_writer import now_stamp
from .write_gateway import write_project_list, write_staff_calendar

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


def resolve_opp_for_create(opp_code: str) -> tuple[str, str]:
    """
    新建 Opp 裁决。
    返回 (mode, message)：
      - ("ok", "") 无冲突
      - ("block", msg) 仍有在跑/锁定行，禁止创建
      - ("reuse_confirmed", msg) 仅终局行（含撤销/作废），新建必须 confirmed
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
    terminal = {"expired", "cancelled", "finished"}
    if "status" not in hit.columns:
        return "block", f"Opp_code {key} 已存在于 Project List，阻止创建。"
    statuses = hit["status"].astype(str).str.strip().str.lower()
    live = hit[~statuses.isin(terminal)]
    if not live.empty:
        return "block", f"Opp_code {key} 已存在于 Project List，阻止创建。"
    return "reuse_confirmed", (
        f"Opp {key} 已有终局记录（撤销/作废/结束），复用新建仅允许 confirmed 并建议上传资料。"
    )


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

    write_project_list(
        pl, action_type="cancel", source="ui", opp_code=str(key),
        summary=f"撤销 · {name} · status→cancelled · 释放 {len(cleared)} 行",
        level="P1", operator=who, role=role,
    )
    write_staff_calendar(
        cal, action_type="cancel", source="ui", opp_code=str(key),
        summary="",
        level="P1", operator=who, role=role,
        skip_log=True,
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
    if end and ae > end:
        return False, "提前结束日期不能晚于原项目结束（延期请先改项目结束日）。"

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

    write_project_list(
        pl, action_type="early_finish", source="ui", opp_code=str(key),
        summary=(
            f"提前结束 · {name} · actual_end={ae.strftime('%Y/%m/%d')} · status→finished · 释放 {len(cleared)} 行"
        ),
        level="P1", operator=who, role=role,
    )
    write_staff_calendar(
        cal, action_type="early_finish", source="ui", opp_code=str(key),
        summary="",
        level="P1", operator=who, role=role,
        skip_log=True,
    )
    clear_data_cache()
    return True, f"已提前结束 Opp {key}（{ae.strftime('%Y/%m/%d')}），后续占用已释放。"


def is_overdue_active(row) -> bool:
    """派生：当前日期 > project_end 且 status=active/in_progress。"""
    st = str(row.get("status") or "").strip().lower()
    if st in ("cancelled", "expired", "finished", "inactive"):
        return False
    end = _to_date(row.get("project_end"))
    if not end:
        return False
    return date.today() > end
