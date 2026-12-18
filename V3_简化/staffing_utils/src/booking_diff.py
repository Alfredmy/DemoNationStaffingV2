"""阶段 D · Booking 区间 diff：集合差 + 仅校验新增日产能。"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Iterable, Optional

import pandas as pd

from .budget import holidays_from_calendar, to_date
from .capacity import check_capacity


def _as_date(v) -> date | None:
    return to_date(v) if not isinstance(v, date) else v


def workday_set(begin, end, *, holidays: Optional[set] = None) -> set[date]:
    b, e = _as_date(begin), _as_date(end)
    if not b or not e or e < b:
        return set()
    holidays = holidays if holidays is not None else holidays_from_calendar()
    out: set[date] = set()
    cur = b
    while cur <= e:
        if cur.weekday() < 5 and cur not in holidays:
            out.add(cur)
        cur += timedelta(days=1)
    return out


def range_diff(old_begin, old_end, new_begin, new_end, *, holidays: Optional[set] = None) -> tuple[set[date], set[date], set[date]]:
    """返回 (added, removed, kept) 工作日集合。"""
    old = workday_set(old_begin, old_end, holidays=holidays)
    new = workday_set(new_begin, new_end, holidays=holidays)
    return new - old, old - new, old & new


def booking_within_project(book_begin, book_end, proj_begin, proj_end) -> tuple[bool, str]:
    bb, be = _as_date(book_begin), _as_date(book_end)
    pb, pe = _as_date(proj_begin), _as_date(proj_end)
    if not bb or not be:
        return False, "请选择 Booking 开始与结束日期。"
    if be < bb:
        return False, "Booking 结束日期须 ≥ 开始日期。"
    if not pb or not pe:
        return False, "项目起止日期无效。"
    if bb < pb or be > pe:
        return False, (
            f"员工 Booking 须落在项目期内（{pb.strftime('%d/%m/%Y')}–{pe.strftime('%d/%m/%Y')}）。"
            "请先改项目日期，再改 Booking。"
        )
    return True, ""


def check_added_dates_capacity(
    staff_no: str,
    added: Iterable[date],
    occupancy_type: str,
    required_pct: float | int,
    *,
    cal: Optional[pd.DataFrame] = None,
    holidays: Optional[set] = None,
    exclude_opp: str | None = None,
) -> tuple[bool, str]:
    """仅对 added 工作日做产能校验；空集合视为通过。"""
    days = sorted({d for d in added if d is not None})
    if not days:
        return True, ""
    for d in days:
        cap = check_capacity(
            staff_no, d, d, occupancy_type, required_pct,
            cal=cal, holidays=holidays, exclude_opp=exclude_opp,
        )
        if not cap.ok:
            reason = cap.reasons[0] if cap.reasons else "不可订"
            return False, reason
    return True, ""
