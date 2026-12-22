"""EM（Engagement Manager）规则：职级池、产能可订候选、换人硬锁辅助。"""
from __future__ import annotations

from typing import Optional, Sequence

import pandas as pd

from .capacity import check_capacity
from .data_loader import active_staff, load_project_experience, load_staff_calendar
from .recommend import _experience_match_table

# 老板确认：EM 仅限这些职级
EM_GRADES = ("D", "C", "B1", "B2", "B3")


def is_em_grade(grade) -> bool:
    g = str(grade or "").strip().upper()
    return g in {x.upper() for x in EM_GRADES}


def em_staff_pool(
    *,
    grades: Optional[Sequence[str]] = None,
    offices: Optional[Sequence[str]] = None,
) -> pd.DataFrame:
    """active 且职级在 EM_GRADES 的员工；可选再按 Grade / Location 收窄。"""
    staff = active_staff()
    if staff is None or staff.empty:
        return pd.DataFrame()
    g = staff["Grade"].astype(str).str.strip().str.upper()
    out = staff[g.isin({x.upper() for x in EM_GRADES})].copy()
    grade_filter = [str(x).strip() for x in (grades or []) if str(x).strip()]
    if grade_filter:
        allowed = {x.upper() for x in grade_filter if is_em_grade(x)}
        out = out[out["Grade"].astype(str).str.strip().str.upper().isin(allowed)]
    office_filter = [str(x).strip() for x in (offices or []) if str(x).strip()]
    if office_filter and "Location" in out.columns:
        out = out[out["Location"].astype(str).str.strip().isin(office_filter)]
    return out


def list_em_candidates(
    begin,
    end,
    occupancy_type: str = "confirmed",
    required_pct: float | int = 100,
    *,
    grades: Optional[Sequence[str]] = None,
    offices: Optional[Sequence[str]] = None,
    sectors: Optional[Sequence[str]] = None,
    directions: Optional[Sequence[str]] = None,
    client_types: Optional[Sequence[str]] = None,
    exclude_opp: str = "",
    cal: Optional[pd.DataFrame] = None,
    include_staff_no: str = "",
) -> pd.DataFrame:
    """返回产能可订的 EM 候选，按经历匹配 score 降序。

    grades / offices：多选，空=不限（仍限在 EM_GRADES 内）。
    sectors / directions / client_types：与抽签同一套打分（共享要求）。
    include_staff_no：当前已选人即使暂时不可订也保留在列表。
    """
    empty_cols = [
        "Staff", "Chinese", "StaffNo", "Grade", "Location",
        "sector_match", "direction_match", "client_match", "score",
    ]
    pool = em_staff_pool(grades=grades, offices=offices)
    if pool.empty:
        return pd.DataFrame(columns=empty_cols)

    occ = str(occupancy_type or "confirmed").strip().lower()
    if occ not in ("confirmed", "tentative"):
        occ = "confirmed"
    try:
        pct = int(float(required_pct))
    except (TypeError, ValueError):
        pct = 100
    if pct not in (50, 100):
        pct = 100

    frame = cal if cal is not None else load_staff_calendar()
    excl = str(exclude_opp or "").strip() or None
    ok_nos: list[str] = []
    for no in pool["StaffNo"].astype(str).tolist():
        if check_capacity(no, begin, end, occ, pct, cal=frame, exclude_opp=excl).ok:
            ok_nos.append(no)

    keep = set(ok_nos)
    inc = str(include_staff_no or "").strip()
    if inc:
        keep.add(inc)
        # include 的人若不在当前 pool（被 Grade/Office 筛掉），从全 EM 池补回
        if inc not in set(pool["StaffNo"].astype(str)):
            extra = em_staff_pool()
            extra = extra[extra["StaffNo"].astype(str) == inc]
            if not extra.empty:
                pool = pd.concat([pool, extra], ignore_index=True).drop_duplicates("StaffNo")

    out = pool[pool["StaffNo"].astype(str).isin(keep)].copy()
    if out.empty:
        return pd.DataFrame(columns=empty_cols)

    secs = [s for s in (sectors or []) if s]
    dirs = [d for d in (directions or []) if d]
    clients = [c for c in (client_types or []) if c]
    scores = _experience_match_table(load_project_experience(), secs, dirs, clients)
    out = out.merge(scores, on="StaffNo", how="left")
    for c in ("sector_match", "direction_match", "client_match"):
        out[c] = out[c].fillna(0).astype(int)
    out["score"] = out["sector_match"] + out["direction_match"] + out["client_match"]
    cols = [c for c in empty_cols if c in out.columns]
    return (
        out[cols]
        .sort_values(["score", "StaffNo"], ascending=[False, True], kind="mergesort")
        .reset_index(drop=True)
    )


def flag_em_change_lock(
    opp_code: str,
    *,
    old_em_no: str,
    new_em_no: str,
    old_em_name: str = "",
    new_em_name: str = "",
    operator: str = "",
    role: str = "",
) -> str:
    """换 EM 硬锁：写 suspected_swap 日志 + status→inactive。返回提示文案。"""
    from .lottery import mark_project_inactive
    from .write_gateway import append_operation_log

    opp = str(opp_code or "").strip()
    if opp.isdigit():
        opp = str(int(opp))
    old_lbl = f"{old_em_name}({old_em_no})" if old_em_name else str(old_em_no)
    new_lbl = f"{new_em_name}({new_em_no})" if new_em_name else str(new_em_no)
    who = operator or "system"
    rl = role or "system"
    append_operation_log(
        operator=who,
        role=rl,
        source="ui",
        action_type="suspected_swap",
        opp_code=opp,
        staff_no=f"{old_em_no},{new_em_no}",
        target_table="project_list",
        target_key=opp,
        summary=f"疑似换人 · {opp} · 更换 EM {old_lbl}→{new_lbl} → inactive，待解锁",
        flags="suspected_swap;em_change",
        level="P0",
    )
    mark_project_inactive(opp, operator=who, role=rl, reason="suspected_swap")
    return (
        f"已更换 EM（{old_lbl} → {new_lbl}）：项目已锁定（inactive），"
        "请管理员在「修改项目」解锁后再继续修改。"
    )
