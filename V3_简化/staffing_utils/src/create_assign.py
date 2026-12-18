"""Admin 新建 · 按员工指定人（不抽签）。

池子对齐修改页 Admin 加人：多段产能 + 经历打分；exclude_opp 创建前为空。
"""
from __future__ import annotations

from typing import Iterable, Sequence

import pandas as pd

from .capacity import check_capacity
from .data_loader import (
    active_staff,
    load_staff_calendar,
    normalize_staff_no,
)
from .recommend import experience_match_counts


_EMPTY_COLS = ["Staff", "Chinese", "StaffNo", "Grade", "Location", "score"]


def _norm_offices(office) -> list[str]:
    if office is None or office == "" or office is False:
        return []
    if isinstance(office, str):
        return [office] if office.strip() else []
    if isinstance(office, (list, tuple, set)):
        return [str(o).strip() for o in office if o is not None and str(o).strip()]
    return []


def slot_pool_fingerprint(
    *,
    grade: str,
    offices,
    segments: Sequence,
    occupancy_type: str,
    sectors,
    directions,
    clients,
    ban_staff_nos: Iterable[str],
) -> str:
    """池子缓存指纹；员工/档期/禁选变化后须重新查询。"""
    offs = tuple(sorted(_norm_offices(offices)))
    segs = tuple(
        (str(b), str(e), int(p))
        for b, e, p in (segments or [])
    )
    bans = tuple(sorted({normalize_staff_no(x) for x in (ban_staff_nos or []) if normalize_staff_no(x)}))
    secs = tuple(sorted(str(s) for s in (sectors or []) if s))
    dirs = tuple(sorted(str(d) for d in (directions or []) if d))
    cls = tuple(sorted(str(c) for c in (clients or []) if c))
    occ = str(occupancy_type or "confirmed").strip().lower()
    return repr((str(grade or ""), offs, segs, occ, secs, dirs, cls, bans))


def build_slot_candidate_pool(
    *,
    grade: str,
    offices=None,
    segments: Sequence | None = None,
    occupancy_type: str = "confirmed",
    sectors=None,
    directions=None,
    clients=None,
    ban_staff_nos: Iterable[str] | None = None,
    include_staff_no: str = "",
    cal: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """按员工 Grade/Office + 多段产能筛可用人，按经历 score 降序。

    ban_staff_nos：EM + 其他坑已选人。
    include_staff_no：当前坑已选人即使暂不可订也保留在列表。
    """
    pool = active_staff()
    g = str(grade or "").strip()
    if g:
        pool = pool[pool["Grade"].astype(str) == g]
    offs = _norm_offices(offices)
    if offs:
        pool = pool[pool["Location"].isin(offs)]
    if pool is None or pool.empty:
        return pd.DataFrame(columns=_EMPTY_COLS)

    bans = {normalize_staff_no(x) for x in (ban_staff_nos or []) if normalize_staff_no(x)}
    inc = normalize_staff_no(include_staff_no)
    if bans:
        pool = pool[~pool["StaffNo"].map(normalize_staff_no).isin(bans - ({inc} if inc else set()))]
        if pool.empty and not inc:
            return pd.DataFrame(columns=_EMPTY_COLS)

    segs = list(segments or [])
    if not segs:
        return pd.DataFrame(columns=_EMPTY_COLS)

    occ = str(occupancy_type or "confirmed").strip().lower()
    if occ not in ("confirmed", "tentative"):
        occ = "confirmed"

    from .capacity import slice_calendar_for_capacity
    from .data_loader import load_staff_calendar_range
    from .visibility import em_staff_by_opp

    cand_nos = [
        normalize_staff_no(r.get("StaffNo"))
        for _, r in pool.iterrows()
        if normalize_staff_no(r.get("StaffNo"))
    ]
    if inc and inc not in cand_nos:
        cand_nos.append(inc)
    seg_lo = min((b for b, _, _ in segs), default=None)
    seg_hi = max((e for _, e, _ in segs), default=None)
    # 未传入 cal：按档期+候选人 SQL 切片（避免全表缓存过时）
    if cal is None and seg_lo is not None and seg_hi is not None:
        frame = load_staff_calendar_range(seg_lo, seg_hi, staff_nos=cand_nos)
    else:
        frame = cal if cal is not None else load_staff_calendar()
        frame = slice_calendar_for_capacity(frame, cand_nos, seg_lo, seg_hi)
    em_map = em_staff_by_opp()
    rows: list[dict] = []
    for _, r in pool.iterrows():
        sno = normalize_staff_no(r.get("StaffNo"))
        if not sno or (sno in bans and sno != inc):
            continue
        ok = True
        for b, e, sp in segs:
            if not check_capacity(
                sno, b, e, occ, sp, cal=frame, holidays=None, exclude_opp=None,
                for_em=False, em_map=em_map,
            ).ok:
                ok = False
                break
        if not ok and sno != inc:
            continue
        if not ok and sno == inc:
            # 已选但产能不过：仍列入，由 UI 提示重查
            sm = dm = cm = 0
        else:
            sm, dm, cm = experience_match_counts(sno, sectors or [], directions or [], clients or [])
        rows.append({
            "Staff": r.get("Staff") or "",
            "Chinese": r.get("Chinese") or "",
            "StaffNo": sno,
            "Grade": r.get("Grade") or "",
            "Location": r.get("Location") or "",
            "score": int(sm) + int(dm) + int(cm),
        })

    # include 若不在 pool（被 Grade/Office 筛掉），补回一行
    if inc and not any(r["StaffNo"] == inc for r in rows):
        all_staff = active_staff()
        hit = all_staff[all_staff["StaffNo"].map(normalize_staff_no) == inc]
        if not hit.empty:
            r = hit.iloc[0]
            sm, dm, cm = experience_match_counts(inc, sectors or [], directions or [], clients or [])
            rows.append({
                "Staff": r.get("Staff") or "",
                "Chinese": r.get("Chinese") or "",
                "StaffNo": inc,
                "Grade": r.get("Grade") or "",
                "Location": r.get("Location") or "",
                "score": int(sm) + int(dm) + int(cm),
            })

    if not rows:
        return pd.DataFrame(columns=_EMPTY_COLS)
    out = pd.DataFrame(rows).drop_duplicates(subset=["StaffNo"], keep="first")
    return out.sort_values(["score", "StaffNo"], ascending=[False, True], kind="mergesort").reset_index(drop=True)


def taken_staff_nos(form: dict, picks: dict, *, except_idx: int | None = None) -> set[str]:
    """EM + 其他坑已选人。"""
    taken: set[str] = set()
    em = normalize_staff_no((form or {}).get("em_staff_no"))
    if em:
        taken.add(em)
    for i, no in (picks or {}).items():
        if except_idx is not None and int(i) == int(except_idx):
            continue
        sn = normalize_staff_no(no)
        if sn:
            taken.add(sn)
    return taken


def assign_complete(slots: list, picks: dict, form: dict) -> tuple[bool, str]:
    """Step1→预算前门禁：每坑一人；0 坑须有 EM。"""
    slots = slots or []
    picks = picks or {}
    em = normalize_staff_no((form or {}).get("em_staff_no"))
    if not slots:
        if em:
            return True, ""
        return False, "请指定 EM，或添加至少 1 名员工并查询选人。"
    missing = []
    for idx in range(len(slots)):
        if not normalize_staff_no(picks.get(idx)):
            missing.append(f"#{idx + 1}")
    if missing:
        return False, f"请为员工 {', '.join(missing)} 指定人员。"
    # 重复
    nos = [normalize_staff_no(picks.get(i)) for i in range(len(slots))]
    nos = [n for n in nos if n]
    dups = sorted({n for n in nos if nos.count(n) > 1})
    if em and em in nos:
        dups = sorted(set(dups) | {em})
    if dups:
        return False, f"人选重复（含与 EM）：{', '.join(dups)}"
    return True, ""
