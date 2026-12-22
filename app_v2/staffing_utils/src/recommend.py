"""智能推荐：按坑位输出可用员工 + 综合分。"""
from __future__ import annotations

from typing import List

import pandas as pd

from . import enums
from .budget import holidays_from_calendar, to_date, workdays_between
from .data_loader import active_staff, load_project_experience, load_staff_calendar


def staff_free_in_range(staff_no: str, start, end, holidays=None) -> bool:
    """所选工作日内无任何已有占用（is_bookable 全部 True 或周末/假日）。"""
    s, e = to_date(start), to_date(end)
    if not s or not e:
        return True
    cal = load_staff_calendar()
    sub = cal[(cal["StaffNo"] == staff_no) & (cal["work_date"] >= pd.Timestamp(s)) & (cal["work_date"] <= pd.Timestamp(e))]
    if sub.empty:
        return True
    # 工作日需 is_bookable
    work = sub[sub["day_type"] == "workday"]
    if not work.empty and not bool(work["is_bookable"].all()):
        return False
    return True


def _has_any_experience(staff_no: str) -> bool:
    exp = load_project_experience()
    return not exp[exp["StaffNo"] == staff_no].empty


def experience_match_counts(staff_no: str, sectors, directions, client_types) -> tuple:
    """返回 (sector_match, direction_match, client_match) 计数。"""
    exp = load_project_experience()
    rows = exp[exp["StaffNo"] == staff_no]
    sm = int(rows["Sector"].isin(sectors).sum()) if sectors else 0
    dm = int(rows["Project_direction"].isin(directions).sum()) if directions else 0
    cm = int(rows["Client_type"].isin(client_types).sum()) if client_types else 0
    return sm, dm, cm


_EMPTY_COLS = [
    "Staff", "Chinese", "StaffNo", "Grade", "Location", "CN_HK",
    "sector_match", "direction_match", "client_match", "score", "breakdown",
]


def _normalize_offices(office) -> List[str]:
    """office 可为 str / list / 空；空表示不限。"""
    if office is None or office == "" or office is False:
        return []
    if isinstance(office, str):
        return [office] if office.strip() else []
    if isinstance(office, (list, tuple, set)):
        return [str(o).strip() for o in office if o is not None and str(o).strip()]
    return []


def recommend_for_slot(
    grade: str,
    office,
    start,
    end,
    sectors: List[str],
    directions: List[str],
    client_types: List[str],
) -> pd.DataFrame:
    """返回候选 DataFrame，按综合分降序。

    综合分 = Sector + Direction + Client 匹配次数。
    硬过滤：可用性(工作日空闲) → Grade → Office（支持多选 Location，OR）。
    无经历新员工：只要时间可用即可入池，综合分固定为 0（不受共享筛影响）。
    """
    sectors = [s for s in (sectors or []) if s]
    directions = [d for d in (directions or []) if d]
    client_types = [c for c in (client_types or []) if c]
    offices = _normalize_offices(office)

    pool = active_staff().copy()
    holidays = holidays_from_calendar()

    # b6 Grade
    if grade:
        pool = pool[pool["Grade"] == grade]
    # b5 Office：空=不限；多选为 Location ∈ 所选集合
    if offices:
        pool = pool[pool["Location"].isin(offices)]
    if pool.empty:
        return pd.DataFrame(columns=_EMPTY_COLS)

    rows = []
    for _, r in pool.iterrows():
        if not staff_free_in_range(r["StaffNo"], start, end, holidays):
            continue
        # 无项目经历的新员工：仍可推荐，得分恒为 0
        if not _has_any_experience(r["StaffNo"]):
            sm = dm = cm = 0
            score = 0
        else:
            sm, dm, cm = experience_match_counts(r["StaffNo"], sectors, directions, client_types)
            score = sm + dm + cm
        rows.append(
            {
                "Staff": r["Staff"],
                "Chinese": r.get("Chinese", ""),
                "StaffNo": r["StaffNo"],
                "Grade": r["Grade"],
                "Location": r["Location"],
                "CN_HK": r.get("CN_HK", ""),
                "sector_match": sm,
                "direction_match": dm,
                "client_match": cm,
                "score": score,
                "breakdown": f"Direction {dm} · Sector {sm} · Client {cm}",
            }
        )

    out = pd.DataFrame(rows)
    if out.empty:
        return pd.DataFrame(columns=_EMPTY_COLS)
    return out.sort_values("score", ascending=False).reset_index(drop=True)
