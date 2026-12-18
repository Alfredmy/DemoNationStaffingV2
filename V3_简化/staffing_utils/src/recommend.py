"""智能推荐：按员工行输出可用员工 + 综合分（产能校验 + 经历匹配）。"""
from __future__ import annotations

from functools import lru_cache
from typing import List, Optional, Set, Tuple

import pandas as pd

from . import config
from .budget import to_date
from .capacity import check_capacity
from .data_loader import (
    active_staff,
    load_project_experience,
    load_staff_calendar,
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
    """兼容旧调用：区间内真实产能已满 100% 的 StaffNo（不含 tentative）。"""
    s, e = to_date(start), to_date(end)
    if not s or not e:
        return set()
    busy: Set[str] = set()
    for no in cal["StaffNo"].dropna().astype(str).unique():
        r = check_capacity(
            no, s, e, "confirmed", 100, cal=cal,
        )
        if not r.ok:
            busy.add(str(no))
    return busy


def staff_free_in_range(
    staff_no: str,
    start,
    end,
    holidays=None,
    *,
    cal: Optional[pd.DataFrame] = None,
    busy: Optional[Set[str]] = None,
    occupancy_type: str = "confirmed",
    required_pct: float | int = 100,
) -> bool:
    """所选工作日内产能可订（双轨 check_capacity）。"""
    if busy is not None and occupancy_type == "confirmed" and float(required_pct) == 100:
        return staff_no not in busy
    frame = cal if cal is not None else load_staff_calendar()
    return check_capacity(
        staff_no, start, end, occupancy_type, required_pct, cal=frame, holidays=holidays,
    ).ok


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


def _recommend_for_slot_impl(
    grade: str,
    offices: Tuple[str, ...],
    start,
    end,
    sectors: Tuple[str, ...],
    directions: Tuple[str, ...],
    client_types: Tuple[str, ...],
    occupancy_type: str,
    required_pct: float,
) -> pd.DataFrame:
    """按当前日历做产能推荐（无结果缓存）。"""
    pool = active_staff()
    if grade:
        pool = pool[pool["Grade"] == grade]
    if offices:
        pool = pool[pool["Location"].isin(offices)]
    if pool.empty:
        return pd.DataFrame(columns=_EMPTY_COLS)

    from .capacity import slice_calendar_for_capacity
    from .visibility import em_staff_by_opp

    cal = load_staff_calendar()
    occ = occupancy_type if occupancy_type in config.PROJECT_OCCUPANCY_TYPES else "confirmed"
    pct = required_pct if required_pct in (50.0, 100.0) else 100.0
    cand_nos = pool["StaffNo"].astype(str).tolist()
    cal = slice_calendar_for_capacity(cal, cand_nos, start, end)
    em_map = em_staff_by_opp()
    ok_nos = []
    for no in cand_nos:
        if check_capacity(no, start, end, occ, pct, cal=cal, em_map=em_map).ok:
            ok_nos.append(no)
    if not ok_nos:
        return pd.DataFrame(columns=_EMPTY_COLS)
    pool = pool[pool["StaffNo"].astype(str).isin(ok_nos)]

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


@lru_cache(maxsize=128)
def _recommend_for_slot_cached(
    grade: str,
    offices: Tuple[str, ...],
    start,
    end,
    sectors: Tuple[str, ...],
    directions: Tuple[str, ...],
    client_types: Tuple[str, ...],
    occupancy_type: str,
    required_pct: float,
) -> pd.DataFrame:
    """Excel 后端加速用；返回的 DataFrame 勿原地修改，对外请 .copy()。"""
    return _recommend_for_slot_impl(
        grade, offices, start, end, sectors, directions, client_types,
        occupancy_type, required_pct,
    )


def _recommend_for_slot_with_cal(
    grade: str,
    offices: List[str],
    start,
    end,
    sectors: List[str],
    directions: List[str],
    client_types: List[str],
    occupancy_type: str,
    required_pct: float,
    cal: pd.DataFrame,
) -> pd.DataFrame:
    """用调用方传入的日历做产能/tentative 门槛（补位同批必须走此路径）。"""
    pool = active_staff()
    if grade:
        pool = pool[pool["Grade"] == grade]
    if offices:
        pool = pool[pool["Location"].isin(offices)]
    if pool.empty:
        return pd.DataFrame(columns=_EMPTY_COLS)

    from .capacity import slice_calendar_for_capacity
    from .visibility import em_staff_by_opp

    occ = occupancy_type if occupancy_type in config.PROJECT_OCCUPANCY_TYPES else "confirmed"
    pct = required_pct if required_pct in (50.0, 100.0) else 100.0
    frame = cal.copy()
    if "work_date" in frame.columns and not pd.api.types.is_datetime64_any_dtype(frame["work_date"]):
        frame["work_date"] = pd.to_datetime(frame["work_date"])
    cand_nos = pool["StaffNo"].astype(str).tolist()
    frame = slice_calendar_for_capacity(frame, cand_nos, start, end)
    em_map = em_staff_by_opp()
    ok_nos = [
        no for no in cand_nos
        if check_capacity(no, start, end, occ, pct, cal=frame, em_map=em_map).ok
    ]
    if not ok_nos:
        return pd.DataFrame(columns=_EMPTY_COLS)
    pool = pool[pool["StaffNo"].astype(str).isin(ok_nos)]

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
    occupancy_type: str = "confirmed",
    required_pct: float | int = 100,
    *,
    cal: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """返回候选 DataFrame，按综合分降序。

    硬过滤：check_capacity(occupancy_type, required_pct) → Grade → Office。
    传入 cal 时用该日历（不走缓存），供补位同批互斥。
    """
    sectors_t = tuple(s for s in (sectors or []) if s)
    directions_t = tuple(d for d in (directions or []) if d)
    clients_t = tuple(c for c in (client_types or []) if c)
    offices_t = tuple(_normalize_offices(office))
    s, e = to_date(start), to_date(end)
    try:
        pct = float(required_pct)
    except (TypeError, ValueError):
        pct = 100.0
    if pct not in (50.0, 100.0):
        pct = 100.0
    occ = (occupancy_type or "confirmed").strip()
    if occ not in config.PROJECT_OCCUPANCY_TYPES:
        occ = "confirmed"
    if cal is not None:
        return _recommend_for_slot_with_cal(
            grade or "", list(offices_t), s, e,
            list(sectors_t), list(directions_t), list(clients_t),
            occ, pct, cal,
        )
    # sqlite：勿用推荐结果 lru（日历无版本键）；excel 可缓存加速
    if config.DB_BACKEND == "sqlite":
        return _recommend_for_slot_impl(
            grade or "",
            offices_t,
            s,
            e,
            sectors_t,
            directions_t,
            clients_t,
            occ,
            pct,
        )
    return _recommend_for_slot_cached(
        grade or "",
        offices_t,
        s,
        e,
        sectors_t,
        directions_t,
        clients_t,
        occ,
        pct,
    ).copy()
