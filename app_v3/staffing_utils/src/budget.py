"""预算与成本计算。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

import pandas as pd

from . import config
from .data_loader import load_charge_rate, load_staff_calendar


def to_date(d) -> date:
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    if isinstance(d, str) and d:
        return datetime.strptime(d, config.DATE_FMT).date()
    if pd.isna(d):
        return None
    return None


def workdays_between(start, end, holidays: Optional[set] = None) -> int:
    """含首尾工作日数；周末不计；holidays 视为非工作日。"""
    s, e = to_date(start), to_date(end)
    if not s or not e or e < s:
        return 0
    holidays = holidays or set()
    n = 0
    cur = s
    while cur <= e:
        if cur.weekday() < 5 and cur not in holidays:
            n += 1
        cur += timedelta(days=1)
    return n


def holidays_from_calendar() -> set:
    """从 Staff Calendar 提取 day_type == holiday 的日期。"""
    cal = load_staff_calendar()
    hd = cal[cal["day_type"] == "holiday"]["work_date"].dropna().dt.date.unique()
    return set(hd)


def _rate_table() -> pd.DataFrame:
    """返回 Grade x CN_HK -> CNY 小时费率。"""
    cr = load_charge_rate().copy()
    cr["rate_cny"] = cr.apply(
        lambda r: r["Hourly standard"]
        if r["Currency"] == "CNY"
        else r["Hourly standard"] * config.HKD_TO_CNY,
        axis=1,
    )
    return cr[["Grade", "CN_HK", "rate_cny"]]


def lookup_hourly_rate_cny(grade: str, cn_hk: str) -> float:
    tbl = _rate_table()
    hit = tbl[(tbl["Grade"] == grade) & (tbl["CN_HK"] == cn_hk)]
    if not hit.empty:
        return float(hit.iloc[0]["rate_cny"])
    # 退而求其次：同 Grade
    hit = tbl[tbl["Grade"] == grade]
    if not hit.empty:
        return float(hit.iloc[0]["rate_cny"])
    return 0.0


def slot_cost(
    grade: str,
    cn_hk: str,
    start,
    end,
    frr: float,
    holidays: Optional[set] = None,
    allocation_pct: float | int = 100,
) -> float:
    """成本 = 费率 × 工作日 × 8h × FRR × (allocation_pct/100)。"""
    wd = workdays_between(start, end, holidays)
    rate = lookup_hourly_rate_cny(grade, cn_hk)
    hours = wd * config.HOURS_PER_WORKDAY
    try:
        pct = float(allocation_pct)
    except (TypeError, ValueError):
        pct = 100.0
    if pct not in (50.0, 100.0):
        pct = 100.0 if pct > 50 else 50.0
    return rate * hours * float(frr or 0) * (pct / 100.0)


def budget_ok(estimated_total: float, budget: float) -> bool:
    if budget is None or pd.isna(budget):
        return True
    return float(estimated_total) <= float(budget)
