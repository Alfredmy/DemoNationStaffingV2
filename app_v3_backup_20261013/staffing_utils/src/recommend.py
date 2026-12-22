"""智能推荐：按坑位输出可用员工 + 综合分（批量向量化）。"""
from __future__ import annotations

from functools import lru_cache
from typing import List, Optional, Set, Tuple

import pandas as pd

from .budget import to_date
from .data_loader import (
    active_staff,
    load_project_experience,
    load_staff_calendar,
    _load_staff_calendar_cached,
)


_EMPTY_COLS = [
    "Staff", "Chinese", "StaffNo", "Grade", "Location", "CN_HK",
    "sector_match", "direction_match", "client_match", "score", "breakdown",
]


def clear_recommend_cache() -> None:
    _recommend_for_slot_cached.cache_clear()


def _normalize_offices(office) -> List[str]:
    """office 可为 str / list / 空；空表示不限。"""
    if office is None or office == "" or office is False:
        return []
    if isinstance(office, str):
        return [office] if office.strip() else []
    if isinstance(office, (list, tuple, set)):
        return [str(o).strip() for o in office if o is not None and str(o).strip()]
    return []


def _busy_staff_nos(cal: pd.DataFrame, start, end) -> Set[str]:
    """区间内至少有一个不可约工作日的 StaffNo 集合。"""
    s, e = to_date(start), to_date(end)
    if not s or not e:
        return set()
    ts, te = pd.Timestamp(s), pd.Timestamp(e)
    busy = cal.loc[
        (cal["work_date"] >= ts)
        & (cal["work_date"] <= te)
        & (cal["day_type"] == "workday")
        & (~cal["is_bookable"].astype(bool)),
        "StaffNo",
    ]
    if busy.empty:
        return set()
    return set(busy.unique())


def staff_free_in_range(
    staff_no: str,
    start,
    end,
    holidays=None,
    *,
    cal: Optional[pd.DataFrame] = None,
    busy: Optional[Set[str]] = None,
) -> bool:
    """所选工作日内无任何已有占用（is_bookable 全部 True 或周末/假日）。"""
    if busy is not None:
        return staff_no not in busy
    frame = cal if cal is not None else load_staff_calendar()
    return staff_no not in _busy_staff_nos(frame, start, end)


def _experience_match_table(
    exp: pd.DataFrame,
    sectors: List[str],
    directions: List[str],
    client_types: List[str],
) -> pd.DataFrame:
    """按 StaffNo 聚合 Sector / Direction / Client 匹配次数。"""
    cols = ["StaffNo", "sector_match", "direction_match", "client_match"]
    if exp is None or exp.empty:
        return pd.DataFrame(columns=cols)

    df = exp[["StaffNo"]].copy()
    if sectors and "Sector" in exp.columns:
        df["sector_match"] = exp["Sector"].isin(sectors).astype(int)
    else:
        df["sector_match"] = 0
    if directions and "Project_direction" in exp.columns:
        df["direction_match"] = exp["Project_direction"].isin(directions).astype(int)
    else:
        df["direction_match"] = 0
    if client_types and "Client_type" in exp.columns:
        df["client_match"] = exp["Client_type"].isin(client_types).astype(int)
    else:
        df["client_match"] = 0

    return (
        df.groupby("StaffNo", as_index=False)[["sector_match", "direction_match", "client_match"]]
        .sum()
    )


def experience_match_counts(staff_no: str, sectors, directions, client_types) -> tuple:
    """返回 (sector_match, direction_match, client_match) 计数。"""
    sectors = [s for s in (sectors or []) if s]
    directions = [d for d in (directions or []) if d]
    client_types = [c for c in (client_types or []) if c]
    tbl = _experience_match_table(load_project_experience(), sectors, directions, client_types)
    hit = tbl[tbl["StaffNo"] == staff_no]
    if hit.empty:
        return 0, 0, 0
    r = hit.iloc[0]
    return int(r["sector_match"]), int(r["direction_match"]), int(r["client_match"])


@lru_cache(maxsize=128)
def _recommend_for_slot_cached(
    grade: str,
    offices: Tuple[str, ...],
    start,
    end,
    sectors: Tuple[str, ...],
    directions: Tuple[str, ...],
    client_types: Tuple[str, ...],
) -> pd.DataFrame:
    """内部缓存版；返回的 DataFrame 勿原地修改，对外请 .copy()。"""
    pool = active_staff()
    if grade:
        pool = pool[pool["Grade"] == grade]
    if offices:
        pool = pool[pool["Location"].isin(offices)]
    if pool.empty:
        return pd.DataFrame(columns=_EMPTY_COLS)

    cal = _load_staff_calendar_cached()
    busy = _busy_staff_nos(cal, start, end)
    if busy:
        pool = pool[~pool["StaffNo"].isin(busy)]
    if pool.empty:
        return pd.DataFrame(columns=_EMPTY_COLS)

    scores = _experience_match_table(
        load_project_experience(), list(sectors), list(directions), list(client_types),
    )
    out = pool[["Staff", "Chinese", "StaffNo", "Grade", "Location", "CN_HK"]].copy()
    out = out.merge(scores, on="StaffNo", how="left")
    for c in ("sector_match", "direction_match", "client_match"):
        out[c] = out[c].fillna(0).astype(int)
    out["score"] = out["sector_match"] + out["direction_match"] + out["client_match"]
    out["breakdown"] = (
        "Direction " + out["direction_match"].astype(str)
        + " · Sector " + out["sector_match"].astype(str)
        + " · Client " + out["client_match"].astype(str)
    )
    return out.sort_values("score", ascending=False).reset_index(drop=True)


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
    sectors_t = tuple(s for s in (sectors or []) if s)
    directions_t = tuple(d for d in (directions or []) if d)
    clients_t = tuple(c for c in (client_types or []) if c)
    offices_t = tuple(_normalize_offices(office))
    s, e = to_date(start), to_date(end)
    return _recommend_for_slot_cached(
        grade or "",
        offices_t,
        s,
        e,
        sectors_t,
        directions_t,
        clients_t,
    ).copy()
