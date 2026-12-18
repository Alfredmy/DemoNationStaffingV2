"""员工花名册：入职 / 改档 / 离职登记（只写 Staff List）与日历同步。"""
from __future__ import annotations

from dataclasses import dataclass, field
import calendar as _pycal
from datetime import date, datetime, timedelta
from typing import Any, Optional

import pandas as pd

from .data_loader import (
    clear_data_cache,
    derive_cn_hk,
    load_project_list_fresh,
    load_staff_calendar_for_staff,
    load_staff_calendar_range,
    load_staff_list,
    normalize_staff_no,
    staff_calendar_date_bounds,
)
from .data_writer import now_stamp
from .write_gateway import (
    write_staff_calendar_for_staff,
    write_staff_list_rows,
)

EMP_REF_PRE_JOIN = "pre_join"
EMP_REF_POST_LEAVE = "post_leave"
_EMP_REFS = {EMP_REF_PRE_JOIN, EMP_REF_POST_LEAVE}


def compose_english_staff_name(surname: str, given: str) -> str:
    """英文姓名：姓 + 空格 + 名 → Staff 列；任一侧空则只返回非空侧。"""
    sur = str(surname or "").strip()
    giv = str(given or "").strip()
    if sur and giv:
        return f"{sur} {giv}"
    return sur or giv


def split_english_staff_name(full: str) -> tuple[str, str]:
    """Staff 列拆回（姓, 名）：首词为姓，其余为空格连接的名；单语则姓=全文、名为空。"""
    s = str(full or "").strip()
    if not s:
        return "", ""
    parts = s.split()
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])
# 画雇佣灰时不可覆盖的真实占用（含 NPT）
_BLOCK_OCC = {"confirmed", "tentative", "leave", "training"}
# 登记/改离职日硬拦：只看项目，不拦 leave/training
_LEAVE_GATE_OCC = {"confirmed", "tentative"}
# 入职前补灰：Plan_join 所在月往前 N 个月的月初（再与全库日历起点取较晚者）
_PRE_JOIN_BACKFILL_MONTHS = 2


def _add_months(d: date, months: int) -> date:
    """按自然月加减；日溢出时落到该月最后一天。"""
    y = d.year + (d.month - 1 + months) // 12
    m = (d.month - 1 + months) % 12 + 1
    last = _pycal.monthrange(y, m)[1]
    return date(y, m, min(d.day, last))


def _pre_join_fill_from(join_d: date) -> date:
    """入职前灰起点：join 所在月往前 N 个月的 1 号。例 join=12/11 或 12/25 → 10/01。"""
    return _add_months(date(join_d.year, join_d.month, 1), -_PRE_JOIN_BACKFILL_MONTHS)


def _to_date(v) -> date | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, pd.Timestamp):
        if pd.isna(v):
            return None
        return v.date()
    try:
        ts = pd.Timestamp(v)
        if pd.isna(ts):
            return None
        return ts.date()
    except Exception:
        return None


def _norm_occ(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).strip().lower()
    return "" if s in ("nan", "none", "<na>") else s


def _norm_ref(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "<na>") else s


@dataclass
class OccupancyHit:
    work_date: date
    occupancy_type: str
    opp_code: str = ""
    occupancy_ref: str = ""


def _project_occupancy_hits(
    staff_no: str,
    *,
    on_or_after: date | None = None,
    before: date | None = None,
    cal: pd.DataFrame | None = None,
) -> list[OccupancyHit]:
    """项目占用摘要（仅 confirmed / tentative；不拦 NPT）。

    on_or_after：离职门禁（该日及之后）。
    before：入职门禁（严格早于入职日；入职当日仍可上项）。
    """
    sn = normalize_staff_no(staff_no)
    if not sn:
        return []
    if cal is not None:
        frame = cal
    else:
        # 门禁只扫该人相关窗：离职日起 / 入职日前；无界则读该人全行
        if on_or_after is not None:
            end_b = staff_calendar_date_bounds()[1] or on_or_after
            frame = load_staff_calendar_range(on_or_after, end_b, staff_nos=[sn])
        elif before is not None:
            start_b = staff_calendar_date_bounds()[0] or (before - timedelta(days=1))
            lo = start_b
            hi = before - timedelta(days=1)
            if hi < lo:
                return []
            frame = load_staff_calendar_range(lo, hi, staff_nos=[sn])
        else:
            frame = load_staff_calendar_for_staff(sn)
    if frame.empty:
        return []
    sub = frame[frame["StaffNo"].map(normalize_staff_no) == sn].copy()
    if sub.empty:
        return []
    hits: list[OccupancyHit] = []
    for _, r in sub.iterrows():
        ot = _norm_occ(r.get("occupancy_type"))
        if ot not in _LEAVE_GATE_OCC:
            continue
        wd = _to_date(r.get("work_date"))
        if wd is None:
            continue
        if on_or_after is not None and wd < on_or_after:
            continue
        if before is not None and wd >= before:
            continue
        opp = r.get("Opp_code")
        opp_s = "" if opp is None or (isinstance(opp, float) and pd.isna(opp)) else str(opp).strip()
        hits.append(
            OccupancyHit(
                work_date=wd,
                occupancy_type=ot,
                opp_code=opp_s,
                occupancy_ref=_norm_ref(r.get("occupancy_ref")),
            )
        )
    hits.sort(key=lambda h: (h.work_date, h.occupancy_type, h.opp_code))
    return hits


def occupancy_on_or_after(staff_no: str, on_or_after: date, *, cal: pd.DataFrame | None = None) -> list[OccupancyHit]:
    """离职日及之后的项目占用摘要（仅 confirmed / tentative；不拦 NPT）。"""
    return _project_occupancy_hits(staff_no, on_or_after=on_or_after, cal=cal)


def occupancy_before(staff_no: str, before: date, *, cal: pd.DataFrame | None = None) -> list[OccupancyHit]:
    """入职日之前的项目占用摘要（仅 confirmed / tentative；不拦 NPT）。

    改 Plan_join 推后时：这些日子本应画成 pre_join，不得与已有项目并存。
    """
    return _project_occupancy_hits(staff_no, before=before, cal=cal)


def _opp_name_map() -> dict[str, str]:
    """Opp_code → Engagement_Name（缺则空串）。"""
    try:
        from .data_loader import normalize_opp_code
    except Exception:
        return {}
    pl = load_project_list_fresh()
    if pl is None or pl.empty or "Opp_code" not in pl.columns:
        return {}
    out: dict[str, str] = {}
    name_col = "Engagement_Name" if "Engagement_Name" in pl.columns else None
    for _, r in pl.iterrows():
        ok = normalize_opp_code(r.get("Opp_code"))
        if ok is None or (isinstance(ok, float) and pd.isna(ok)):
            continue
        opp_s = str(ok).strip()
        if not opp_s or opp_s.lower() in ("nan", "none", "<na>"):
            continue
        nm = ""
        if name_col:
            raw = r.get(name_col)
            if raw is not None and not (isinstance(raw, float) and pd.isna(raw)):
                nm = str(raw).strip()
        if opp_s not in out or (nm and not out[opp_s]):
            out[opp_s] = nm
    return out


def occupancy_summary_lines(hits: list[OccupancyHit], *, limit: int = 12) -> list[str]:
    if not hits:
        return []
    names = _opp_name_map()
    # 按 Opp/类型聚合；附带项目名（日历 occupancy_ref 或 Project List）
    buckets: dict[tuple[str, str], list[date]] = {}
    label: dict[tuple[str, str], str] = {}
    for h in hits:
        opp = (h.opp_code or "").strip()
        key = (h.occupancy_type, opp or h.occupancy_ref or "-")
        buckets.setdefault(key, []).append(h.work_date)
        nm = (h.occupancy_ref or "").strip() or (names.get(opp) if opp else "") or ""
        if key not in label or (nm and not label[key]):
            label[key] = nm
    lines: list[str] = []
    for (ot, key), days in sorted(buckets.items(), key=lambda x: (min(x[1]), x[0][0])):
        d0, d1 = min(days), max(days)
        span = d0.isoformat() if d0 == d1 else f"{d0.isoformat()} ~ {d1.isoformat()}"
        proj = label.get((ot, key)) or ""
        if ot in ("confirmed", "tentative"):
            if proj and key not in ("-", proj):
                lines.append(f"{ot} · {proj}（Opp {key}）· {span}（{len(days)} 天）")
            elif proj:
                lines.append(f"{ot} · {proj} · {span}（{len(days)} 天）")
            else:
                lines.append(f"{ot} · Opp {key} · {span}（{len(days)} 天）")
        else:
            lines.append(f"{ot} · {proj or key} · {span}（{len(days)} 天）")
        if len(lines) >= limit:
            break
    if len(buckets) > limit:
        lines.append(f"…另有 {len(buckets) - limit} 组占用")
    return lines


def add_staff(
    *,
    staff: str,
    chinese: str,
    staff_no: str,
    grade: str,
    location: str,
    region: str,
    plan_join_date: date,
) -> tuple[bool, str]:
    """入职：只写 Staff List。"""
    sn = normalize_staff_no(staff_no)
    name = str(staff or "").strip()
    cn = str(chinese or "").strip()
    missing: list[str] = []
    if not name:
        missing.append("Staff（英文名）")
    if not cn:
        missing.append("Chinese")
    if not sn:
        missing.append("StaffNo")
    if plan_join_date is None:
        missing.append("Plan_join_date")
    if not str(grade or "").strip():
        missing.append("Grade")
    if not str(location or "").strip():
        missing.append("Location")
    if not str(region or "").strip():
        missing.append("Region")
    if missing:
        return False, "请填写全部必填项：" + "、".join(missing)

    pl = load_staff_list()
    hit = pl[pl["StaffNo"].map(normalize_staff_no) == sn] if not pl.empty else pl
    if not hit.empty:
        r0 = hit.iloc[0]
        exist_name = str(r0.get("Staff") or "").strip() or "—"
        exist_st = str(r0.get("Status") or "").strip() or "—"
        return False, f"StaffNo {sn} 已在花名册中（{exist_name}，Status={exist_st}），不允许重复添加"

    row = {
        "Location": str(location).strip(),
        "Staff": name,
        "Chinese": str(chinese or "").strip(),
        "Grade": str(grade).strip(),
        "StaffNo": sn,
        "Region": str(region or "").strip(),
        "Status": "active",
        "CN_HK": derive_cn_hk(location),
        "Plan_join_date": pd.Timestamp(plan_join_date),
        "Plan_leave_date": pd.NaT,
    }
    after = {
        "Staff": name,
        "Chinese": str(chinese or "").strip(),
        "StaffNo": sn,
        "Grade": str(grade).strip(),
        "Location": str(location).strip(),
        "Region": str(region or "").strip(),
        "CN_HK": derive_cn_hk(location),
        "Status": "active",
        "Plan_join_date": plan_join_date.isoformat(),
        "Plan_leave_date": "",
    }
    write_staff_list_rows(
        pd.DataFrame([row]),
        action_type="staff_join",
        staff_no=sn,
        summary=(
            f"入职 {name}（{sn}）：Grade={after['Grade']}，Location={after['Location']}，"
            f"Region={after['Region'] or '—'}，Plan_join={after['Plan_join_date']}"
        ),
        before_snapshot="",
        after_snapshot=after,
        level="P1",
    )
    ok_cal, cal_msg = apply_employment_calendar_for_staff(sn)
    if not ok_cal:
        return True, f"已登记入职 {name}（{sn}），但日历更新失败：{cal_msg}"
    return True, f"已登记入职 {name}（{sn}），并已写入/更新日历。"


def _fmt_field(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "（空）"
    try:
        if pd.isna(v):
            return "（空）"
    except (TypeError, ValueError):
        pass
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date) and not isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, pd.Timestamp):
        if pd.isna(v):
            return "（空）"
        return v.date().isoformat()
    s = str(v).strip()
    if not s or s.lower() in ("nan", "none", "<na>", "nat"):
        return "（空）"
    return s


def validate_join_before_leave(join_d: date | None, leave_d: date | None) -> str | None:
    """有入职日与离职日时：离职日须 ≥ 入职日 + 1 天。通过返回 None，否则返回提示。"""
    if join_d is None or leave_d is None:
        return None
    if leave_d < join_d + timedelta(days=1):
        return (
            f"离职日期必须在入职日期后至少 1 天"
            f"（入职 {_fmt_field(join_d)}，离职 {_fmt_field(leave_d)}）"
        )
    return None


def update_staff(
    staff_no: str,
    *,
    staff: str | None = None,
    chinese: str | None = None,
    grade: str | None = None,
    location: str | None = None,
    region: str | None = None,
    plan_join_date: date | None = ...,
    plan_leave_date: date | None = ...,
) -> tuple[bool, str]:
    """改档：只写 Staff List。StaffNo 不可改。plan_* 传 ... 表示不改；传 None 表示清空。"""
    sn = normalize_staff_no(staff_no)
    pl = load_staff_list()
    mask = pl["StaffNo"].map(normalize_staff_no) == sn
    if not mask.any():
        return False, f"未找到 StaffNo {sn}"

    idx = pl.index[mask][0]
    before_row = pl.loc[idx]
    display = str(before_row.get("Staff") or sn).strip()

    # 先算目标值，再与旧值比，只记真正变更的字段
    targets: dict[str, Any] = {}
    if staff is not None:
        targets["Staff"] = str(staff).strip()
    if chinese is not None:
        targets["Chinese"] = str(chinese).strip()
    if grade is not None:
        targets["Grade"] = str(grade).strip()
    if location is not None:
        targets["Location"] = str(location).strip()
        targets["CN_HK"] = derive_cn_hk(location)
    if region is not None:
        targets["Region"] = str(region).strip()
    if plan_join_date is not ...:
        if plan_join_date is not None:
            hits_join = occupancy_before(sn, plan_join_date)
            if hits_join:
                lines = occupancy_summary_lines(hits_join)
                return False, (
                    "计划入职日之前仍有项目占用（confirmed / tentative），"
                    "请先到「修改项目」调整或释放：\n- " + "\n- ".join(lines)
                )
        targets["Plan_join_date"] = plan_join_date
    if plan_leave_date is not ...:
        if plan_leave_date is not None:
            hits = occupancy_on_or_after(sn, plan_leave_date)
            if hits:
                lines = occupancy_summary_lines(hits)
                return False, "计划离职日及之后仍有项目占用，请先到「修改项目」释放：\n- " + "\n- ".join(lines)
        targets["Plan_leave_date"] = plan_leave_date

    def _eff_str(col: str) -> str:
        if col in targets:
            return str(targets[col] or "").strip()
        return str(before_row.get(col) or "").strip()

    eff_join = _to_date(targets["Plan_join_date"]) if "Plan_join_date" in targets else _to_date(before_row.get("Plan_join_date"))
    eff_leave = _to_date(targets["Plan_leave_date"]) if "Plan_leave_date" in targets else _to_date(before_row.get("Plan_leave_date"))
    missing: list[str] = []
    if not _eff_str("Staff"):
        missing.append("Staff（英文名）")
    if not _eff_str("Chinese"):
        missing.append("Chinese")
    if not _eff_str("Grade"):
        missing.append("Grade")
    if not _eff_str("Location"):
        missing.append("Location")
    if not _eff_str("Region"):
        missing.append("Region")
    # Plan_join_date：老员工可空（改档唯一例外）；新增入职仍必填
    if missing:
        return False, "请填写全部必填项：" + "、".join(missing)
    bad = validate_join_before_leave(eff_join, eff_leave)
    if bad:
        return False, bad

    changes: list[str] = []

    before_snap: dict[str, str] = {}
    after_snap: dict[str, str] = {}
    for col, new_v in targets.items():
        old_v = before_row.get(col)
        old_s = _fmt_field(old_v)
        if col in ("Plan_join_date", "Plan_leave_date"):
            new_s = _fmt_field(new_v)
            same = _to_date(old_v) == _to_date(new_v)
        else:
            new_s = _fmt_field(new_v)
            same = old_s == new_s
        if same:
            continue
        changes.append(f"{col} {old_s}→{new_s}")
        before_snap[col] = old_s
        after_snap[col] = new_s

    if not changes:
        return True, f"{display}（{sn}）无字段变更，未写库。"

    for col in after_snap:
        new_v = targets[col]
        if col in ("Plan_join_date", "Plan_leave_date"):
            pl.at[idx, col] = pd.Timestamp(new_v) if new_v is not None else pd.NaT
        else:
            pl.at[idx, col] = new_v

    # 清理已离职 → inactive 后，若离职日清空或推到今天及以后，自动恢复 active（否则日历看不到）
    old_status = str(before_row.get("Status") or "").strip().lower()
    reactivated = False
    if old_status == "inactive":
        today = date.today()
        if eff_leave is None or eff_leave >= today:
            pl.at[idx, "Status"] = "active"
            before_snap["Status"] = _fmt_field(before_row.get("Status"))
            after_snap["Status"] = "active"
            changes.append("Status inactive→active")
            reactivated = True

    new_name = str(pl.at[idx, "Staff"] or display).strip()
    summary = f"更新 {new_name}（{sn}）：" + "；".join(changes)
    write_staff_list_rows(
        pl.loc[[idx]].copy(),
        action_type="staff_update",
        staff_no=sn,
        summary=summary,
        before_snapshot=before_snap,
        after_snapshot=after_snap,
        level="P2",
    )
    plan_touched = any(c in after_snap for c in ("Plan_join_date", "Plan_leave_date"))
    if plan_touched or reactivated:
        ok_cal, cal_msg = apply_employment_calendar_for_staff(sn)
        if not ok_cal:
            return True, f"已更新 {new_name}（{sn}），但日历更新失败：{cal_msg}"
        extra = "；已恢复 active" if reactivated else ""
        return True, f"已更新 {new_name}（{sn}），并已按计划日期重画日历{extra}。"
    return True, f"已更新 {new_name}（{sn}）。"


def set_leave_date(staff_no: str, leave_date: date) -> tuple[bool, str]:
    """离职登记：写 Plan_leave_date（仍 active），并立即重画离职日后日历灰。"""
    if leave_date is None:
        return False, "请填写计划离职日"
    sn = normalize_staff_no(staff_no)
    pl = load_staff_list()
    mask = pl["StaffNo"].map(normalize_staff_no) == sn
    if not mask.any():
        return False, f"未找到 StaffNo {sn}"
    row = pl.loc[mask].iloc[0]
    if str(row.get("Status") or "").strip().lower() == "inactive":
        return False, f"{sn} 已是 inactive，无需再登记离职"

    bad = validate_join_before_leave(_to_date(row.get("Plan_join_date")), leave_date)
    if bad:
        return False, bad

    hits = occupancy_on_or_after(sn, leave_date)
    if hits:
        lines = occupancy_summary_lines(hits)
        return False, "计划离职日及之后仍有项目占用，请先到「修改项目」释放：\n- " + "\n- ".join(lines)

    idx = pl.index[mask][0]
    old_leave = _fmt_field(row.get("Plan_leave_date"))
    name = str(row.get("Staff") or sn).strip()
    pl.at[idx, "Plan_leave_date"] = pd.Timestamp(leave_date)
    write_staff_list_rows(
        pl.loc[[idx]].copy(),
        action_type="staff_leave_set",
        staff_no=sn,
        summary=(
            f"登记离职 {name}（{sn}）：Plan_leave_date {old_leave}→{leave_date.isoformat()}"
            f"（Status 仍为 active，已更新日历灰）"
        ),
        before_snapshot={"Plan_leave_date": old_leave, "Status": _fmt_field(row.get("Status"))},
        after_snapshot={"Plan_leave_date": leave_date.isoformat(), "Status": "active"},
        level="P1",
    )
    ok_cal, cal_msg = apply_employment_calendar_for_staff(sn)
    if not ok_cal:
        return True, f"已登记离职日 {leave_date.isoformat()}，但日历更新失败：{cal_msg}"
    return True, f"已登记离职日 {leave_date.isoformat()}，并已将离职日起日历标为不可订灰格。"


@dataclass
class SyncPersonPreview:
    staff_no: str
    staff: str
    inactivate: bool = False
    skip_reason: str = ""


@dataclass
class SyncPreview:
    people: list[SyncPersonPreview] = field(default_factory=list)
    cal_end: date | None = None

    @property
    def to_inactivate(self) -> list[SyncPersonPreview]:
        return [p for p in self.people if p.inactivate]

    @property
    def to_skip(self) -> list[SyncPersonPreview]:
        return [p for p in self.people if p.skip_reason]


def _calendar_date_set(cal: pd.DataFrame, staff_no: str) -> set[date]:
    sn = normalize_staff_no(staff_no)
    sub = cal[cal["StaffNo"].map(normalize_staff_no) == sn]
    out: set[date] = set()
    for v in sub["work_date"]:
        d = _to_date(v)
        if d is not None:
            out.add(d)
    return out


def _peer_day_kind(r) -> str:
    """单行归类：holiday | weekend | workday（含占用日，供调休多数票）。"""
    ot = _norm_occ(r.get("occupancy_type"))
    dt = _norm_occ(r.get("day_type"))
    if ot == "holiday" or dt == "holiday":
        return "holiday"
    if ot == "weekend" or dt == "weekend":
        return "weekend"
    return "workday"


def _day_kind_from_tmpl(d: date, tmpl: dict[date, str]) -> str:
    """模板优先；未命中则自然周末→weekend，其余→workday。"""
    if d in tmpl:
        return tmpl[d]
    if d.weekday() >= 5:
        return "weekend"
    return "workday"


def _holiday_weekend_template(
    cal: pd.DataFrame | None,
    cn_hk: str,
    *,
    start: date | None = None,
    end: date | None = None,
) -> dict[date, str]:
    """同 CN_HK 假日/调休骨架（多数票，避免并集污染）。雇佣灰不计。

    - 工作日：≥50% holiday → holiday；≥50% weekend → weekend
    - 自然周末：默认不进表（调用方当 weekend）；≥50% workday → workday（调休）
      周末若 ≥50% holiday 亦写入 holiday
    cal 可空：有 start/end 时按同区 active 同事切片打库。
    """
    staff = load_staff_list()
    if staff.empty or "CN_HK" not in staff.columns:
        return {}
    peers = staff[
        (staff["CN_HK"].astype(str) == str(cn_hk))
        & (staff["Status"].astype(str).str.strip().str.lower() == "active")
    ]
    nos = sorted({normalize_staff_no(x) for x in peers["StaffNo"].tolist() if normalize_staff_no(x)})
    n_peer = len(nos)
    if n_peer == 0:
        return {}
    if cal is not None and not cal.empty:
        sub = cal[cal["StaffNo"].map(normalize_staff_no).isin(set(nos))].copy()
    elif start is not None and end is not None:
        sub = load_staff_calendar_range(start, end, staff_nos=nos)
    else:
        return {}
    if sub.empty:
        return {}
    # date → {staff: kind}
    marks: dict[date, dict[str, str]] = {}
    for _, r in sub.iterrows():
        if _norm_ref(r.get("occupancy_ref")) in _EMP_REFS:
            continue
        d = _to_date(r.get("work_date"))
        sn = normalize_staff_no(r.get("StaffNo"))
        if d is None or not sn:
            continue
        kind = _peer_day_kind(r)
        bucket = marks.setdefault(d, {})
        prev = bucket.get(sn, "")
        # holiday > weekend > workday
        rank = {"holiday": 3, "weekend": 2, "workday": 1}
        if rank.get(kind, 0) >= rank.get(prev, 0):
            bucket[sn] = kind
    out: dict[date, str] = {}
    thresh = max(1, int((n_peer + 1) // 2))  # ≥50%
    for d, by_sn in marks.items():
        if len(by_sn) < thresh:
            continue
        n_h = sum(1 for v in by_sn.values() if v == "holiday")
        n_we = sum(1 for v in by_sn.values() if v == "weekend")
        n_wd = sum(1 for v in by_sn.values() if v == "workday")
        if d.weekday() >= 5:
            if n_h >= thresh:
                out[d] = "holiday"
            elif n_wd >= thresh:
                out[d] = "workday"  # 调休：周末变可订工作日
            # 多数 weekend → 省略，调用方按自然周末处理
        else:
            if n_h >= thresh:
                out[d] = "holiday"
            elif n_we >= thresh:
                out[d] = "weekend"
            # 多数 workday → 省略，调用方当普通工作日
    return out


def list_staff_needing_calendar_sync(*, today: date | None = None) -> list[str]:
    """active 且有 Plan_join、日历完全缺失的 StaffNo（供侧栏提示）。"""
    del today  # 签名保留；判定不依赖 today
    staff = load_staff_list()
    if staff.empty:
        return []
    from . import config as _cfg

    if _cfg.DB_BACKEND == "sqlite":
        from .sqlite_store import staff_nos_present_in_calendar

        present = staff_nos_present_in_calendar()
    else:
        from .data_loader import load_staff_calendar

        cal = load_staff_calendar()
        present = (
            set(cal["StaffNo"].dropna().map(normalize_staff_no).unique())
            if not cal.empty
            else set()
        )
    out: list[str] = []
    for _, r in staff.iterrows():
        if str(r.get("Status") or "").strip().lower() != "active":
            continue
        join_d = _to_date(r.get("Plan_join_date"))
        if join_d is None:
            continue
        sn = normalize_staff_no(r.get("StaffNo"))
        if sn and sn not in present:
            out.append(sn)
    return out


def preview_employment_sync(*, today: date | None = None) -> SyncPreview:
    """预览「执行同步」：仅到期 inactive / 因占用跳过。"""
    today = today or date.today()
    staff = load_staff_list()
    preview = SyncPreview()
    _, end_d = staff_calendar_date_bounds()
    preview.cal_end = end_d

    for _, r in staff.iterrows():
        sn = normalize_staff_no(r.get("StaffNo"))
        if not sn:
            continue
        if str(r.get("Status") or "").strip().lower() != "active":
            continue
        leave_d = _to_date(r.get("Plan_leave_date"))
        if leave_d is None or leave_d >= today:
            continue
        name = str(r.get("Staff") or sn)
        hits = occupancy_on_or_after(sn, leave_d)
        if hits:
            preview.people.append(
                SyncPersonPreview(
                    staff_no=sn,
                    staff=name,
                    skip_reason="离职日及之后仍有占用",
                )
            )
        else:
            preview.people.append(
                SyncPersonPreview(
                    staff_no=sn,
                    staff=name,
                    inactivate=True,
                )
            )
    return preview


def _iter_days(start: date, end: date):
    cur = start
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


def _is_blocking_row(r) -> bool:
    return _norm_occ(r.get("occupancy_type")) in _BLOCK_OCC


def _is_real_hard_day(r) -> bool:
    ot = _norm_occ(r.get("occupancy_type"))
    dt = _norm_occ(r.get("day_type"))
    ref = _norm_ref(r.get("occupancy_ref"))
    if ref in _EMP_REFS:
        return False
    return ot in ("weekend", "holiday") or dt in ("weekend", "holiday")


def _row_free_workday(staff_name: str, staff_no: str, day: date, stamp: str, office: str = "") -> dict:
    row = {
        "staff_name": staff_name,
        "StaffNo": staff_no,
        "work_date": pd.Timestamp(day),
        "day_type": "workday",
        "occupancy_type": None,
        "occupancy_ref": None,
        "Opp_code": None,
        "allocation_pct": None,
        "is_bookable": True,
        "last_updated": stamp,
    }
    if office:
        row["office"] = office
    return row


def _row_emp_grey(
    staff_name: str, staff_no: str, day: date, stamp: str, ref: str, *, office: str = "",
) -> dict:
    row = {
        "staff_name": staff_name,
        "StaffNo": staff_no,
        "work_date": pd.Timestamp(day),
        "day_type": "weekend",
        "occupancy_type": "weekend",
        "occupancy_ref": ref,
        "Opp_code": None,
        "allocation_pct": None,
        "is_bookable": False,
        "last_updated": stamp,
    }
    if office:
        row["office"] = office
    return row


def _row_template_hard(
    staff_name: str, staff_no: str, day: date, stamp: str, kind: str, *, office: str = "",
) -> dict:
    row = {
        "staff_name": staff_name,
        "StaffNo": staff_no,
        "work_date": pd.Timestamp(day),
        "day_type": kind,
        "occupancy_type": kind,
        "occupancy_ref": None,
        "Opp_code": None,
        "allocation_pct": None,
        "is_bookable": False,
        "last_updated": stamp,
    }
    if office:
        row["office"] = office
    return row


def _apply_day_kind(
    cal: pd.DataFrame,
    idx,
    *,
    kind: str,
    ref,
    bookable: bool,
    stamp: str,
) -> None:
    cal.at[idx, "day_type"] = kind
    cal.at[idx, "occupancy_type"] = None if kind == "workday" else kind
    cal.at[idx, "occupancy_ref"] = ref
    cal.at[idx, "Opp_code"] = None
    cal.at[idx, "allocation_pct"] = None
    cal.at[idx, "is_bookable"] = bookable
    cal.at[idx, "last_updated"] = stamp


def _calendar_end(cal: pd.DataFrame) -> date | None:
    if cal is None or cal.empty or cal["work_date"].isna().all():
        return None
    return _to_date(cal["work_date"].max())


def _calendar_start(cal: pd.DataFrame) -> date | None:
    if cal is None or cal.empty or cal["work_date"].isna().all():
        return None
    return _to_date(cal["work_date"].min())


def apply_employment_calendar_for_staff(staff_no: str) -> tuple[bool, str]:
    """按该人 Plan_*：补日历至期末，并重画 pre_join / post_leave 雇佣灰。

    有 Plan_join 时：从 max(全库起点, join 月往前 2 个月的月初) 补到期末；
    入职前工作日标 pre_join 灰（避免只从 join 起写导致入职前无行）。
    只读写该人日历行（+ 同区同事切片做假日模板），不整表写库。
    """
    sn = normalize_staff_no(staff_no)
    if not sn:
        return False, "StaffNo 无效"
    pl = load_staff_list()
    hit = pl[pl["StaffNo"].map(normalize_staff_no) == sn]
    if hit.empty:
        return False, f"未找到 StaffNo {sn}"
    r = hit.iloc[0]
    start_d, end_d = staff_calendar_date_bounds()
    if end_d is None:
        return False, "Staff Calendar 无有效日期"

    cal = load_staff_calendar_for_staff(sn)
    if "occupancy_ref" not in cal.columns:
        cal["occupancy_ref"] = None

    join_d = _to_date(r.get("Plan_join_date"))
    leave_d = _to_date(r.get("Plan_leave_date"))
    name = str(r.get("Staff") or sn)
    loc = str(r.get("Location") or "")
    cn_hk = str(r.get("CN_HK") or derive_cn_hk(loc))

    fill_from: date | None = None
    have = _calendar_date_set(cal, sn)
    if join_d is not None:
        fill_from = _pre_join_fill_from(join_d)
        if start_d is not None and fill_from < start_d:
            fill_from = start_d
    elif leave_d is not None and have and max(have) < end_d:
        fill_from = max(have) + timedelta(days=1)

    tmpl_lo = fill_from or start_d or end_d
    tmpl = _holiday_weekend_template(
        None, cn_hk, start=tmpl_lo, end=end_d,
    )
    stamp = now_stamp()
    leave_blocked = False
    if leave_d is not None:
        leave_blocked = bool(occupancy_on_or_after(sn, leave_d, cal=cal))

    # 有入职日：[join 月−2 的月初, 期末]（不低于全库起点）；入职前标灰。仅离职：向后补。
    if fill_from is not None and fill_from <= end_d:
        new_rows: list[dict] = []
        for d in _iter_days(fill_from, end_d):
            if d in have:
                continue
            kind = _day_kind_from_tmpl(d, tmpl)
            if join_d is not None and d < join_d:
                if kind in ("holiday", "weekend"):
                    new_rows.append(_row_template_hard(name, sn, d, stamp, kind, office=loc))
                else:
                    # 含调休 workday：入职前仍画雇佣灰
                    new_rows.append(_row_emp_grey(name, sn, d, stamp, EMP_REF_PRE_JOIN, office=loc))
            elif leave_d is not None and d >= leave_d and not leave_blocked:
                if kind in ("holiday", "weekend"):
                    new_rows.append(_row_template_hard(name, sn, d, stamp, kind, office=loc))
                else:
                    new_rows.append(_row_emp_grey(name, sn, d, stamp, EMP_REF_POST_LEAVE, office=loc))
            elif kind in ("holiday", "weekend"):
                new_rows.append(_row_template_hard(name, sn, d, stamp, kind, office=loc))
            else:
                new_rows.append(_row_free_workday(name, sn, d, stamp, office=loc))
        if new_rows:
            cal = pd.concat([cal, pd.DataFrame(new_rows)], ignore_index=True)
            if "occupancy_ref" not in cal.columns:
                cal["occupancy_ref"] = None

    idxs = cal.index[cal["StaffNo"].map(normalize_staff_no) == sn]
    if len(idxs) == 0:
        return False, "日历仍无该员工行（请确认 Plan_join_date 与日历期末）"

    for i in idxs:
        ref0 = _norm_ref(cal.at[i, "occupancy_ref"] if "occupancy_ref" in cal.columns else None)
        if ref0 in _EMP_REFS and not _is_blocking_row(cal.loc[i]):
            wd = _to_date(cal.at[i, "work_date"])
            if wd is None:
                continue
            kind = _day_kind_from_tmpl(wd, tmpl)
            if kind in ("holiday", "weekend"):
                _apply_day_kind(cal, i, kind=kind, ref=None, bookable=False, stamp=stamp)
            else:
                _apply_day_kind(cal, i, kind="workday", ref=None, bookable=True, stamp=stamp)

    for i in idxs:
        if _is_blocking_row(cal.loc[i]):
            continue
        wd = _to_date(cal.at[i, "work_date"])
        if wd is None:
            continue
        ref0 = _norm_ref(cal.at[i, "occupancy_ref"])
        ot0 = _norm_occ(cal.at[i, "occupancy_type"])
        dt0 = _norm_occ(cal.at[i, "day_type"])
        if ref0 not in _EMP_REFS and (ot0 in ("weekend", "holiday") or dt0 in ("weekend", "holiday")):
            continue
        want = ""
        if join_d is not None and wd < join_d:
            want = EMP_REF_PRE_JOIN
        elif leave_d is not None and wd >= leave_d and not leave_blocked:
            want = EMP_REF_POST_LEAVE
        if not want:
            continue
        # 假日/自然周末保持硬锁；调休 workday 与普通工作日一样可画雇佣灰
        if _day_kind_from_tmpl(wd, tmpl) in ("holiday", "weekend"):
            continue
        _apply_day_kind(cal, i, kind="weekend", ref=want, bookable=False, stamp=stamp)

    staff_rows = cal[cal["StaffNo"].map(normalize_staff_no) == sn].copy()
    write_staff_calendar_for_staff(
        staff_no=sn,
        rows=staff_rows,
        action_type="staff_cal_paint",
        source="ui",
        summary=f"按 Plan 更新 {name}（{sn}）日历 join={_fmt_field(join_d)} leave={_fmt_field(leave_d)}",
        level="P1",
    )
    if leave_blocked:
        return True, "日历已更新，但离职日后仍有占用，未覆盖那些天的灰格"
    return True, "ok"


def sync_staff_calendar_employment(*, today: date | None = None) -> tuple[bool, str, SyncPreview]:
    """执行同步：仅将 Plan_leave < 今天 且无跨期占用的人 Status→inactive。

    花名册保留该人（不删 Staff List 行）；不改日历格（离职灰由登记离职即时完成）。
    排班视图按 Status 过滤后不再展示。
    """
    today = today or date.today()
    staff = load_staff_list()
    inactive_nos: list[str] = []
    skip_nos: list[str] = []
    touched_rows: list[pd.Series] = []

    for _, r in staff.iterrows():
        sn = normalize_staff_no(r.get("StaffNo"))
        if not sn:
            continue
        if str(r.get("Status") or "").strip().lower() != "active":
            continue
        leave_d = _to_date(r.get("Plan_leave_date"))
        if leave_d is None or leave_d >= today:
            continue
        if occupancy_on_or_after(sn, leave_d):
            skip_nos.append(sn)
            continue
        row = r.copy()
        row["Status"] = "inactive"
        touched_rows.append(row)
        inactive_nos.append(sn)

    def _nos_bit(label: str, nos: list[str], *, limit: int = 8) -> str:
        if not nos:
            return f"{label} 0"
        uniq = list(dict.fromkeys(nos))
        shown = "、".join(uniq[:limit])
        more = f" 等{len(uniq)}人" if len(uniq) > limit else ""
        return f"{label} {len(uniq)}（{shown}{more}）"

    if touched_rows:
        write_staff_list_rows(
            pd.DataFrame(touched_rows),
            action_type="staff_sync",
            source="ui",
            staff_no=",".join(list(dict.fromkeys(inactive_nos))[:20]),
            summary=_nos_bit("同步后 Status→inactive", inactive_nos),
            after_snapshot={"inactive": inactive_nos, "skipped": skip_nos},
            level="P1",
        )
    clear_data_cache()
    msg = f"同步完成：设为 inactive {len(set(inactive_nos))} 人，跳过 {len(set(skip_nos))} 人。"
    if skip_nos:
        msg += " 跳过者离职日后仍有占用，请先释放后再同步。"
    if not inactive_nos and not skip_nos:
        msg = "当前无需同步（没有 Plan_leave 已早于今天的在职员工）。"
    return True, msg, preview_employment_sync(today=today)
