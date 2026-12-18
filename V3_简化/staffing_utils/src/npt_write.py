"""非项目时间（leave / training）写库：按人+日期增量，不整表重写日历。"""
from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from .capacity import (
    apply_project_adjust_for_npt,
    check_capacity,
    iter_staff_workdays,
    log_yield_days,
)
from .data_loader import load_staff_calendar, normalize_staff_no
from .data_writer import now_stamp
from .write_gateway import (
    write_staff_calendar_day_patch,
    write_staff_calendar_npt_delete,
)


def _fmt_npt_dates(begin, end) -> str:
    if begin == end:
        return begin.strftime("%Y/%m/%d")
    return f"{begin.strftime('%Y/%m/%d')}–{end.strftime('%Y/%m/%d')}"


def _day_iso(d) -> str:
    if isinstance(d, pd.Timestamp):
        return d.strftime("%Y-%m-%d")
    if isinstance(d, date):
        return d.strftime("%Y-%m-%d")
    ts = pd.to_datetime(d, errors="coerce")
    if pd.isna(ts):
        return ""
    return ts.strftime("%Y-%m-%d")


def _staff_slice(cal: pd.DataFrame, staff_no: str) -> pd.DataFrame:
    sn = normalize_staff_no(staff_no)
    out = cal[cal["StaffNo"].map(normalize_staff_no) == sn].copy()
    if not out.empty and "work_date" in out.columns:
        out["work_date"] = pd.to_datetime(out["work_date"], errors="coerce")
    return out


def add_non_project_time(
    *,
    staff_no: str,
    staff_name: str,
    begin: date,
    end: date,
    occ: str,
    ref: str,
    allocation_pct: int = 100,
) -> tuple[str | None, str | None]:
    """新增 leave/training。返回 (error, warning)；成功时 error=None。"""
    sn = normalize_staff_no(staff_no)
    pct = int(allocation_pct or 100)
    if pct not in (50, 100):
        pct = 100
    occ_s = str(occ or "leave").strip().lower()
    ref_s = str(ref or "").strip()

    cal = load_staff_calendar()
    staff_cal = _staff_slice(cal, sn)
    writable = list(iter_staff_workdays(staff_cal, sn, begin, end))
    if not writable:
        return ("所选区间无工作日可写（该员工日历上均为周末/假日）。", None)

    # 排除将覆盖的同类型 NPT + 按 remain 调整项目天，再验产能（仅此人）
    prelim = staff_cal[~(
        (staff_cal["occupancy_type"].astype(str).str.lower() == occ_s)
        & (staff_cal["work_date"] >= pd.Timestamp(begin))
        & (staff_cal["work_date"] <= pd.Timestamp(end))
    )].copy()
    prelim, _ = apply_project_adjust_for_npt(
        prelim, sn, writable, npt_pct=pct, npt_occ=occ_s,
    )
    cap = check_capacity(
        sn, begin, end, occ_s, pct, cal=prelim, holidays=None,
    )
    if not cap.ok:
        return (f"产能不足：{cap.reasons[0] if cap.reasons else '区间内不可订'}", None)

    new_rows = []
    stamp = now_stamp()
    for cur in writable:
        new_rows.append({
            "staff_name": staff_name,
            "StaffNo": sn,
            "work_date": pd.Timestamp(cur),
            "day_type": "workday",
            "occupancy_type": occ_s,
            "occupancy_ref": ref_s,
            "Opp_code": None,
            "allocation_pct": pct,
            "is_bookable": False,
            "last_updated": stamp,
            "office": "",
        })
    days = [n["work_date"] for n in new_rows]
    staff_cal, yields = apply_project_adjust_for_npt(
        staff_cal, sn, days, npt_pct=pct, npt_occ=occ_s,
    )
    drop = (
        (staff_cal["work_date"].isin(days))
        & (
            (staff_cal["occupancy_type"].astype(str).str.lower() == occ_s)
            | staff_cal["occupancy_type"].isna()
            | (staff_cal["occupancy_type"].astype(str).str.strip() == "")
            | (staff_cal["occupancy_type"].astype(str).str.lower() == "nan")
        )
    )
    staff_cal = pd.concat([staff_cal[~drop], pd.DataFrame(new_rows)], ignore_index=True)

    day_isos = sorted({_day_iso(d) for d in days if _day_iso(d)})
    day_ts = {pd.Timestamp(d) for d in day_isos}
    patch = staff_cal[staff_cal["work_date"].isin(day_ts)].copy()

    name = str(staff_name or "")
    date_txt = _fmt_npt_dates(begin, end)
    summary = (
        f"新增非项目时间 · {occ_s}/{ref_s} · {name}({sn}) "
        f"· {pct}% · {date_txt}"
    )
    if yields:
        n_clear = sum(1 for y in yields if y.get("action") != "shrink")
        n_shrink = sum(1 for y in yields if y.get("action") == "shrink")
        bits_sum = []
        if n_clear:
            bits_sum.append(f"清空项目 {n_clear} 天")
        if n_shrink:
            bits_sum.append(f"缩% {n_shrink} 天")
        if bits_sum:
            summary += " · " + "、".join(bits_sum)

    write_staff_calendar_day_patch(
        staff_no=sn,
        day_isos=day_isos,
        rows=patch,
        action_type="npt_add",
        source="ui",
        summary=summary,
        level="P2",
    )
    if yields:
        log_yield_days(
            yields,
            npt_occ=occ_s,
            npt_ref=ref_s,
            staff_label=f"{name}({sn})",
            npt_pct=pct,
        )

    if not yields:
        return (None, None)
    n_clear = sum(1 for y in yields if y.get("action") != "shrink")
    n_shrink = sum(1 for y in yields if y.get("action") == "shrink")
    bits: list[str] = []
    if n_clear:
        bits.append(f"已清空 {n_clear} 条项目天")
    if n_shrink:
        bits.append(f"已缩减 {n_shrink} 条项目占用%")
    bits.append("（P0 yield_day，见通知中心；不补人）。")
    return (None, " ".join(bits))


def delete_non_project_time(
    *,
    staff_no: str,
    staff_label: str,
    work_dates: list[Any],
) -> tuple[str | None, str | None]:
    """删除勾选日上的 leave/training。返回 (error, warning)。"""
    sn = normalize_staff_no(staff_no)
    day_isos = sorted({_day_iso(d) for d in (work_dates or []) if _day_iso(d)})
    if not sn or not day_isos:
        return ("未选择有效日期。", None)
    if len(day_isos) == 1:
        date_txt = day_isos[0].replace("-", "/")
    else:
        date_txt = f"{day_isos[0].replace('-', '/')}–{day_isos[-1].replace('-', '/')}"
    label = staff_label or sn
    n = write_staff_calendar_npt_delete(
        staff_no=sn,
        day_isos=day_isos,
        action_type="npt_del",
        source="ui",
        summary=f"删除非项目时间 · {label} · {date_txt}",
        level="P2",
    )
    if n <= 0:
        return ("未删除任何 leave/training 行（可能已被清掉）。", None)
    return (None, f"删除成功：已释放 {label} · {n} 行为空闲（{date_txt}）。")
