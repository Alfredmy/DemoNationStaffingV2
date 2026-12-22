"""工作日与预算计算。预算未通过则禁止进入下一步（见 question.md Q4）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterable, Optional, Union

import pandas as pd

from .config import HKD_TO_CNY, HOURS_PER_WORKDAY


DateLike = Union[date, datetime, pd.Timestamp]


def to_date(d: DateLike) -> date:
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, pd.Timestamp):
        return d.date()
    return d


def workdays_between(
    start: DateLike,
    end: DateLike,
    holiday_dates: Optional[Iterable[DateLike]] = None,
) -> int:
    """含起止日；排除周末；可选排除公共假日。"""
    s, e = to_date(start), to_date(end)
    if e < s:
        return 0
    holidays = {to_date(h) for h in (holiday_dates or [])}
    n = 0
    cur = s
    while cur <= e:
        if cur.weekday() < 5 and cur not in holidays:
            n += 1
        cur += timedelta(days=1)
    return n


def holidays_from_calendar(calendar: pd.DataFrame) -> set[date]:
    if calendar is None or calendar.empty:
        return set()
    mask = calendar["occupancy_type"].astype(str).str.lower() == "holiday"
    return set(calendar.loc[mask, "work_date"].dropna().map(to_date))


def lookup_hourly_rate_cny(
    grade: str,
    cn_hk: str,
    charge_rate: pd.DataFrame,
) -> Optional[float]:
    """返回 CNY 小时费率；HK 按汇率折算。找不到返回 None。"""
    g = str(grade).strip()
    region = str(cn_hk).strip().upper()
    cr = charge_rate.copy()
    cr["Grade"] = cr["Grade"].astype(str).str.strip()
    cr["CN_HK"] = cr["CN_HK"].astype(str).str.strip().str.upper()
    hit = cr[(cr["Grade"] == g) & (cr["CN_HK"] == region)]
    if hit.empty:
        # 试用不区分大小写
        hit = cr[(cr["Grade"].str.upper() == g.upper()) & (cr["CN_HK"] == region)]
    if hit.empty:
        return None
    rate = float(hit.iloc[0]["Hourly_standard"])
    currency = str(hit.iloc[0].get("Currency", "CNY")).strip().upper()
    if currency == "HKD" or region == "HK":
        rate = rate * HKD_TO_CNY
    return rate


def slot_cost(
    grade: str,
    cn_hk: str,
    start: DateLike,
    end: DateLike,
    frr: float,
    charge_rate: pd.DataFrame,
    holiday_dates: Optional[Iterable[DateLike]] = None,
) -> dict:
    """单个坑位/员工成本。"""
    days = workdays_between(start, end, holiday_dates)
    rate = lookup_hourly_rate_cny(grade, cn_hk, charge_rate)
    if rate is None:
        return {
            "workdays": days,
            "hours": days * HOURS_PER_WORKDAY,
            "rate_cny": None,
            "cost": None,
            "error": f"未找到费率 Grade={grade}, CN_HK={cn_hk}",
        }
    hours = days * HOURS_PER_WORKDAY
    cost = rate * hours * float(frr)
    return {
        "workdays": days,
        "hours": hours,
        "rate_cny": rate,
        "cost": cost,
        "error": None,
    }


def budget_ok(total_cost: float, budget: float) -> bool:
    return float(total_cost) <= float(budget)
