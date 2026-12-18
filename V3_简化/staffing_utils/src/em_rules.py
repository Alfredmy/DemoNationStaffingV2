"""EM（Engagement Manager）规则：职级池、产能可订候选、换人硬锁辅助。"""
from __future__ import annotations

from typing import Optional, Sequence

import pandas as pd

from .capacity import check_capacity
from .data_loader import active_staff, load_project_experience, load_staff_calendar
from .recommend import _experience_match_table

# EM 可选职级（不含 P/E；P/E 仅用于 EP）
EM_GRADES = ("D", "C", "B1", "B2", "B3")

# EP：Partner / Director（不含 Managing M）
EP_GRADES = ("P", "E")


def is_em_grade(grade) -> bool:
    g = str(grade or "").strip().upper()
    return g in {x.upper() for x in EM_GRADES}


def is_ep_grade(grade) -> bool:
    g = str(grade or "").strip().upper()
    return g in {x.upper() for x in EP_GRADES}


def _first_name_key(staff_name) -> str:
    """西文姓名取 given name（空格前第一段）用于排序。"""
    parts = str(staff_name or "").strip().split()
    return (parts[0] if parts else "").casefold()


def list_ep_staff_nos(staff_df: pd.DataFrame | None) -> list[str]:
    """EP 候选工号：Grade∈{P,E}，按名（first name）→全名→工号排序。"""
    if staff_df is None or staff_df.empty:
        return []
    df = staff_df.copy()
    df["StaffNo"] = df["StaffNo"].astype(str).str.strip()
    if "Staff" in df.columns:
        df["Staff"] = df["Staff"].astype(str).str.strip()
    else:
        df["Staff"] = df["StaffNo"]
    g = df["Grade"].astype(str).str.strip().str.upper()
    df = df[g.isin({x.upper() for x in EP_GRADES})]
    if df.empty:
        return []
    df = df.assign(_fn=df["Staff"].map(_first_name_key))
    df = df.sort_values(["_fn", "Staff", "StaffNo"], kind="mergesort")
    return df["StaffNo"].astype(str).tolist()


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
    segments: Optional[Sequence] = None,
) -> pd.DataFrame:
    """返回产能可订的 EM 候选，按经历匹配 score 降序。

    grades / offices：多选，空=不限（仍限在 EM_GRADES 内）。
    sectors / directions / client_types：与抽签同一套打分（共享要求）。
    include_staff_no：当前已选人即使暂时不可订也保留在列表。
    segments：多段 [(begin,end,pct), ...]；提供时按段验产能，忽略单段 begin/end/pct。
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

    # 归一多段；无 segments 时退回单段 begin–end
    segs: list[tuple] = []
    if segments:
        from .booking_segments import merge_segments
        segs = merge_segments(segments)
    if not segs and begin is not None and end is not None:
        segs = [(begin, end, pct)]
    if not segs:
        return pd.DataFrame(columns=empty_cols)

    nos = [str(x).strip() for x in pool["StaffNo"].astype(str).tolist() if str(x).strip()]
    inc = str(include_staff_no or "").strip()
    if inc and inc not in nos:
        nos.append(inc)
    seg_lo = min((b for b, _, _ in segs), default=None)
    seg_hi = max((e for _, e, _ in segs), default=None)
    if cal is None and seg_lo is not None and seg_hi is not None:
        from .data_loader import load_staff_calendar_range

        frame = load_staff_calendar_range(seg_lo, seg_hi, staff_nos=nos)
    else:
        frame = cal if cal is not None else load_staff_calendar()
    excl = str(exclude_opp or "").strip() or None
    # holidays=None：假日按每人日历 is_hard_blocked
    ok_nos: list[str] = []
    for no in pool["StaffNo"].astype(str).tolist():
        ok = True
        for b, e, sp in segs:
            # EM 只验真实产能，不跑 Member tentative 条数
            if not check_capacity(
                no, b, e, occ, sp, cal=frame, holidays=None, exclude_opp=excl,
                for_em=True,
            ).ok:
                ok = False
                break
        if ok:
            ok_nos.append(no)

    keep = set(ok_nos)
    try:
        from .data_loader import normalize_staff_no as _norm_no
    except Exception:
        def _norm_no(x):  # type: ignore
            return str(x or "").strip()
    keep = {_norm_no(x) for x in keep}
    pool = pool.copy()
    pool["StaffNo"] = pool["StaffNo"].map(_norm_no)
    inc = _norm_no(include_staff_no)
    if inc:
        keep.add(inc)
        # include 的人若不在当前 pool（被 Grade/Office 筛掉），从全 EM 池补回
        if inc not in set(pool["StaffNo"].astype(str)):
            extra = em_staff_pool()
            extra = extra.copy()
            extra["StaffNo"] = extra["StaffNo"].map(_norm_no)
            extra = extra[extra["StaffNo"] == inc]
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
