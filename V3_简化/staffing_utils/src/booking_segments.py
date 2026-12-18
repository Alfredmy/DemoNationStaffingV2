"""Booking 多段档期：每段独立 begin/end/allocation_pct（50|100）。"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Iterable

import pandas as pd

Seg = tuple[date, date, int]  # begin, end, allocation_pct


def to_date(d) -> date | None:
    if d is None or (isinstance(d, float) and pd.isna(d)):
        return None
    if isinstance(d, date) and not isinstance(d, pd.Timestamp):
        return d
    try:
        ts = pd.Timestamp(d)
        if pd.isna(ts):
            return None
        return ts.date()
    except Exception:
        return None


def norm_pct(v) -> int:
    try:
        p = int(float(v))
    except (TypeError, ValueError):
        return 100
    return p if p in (50, 100) else 100


def _can_join(prev_end: date, nxt_begin: date) -> bool:
    gap = (nxt_begin - prev_end).days
    if gap <= 1:
        return True
    if 1 < gap <= 3:
        return all((prev_end + timedelta(days=i)).weekday() >= 5 for i in range(1, gap))
    return False


def merge_segments(segs: Iterable[Seg | tuple]) -> list[Seg]:
    """合并重叠/相接段；仅当占用%相同才合并。"""
    cleaned: list[Seg] = []
    for item in segs:
        if len(item) >= 3:
            b, e, p = item[0], item[1], item[2]
        elif len(item) == 2:
            b, e, p = item[0], item[1], 100
        else:
            continue
        bb, ee = to_date(b), to_date(e)
        if bb and ee and ee >= bb:
            cleaned.append((bb, ee, norm_pct(p)))
    if not cleaned:
        return []
    cleaned.sort(key=lambda x: (x[0], x[2], x[1]))
    out: list[Seg] = [cleaned[0]]
    for b, e, p in cleaned[1:]:
        pb, pe, pp = out[-1]
        if p == pp and _can_join(pe, b):
            out[-1] = (pb, max(pe, e), pp)
        else:
            out.append((b, e, p))
    return out


def segments_from_day_pcts(day_pcts: dict[date, int] | list[tuple[date, int]]) -> list[Seg]:
    """离散工作日+占用% → 连续段（同%且相接才并）。"""
    if isinstance(day_pcts, dict):
        pairs = [(d, norm_pct(p)) for d, p in day_pcts.items() if to_date(d)]
    else:
        pairs = [(to_date(d), norm_pct(p)) for d, p in day_pcts if to_date(d)]
    pairs = sorted({(to_date(d), norm_pct(p)) for d, p in pairs if to_date(d)})
    if not pairs:
        return []
    segs: list[Seg] = []
    b = e = pairs[0][0]
    cur_p = pairs[0][1]
    for d, p in pairs[1:]:
        if p == cur_p and _can_join(e, d):
            e = d
        else:
            segs.append((b, e, cur_p))
            b = e = d
            cur_p = p
    segs.append((b, e, cur_p))
    return segs


def segments_from_calendar_sub(sub: pd.DataFrame) -> list[Seg]:
    if sub is None or sub.empty:
        return []
    pairs: list[tuple[date, int]] = []
    for _, r in sub.iterrows():
        d = to_date(r.get("work_date"))
        if d:
            pairs.append((d, norm_pct(r.get("allocation_pct"))))
    return segments_from_day_pcts(pairs)


def norm_segments(
    obj: dict | None,
    *,
    default_pct: int | None = None,
) -> list[Seg]:
    """从草稿/员工 dict 取段；兼容旧版仅 begin–end + allocation_pct。"""
    if not obj:
        return []
    fallback = norm_pct(
        default_pct if default_pct is not None else obj.get("allocation_pct", 100)
    )
    raw = obj.get("segments")
    segs: list[Seg] = []
    if isinstance(raw, (list, tuple)) and raw:
        for item in raw:
            if isinstance(item, dict):
                bb, ee = to_date(item.get("begin")), to_date(item.get("end"))
                p = norm_pct(item.get("allocation_pct", fallback))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                bb, ee = to_date(item[0]), to_date(item[1])
                p = norm_pct(item[2] if len(item) >= 3 else fallback)
            else:
                continue
            if bb and ee and ee >= bb:
                segs.append((bb, ee, p))
        if segs:
            return merge_segments(segs)
    bb, ee = to_date(obj.get("begin")), to_date(obj.get("end"))
    if bb and ee and ee >= bb:
        return [(bb, ee, fallback)]
    return []


def segments_payload(segs: list[Seg]) -> list[dict]:
    return [
        {"begin": b, "end": e, "allocation_pct": norm_pct(p)}
        for b, e, p in segs
    ]


def ranges_overlap(b1: date, e1: date, b2: date, e2: date) -> bool:
    """闭区间 [b1,e1] 与 [b2,e2] 是否有交集（同一天落在两段内即重叠）。"""
    return b1 <= e2 and b2 <= e1


def validate_segments_no_overlap(segs: Iterable[Seg | tuple]) -> str | None:
    """多段日期不得重叠；仅相接（前段 end 次日 = 后段 begin）允许。失败返回中文原因。"""
    cleaned: list[Seg] = []
    for item in segs or []:
        if len(item) >= 3:
            b, e, p = item[0], item[1], item[2]
        elif len(item) == 2:
            b, e, p = item[0], item[1], 100
        else:
            continue
        bb, ee = to_date(b), to_date(e)
        if bb and ee and ee >= bb:
            cleaned.append((bb, ee, norm_pct(p)))
    if len(cleaned) < 2:
        return None
    ordered = sorted(enumerate(cleaned), key=lambda x: (x[1][0], x[1][1], x[0]))
    for k in range(1, len(ordered)):
        i_prev, (pb, pe, _pp) = ordered[k - 1]
        i_cur, (cb, ce, _cp) = ordered[k]
        # 相接：pe + 1 day == cb → 允许
        if cb <= pe:
            a, b = (i_prev + 1, i_cur + 1) if i_prev < i_cur else (i_cur + 1, i_prev + 1)
            return (
                f"段 {a}（{pb.strftime('%Y/%m/%d')}–{pe.strftime('%Y/%m/%d')}）"
                f"与段 {b}（{cb.strftime('%Y/%m/%d')}–{ce.strftime('%Y/%m/%d')}）日期重叠，"
                "请调整后再保存。"
            )
    return None


def suggest_next_segment_span(
    existing: Iterable[Seg | tuple] | None,
    *,
    project_begin=None,
    project_end=None,
) -> tuple[date, date, bool]:
    """追加段默认窗：已有段结束后下一天 → 项目结束。

    返回 (begin, end, has_room)。若已有档期已铺满至项目结束，has_room=False，
    日期仍给 last_end 次日的单日占位（不再退回整段项目窗，避免一追加就重叠/合并）。
    """
    pb = to_date(project_begin) or date.today()
    pe = to_date(project_end) or pb
    last_end = None
    for item in existing or []:
        if len(item) >= 2:
            ee = to_date(item[1])
            if ee and (last_end is None or ee > last_end):
                last_end = ee
    if last_end is None:
        return pb, pe, True
    sug_b = last_end + timedelta(days=1)
    if sug_b > pe:
        return sug_b, sug_b, False
    return sug_b, pe, True


def will_collapse_on_merge(segs: Iterable[Seg | tuple]) -> bool:
    """用户追加后若 merge 段数变少（相接/重叠且同占用%），视为无法形成独立新段。"""
    cleaned: list[Seg] = []
    for item in segs or []:
        if len(item) >= 3:
            b, e, p = item[0], item[1], item[2]
        elif len(item) == 2:
            b, e, p = item[0], item[1], 100
        else:
            continue
        bb, ee = to_date(b), to_date(e)
        if bb and ee and ee >= bb:
            cleaned.append((bb, ee, norm_pct(p)))
    if len(cleaned) < 2:
        return False
    return len(merge_segments(cleaned)) < len(cleaned)


def apply_segments(obj: dict, segs: list[Seg]) -> dict:
    """写入 segments，同步 begin/end 与顶栏 allocation_pct（取首段%作默认）。"""
    merged = merge_segments(segs)
    out = dict(obj)
    out["segments"] = segments_payload(merged)
    if merged:
        out["begin"] = merged[0][0]
        out["end"] = max(e for _, e, _ in merged)
        out["allocation_pct"] = merged[0][2]
    return out


def booked_day_pcts(obj: dict | None, holidays: set | None = None) -> dict[date, int]:
    """实际占用日 → 占用%。同日多段取较大%（保守）。"""
    from src.capacity import iter_workdays

    out: dict[date, int] = {}
    for b, e, p in norm_segments(obj):
        for d in iter_workdays(b, e, holidays):
            prev = out.get(d)
            out[d] = p if prev is None else max(prev, p)
    return out


def booked_days(obj: dict | None, holidays: set | None = None) -> set[date]:
    return set(booked_day_pcts(obj, holidays))


def fmt_seg_range(b: date, e: date) -> str:
    """日期区间展示：同年省尾年，同月再省尾月。"""
    if b == e:
        return b.strftime("%Y/%m/%d")
    left = b.strftime("%Y/%m/%d")
    if b.year != e.year:
        right = e.strftime("%Y/%m/%d")
    elif b.month != e.month:
        right = e.strftime("%m/%d")
    else:
        right = e.strftime("%d")
    return f"{left}–{right}"


def fmt_segments_span(obj: dict | None) -> str:
    """紧凑单行（表格/caption）：段间用；连接。"""
    segs = norm_segments(obj)
    if not segs:
        return "?"
    bits = [f"{fmt_seg_range(b, e)} · {p}%" for b, e, p in segs]
    return "；".join(bits)


def em_booking_dict(f: dict | None) -> dict:
    """表单 EM 档期视图：与项目 begin/end 分离，供 norm_segments / 编辑器使用。"""
    f = f or {}
    return {
        "segments": list(f.get("em_segments") or []),
        "begin": f.get("em_begin") or f.get("begin"),
        "end": f.get("em_end") or f.get("end"),
        "allocation_pct": f.get("em_pct") or 100,
    }


def em_segs(f: dict | None) -> list[Seg]:
    """EM 多段；无 em_segments 时回退 em_begin/em_end/em_pct（或项目起止）。"""
    return norm_segments(em_booking_dict(f))


def set_em_segs(f: dict, segs: Iterable[Seg | tuple]) -> dict:
    """写回 form 的 em_segments / em_begin / em_end / em_pct。"""
    out = apply_segments({}, list(segs) if segs else [])
    f["em_segments"] = out.get("segments") or []
    if out.get("begin") is not None:
        f["em_begin"] = out["begin"]
    if out.get("end") is not None:
        f["em_end"] = out["end"]
    if out.get("allocation_pct") is not None:
        f["em_pct"] = out["allocation_pct"]
    return f


def fmt_em_span(f: dict | None) -> str:
    return fmt_segments_span(em_booking_dict(f))


def ensure_em_segs(f: dict) -> list[Seg]:
    """保证 form 有至少一段 EM 档期并写回字段。"""
    segs = em_segs(f)
    if segs:
        set_em_segs(f, segs)
        return segs
    bb, ee = to_date(f.get("begin")), to_date(f.get("end"))
    if bb and ee and ee >= bb:
        set_em_segs(f, [(bb, ee, 100)])
        return em_segs(f)
    return []
