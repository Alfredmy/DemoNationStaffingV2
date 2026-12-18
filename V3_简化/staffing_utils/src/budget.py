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


def workdays_for_staff(
    staff_no: str,
    start,
    end,
    cal: pd.DataFrame | None = None,
) -> int:
    """按个人日历可订日计数（与写盘 is_hard_blocked 一致，含调休/区域假日）。"""
    from .capacity import is_hard_blocked
    from .data_loader import normalize_staff_no

    s, e = to_date(start), to_date(end)
    if not s or not e or e < s:
        return 0
    sn = normalize_staff_no(staff_no)
    if not sn:
        return 0
    frame = cal if cal is not None else load_staff_calendar()
    n = 0
    cur = s
    while cur <= e:
        if not is_hard_blocked(frame, sn, cur):
            n += 1
        cur += timedelta(days=1)
    return n


def norm_allocation_pct(allocation_pct: float | int | None) -> float:
    """占用% 归一为 50 或 100（与 slot_cost 一致）。"""
    try:
        pct = float(allocation_pct)
    except (TypeError, ValueError):
        pct = 100.0
    if pct not in (50.0, 100.0):
        pct = 100.0 if pct > 50 else 50.0
    return pct


def fte_workdays(workdays: int, allocation_pct: float | int | None = 100) -> float:
    """折合工作日 = 日历工作日 × (占用%/100)。"""
    wd = max(0, int(workdays or 0))
    return wd * (norm_allocation_pct(allocation_pct) / 100.0)


def fte_hours(workdays: int, allocation_pct: float | int | None = 100) -> float:
    """折合工时 = 折合工作日 × 每日工时。"""
    return fte_workdays(workdays, allocation_pct) * float(config.HOURS_PER_WORKDAY)


def explicit_holidays_from_calendar() -> set:
    """仅 day_type / occupancy_type == holiday 的明确假日（不含「工作日标成 weekend」）。"""
    cal = load_staff_calendar()
    if cal is None or cal.empty or "work_date" not in cal.columns:
        return set()
    wd = pd.to_datetime(cal["work_date"], errors="coerce")
    valid = wd.notna()
    if not valid.any():
        return set()
    hol = pd.Series(False, index=cal.index)
    for col in ("day_type", "occupancy_type"):
        if col not in cal.columns:
            continue
        hol |= cal[col].astype(str).str.strip().str.lower().eq("holiday")
    if not hol.any():
        return set()
    return set(wd.loc[valid & hol].dt.date.unique())


def holidays_from_calendar() -> set:
    """从 Staff Calendar 提取公司非工作日（全局假日集合）。

    - day_type / occupancy_type == holiday → 计入
    - 工作日被标成 weekend（如圣诞）：仅当**当天多数行**如此标记才计入
      （避免单行脏数据把全员该日当成假日，导致甘特/预算工作日被掏空）
    - 普通周六日不必进集合（iter_workdays 已按 weekday 跳过）

    注意：NPT 新增请假勿直接用本函数做「可写日」过滤——真实库常把空闲模板
    工作日标成 weekend，多数票会误杀整段；NPT 应使用 explicit_holidays +
    该人员 is_hard_blocked。
    """
    cal = load_staff_calendar()
    if cal is None or cal.empty or "work_date" not in cal.columns:
        return set()
    wd = pd.to_datetime(cal["work_date"], errors="coerce")
    valid = wd.notna()
    if not valid.any():
        return set()
    out: set = set(explicit_holidays_from_calendar())

    # 工作日 + 标成 weekend：按日看占比，过半才视为公司假日（预算/甘特用）
    we = pd.Series(False, index=cal.index)
    for col in ("day_type", "occupancy_type"):
        if col not in cal.columns:
            continue
        we |= cal[col].astype(str).str.strip().str.lower().eq("weekend")
    weekday = valid & (wd.dt.weekday < 5)
    if (weekday & we).any():
        tmp = pd.DataFrame({"_d": wd.loc[weekday].dt.date, "_we": we.loc[weekday].to_numpy()})
        share = tmp.groupby("_d")["_we"].mean()
        out |= set(share[share >= 0.5].index.tolist())
    return out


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
    *,
    workdays: int | None = None,
) -> float:
    """成本 = 费率 × 工作日 × 8h × FRR × (allocation_pct/100)。

    workdays: 若给定则按实际占用日数计（多段/挖洞后）；否则按 begin–end 工作日。
    """
    wd = int(workdays) if workdays is not None else workdays_between(start, end, holidays)
    if wd < 0:
        wd = 0
    rate = lookup_hourly_rate_cny(grade, cn_hk)
    hours = fte_hours(wd, allocation_pct)
    return rate * hours * float(frr or 0)


def budget_ok(estimated_total: float, budget: float) -> bool:
    """总成本 ≤ 预算；预算缺失或 ≤0 视为未通过（与必填预算一致）。"""
    if budget is None or (isinstance(budget, float) and pd.isna(budget)):
        return False
    try:
        b = float(budget)
    except (TypeError, ValueError):
        return False
    if b <= 0:
        return False
    try:
        return float(estimated_total) <= b
    except (TypeError, ValueError):
        return False


# 增值税：含税价 ÷ 1.06 → 不含税（落库 / 校验只用不含税）
VAT_INCLUSIVE_DIVISOR = 1.06


def to_ex_tax_budget(amount: float | int | None, *, tax_inclusive: bool) -> float:
    """由录入金额得到不含税预算。

    tax_inclusive=True → amount / 1.06；False → amount 原样。
    无效或空 → 0.0（与 money_input 空输入一致，供必填校验拦截）。
    """
    if amount is None or (isinstance(amount, float) and pd.isna(amount)):
        return 0.0
    try:
        v = float(amount)
    except (TypeError, ValueError):
        return 0.0
    if v <= 0:
        return 0.0 if v == 0 else v
    if tax_inclusive:
        return round(v / float(VAT_INCLUSIVE_DIVISOR), 2)
    return round(v, 2)


def budget_input_label(*, tax_inclusive: bool) -> str:
    """手填框标签；右侧「入库不含税预算」为自动计算只读。"""
    return "含税预算（CNY）*" if tax_inclusive else "非含税预算（CNY）*"
