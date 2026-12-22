"""智能推荐：可用性 → Direction/Sector/ClientType → Office/Grade → 评分排序。"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Iterable, Optional

import pandas as pd

from .budget import to_date
from .data_loader import active_staff


def staff_free_in_range(
    staff_nos: Iterable[str],
    start: date,
    end: date,
    calendar: pd.DataFrame,
) -> set[str]:
    """区间内每个工作日均 is_bookable 的员工。周末不要求。"""
    s, e = to_date(start), to_date(end)
    cal = calendar.copy()
    cal["work_date"] = pd.to_datetime(cal["work_date"])
    mask = (cal["work_date"].dt.date >= s) & (cal["work_date"].dt.date <= e)
    window = cal.loc[mask]
    needed = set()
    cur = s
    while cur <= e:
        if cur.weekday() < 5:
            needed.add(cur)
        cur += timedelta(days=1)
    if not needed:
        return set(str(x) for x in staff_nos)

    free = set()
    for sno in staff_nos:
        sub = window[window["StaffNo"].astype(str) == str(sno)]
        ok = True
        for d in needed:
            day = sub[sub["work_date"].dt.date == d]
            if day.empty:
                continue
            if not bool(day.iloc[0]["is_bookable"]):
                ok = False
                break
        if ok:
            free.add(str(sno))
    return free


def _has_any_experience(staff_no: str, exp: pd.DataFrame) -> bool:
    if exp is None or exp.empty:
        return False
    return not exp[exp["StaffNo"].astype(str) == str(staff_no)].empty


def experience_match_counts(
    staff_no: str,
    exp: pd.DataFrame,
    directions: list[str],
    sectors: list[str],
    client_types: list[str],
) -> dict:
    sub = exp[exp["StaffNo"].astype(str) == str(staff_no)] if exp is not None else pd.DataFrame()

    def count_dim(col: str, wanted: list[str]) -> int:
        if not wanted:
            return 0
        if col not in sub.columns or sub.empty:
            return 0
        vals = set(sub[col].dropna().astype(str).str.strip())
        return sum(1 for w in wanted if w in vals)

    d = count_dim("Project_direction", directions)
    s = count_dim("Sector", sectors)
    c = count_dim("Client_type", client_types)
    return {
        "dir": d,
        "sector": s,
        "client": c,
        "total": d + s + c,
        "pass_dir": (not directions) or d >= 1,
        "pass_sector": (not sectors) or s >= 1,
        "pass_client": (not client_types) or c >= 1,
    }


def recommend_for_slot(
    staff_list: pd.DataFrame,
    calendar: pd.DataFrame,
    exp: pd.DataFrame,
    grade: str,
    office: Optional[str],
    start: date,
    end: date,
    directions: list[str],
    sectors: list[str],
    client_types: list[str],
) -> pd.DataFrame:
    """
    返回推荐表。

    Q7: 排除 Status=inactive。
    Q8: 无 Project Experience 的员工，仅当 Sector / Project Direction / Client Type
        三个共享筛选项均为空时才进入候选；任一维有勾选则必须有经历匹配。
    """
    staff = active_staff(staff_list)
    staff["StaffNo"] = staff["StaffNo"].astype(str)

    shared_empty = (not directions) and (not sectors) and (not client_types)

    # b1 availability
    free = staff_free_in_range(staff["StaffNo"].tolist(), start, end, calendar)
    staff = staff[staff["StaffNo"].isin(free)]

    rows = []
    for _, r in staff.iterrows():
        sno = r["StaffNo"]
        has_exp = _has_any_experience(sno, exp)

        # Q8: 无经历员工 —— 仅三共享筛全空时允许
        if not has_exp and not shared_empty:
            continue

        scores = experience_match_counts(sno, exp, directions, sectors, client_types)
        # b2-b4 hard filter（空维跳过）
        if not scores["pass_dir"] or not scores["pass_sector"] or not scores["pass_client"]:
            continue
        # b5 office
        if office:
            if str(r.get("Location", "")).strip() != str(office).strip():
                continue
        # b6 grade
        if str(r.get("Grade", "")).strip() != str(grade).strip():
            continue
        rows.append(
            {
                "StaffNo": sno,
                "Staff": r.get("Staff"),
                "Chinese": r.get("Chinese"),
                "Grade": r.get("Grade"),
                "Location": r.get("Location"),
                "CN_HK": r.get("CN_HK"),
                "score_dir": scores["dir"],
                "score_sector": scores["sector"],
                "score_client": scores["client"],
                "score_total": scores["total"],
            }
        )
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out.sort_values("score_total", ascending=False).reset_index(drop=True)
