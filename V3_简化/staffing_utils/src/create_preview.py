"""新建 Step 1 · 团队员工可订池预检（只汇总，不定人、不抽签）。

各行独立：不排除其他行「将占用」的人；可选排除 EM（与抽签步一致）。
产能按**多段各自占用%**校验（对齐 Admin 指定池 / 写库），
避免「总跨度 + 最高%」把前半段 50%、后半段 100% 的可订人误判为 0。
多选 Office 时按办公室分行汇总（SH / CD 各一行）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, Optional, Sequence

import pandas as pd

from .budget import to_date
from .create_assign import build_slot_candidate_pool
from .data_loader import active_staff, normalize_staff_no


@dataclass(frozen=True)
class SlotPoolOfficeRow:
    grade: str
    office: str
    available: int
    score_max: Optional[int]
    score_min: Optional[int]

    def as_table_row(self) -> dict:
        return {
            "Grade": self.grade or "—",
            "Office": self.office or "不限",
            "可订人数": int(self.available),
            "匹配最高分": "—" if self.score_max is None else int(self.score_max),
            "匹配最低分": "—" if self.score_min is None else int(self.score_min),
        }


@dataclass(frozen=True)
class SlotPoolSummary:
    """available = 各 Office 可订人数合计（人互斥在不同 Location，可加总）。"""
    available: int
    rows: tuple[SlotPoolOfficeRow, ...] = field(default_factory=tuple)
    grade: str = ""

    def as_table_rows(self) -> list[dict]:
        if self.rows:
            return [r.as_table_row() for r in self.rows]
        return [{
            "Grade": self.grade or "—",
            "Office": "—",
            "可订人数": 0,
            "匹配最高分": "—",
            "匹配最低分": "—",
        }]


def _norm_segs(segments: Sequence | None) -> list[tuple[date, date, int]]:
    out: list[tuple[date, date, int]] = []
    for item in segments or []:
        if not item or len(item) < 2:
            continue
        b, e = to_date(item[0]), to_date(item[1])
        if not b or not e or e < b:
            continue
        try:
            p = int(item[2]) if len(item) > 2 else 100
        except (TypeError, ValueError):
            p = 100
        if p not in (50, 100):
            p = 100
        out.append((b, e, p))
    return out


def _norm_offices(offices) -> list[str]:
    if offices is None or offices == "" or offices is False:
        return []
    if isinstance(offices, str):
        return [offices.strip()] if offices.strip() else []
    if isinstance(offices, (list, tuple, set)):
        return [str(o).strip() for o in offices if o is not None and str(o).strip()]
    return []


def slot_preview_fingerprint(
    *,
    grade: str,
    offices,
    segments: Sequence | None,
    occupancy_type: str,
    sectors,
    directions,
    clients,
    exclude_staff: Iterable[str] | None = None,
) -> str:
    segs = _norm_segs(segments)
    offs_t = tuple(sorted(_norm_offices(offices)))
    segs_t = tuple((b.isoformat(), e.isoformat(), p) for b, e, p in segs)
    bans = tuple(sorted({
        normalize_staff_no(x) for x in (exclude_staff or []) if normalize_staff_no(x)
    }))
    return repr((
        str(grade or "").strip(),
        offs_t,
        segs_t,
        str(occupancy_type or "confirmed").strip().lower(),
        tuple(sorted(str(s) for s in (sectors or []) if s)),
        tuple(sorted(str(d) for d in (directions or []) if d)),
        tuple(sorted(str(c) for c in (clients or []) if c)),
        bans,
    ))


def _summarize_pool(
    pool: pd.DataFrame | None,
    *,
    grade: str,
    office: str,
) -> SlotPoolOfficeRow:
    if pool is None or pool.empty:
        return SlotPoolOfficeRow(grade, office, 0, None, None)
    if "score" not in pool.columns:
        return SlotPoolOfficeRow(grade, office, int(len(pool)), None, None)
    scores = pd.to_numeric(pool["score"], errors="coerce").dropna()
    if scores.empty:
        return SlotPoolOfficeRow(grade, office, int(len(pool)), None, None)
    return SlotPoolOfficeRow(
        grade=grade,
        office=office,
        available=int(len(pool)),
        score_max=int(scores.max()),
        score_min=int(scores.min()),
    )


def preview_member_slot_pool(
    *,
    grade: str,
    offices=None,
    segments: Sequence | None = None,
    occupancy_type: str = "confirmed",
    sectors=None,
    directions=None,
    clients=None,
    exclude_staff: Iterable[str] | None = None,
    cal: pd.DataFrame | None = None,
) -> SlotPoolSummary:
    """各行独立预检。多选 Office → 每办公室一行；空=不限 → 按花名册 Location 分行。"""
    g = str(grade or "").strip()
    offs = _norm_offices(offices)
    segs = _norm_segs(segments)
    if not g or not segs:
        empty = SlotPoolOfficeRow(g, "、".join(offs) if offs else "不限", 0, None, None)
        return SlotPoolSummary(0, rows=(empty,), grade=g)

    bans = list(exclude_staff or [])
    secs = list(sectors or [])
    dirs = list(directions or [])
    cls = list(clients or [])

    # 预拉档期内本 Grade 候选人日历切片，多办公室复用（避免每办公室打一次库）
    frame = cal
    if frame is None:
        from .data_loader import load_staff_calendar_range, normalize_staff_no

        roster0 = active_staff()
        g_staff0 = roster0[roster0["Grade"].astype(str).str.strip() == g] if not roster0.empty else roster0
        nos = [
            normalize_staff_no(x) for x in (g_staff0["StaffNo"].tolist() if not g_staff0.empty else [])
            if normalize_staff_no(x)
        ]
        for b in bans:
            sn = normalize_staff_no(b)
            if sn and sn not in nos:
                nos.append(sn)
        seg_lo = min((b for b, _, _ in segs), default=None)
        seg_hi = max((e for _, e, _ in segs), default=None)
        if nos and seg_lo is not None and seg_hi is not None:
            frame = load_staff_calendar_range(seg_lo, seg_hi, staff_nos=nos)

    def _one(office_filter, office_label: str) -> SlotPoolOfficeRow:
        pool = build_slot_candidate_pool(
            grade=g,
            offices=office_filter,
            segments=segs,
            occupancy_type=occupancy_type,
            sectors=secs,
            directions=dirs,
            clients=cls,
            ban_staff_nos=bans,
            cal=frame,
        )
        return _summarize_pool(pool, grade=g, office=office_label)

    if offs:
        rows = tuple(_one([o], o) for o in offs)
    else:
        roster = active_staff()
        if roster is not None and not roster.empty and "Grade" in roster.columns:
            g_staff = roster[roster["Grade"].astype(str).str.strip() == g]
        else:
            g_staff = roster
        locs: list[str] = []
        if g_staff is not None and not g_staff.empty and "Location" in g_staff.columns:
            locs = sorted({
                str(x).strip() for x in g_staff["Location"].tolist()
                if x is not None and str(x).strip()
                and str(x).strip().lower() not in ("nan", "none", "<na>")
            })
        if locs:
            rows = tuple(_one([loc], loc) for loc in locs)
        else:
            rows = (_one([], "不限"),)

    total = sum(r.available for r in rows)
    return SlotPoolSummary(available=total, rows=rows, grade=g)
