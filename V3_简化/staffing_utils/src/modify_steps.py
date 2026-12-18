"""修改项目 · 人员 Booking 甘特、调整、新增抽屉、Step 2/3。

人员变更写入 session 草稿（tsns_mp_drafts / tsns_mp_removed）；甘特与预算基于草稿。
仅 Step 3「确认修改并保存」且预算通过后，才写回 Staff Calendar（及 Project List / Experience）。
"""
from __future__ import annotations

from datetime import date, timedelta
from html import escape

import pandas as pd
import streamlit as st

from src import booking_segments as _bseg
from src import config, enums, ui_common
from src.auth import current_account, current_role, require_admin
from src.booking_diff import booking_within_project
from src.budget import (
    budget_ok,
    fte_hours,
    fte_workdays,
    holidays_from_calendar,
    slot_cost,
    workdays_between,
)
from src.capacity import check_capacity
from src.data_loader import (
    active_staff,
    clear_data_cache,
    derive_cn_hk,
    load_project_experience,
    load_project_list_fresh,
    load_staff_calendar_for_opp,
    load_staff_calendar_range,
    load_staff_list,
    normalize_opp_code,
    normalize_staff_no,
)
from src.data_writer import now_stamp
from src.lottery import (
    draw_allowed,
    draw_for_slot,
    is_slot_locked,
    log_draw,
    log_reject,
    mark_project_inactive,
)
from src.recommend import experience_match_counts, recommend_for_slot
from src.swap_guard import (
    build_personnel_flag,
    detect_and_flag_swap,
    is_swap_locked,
    merge_log_flags,
)
from src.visibility import filter_by_visibility
from src.write_errors import WriteConflictError
from src.write_gateway import append_operation_log, write_staffing_bundle
from src.write_txn import read_row_version

_PROJECT_OCC = {"confirmed", "tentative"}


def _calendar_for_capacity(
    staff_nos,
    segs,
    *,
    extra_begin=None,
    extra_end=None,
) -> pd.DataFrame:
    """按工号 + 档期窗 SQL/内存切片（不吃全表缓存，免侧栏「刷新数据」）。"""
    nos = [
        normalize_staff_no(x) or str(x)
        for x in (staff_nos or [])
        if normalize_staff_no(x) or str(x).strip()
    ]
    dates = []
    for item in segs or []:
        if not item:
            continue
        b = _to_date(item[0]) if len(item) >= 1 else None
        e = _to_date(item[1]) if len(item) >= 2 else None
        if b:
            dates.append(b)
        if e:
            dates.append(e)
    eb, ee = _to_date(extra_begin), _to_date(extra_end)
    if eb:
        dates.append(eb)
    if ee:
        dates.append(ee)
    if not nos or not dates:
        return pd.DataFrame()
    return load_staff_calendar_range(min(dates), max(dates), staff_nos=nos)


def _norm_pct(v) -> int:
    try:
        p = int(float(v))
    except (TypeError, ValueError):
        return 100
    return p if p in (50, 100) else 100


def _draft_pct(dft: dict) -> int:
    segs = _norm_segments(dft)
    if segs:
        return int(segs[0][2])
    return _norm_pct(dft.get("allocation_pct") if dft else 100)


def _merge_date_segments(segs):
    """兼容旧调用：可收 (b,e) 或 (b,e,pct)。"""
    normed = []
    for item in segs or []:
        if len(item) >= 3:
            normed.append((item[0], item[1], item[2]))
        elif len(item) == 2:
            normed.append((item[0], item[1], 100))
    return _bseg.merge_segments(normed)


def _segments_from_workdays(days: list[date] | set[date], pct: int = 100):
    """离散日 → 段（统一占用%）。"""
    p = _norm_pct(pct)
    return _bseg.segments_from_day_pcts({d: p for d in days if _to_date(d)})


def _norm_segments(dft: dict | None):
    """草稿档期：list[(begin, end, allocation_pct)]。"""
    return _bseg.norm_segments(dft)


def _segments_payload(segs) -> list[dict]:
    return _bseg.segments_payload(list(segs) if segs else [])


def _apply_segments_to_draft(dft: dict, segs) -> dict:
    """写入 segments（含每段占用%），同步 begin/end / 默认 allocation_pct。"""
    return _bseg.apply_segments(dft, list(segs) if segs else [])


def _draft_booked_days(dft: dict | None, holidays: set | None = None) -> set[date]:
    return _bseg.booked_days(dft, holidays)


def _draft_booked_day_pcts(dft: dict | None, holidays: set | None = None) -> dict:
    return _bseg.booked_day_pcts(dft, holidays)


def _fmt_segments_span(dft: dict | None) -> str:
    return _bseg.fmt_segments_span(dft)


def _check_segments_capacity(
    staff_no: str,
    dft: dict,
    occ: str,
    pct: int | None = None,
    *,
    cal,
    holidays,
    exclude_opp: str | None,
    for_em: bool = False,
):
    """按段验产能；每段用自己的占用%（pct 参数仅作无段%时的兜底）。

    for_em：EM 只验真实产能，不跑 Member tentative 条数。
    """
    from src.capacity import CapacityResult
    last = CapacityResult(ok=True)
    segs = _norm_segments(dft)
    fallback = _norm_pct(pct if pct is not None else _draft_pct(dft))
    for b, e, sp in segs:
        last = check_capacity(
            staff_no, b, e, occ, sp or fallback,
            cal=cal, holidays=holidays, exclude_opp=exclude_opp,
            for_em=for_em,
        )
        if not last.ok:
            return last
    return last


def _idx(opts, val, default=0):
    try:
        return opts.index(val)
    except (ValueError, AttributeError, TypeError):
        return default


def _opp_key(opp) -> str:
    return str(normalize_opp_code(opp) or opp)


def _drafts(opp) -> dict:
    store = st.session_state.setdefault("tsns_mp_drafts", {})
    return store.setdefault(_opp_key(opp), {})


def _persist_opp_drafts(opp, drafts: dict) -> None:
    """顶层重写 tsns_mp_drafts，避免 Streamlit 对嵌套 dict 原地修改不跨 rerun 持久化。"""
    key = _opp_key(opp)
    store = dict(st.session_state.get("tsns_mp_drafts") or {})
    cleaned = _rekey_drafts(drafts)
    store[key] = {no: dict(d) for no, d in cleaned.items()}
    st.session_state["tsns_mp_drafts"] = store


def _set_staff_draft(opp, no: str, **fields) -> dict:
    sn = normalize_staff_no(no) or str(no or "").strip()
    drafts = dict(_drafts(opp))
    dk = _draft_key(drafts, sn) or sn
    cur = dict(drafts.get(dk) or {})
    if dk != sn:
        drafts.pop(dk, None)
    cur.update(fields)
    if "begin" in cur:
        cur["begin"] = _to_date(cur["begin"])
    if "end" in cur:
        cur["end"] = _to_date(cur["end"])
    drafts[sn] = cur
    _persist_opp_drafts(opp, drafts)
    return cur


def _removed(opp) -> list:
    store = st.session_state.setdefault("tsns_mp_removed", {})
    key = _opp_key(opp)
    if key not in store:
        store[key] = []
    return store[key]


def _persist_removed(opp, removed: list) -> None:
    key = _opp_key(opp)
    store = dict(st.session_state.get("tsns_mp_removed") or {})
    store[key] = list(removed)
    st.session_state["tsns_mp_removed"] = store


def _to_date(v):
    if v is None or (isinstance(v, float) and pd.isna(v)) or pd.isna(v):
        return None
    if isinstance(v, date) and not isinstance(v, pd.Timestamp):
        return v
    if isinstance(v, pd.Timestamp):
        return v.date()
    return pd.Timestamp(v).date()


def _pl_cell(v) -> str:
    """Project List 单元格 → 可比对字符串。"""
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    return str(v).strip()


def _fmt_money(v) -> str:
    try:
        return f"{float(v):,.0f}"
    except (TypeError, ValueError):
        return _pl_cell(v) or "0"


def _fmt_frr(v) -> str:
    try:
        return f"{float(v):.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return _pl_cell(v) or ""


def _fmt_proj_span(begin, end) -> str:
    b, e = _to_date(begin), _to_date(end)
    if b and e:
        if b == e:
            return b.strftime("%Y/%m/%d")
        return f"{b.strftime('%Y/%m/%d')}–{e.strftime('%Y/%m/%d')}"
    return _pl_cell(begin) or _pl_cell(end) or "?"


def _project_info_change_bits(old_row: dict, form: dict) -> list[str]:
    """对比写库前 PL 行与表单，生成可读的项目信息变更片段。"""
    bits: list[str] = []
    if not old_row:
        return bits

    def _add(label: str, old_s: str, new_s: str) -> None:
        if old_s != new_s:
            bits.append(f"改{label} {old_s or '（空）'}→{new_s or '（空）'}")

    _add("项目名", _pl_cell(old_row.get("Engagement_Name")), _pl_cell(form.get("name")))

    old_ep_no = _pl_cell(old_row.get("EP_StaffNo"))
    new_ep_no = _pl_cell(form.get("ep_staff_no"))
    old_ep = _pl_cell(old_row.get("EP"))
    new_ep = _pl_cell(form.get("ep"))
    if old_ep_no != new_ep_no or old_ep != new_ep:
        o = f"{old_ep}({old_ep_no})" if old_ep_no else (old_ep or "（空）")
        n = f"{new_ep}({new_ep_no})" if new_ep_no else (new_ep or "（空）")
        _add("EP", o, n)

    # EM 换人由「改EM」专段记录；此处仅当未走 em_changed 时补姓名/工号文案差
    old_em_no = _pl_cell(old_row.get("EM_StaffNo"))
    new_em_no = _pl_cell(form.get("em_staff_no"))
    old_em = _pl_cell(old_row.get("EM"))
    new_em = _pl_cell(form.get("em"))
    if old_em_no == new_em_no and old_em != new_em:
        _add("EM名", old_em or "（空）", new_em or "（空）")

    try:
        ob = float(old_row.get("budget") or 0)
    except (TypeError, ValueError):
        ob = 0.0
    try:
        nb = float(form.get("budget") or 0)
    except (TypeError, ValueError):
        nb = 0.0
    if abs(ob - nb) >= 0.5:
        _add("预算", _fmt_money(ob), _fmt_money(nb))

    try:
        ofrr = float(old_row.get("FRR") or 0)
    except (TypeError, ValueError):
        ofrr = 0.0
    try:
        nfrr = float(form.get("frr") or 0)
    except (TypeError, ValueError):
        nfrr = 0.0
    if abs(ofrr - nfrr) >= 0.005:
        _add("FRR", _fmt_frr(ofrr), _fmt_frr(nfrr))

    old_span = _fmt_proj_span(old_row.get("project_begin"), old_row.get("project_end"))
    new_span = _fmt_proj_span(form.get("begin"), form.get("end"))
    _add("项目期", old_span, new_span)

    _add("Sector", _pl_cell(old_row.get("Sector")), _pl_cell(form.get("sector")))
    _add("Client", _pl_cell(old_row.get("Client_type")), _pl_cell(form.get("client")))
    _add("Direction", _pl_cell(old_row.get("Project_direction")), _pl_cell(form.get("direction")))

    old_occ = _pl_cell(old_row.get("occupancy_type")).lower()
    new_occ = _pl_cell(form.get("occ")).lower()
    if old_occ != new_occ:
        _add("占用类型", old_occ or "（空）", new_occ or "（空）")

    return bits


def _staff_row(staff_df, no: str):
    """按规范化工号取花名册行（兼容 86519792 / 86519792.0 / float）。"""
    sn = normalize_staff_no(no)
    if not sn or staff_df is None or staff_df.empty:
        return None
    hit = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == sn]
    return hit.iloc[0] if not hit.empty else None


def _rekey_drafts(drafts: dict | None) -> dict:
    """草稿键统一为 normalize_staff_no；合并 86519792 与 86519792.0 重复项。"""
    out: dict = {}
    for k, v in (drafts or {}).items():
        nk = normalize_staff_no(k) or str(k).strip()
        if not nk:
            continue
        cur = dict(v or {})
        if nk not in out:
            out[nk] = cur
            continue
        prev = out[nk]
        prev_n = len(_draft_booked_day_pcts(prev, None))
        cur_n = len(_draft_booked_day_pcts(cur, None))
        # 保留占用日更多的；并列时优先 dirty / is_new
        take_cur = cur_n > prev_n or (
            cur_n == prev_n
            and (bool(cur.get("dirty")) or bool(cur.get("is_new")))
            and not (bool(prev.get("dirty")) or bool(prev.get("is_new")))
        )
        if take_cur:
            merged = {**prev, **cur}
            segs = _norm_segments(cur) or _norm_segments(prev)
            if segs:
                merged = _apply_segments_to_draft(merged, segs)
            out[nk] = merged
    return out


def _person_who(no: str, *, staff_df, mask: bool = False, seq: int = 0) -> str:
    """与 Step3 摘要一致：姓名 · 工号；脱敏为 员工#N · ***。"""
    if mask:
        return f"员工#{seq} · ***" if seq else "*** · ***"
    rec = _staff_row(staff_df, no)
    nm = str(rec.get("Staff") or no) if rec is not None else str(no)
    return f"{nm} · {no}"


def _person_ofs_grade(no: str, dft: dict | None, staff_df) -> tuple[str, str]:
    rec = _staff_row(staff_df, no)
    grade = _cell_str(rec.get("Grade")) if rec is not None else ""
    ofs = _cell_str((dft or {}).get("office")) or (
        _cell_str(rec.get("Location")) if rec is not None else ""
    )
    return ofs, grade


def _person_span_pct(begin, end, pct: int | None = None) -> str:
    span = _fmt_proj_span(begin, end)
    if pct is None:
        return span
    return f"{span}@{int(pct)}%"


def _person_span_pct_from_draft(dft: dict | None) -> str:
    """多段档期摘要，如 a–b；c–d@100%。"""
    if not dft:
        return "?"
    span = _fmt_segments_span(dft)
    return f"{span}@{int(_draft_pct(dft))}%"


def _person_line(action: str, who: str, *, ofs: str = "", grade: str = "", span: str = "") -> str:
    """Step3 / 操作日志共用：删除/新增/改期… · 人 · OFS · Grade · 区间。"""
    bits = [f"{action} {who}"]
    if ofs:
        bits.append(ofs)
    if grade:
        bits.append(grade)
    if span:
        bits.append(span)
    return " · ".join(bits)


def build_personnel_draft_lines(
    *,
    active: list,
    removed: list,
    drafts: dict,
    staff_df,
    mask: bool = False,
    include_kept: bool = True,
    old_spans: dict | None = None,
    old_pcts: dict | None = None,
    skip_nos: set | None = None,
) -> list[str]:
    """人员变更摘要行（与 Step3 草稿一致）。

    include_kept=True：在项未改也列「改期/保留」（确认页用）；
    False：仅删除/新增/有 dirty 的改动（写日志用）。
    old_spans/old_pcts：删除时草稿可能已 pop，用日历旧区间补全。
    """
    lines: list[str] = []
    skip = {str(x) for x in (skip_nos or set())}
    rem = [str(x) for x in (removed or [])]
    for no in rem:
        if no in skip:
            continue
        dft = drafts.get(no) or drafts.get(str(no)) or {}
        if dft.get("is_new"):
            continue
        who = _person_who(no, staff_df=staff_df, mask=mask)
        ofs, grade = _person_ofs_grade(no, dft, staff_df)
        if _norm_segments(dft):
            span = _person_span_pct_from_draft(dft)
        elif dft.get("begin") is not None:
            span = _person_span_pct(dft.get("begin"), dft.get("end"), _draft_pct(dft))
        else:
            ob, oe = (old_spans or {}).get(no, (None, None))
            opct = (old_pcts or {}).get(no)
            span = _person_span_pct(ob, oe, opct) if ob or oe else ""
        lines.append(_person_line("删除", who, ofs=ofs, grade=grade, span=span))

    for i, no in enumerate([str(x) for x in (active or [])], 1):
        if no in skip:
            continue
        dft = drafts.get(no) or drafts.get(str(no)) or {}
        who = _person_who(no, staff_df=staff_df, mask=mask, seq=i)
        ofs, grade = _person_ofs_grade(no, dft, staff_df)
        pct = _draft_pct(dft)
        span = _person_span_pct_from_draft(dft) if _norm_segments(dft) else _person_span_pct(
            dft.get("begin"), dft.get("end"), pct,
        )
        if dft.get("is_new"):
            lines.append(_person_line("新增", who, ofs=ofs, grade=grade, span=span))
        elif dft.get("dirty"):
            ob, oe = (old_spans or {}).get(str(no), (None, None))
            db, de = _to_date(dft.get("begin")), _to_date(dft.get("end"))
            old_pct = int((old_pcts or {}).get(str(no), pct))
            date_changed = (ob, oe) != (db, de)
            pct_changed = old_pct != pct
            if not include_kept and pct_changed and not date_changed:
                lines.append(
                    _person_line(
                        "改占用", who, ofs=ofs, grade=grade,
                        span=f"{old_pct}%→{pct}% · {_person_span_pct(db, de)}",
                    )
                )
            elif not include_kept and date_changed and pct_changed:
                lines.append(
                    _person_line(
                        "改期", who, ofs=ofs, grade=grade,
                        span=f"{_person_span_pct(ob, oe, old_pct)}→{_person_span_pct(db, de, pct)}",
                    )
                )
            else:
                # 确认页：统一「改期」；或仅日期变
                tag = "改期" if not include_kept else "改期"
                lines.append(_person_line(tag, who, ofs=ofs, grade=grade, span=span))
        elif include_kept:
            lines.append(_person_line("改期/保留", who, ofs=ofs, grade=grade, span=span))
    return lines


def _cell_str(v) -> str:
    """占用字段转字符串；兼容 None / NaN / pd.NA。"""
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "<na>") else s


def _project_bookings(opp) -> pd.DataFrame:
    # 本 Opp 占用不经 partner 日历隐 tent：能打开该项目即可见其在项人（转化入口）
    return load_staff_calendar_for_opp(opp)


def _ensure_drafts(opp, form) -> dict:
    """用 Calendar 现有占用种子草稿。
    未「应用日期」的在项员工（dirty=False）每次从 Calendar 同步起止，避免被项目默认日期污染。
    已不在日历上的非新增草稿会剔除（避免同 Opp 重建/外部补位后 session 残留幽灵行）。
    """
    raw_drafts = dict(_drafts(opp))
    drafts = _rekey_drafts(raw_drafts)
    # 键被规范化或合并（如 86519792.0 → 86519792）时需回写 session
    changed = set(drafts.keys()) != set(map(str, raw_drafts.keys())) or len(drafts) != len(raw_drafts)
    removed = [normalize_staff_no(x) or str(x) for x in _removed(opp)]
    removed_set = {x for x in removed if x}
    bookings = _project_bookings(opp)
    staff_df = load_staff_list()
    booking_nos: set[str] = set()
    if not bookings.empty and "StaffNo" in bookings.columns:
        booking_nos = {
            normalize_staff_no(x) or str(x)
            for x in bookings["StaffNo"].tolist()
            if normalize_staff_no(x) or str(x).strip()
        }

    for no in list(booking_nos):
        if no in removed_set:
            continue
        sub = bookings[bookings["StaffNo"].map(normalize_staff_no) == no]
        cal_segs = _bseg.segments_from_calendar_sub(sub)
        b = cal_segs[0][0] if cal_segs else _to_date(sub["work_date"].min())
        e = max(ee for _, ee, _ in cal_segs) if cal_segs else _to_date(sub["work_date"].max())
        pct = int(cal_segs[0][2]) if cal_segs else 100
        srec = _staff_row(staff_df, no)
        office = srec["Location"] if srec is not None else ""
        # 兼容旧草稿键类型（含 .0 后缀）
        draft_key = _draft_key(drafts, no) or no
        if draft_key not in drafts:
            seed = {
                "office": office,
                "begin": b or form.get("begin"),
                "end": e or form.get("end"),
                "allocation_pct": pct,
                "is_new": False,
                "dirty": False,
            }
            fallback = []
            if _to_date(seed["begin"]) and _to_date(seed["end"]):
                fallback = [(_to_date(seed["begin"]), _to_date(seed["end"]), pct)]
            drafts[no] = _apply_segments_to_draft(seed, cal_segs or fallback)
            changed = True
        elif not drafts[draft_key].get("is_new") and not drafts[draft_key].get("dirty"):
            cur = dict(drafts[draft_key])
            nb = b or cur.get("begin") or form.get("begin")
            ne = e or cur.get("end") or form.get("end")
            noff = cur.get("office") or office
            npct = cur.get("allocation_pct") or pct
            fallback = [(nb, ne, _norm_pct(npct))] if nb and ne else []
            new_cur = _apply_segments_to_draft(
                {**cur, "office": noff, "allocation_pct": _norm_pct(npct)},
                cal_segs or fallback,
            )
            if (
                cur.get("begin"), cur.get("end"), cur.get("office"),
                cur.get("allocation_pct"), cur.get("segments"),
            ) != (
                new_cur.get("begin"), new_cur.get("end"), new_cur.get("office"),
                new_cur.get("allocation_pct"), new_cur.get("segments"),
            ):
                drafts[draft_key] = new_cur
                changed = True
            elif not cur.get("office") and office:
                cur["office"] = office
                drafts[draft_key] = cur
                changed = True
            elif "allocation_pct" not in cur:
                cur["allocation_pct"] = pct
                drafts[draft_key] = cur
                changed = True

    # 剔除：日历已无、且非「本次新增未保存」的幽灵草稿（含同 Opp 重建残留）
    for key in list(drafts.keys()):
        no = normalize_staff_no(key) or str(key)
        d = drafts.get(key) or {}
        if d.get("is_new"):
            continue
        if no in booking_nos:
            continue
        drafts.pop(key, None)
        changed = True
        if no in removed_set:
            removed_set.discard(no)

    # 已确认 EM（form）若不在日历上（如撤销后恢复）：补进草稿，否则甘特/预算为空
    form_em = _form_em_no(form)
    if form_em and form_em not in removed_set:
        if _seed_em_draft_row(
            opp, form, form_em, drafts, staff_df,
            is_new=(form_em not in booking_nos),
        ):
            changed = True

    new_removed = [n for n in removed if n in removed_set and n in booking_nos]
    if new_removed != removed:
        _persist_removed(opp, new_removed)

    if changed:
        _persist_opp_drafts(opp, drafts)
    return _drafts(opp)


def _active_members(opp, form) -> list[str]:
    drafts = _ensure_drafts(opp, form)
    removed = {normalize_staff_no(x) or str(x) for x in _removed(opp)}
    return [no for no in drafts.keys() if (normalize_staff_no(no) or no) not in removed]


def _sort_members_by_grade(members: list[str], form, staff_df=None) -> list[str]:
    """EM 第一行，其余按 enums.GRADE_DISPLAY_ORDER；未知职级靠后，同级按姓名/工号。"""
    if not members:
        return []
    if staff_df is None:
        staff_df = load_staff_list()
    em = _form_em_no(form)

    def _key(no: str):
        sn = normalize_staff_no(no) or str(no or "").strip()
        is_em = 0 if (em and sn == em) else 1
        rec = _staff_row(staff_df, no)
        grade = (_cell_str(rec.get("Grade")) if rec is not None else "").strip().upper()
        rank = enums.grade_display_rank(grade)
        name = (_cell_str(rec.get("Staff")) if rec is not None else "").casefold()
        return (is_em, rank, grade, name, sn)

    return sorted(members, key=_key)


def _ordered_active_members(opp, form, staff_df=None) -> list[str]:
    """在项人员：按 EM + 职级序（甘特 / 选人共用）。"""
    return _sort_members_by_grade(_active_members(opp, form), form, staff_df)


_AT_LEAST_ONE_MSG = "项目至少需要保留 1 人。"


def has_at_least_one_member(opp, form) -> bool:
    """草稿已确认态：有 EM，或至少 1 名未移除 Member。"""
    if normalize_staff_no((form or {}).get("em_staff_no")):
        return True
    return bool(_active_members(opp, form))


def _form_em_no(form) -> str:
    return normalize_staff_no((form or {}).get("em_staff_no")) or ""


def _non_em_members(opp, form) -> list[str]:
    """甘特选人 / Member Booking 可选名单：排除已确认 EM（职级序，保留草稿键）。"""
    em = _form_em_no(form)
    cleaned: list[str] = []
    seen: set[str] = set()
    for x in _ordered_active_members(opp, form):
        n = normalize_staff_no(x) or str(x or "").strip()
        if not n or n == em or n in seen:
            continue
        seen.add(n)
        cleaned.append(x)
    return cleaned


def _active_staff_set(opp, form) -> set[str]:
    """当前草稿在项工号（含已确认 EM）。"""
    nos: set[str] = set()
    for x in _active_members(opp, form):
        n = normalize_staff_no(x) or str(x or "").strip()
        if n:
            nos.add(n)
    em = _form_em_no(form)
    if em:
        nos.add(em)
    return nos


def would_leave_zero_people(opp, form, remove_no: str) -> bool:
    """若从当前在项中去掉 remove_no，是否变成 0 人。"""
    sn = normalize_staff_no(remove_no) or str(remove_no or "").strip()
    if not sn:
        return False
    left = _active_staff_set(opp, form)
    left.discard(sn)
    return not left


def _pick_in_list(pick, options: list[str]) -> str | None:
    """按规范化工号在 options（草稿键）中定位。"""
    sn = normalize_staff_no(pick) or str(pick or "").strip()
    if not sn:
        return None
    for x in options:
        if (normalize_staff_no(x) or str(x)) == sn:
            return x
    return None


def _ensure_pick_is_member(opp, form) -> None:
    """选人指向 Member；若指向 EM / 无效则改到首位 Member 或清空。"""
    pickable = _non_em_members(opp, form)
    hit = _pick_in_list(st.session_state.get("tsns_mp_pick_staff"), pickable)
    st.session_state.tsns_mp_pick_staff = hit if hit is not None else (pickable[0] if pickable else None)


def _draft_key(drafts: dict, no: str):
    sn = normalize_staff_no(no) or str(no or "").strip()
    if not sn:
        return None
    if sn in drafts:
        return sn
    return next(
        (k for k in drafts if normalize_staff_no(k) == sn or str(k) == str(no)),
        None,
    )


def _seed_em_draft_row(
    opp,
    form,
    em_no: str,
    drafts: dict,
    staff_df,
    *,
    is_new: bool = True,
) -> bool:
    """若草稿尚无该 EM，按 form 多段 / 项目日期写入一行。返回是否新增。"""
    sn = normalize_staff_no(em_no) or str(em_no or "").strip()
    if not sn or _draft_key(drafts, sn) is not None:
        return False
    srec = _staff_row(staff_df, sn)
    office = srec["Location"] if srec is not None else ""
    from src.booking_segments import em_segs, ensure_em_segs

    ensure_em_segs(form or {})
    seed_segs = em_segs(form)
    if not seed_segs:
        begin = (form or {}).get("begin")
        end = (form or {}).get("end")
        db_em = normalize_staff_no((form or {}).get("_db_em_staff_no"))
        bookings = _project_bookings(opp)
        if db_em and not bookings.empty:
            sub = bookings[bookings["StaffNo"].map(normalize_staff_no) == db_em]
            if not sub.empty:
                begin = _to_date(sub["work_date"].min()) or begin
                end = _to_date(sub["work_date"].max()) or end
                cal_segs = _bseg.segments_from_calendar_sub(sub)
                if cal_segs:
                    seed_segs = cal_segs
        if not seed_segs:
            bb, ee = _to_date(begin), _to_date(end)
            if bb and ee and ee >= bb:
                seed_segs = [(bb, ee, 100)]
    seed = {
        "office": office,
        "allocation_pct": 100,
        "is_new": bool(is_new),
        "dirty": True,
    }
    if seed_segs:
        drafts[sn] = _apply_segments_to_draft(seed, seed_segs)
    else:
        drafts[sn] = {
            **seed,
            "begin": (form or {}).get("begin"),
            "end": (form or {}).get("end"),
        }
    return True


def sync_em_segments_to_draft(opp, form) -> None:
    """把 form 的 EM 多段写回当前 EM 甘特草稿（档期编辑后即时同步）。"""
    from src.booking_segments import em_segs

    em_no = normalize_staff_no((form or {}).get("em_staff_no"))
    segs = em_segs(form)
    if not em_no or not segs:
        return
    drafts = _drafts(opp)
    dk = _draft_key(drafts, em_no)
    if dk is None:
        return
    cur = drafts.get(dk) or {}
    if _norm_segments(cur) == segs:
        return
    drafts[dk] = _apply_segments_to_draft({**cur, "dirty": True}, segs)
    _persist_opp_drafts(opp, drafts)
    st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1


def commit_em_to_draft(opp, form) -> None:
    """确认选用/更换/清空 EM：写入甘特草稿并 bump 刷新。

    下拉仅预选；点「确认修改」后才调用本函数，避免每次点选都半同步。
    勿在调用前清掉 em_synced：空串表示「已确认清空」，须与「尚未同步」区分，
    否则加回库内同一 EM 会被当成无变化而不从日历恢复。
    """
    _sync_em_draft_for_gantt(opp, form)
    sync_em_segments_to_draft(opp, form)
    # 保证甘特至少刷新一次（换人/清人/同人重确认）
    st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1
    # 选人仅面向 Member；勿把 EM 塞进下方 Booking 编辑
    _ensure_pick_is_member(opp, form)


def _sync_em_draft_for_gantt(opp, form) -> None:
    """换/清 EM 后立刻同步甘特草稿（tentative / confirmed 同一套）。

    旧 EM→removed（或清 is_new）；新 EM→is_new；清空则只释放旧 EM。
    用 session 记忆已同步工号，避免每帧重写。
    sync_key 缺失=尚未同步（按库内 EM 视作 prev）；显式 ""=已确认清空。
    """
    key = _opp_key(opp)
    db_em = normalize_staff_no((form or {}).get("_db_em_staff_no"))
    new_em = normalize_staff_no((form or {}).get("em_staff_no"))
    sync_key = f"tsns_mp_em_synced_{key}"
    if sync_key in st.session_state:
        prev = normalize_staff_no(st.session_state.get(sync_key)) or ""
    else:
        prev = db_em
    if new_em == prev:
        return

    drafts = _rekey_drafts(_ensure_drafts(opp, form))
    rem_set = {normalize_staff_no(x) or str(x) for x in _removed(opp)}
    rem_set.discard("")
    staff_df = load_staff_list()
    changed = False

    def _drop_em_from_draft(victim: str) -> None:
        nonlocal changed
        vic = normalize_staff_no(victim) or str(victim or "").strip()
        if not vic:
            return
        dk = _draft_key(drafts, vic)
        if dk is not None:
            if not (drafts.get(dk) or {}).get("is_new"):
                rem_set.add(vic)
            drafts.pop(dk, None)
            changed = True
        elif vic not in rem_set:
            rem_set.add(vic)
            changed = True

    # 清掉上一次「临时换入」的 is_new EM（若不是本次所选、也不是库内 EM）
    if prev and prev != new_em and prev != db_em:
        pk = _draft_key(drafts, prev)
        if pk is not None and (drafts.get(pk) or {}).get("is_new"):
            drafts.pop(pk, None)
            rem_set.discard(prev)
            changed = True
        elif prev and prev != new_em:
            _drop_em_from_draft(prev)

    if not new_em:
        # 清空 EM：释放库内 / 上一任 EM 的本项目占用
        for victim in {db_em, prev}:
            if victim:
                _drop_em_from_draft(victim)
        _persist_removed(opp, sorted(rem_set))
        _persist_opp_drafts(opp, drafts)
        st.session_state[sync_key] = ""
        st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1
        return

    if new_em == db_em:
        # 改回 / 确认库内同一 EM：移出 removed；日历无行时（撤销后恢复）仍须 seed
        if db_em and db_em in rem_set:
            rem_set.discard(db_em)
            changed = True
        _persist_removed(opp, [n for n in rem_set])
        _persist_opp_drafts(opp, drafts)
        drafts = _rekey_drafts(_ensure_drafts(opp, form))
        if _seed_em_draft_row(opp, form, new_em, drafts, staff_df, is_new=True):
            _persist_opp_drafts(opp, drafts)
        st.session_state[sync_key] = new_em
        st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1
        return

    # 新 EM ≠ 库内：旧 EM 标记移除；新 EM 写入草稿
    if db_em and db_em != new_em:
        _drop_em_from_draft(db_em)

    if _seed_em_draft_row(opp, form, new_em, drafts, staff_df, is_new=True):
        changed = True
    rem_set.discard(new_em)

    if changed or new_em != prev:
        _persist_removed(opp, sorted(rem_set))
        _persist_opp_drafts(opp, drafts)
        st.session_state[sync_key] = new_em
        st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1


def _is_tentative_form(form) -> bool:
    return str((form or {}).get("occ") or "").strip().lower() == "tentative"


def _mask_tentative_identity(form) -> bool:
    """意向项目：仅 partner 脱敏；管理员可见真实姓名/工号。"""
    return _is_tentative_form(form) and (not require_admin())


# ---------------------------------------------------------------------------
# ANCHOR: staffing_member_layout
# 回滚试行：把 STAFFING_MEMBER_LAYOUT 改回 "flat_v1"
#   flat_v1 = 甘特下同页：按钮 + 新增抽屉 + 既有 Booking（改 Tab 前）
#   tabs_v2 = 甘特在 Tab 外；「既有员工 | 新增员工」分区（当前试行）
# ---------------------------------------------------------------------------
STAFFING_MEMBER_LAYOUT = "tabs_v2"

_PANE_EXISTING = "既有员工"
_PANE_ADD = "新增员工"
_PANE_KEY = "tsns_mp_staff_pane"
# 加入/关闭后切回「既有」须走 pending：widget 实例化后不能直接改 _PANE_KEY
_PANE_PENDING = "tsns_mp_staff_pane_pending"


def _queue_staff_pane(pane: str) -> None:
    """排队切换人员分区；在 segmented_control 渲染前由 _apply_staff_pane_pending 生效。"""
    st.session_state[_PANE_PENDING] = pane


def _apply_staff_pane_pending() -> None:
    pending = st.session_state.pop(_PANE_PENDING, None)
    if pending in (_PANE_EXISTING, _PANE_ADD):
        st.session_state[_PANE_KEY] = pending
    elif _PANE_KEY not in st.session_state:
        st.session_state[_PANE_KEY] = _PANE_EXISTING


def staffing(opp, form):
    _sync_em_draft_for_gantt(opp, form)
    mask = _mask_tentative_identity(form)
    st.divider()
    ui_common.section_title(
        "人员 Booking 调整",
        "横轴 = 项目开始前 1 周 ～ 结束后 2 周（草稿超窗则自动扩展）"
        + (" · 意向项目：姓名/工号已脱敏（合伙人）" if mask else ""),
    )

    _ensure_pick_is_member(opp, form)
    st.markdown(
        '<div style="color:#c62828;font-size:0.85rem;line-height:1.45">'
        "EM 档期请在上方「EM · 多段档期」调整；下方选人仅针对 Member。"
        "</div>",
        unsafe_allow_html=True,
    )


    guard_err = st.session_state.pop("tsns_mp_staff_guard_err", None)
    if guard_err:
        st.error(guard_err)
    guard_ok = st.session_state.pop("tsns_mp_staff_guard_ok", None)
    if guard_ok:
        st.success(guard_ok)

    # ANCHOR: staffing_member_layout — 回滚改 STAFFING_MEMBER_LAYOUT = "flat_v1"
    if STAFFING_MEMBER_LAYOUT == "flat_v1":
        _staffing_layout_flat_v1(opp, form, mask)
    else:
        _staffing_layout_tabs_v2(opp, form, mask)


def _cut_segments_before_today(
    segs,
    *,
    today: date | None = None,
) -> list:
    """退订：保留严格早于 today 的占用；跨 today 的段裁到 yesterday；今天及以后丢弃。"""
    today = today or date.today()
    yesterday = today - timedelta(days=1)
    kept = []
    for item in segs or []:
        if len(item) >= 3:
            b, e, p = item[0], item[1], item[2]
        elif len(item) == 2:
            b, e, p = item[0], item[1], 100
        else:
            continue
        bb, ee = _to_date(b), _to_date(e)
        if not bb or not ee or ee < bb:
            continue
        pp = _norm_pct(p)
        if ee < today:
            kept.append((bb, ee, pp))
        elif bb >= today:
            continue
        elif bb <= yesterday:
            kept.append((bb, yesterday, pp))
    return _merge_date_segments(kept)


def _staffing_remove_selected(opp, form, pickable: list) -> None:
    """移除员工：草稿中删掉该 Member 全部记录（保存后日历全释放）。"""
    no = _pick_in_list(st.session_state.get("tsns_mp_pick_staff"), pickable)
    em_no = _form_em_no(form)
    sn = normalize_staff_no(no) or ""
    if no and em_no and sn == em_no:
        st.warning("不可在甘特删除当前 EM。请在上方「EM 指定」更换或清空（清空须至少留 1 名 Member）。")
        return
    if no and would_leave_zero_people(opp, form, no):
        st.session_state["tsns_mp_staff_guard_err"] = _AT_LEAST_ONE_MSG
        st.rerun()
        return
    if not no:
        return
    drafts = dict(_drafts(opp))
    removed = list(_removed(opp))
    dk = _draft_key(drafts, no) or no
    if (drafts.get(dk) or {}).get("is_new"):
        drafts.pop(dk, None)
        _persist_opp_drafts(opp, drafts)
    elif sn and sn not in {normalize_staff_no(x) or str(x) for x in removed}:
        removed.append(sn)
        _persist_removed(opp, removed)
    _ensure_pick_is_member(opp, form)
    st.session_state["tsns_mp_staff_guard_ok"] = "已标记移除该员工全部 Booking（保存后生效）。"
    st.rerun()


def _staffing_unsubscribe_selected(opp, form, pickable: list) -> None:
    """退订员工：自今天起裁切 Booking；过去保留。

    - 档期已全部结束（end < today）→ 不可退订
    - 档期尚未开始（begin >= today）→ 等同整单移除
    - 进行中（跨 today）→ 保留 today 之前，裁掉今天及以后
    """
    no = _pick_in_list(st.session_state.get("tsns_mp_pick_staff"), pickable)
    em_no = _form_em_no(form)
    sn = normalize_staff_no(no) or ""
    if no and em_no and sn == em_no:
        st.warning("不可退订当前 EM。请在上方「EM 指定」更换或清空。")
        return
    if not no:
        return

    drafts = dict(_drafts(opp))
    dk = _draft_key(drafts, no) or no
    dft = drafts.get(dk)
    if not dft:
        st.session_state["tsns_mp_staff_guard_err"] = "未找到该员工草稿档期。"
        st.rerun()
        return

    today = date.today()
    segs = _norm_segments(dft)
    if not segs:
        bb, ee = _to_date(dft.get("begin")), _to_date(dft.get("end"))
        if bb and ee and ee >= bb:
            segs = [(bb, ee, _draft_pct(dft))]
    if not segs:
        st.session_state["tsns_mp_staff_guard_err"] = "该员工无有效档期，无法退订。"
        st.rerun()
        return

    begin0 = min(b for b, _, _ in segs)
    end0 = max(e for _, e, _ in segs)

    # 过去项目 / 档期已结束
    if end0 < today:
        st.session_state["tsns_mp_staff_guard_err"] = (
            "该员工档期已全部结束，无法退订；如需清历史请用「移除员工」。"
        )
        st.rerun()
        return

    # 未来项目 / 档期尚未开始 → 整单移除
    if begin0 >= today:
        _staffing_remove_selected(opp, form, pickable)
        return

    kept = _cut_segments_before_today(segs, today=today)
    if not kept:
        # 裁后无过去占用 → 整单移除
        _staffing_remove_selected(opp, form, pickable)
        return

    office = _staff_bound_office(dk, dft)
    # 缩档不增产能占用；直接写草稿，避免无谓产能拦截
    default_p = int(kept[0][2]) if kept else 100
    out = _apply_segments_to_draft(
        {"office": office, "allocation_pct": default_p, "dirty": True},
        kept,
    )
    cur = dict(dft)
    cur.update(out)
    cur["office"] = office
    cur["allocation_pct"] = default_p
    cur["dirty"] = True
    # 若曾误标 removed，退订裁切后应仍在项
    removed = [
        x for x in _removed(opp)
        if (normalize_staff_no(x) or str(x)) != sn
    ]
    drafts[dk] = cur
    _persist_opp_drafts(opp, drafts)
    _persist_removed(opp, removed)
    st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1
    # 强制 Booking 控件按新草稿重灌
    st.session_state.pop(f"tsns_mp_book_sync_{_opp_key(opp)}_{dk}", None)
    st.session_state["tsns_mp_staff_guard_ok"] = (
        f"已退订：保留 {kept[0][0]}～{kept[-1][1]}，自 {today} 起清空（保存后生效）。"
    )
    st.rerun()


# 兼容旧名
_staffing_delete_selected = _staffing_remove_selected


def _staffing_layout_flat_v1(opp, form, mask: bool) -> None:
    """ANCHOR rollback 布局：甘特下同页按钮 + 新增抽屉 + 既有改期。"""
    pickable = _non_em_members(opp, form)
    if st.button("+ 新增员工", type="primary", key="tsns_mp_add_staff_btn"):
        st.session_state["tsns_mp_show_add"] = True
        st.rerun()
    _gantt(opp, form, mask_identity=mask)
    if st.session_state.get("tsns_mp_show_add"):
        _add_drawer(opp, form, mask_identity=mask, in_tab=False)
    if pickable:
        _booking_editor(opp, form, mask_identity=mask)
    else:
        st.caption("当前无可选 Member。EM 档期请使用上方「EM · 多段档期」；可用「+ 新增员工」添加 Member。")


def _staffing_layout_tabs_v2(opp, form, mask: bool) -> None:
    """试行：甘特在 Tab 外；既有改期/删除 | 新增加人。"""
    pickable = _non_em_members(opp, form)
    _gantt(opp, form, mask_identity=mask)

    _apply_staff_pane_pending()
    st.write("")  # 与上方甘特空一行
    # 可控切换（加入成功后切回既有）；视觉上等同 Tab
    if hasattr(st, "segmented_control"):
        pane = st.segmented_control(
            "人员操作",
            options=[_PANE_EXISTING, _PANE_ADD],
            key=_PANE_KEY,
            label_visibility="collapsed",
        )
        if pane is None:
            pane = st.session_state.get(_PANE_KEY) or _PANE_EXISTING
    else:
        pane = st.radio(
            "人员操作",
            [_PANE_EXISTING, _PANE_ADD],
            horizontal=True,
            key=_PANE_KEY,
            label_visibility="collapsed",
        )

    if pane == _PANE_ADD:
        _add_drawer(opp, form, mask_identity=mask, in_tab=True)
        return

    # —— 既有员工（「退订员工 / 移除员工」在 Booking 标题下方靠右）——
    if pickable:
        _booking_editor(opp, form, mask_identity=mask)
    else:
        st.caption(
            "当前无可选 Member。EM 档期请使用上方「EM · 多段档期」；"
            "请切到「新增员工」添加 Member。"
        )


def _gantt(opp, form, *, mask_identity: bool = False):
    drafts = _ensure_drafts(opp, form)
    staff_df = load_staff_list()
    members = _ordered_active_members(opp, form, staff_df)
    opp_key = normalize_opp_code(opp)
    if not members:
        st.info("本项目暂无在项人员（可点「+ 新增员工」补位 / 填坑）。")
        return

    begin, end = form["begin"], form["end"]
    # 展示窗：项目开始前 1 周 ～ 结束后 2 周，并盖住所有草稿 booking 区间
    start = begin - timedelta(days=7)
    finish = end + timedelta(days=14)
    for no in members:
        db0, de0 = _to_date(drafts[no].get("begin")), _to_date(drafts[no].get("end"))
        if db0:
            start = min(start, db0)
        if de0:
            finish = max(finish, de0)
    days = []
    cur = start
    while cur <= finish:
        days.append(cur)
        cur += timedelta(days=1)
    holidays = holidays_from_calendar()

    # 预取各员工在展示窗内的日历占用（SQL 切片，不依赖全表缓存）
    member_nos = [normalize_staff_no(m) or str(m) for m in members]
    cal = filter_by_visibility(
        load_staff_calendar_range(start, finish, staff_nos=member_nos),
        current_role(),
        table="staff_calendar",
    )
    cal_win = cal

    em_no = _form_em_no(form)
    pickable = _non_em_members(opp, form)
    labels = {}
    for i, no in enumerate(members, 1):
        is_em = bool(em_no and (normalize_staff_no(no) or str(no)) == em_no)
        em_tag = " · EM" if is_em else ""
        if mask_identity:
            labels[no] = f"员工#{i} · ***{em_tag}"
        else:
            srec = _staff_row(staff_df, no)
            name = srec["Staff"] if srec is not None else no
            labels[no] = f"{name}（{no}）{em_tag}"

    _ensure_pick_is_member(opp, form)
    pick = st.session_state.get("tsns_mp_pick_staff")
    if pickable:
        radio_key = f"tsns_mp_pick_staff_radio_{_opp_key(opp)}"
        cur_pick = _pick_in_list(pick, pickable) or pickable[0]
        if radio_key in st.session_state and _pick_in_list(st.session_state.get(radio_key), pickable) is None:
            st.session_state[radio_key] = cur_pick
        st.write("")  # 与上方甘特/图例空一行
        ui_common.section_title_sm("选择员工（甘特图同步高亮 · 不含 EM）")
        pick = st.radio(
            "选择员工（甘特图同步高亮 · 不含 EM）",
            pickable,
            index=pickable.index(cur_pick),
            format_func=lambda no: labels.get(no, no),
            horizontal=True,
            key=radio_key,
            label_visibility="collapsed",
            help="EM 不可在此选中；档期请用上方「EM · 多段档期」。",
        )
        st.session_state.tsns_mp_pick_staff = pick
    else:
        pick = None
        st.caption("无可选 Member（当前仅 EM 或不含 Member）。甘特仍显示 EM 行；档期请在上方调整。")

    from src.capacity import is_hard_blocked
    from src.occ_palette import leave_train_class, other_cell_class, self_cell_class
    from src.visibility import em_staff_by_opp, is_staff_em_of_opp
    self_occ = str((form or {}).get("occ") or "confirmed").strip().lower()
    # Opp → (项目名, 合伙人 EP)，供其他项目格 tooltip
    pl = load_project_list_fresh()
    em_map = em_staff_by_opp(pl)
    other_meta: dict[str, tuple[str, str]] = {}
    if pl is not None and not pl.empty and "Opp_code" in pl.columns:
        for _, pr in pl.iterrows():
            ok = normalize_opp_code(pr.get("Opp_code"))
            # normalize 空值可能为 pd.NA；勿用 `if not ok`
            if ok is None or pd.isna(ok):
                continue
            opp_m = str(ok).strip()
            if not opp_m or opp_m.lower() in ("nan", "none", "<na>"):
                continue
            nm = _cell_str(pr.get("Engagement_Name")) if "Engagement_Name" in pl.columns else ""
            ep = _cell_str(pr.get("EP")) if "EP" in pl.columns else ""
            other_meta[opp_m] = (nm, ep)
    rows = []
    for i, no in enumerate(members, 1):
        srec = _staff_row(staff_df, no)
        dft = drafts[no]
        db, de = _to_date(dft["begin"]), _to_date(dft["end"])
        day_pcts = _draft_booked_day_pcts(dft, holidays)
        staff_key = normalize_staff_no(no) or str(no)
        sub = cal_win[cal_win["StaffNo"].map(normalize_staff_no) == staff_key]
        cells = []  # list of (cls, txt, tip)
        for d in days:
            ts = pd.Timestamp(d)
            # 灰格：自然周末 / 全局假日 / 该人员日历 weekend|holiday（如周五圣诞）
            # 后者若不判，会跳过 weekend 行后误落成 free（白）
            if d.weekday() >= 5 or d in holidays or is_hard_blocked(cal, staff_key, d):
                cells.append(("wknd", "", ""))
                continue
            day_rows = sub[sub["work_date"] == ts]
            # 本项目草稿：默认可钦定绿/青；同日有 leave/training 则叠字 + leave 黄底
            if d in day_pcts:
                pct = int(day_pcts[d])
                npt_bits: list[str] = []
                npt_tips: list[str] = []
                if not day_rows.empty:
                    for _, r0 in day_rows.iterrows():
                        ot = _cell_str(r0.get("occupancy_type"))
                        ref = _cell_str(r0.get("occupancy_ref"))
                        rp = _norm_pct(r0.get("allocation_pct"))
                        pct_i = int(rp) if rp else 100
                        if ot == "leave":
                            npt_bits.append(f"L{pct_i}")
                            npt_tips.append(f"leave | {ref or '—'}{pct_i}%")
                        elif ot == "training":
                            npt_bits.append(f"T{pct_i}")
                            npt_tips.append(f"training | {ref or '—'}{pct_i}%")
                if npt_bits:
                    txt = "/".join(npt_bits + [str(pct)])
                    tip = " | ".join(npt_tips + [f"本项目{pct}%"])
                    # 只要同日有 leave/training → 黄底（leave 图例色）
                    cells.append((leave_train_class("leave", 100), txt, tip))
                else:
                    cells.append((self_cell_class(self_occ, pct), f"{pct}", ""))
                continue
            painted = False
            if not day_rows.empty:
                # leave / training 优先单格；其他真实占用（confirmed + tentative EM）可叠 50/50
                other_hits: list[tuple[str, int, str]] = []  # (occ, pct, tip_line)
                for _, r0 in day_rows.iterrows():
                    ot = _cell_str(r0.get("occupancy_type"))
                    ref = _cell_str(r0.get("occupancy_ref"))
                    row_opp = normalize_opp_code(r0.get("Opp_code"))
                    same_opp = (row_opp == opp_key) if row_opp is not None and not pd.isna(row_opp) else False
                    rp = _norm_pct(r0.get("allocation_pct"))
                    # 雇佣灰存成 weekend + occupancy_ref；须先于 weekend 跳过逻辑画出
                    if ref in ("pre_join", "post_leave"):
                        tip = "入职前不可订" if ref == "pre_join" else "离职后不可订"
                        cells.append(("wknd", "", tip))
                        painted = True
                        break
                    if not ot or ot in ("weekend", "holiday"):
                        continue
                    if same_opp and ot in _PROJECT_OCC:
                        # 草稿未覆盖的日子：预览为空闲（保存时释放）
                        continue
                    if ot == "leave":
                        cells.append((
                            leave_train_class("leave", int(rp) if rp else 100),
                            f"L{int(rp)}" if rp else (ref or "L")[:2],
                            "",
                        ))
                        painted = True
                        break
                    if ot == "training":
                        cells.append((
                            leave_train_class("training", int(rp) if rp else 100),
                            f"T{int(rp)}" if rp else (ref or "T")[:2],
                            "",
                        ))
                        painted = True
                        break
                    if ot == "tentative":
                        # Member tentative 不扣真实产能，甘特不画；tentative EM 与 confirmed 同等展示
                        if not is_staff_em_of_opp(staff_key, row_opp, em_map=em_map):
                            continue
                    elif ot != "confirmed":
                        continue
                    if row_opp is None or pd.isna(row_opp):
                        opp_s = ""
                    else:
                        opp_s = str(row_opp).strip()
                        if opp_s.lower() in ("nan", "none", "<na>"):
                            opp_s = ""
                    nm0, ep0 = other_meta.get(opp_s, ("", ""))
                    pname = ref or nm0 or opp_s or "—"
                    pct_i = int(rp) if rp else 100
                    role = "意向EM" if ot == "tentative" else "confirmed"
                    tip_line = (
                        f"{role} | {pname}{pct_i}% · {opp_s or '—'} · {ep0 or '—'}"
                    )
                    other_hits.append((ot, pct_i, tip_line))
                if painted:
                    continue
                if other_hits:
                    # confirmed 优先定色；档位按合计占用
                    has_conf = any(ot == "confirmed" for ot, _, _ in other_hits)
                    total_pct = sum(p for _, p, _ in other_hits)
                    paint_occ = "confirmed" if has_conf else "tentative"
                    txt = "/".join(str(p) for _, p, _ in other_hits)
                    tip = " | ".join(t for _, _, t in other_hits)
                    cells.append((
                        other_cell_class(paint_occ, total_pct),
                        txt,
                        tip,
                    ))
                    painted = True
            if painted:
                continue
            if d < begin or d > end:
                cells.append(("out", "", ""))
            else:
                cells.append(("free", "", ""))
        is_em = bool(em_no and (normalize_staff_no(no) or str(no)) == em_no)
        if mask_identity:
            disp_name = f"员工#{i}" + (" · EM" if is_em else "")
        else:
            base = srec["Staff"] if srec is not None else no
            disp_name = f"{base}" + (" · EM" if is_em else "")
        segs = _norm_segments(dft)
        if len(segs) > 1:
            rng_txt = "；".join(
                (
                    f"{b.strftime('%d/%m')}@{p}%"
                    if b == e
                    else f"{b.strftime('%d/%m')}–{e.strftime('%d/%m')}@{p}%"
                )
                for b, e, p in segs
            )
        elif db and de:
            p0 = int(segs[0][2]) if segs else _draft_pct(dft)
            rng_txt = f"{db.strftime('%d/%m')}–{de.strftime('%d/%m')}@{p0}%"
        else:
            rng_txt = ""
        pcts = sorted({int(p) for _, _, p in segs}) if segs else [_draft_pct(dft)]
        pct_label = "/".join(f"{p}%" for p in pcts)
        rows.append({
            "StaffNo": no,
            "name": disp_name,
            "grade": _cell_str(srec["Grade"]) if srec is not None else "",
            "ofs": _cell_str(dft.get("office")) or (_cell_str(srec["Location"]) if srec is not None else ""),
            "pct": pct_label,
            "cells": cells,
            "begin": db,
            "end": de,
            "rng": rng_txt,
        })

    th = "".join(
        f"<th>{d.strftime('%d/%m')}<br/>{['一','二','三','四','五','六','日'][d.weekday()]}</th>"
        for d in days
    )
    body = ""
    for r in rows:
        rng = r.get("rng") or ""
        pct_bit = str(r.get("pct") or "")
        if pct_bit and not pct_bit.endswith("%"):
            pct_bit = f"{pct_bit}%"
        meta = " · ".join(x for x in [r["ofs"], r["grade"], pct_bit] if x)
        cells_html = "".join(
            (
                f'<td class="gc {cls}" title="{escape(tip)}">{txt}</td>'
                if tip
                else f'<td class="gc {cls}">{txt}</td>'
            )
            for cls, txt, tip in r["cells"]
        )
        row_cls = (
            "sel"
            if pick is not None
            and (normalize_staff_no(r["StaffNo"]) or r["StaffNo"])
            == (normalize_staff_no(pick) or pick)
            else ""
        )
        name_html = f'<b>{r["name"]}</b>' + ("<br/><span class='ss'>***</span>" if mask_identity else "")
        body += (
            f'<tr class="{row_cls}"><td class="sc">{name_html}<br/>'
            f'<span class="ss">{meta}</span><br/><span class="ss">{rng}</span></td>'
            f"{cells_html}</tr>"
        )
    from src.occ_palette import GANTT_OTHER_SCHEME, gantt_css, gantt_legend_items
    st.markdown(
        f"<style>{gantt_css(GANTT_OTHER_SCHEME)}</style>"
        f'<div style="overflow-x:auto"><table class="gantt"><thead><tr><th class="sc">员工</th>{th}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>",
        unsafe_allow_html=True,
    )
    ui_common.legend(gantt_legend_items(GANTT_OTHER_SCHEME))


def _booking_try_set_segments(opp, no, form, segs, *, office, pct=100) -> str | None:
    """校验并写入多段草稿（每段可带占用%）。失败返回错误文案。"""
    # 补齐旧调用 (b,e) → (b,e,pct)
    filled = []
    for item in segs or []:
        if len(item) >= 3:
            filled.append((item[0], item[1], _norm_pct(item[2])))
        elif len(item) == 2:
            filled.append((item[0], item[1], _norm_pct(pct)))
    overlap_why = _bseg.validate_segments_no_overlap(filled)
    if overlap_why:
        return overlap_why
    merged = _merge_date_segments(filled)
    if not merged:
        return "至少保留一段有效档期。"
    # 合并后段数变少且输入曾有重叠同%：对用户说明
    if len(filled) >= 2 and len(merged) < len(filled):
        # 相接同%合并是允许的；仅当存在日期交集时上面 overlap 已拦住
        pass
    for b, e, _sp in merged:
        ok_rng, why = booking_within_project(b, e, form.get("begin"), form.get("end"))
        if not ok_rng:
            return why
    occ = str(form.get("occ") or "confirmed").strip().lower()
    excl = str(normalize_opp_code(opp) or opp)
    default_p = int(merged[0][2]) if merged else _norm_pct(pct)
    trial = _apply_segments_to_draft({"allocation_pct": default_p}, merged)
    em_no = normalize_staff_no((form or {}).get("em_staff_no"))
    is_em = bool(em_no and (normalize_staff_no(no) or str(no)) == em_no)
    cal = _calendar_for_capacity([no], merged)
    cap = _check_segments_capacity(
        no, trial, occ, default_p, cal=cal, holidays=None, exclude_opp=excl,
        for_em=is_em,
    )
    if not cap.ok:
        return f"产能不足：{cap.reasons[0] if cap.reasons else '区间不可订'}"
    out = _apply_segments_to_draft(
        {"office": office, "allocation_pct": default_p, "dirty": True},
        merged,
    )
    # 保留 is_new 等原字段
    cur = dict(_drafts(opp).get(no) or {})
    cur.update(out)
    cur["office"] = office
    cur["allocation_pct"] = default_p
    cur["dirty"] = True
    drafts = dict(_drafts(opp))
    drafts[no] = cur
    _persist_opp_drafts(opp, drafts)
    st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1
    return None


def _live_segments_from_widgets(no: str, fallback_segs) -> list | None:
    """从多段面板控件读当前已有段；无效则返回 None。"""
    out = []
    n = len(fallback_segs or [])
    for i in range(n):
        nb = _to_date(st.session_state.get(f"tsns_mp_seg_b_{no}_{i}"))
        ne = _to_date(st.session_state.get(f"tsns_mp_seg_e_{no}_{i}"))
        npct = _norm_pct(st.session_state.get(f"tsns_mp_seg_p_{no}_{i}"))
        if not nb or not ne or ne < nb:
            return None
        out.append((nb, ne, npct))
    return out if out else list(fallback_segs or [])


def _staff_bound_office(no: str, dft: dict | None = None) -> str:
    """Office 与员工花名册 Location 绑定；草稿仅作回退。"""
    hit = _staff_row(load_staff_list(), no)
    if hit is not None:
        loc = str(hit.get("Location") or "").strip()
        if loc:
            return loc
    return str((dft or {}).get("office") or "").strip()


def _book_focus_key(opp) -> str:
    return f"tsns_mp_book_focus_{_opp_key(opp)}"


def _force_hydrate_member_booking_widgets(opp, no: str, dft: dict) -> bool:
    """换人时强制从草稿重灌档期控件（含 Partner 单段 + Admin 多段 + 待添加）。

    返回 True 表示发生了换人重灌。同人改期仍靠既有 token/sync 比对回填。
    """
    focus_k = _book_focus_key(opp)
    sn = normalize_staff_no(no) or str(no)
    if st.session_state.get(focus_k) == sn:
        return False
    ok = _opp_key(opp)
    segs = _norm_segments(dft)
    for i, (sb, se, sp) in enumerate(segs):
        pct = int(sp) if int(sp) in (50, 100) else 100
        st.session_state[f"tsns_mp_seg_b_{no}_{i}"] = sb
        st.session_state[f"tsns_mp_seg_e_{no}_{i}"] = se
        st.session_state[f"tsns_mp_seg_p_{no}_{i}"] = pct
        st.session_state[f"tsns_mp_seg_tok_{ok}_{no}_{i}"] = (
            sb.isoformat(), se.isoformat(), pct,
        )
    begin_key = f"tsns_mp_book_begin_{no}"
    end_key = f"tsns_mp_book_end_{no}"
    pct_key = f"tsns_mp_book_pct_{no}"
    sync_key = f"tsns_mp_book_sync_{ok}_{no}"
    staff_office = _staff_bound_office(no, dft)
    st.session_state[begin_key] = dft.get("begin")
    st.session_state[end_key] = dft.get("end")
    st.session_state[pct_key] = _draft_pct(dft)
    seg_token = tuple((b.isoformat(), e.isoformat(), int(p)) for b, e, p in segs)
    st.session_state[sync_key] = (
        dft.get("begin"), dft.get("end"), staff_office,
        dft.get("allocation_pct"), bool(dft.get("dirty")), seg_token,
    )
    # 待添加段按新人末段重算
    st.session_state.pop(f"tsns_mp_seg_add_tok_{no}", None)
    st.session_state.pop(f"tsns_mp_seg_add_b_{no}", None)
    st.session_state.pop(f"tsns_mp_seg_add_e_{no}", None)
    st.session_state[focus_k] = sn
    return True


def _booking_segments_panel(opp, no, form, dft: dict) -> None:
    """Admin 多段编辑：唯一改期入口（顶栏仅摘要）。"""
    segs = _norm_segments(dft)
    office = _staff_bound_office(no, dft)
    default_pct = _draft_pct(dft)
    n = len(segs)
    sn = normalize_staff_no(no) or str(no)
    staff_df = load_staff_list()
    hit = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == sn]
    who = str(hit.iloc[0].get("Staff") or sn).strip() if not hit.empty else sn
    ui_common.section_title_sm(f"多段档期（共 {n} 段 · {who}）")
    st.markdown(
        '<strong>① <span style="color:#c62828">已</span>有档期</strong>',
        unsafe_allow_html=True,
    )
    st.caption(
        "改日期/占用% 后点「应用本段」写入草稿；拆段时可先改本段再「追加一段」"
        "（追加会带上上方未点应用的修改）。至少保留一段；各段占用%可不同。"
    )
    for i, (sb, se, sp) in enumerate(segs):
        bk = f"tsns_mp_seg_b_{no}_{i}"
        ek = f"tsns_mp_seg_e_{no}_{i}"
        pk = f"tsns_mp_seg_p_{no}_{i}"
        token_k = f"tsns_mp_seg_tok_{_opp_key(opp)}_{no}_{i}"
        pct = int(sp) if int(sp) in (50, 100) else 100
        tok = (sb.isoformat(), se.isoformat(), pct)
        # 仅草稿指纹变了（或控件尚未创建）才回灌；勿因「控件≠草稿」回滚，
        # 否则未点「应用本段」前改日期会被立刻盖回旧值。
        if (
            st.session_state.get(token_k) != tok
            or bk not in st.session_state
            or ek not in st.session_state
            or pk not in st.session_state
        ):
            st.session_state[bk] = sb
            st.session_state[ek] = se
            st.session_state[pk] = pct
            st.session_state[token_k] = tok
        r1, r2, r3, r4, r5 = st.columns([2, 2, 1, 1, 1])
        r1.date_input(f"已有段 {i + 1} · 开始", key=bk)
        r2.date_input(f"已有段 {i + 1} · 结束", key=ek)
        r3.selectbox(
            f"已有段 {i + 1} · 占用%", [50, 100], key=pk, format_func=lambda x: f"{x}%",
        )

        def _apply_one(idx=i, begin_k=bk, end_k=ek, pct_k=pk):
            # 保存时用控件上的全部已有段，避免只改一段却与其它控件未同步草稿冲突
            live = _live_segments_from_widgets(no, _norm_segments(_drafts(opp).get(no) or dft))
            if live is None:
                st.session_state["tsns_mp_book_apply_err"] = "段结束须 ≥ 开始。"
                return
            if idx >= len(live):
                st.session_state["tsns_mp_book_apply_err"] = "段索引已失效，请刷新。"
                return
            nb = _to_date(st.session_state.get(begin_k))
            ne = _to_date(st.session_state.get(end_k))
            npct = _norm_pct(st.session_state.get(pct_k))
            if not nb or not ne or ne < nb:
                st.session_state["tsns_mp_book_apply_err"] = "段结束须 ≥ 开始。"
                return
            live[idx] = (nb, ne, npct)
            why = _booking_try_set_segments(opp, no, form, live, office=office, pct=npct)
            if why:
                st.session_state["tsns_mp_book_apply_err"] = why
            else:
                st.session_state["tsns_mp_book_apply_ok"] = True

        def _del_one(idx=i):
            live = _live_segments_from_widgets(no, _norm_segments(_drafts(opp).get(no) or dft))
            if live is None:
                st.session_state["tsns_mp_book_apply_err"] = "段结束须 ≥ 开始。"
                return
            if len(live) <= 1:
                st.session_state["tsns_mp_book_apply_err"] = "至少保留一段。"
                return
            if idx >= len(live):
                st.session_state["tsns_mp_book_apply_err"] = "段索引已失效，请刷新。"
                return
            live.pop(idx)
            why = _booking_try_set_segments(opp, no, form, live, office=office, pct=default_pct)
            if why:
                st.session_state["tsns_mp_book_apply_err"] = why
            else:
                st.session_state["tsns_mp_book_apply_ok"] = True

        r4.markdown(
            "<div style='font-size:0.875rem;line-height:1.6;margin-bottom:0.25rem;"
            "color:transparent;user-select:none'>.</div>",
            unsafe_allow_html=True,
        )
        r4.button("应用本段", key=f"tsns_mp_seg_apply_{no}_{i}", on_click=_apply_one)
        r5.markdown(
            "<div style='font-size:0.875rem;line-height:1.6;margin-bottom:0.25rem;"
            "color:transparent;user-select:none'>.</div>",
            unsafe_allow_html=True,
        )
        r5.button("删除", key=f"tsns_mp_seg_del_{no}_{i}", on_click=_del_one)

    st.divider()
    st.markdown(
        '<strong>② <span style="color:#c62828">可</span>添加档期（草稿）</strong>',
        unsafe_allow_html=True,
    )
    st.caption(
        "默认从已有段结束后下一天起。追加时会合并上方已有段的当前填写值"
        "（无需先点「应用本段」），再写入新段。"
    )
    add_b_k = f"tsns_mp_seg_add_b_{no}"
    add_e_k = f"tsns_mp_seg_add_e_{no}"
    add_p_k = f"tsns_mp_seg_add_p_{no}"
    add_tok_k = f"tsns_mp_seg_add_tok_{no}"
    # 建议窗基于「控件上的已有段」末尾，便于拆段：先改结束日再追加
    live_for_suggest = _live_segments_from_widgets(no, segs) or segs
    add_b, add_e, has_room = _bseg.suggest_next_segment_span(
        live_for_suggest,
        project_begin=form.get("begin"),
        project_end=form.get("end"),
    )
    if not has_room:
        st.info("已有档期已覆盖到项目结束日。请先缩短已有段再追加，或使用不同占用%。")
    last_end = max((se for _, se, _ in live_for_suggest), default=None)
    add_tok = (
        str(form.get("begin") or ""),
        str(form.get("end") or ""),
        str(last_end or ""),
        str(len(live_for_suggest)),
        # 已有段控件指纹：改结束日后重算「待添加」默认起点
        tuple(
            (
                str(st.session_state.get(f"tsns_mp_seg_b_{no}_{i}") or ""),
                str(st.session_state.get(f"tsns_mp_seg_e_{no}_{i}") or ""),
                str(st.session_state.get(f"tsns_mp_seg_p_{no}_{i}") or ""),
            )
            for i in range(len(segs))
        ),
    )
    if (
        st.session_state.get(add_tok_k) != add_tok
        or add_b_k not in st.session_state
        or add_e_k not in st.session_state
    ):
        st.session_state[add_b_k] = add_b
        st.session_state[add_e_k] = add_e
        st.session_state[add_tok_k] = add_tok
    if add_p_k not in st.session_state:
        st.session_state[add_p_k] = default_pct if default_pct in (50, 100) else 100

    def _add_seg():
        nb = _to_date(st.session_state.get(add_b_k))
        ne = _to_date(st.session_state.get(add_e_k))
        npct = _norm_pct(st.session_state.get(add_p_k))
        if not nb or not ne or ne < nb:
            st.session_state["tsns_mp_book_apply_err"] = "新段结束须 ≥ 开始。"
            return
        # 关键：用上方已有段控件当前值（可先缩短再追加，不必先点应用本段）
        cur = _live_segments_from_widgets(no, _norm_segments(_drafts(opp).get(no) or dft))
        if cur is None:
            st.session_state["tsns_mp_book_apply_err"] = "已有段日期无效（结束须 ≥ 开始）。"
            return
        trial = cur + [(nb, ne, npct)]
        if _bseg.will_collapse_on_merge(trial):
            st.session_state["tsns_mp_book_apply_err"] = (
                "新段与已有段相接（或仅隔周末）且占用%相同，追加后会被合并成一段。"
                "请直接改已有段结束日期，或改用不同占用%后再追加。"
            )
            return
        why = _booking_try_set_segments(opp, no, form, trial, office=office, pct=npct)
        if why:
            st.session_state["tsns_mp_book_apply_err"] = why
        else:
            st.session_state["tsns_mp_book_apply_ok"] = True
            st.session_state.pop(add_tok_k, None)

    a1, a2, a3, a4 = st.columns([2, 2, 1, 1.1])
    a1.date_input("待添加 · 开始", key=add_b_k)
    a2.date_input("待添加 · 结束", key=add_e_k)
    a3.selectbox("待添加 · 占用%", [50, 100], key=add_p_k, format_func=lambda x: f"{x}%")
    a4.markdown(
        "<div style='font-size:0.875rem;line-height:1.6;margin-bottom:0.25rem;"
        "color:transparent;user-select:none'>.</div>",
        unsafe_allow_html=True,
    )
    a4.button(
        "追加一段",
        type="primary",
        key=f"tsns_mp_seg_add_{no}",
        on_click=_add_seg,
        use_container_width=True,
    )


def _booking_editor(opp, form, *, mask_identity: bool = False):
    """仅编辑 Member Booking；EM 不进入本区。"""
    is_admin = require_admin()
    pickable = _non_em_members(opp, form)
    if not pickable:
        return
    _ensure_pick_is_member(opp, form)
    ui_common.section_title_sm("调整已订员工")
    if is_admin:
        st.caption("改期 / 拆段 / 追加请用下方「已在项 · 多段档期」（加人请切「新增员工」）。")
    else:
        st.caption(
            "日期默认=该员工本项目原 booking；「应用」写入连续单段。"
            "Office 随员工绑定，只读。"
            " EM 档期请用页面上方「EM · 多段档期」。"
        )
    _, unsub_col, rm_col = st.columns([3.5, 1.1, 1.1])
    if unsub_col.button(
        "退订员工",
        type="primary",
        key="tsns_mp_unsub_staff_btn",
        disabled=not pickable,
        help=(
            "自今天起清空该 Member 本项目 Booking，保留今天之前的占用。"
            "档期已全部结束则不可退订；尚未开始则等同整单移除。"
            " EM 请在上方「EM 指定」更换或清空。"
        ),
        use_container_width=True,
    ):
        _staffing_unsubscribe_selected(opp, form, pickable)
    if rm_col.button(
        "移除员工",
        type="primary",
        key="tsns_mp_del_staff_btn",
        disabled=not pickable,
        help="删除该 Member 本项目全部 Booking（含历史）。EM 请在上方「EM 指定」更换或清空。",
        use_container_width=True,
    ):
        _staffing_remove_selected(opp, form, pickable)
    no = _pick_in_list(st.session_state.get("tsns_mp_pick_staff"), pickable)
    if not no:
        return
    members = pickable
    staff_df = load_staff_list()
    sn = normalize_staff_no(no) or str(no)
    srec = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == sn]
    srec = srec.iloc[0] if not srec.empty else None
    drafts = _ensure_drafts(opp, form)
    dk = _draft_key(drafts, no) or no
    d = drafts.get(dk)
    if not d:
        return
    no = dk
    seq = next((i + 1 for i, x in enumerate(members) if (normalize_staff_no(x) or x) == sn), 0)
    staff_office = _staff_bound_office(no, d)

    begin_key = f"tsns_mp_book_begin_{no}"
    end_key = f"tsns_mp_book_end_{no}"
    pct_key = f"tsns_mp_book_pct_{no}"
    sync_key = f"tsns_mp_book_sync_{_opp_key(opp)}_{no}"
    err = st.session_state.pop("tsns_mp_book_apply_err", None)
    if err:
        st.error(err)
    elif st.session_state.pop("tsns_mp_book_apply_ok", None):
        st.success("草稿已更新，甘特已按新区间刷新。")

    # 换人：强制按该人草稿重灌控件，避免 date_input 停在 today / 不跟选人变
    _force_hydrate_member_booking_widgets(opp, no, d)

    segs_now = _norm_segments(d)
    seg_token = tuple((b.isoformat(), e.isoformat(), int(p)) for b, e, p in segs_now)
    sync_token = (
        d.get("begin"), d.get("end"), staff_office,
        d.get("allocation_pct"), bool(d.get("dirty")), seg_token,
    )
    draft_p = _draft_pct(d)
    # 同多段面板：只在草稿 sync 指纹变化或控件未建时回灌，保留未点「应用」前的编辑
    if (
        st.session_state.get(sync_key) != sync_token
        or begin_key not in st.session_state
        or end_key not in st.session_state
        or pct_key not in st.session_state
    ):
        st.session_state[begin_key] = d["begin"]
        st.session_state[end_key] = d["end"]
        st.session_state[pct_key] = draft_p
        st.session_state[sync_key] = sync_token

    if mask_identity:
        staff_val = f"员工#{seq} · ***"
    else:
        staff_val = f"{srec['Staff']} ({no})" if srec is not None else no

    if is_admin:
        # 既有 Tab：取消多段折叠，员工信息 + 档期整块边框框住
        with st.container(border=True):
            c1, c2 = st.columns([1.6, 1.2])
            c1.text_input(
                "当前员工",
                value=staff_val,
                disabled=True,
                key=f"tsns_mp_book_staff_{no}",
            )
            c2.text_input(
                "Office（随员工，不可改）",
                value=staff_office or "—",
                disabled=True,
                key=f"tsns_mp_book_office_ro_{no}",
            )
            from src.segments_ui import render_schedule_adjust_summary

            render_schedule_adjust_summary(d)
            _booking_segments_panel(opp, no, form, d)
        return

    # Partner：保留单段 overall 编辑；Office 只读
    def _on_apply_dates():
        b = _to_date(st.session_state.get(begin_key))
        e = _to_date(st.session_state.get(end_key))
        pct = _norm_pct(st.session_state.get(pct_key))
        why = _booking_try_set_segments(
            opp, no, form, [(b, e, pct)], office=staff_office, pct=pct,
        )
        if why:
            st.session_state["tsns_mp_book_apply_err"] = why
            return
        st.session_state[sync_key] = (
            b, e, staff_office, pct, True, ((b.isoformat(), e.isoformat(), int(pct)),),
        )
        st.session_state["tsns_mp_book_apply_ok"] = True

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.text_input(
        "当前员工",
        value=staff_val,
        disabled=True,
        key=f"tsns_mp_book_staff_{no}",
    )
    c2.text_input(
        "Office（随员工，不可改）",
        value=staff_office or "—",
        disabled=True,
        key=f"tsns_mp_book_office_ro_{no}",
    )
    c3.selectbox("占用%", [50, 100], key=pct_key, format_func=lambda x: f"{x}%")
    c4.date_input("Booking 开始", key=begin_key)
    c5.date_input("Booking 结束", key=end_key)
    c6.markdown(
        "<div style='font-size:0.875rem;line-height:1.6;margin-bottom:0.25rem;"
        "color:transparent;user-select:none'>.</div>",
        unsafe_allow_html=True,
    )
    c6.button(
        "应用",
        use_container_width=True,
        key=f"tsns_mp_book_apply_{no}",
        on_click=_on_apply_dates,
    )


def build_form_from_db_row(opp, r) -> dict:
    """从 Project List 行生成修改页 form（库快照，不含草稿字段）。"""
    idx = getattr(r, "index", [])
    ep_no0 = normalize_staff_no(r["EP_StaffNo"]) if "EP_StaffNo" in idx else ""
    em_no0 = normalize_staff_no(r["EM_StaffNo"]) if "EM_StaffNo" in idx else ""
    db_occ = str(r["occupancy_type"]).strip() if pd.notna(r.get("occupancy_type")) else "confirmed"
    begin = r["project_begin"].date() if pd.notna(r.get("project_begin")) else date(2026, 7, 2)
    end = r["project_end"].date() if pd.notna(r.get("project_end")) else date(2026, 7, 31)
    sector = r["Sector"] if pd.notna(r.get("Sector")) else (enums.SECTORS[0] if enums.SECTORS else "")
    client = r["Client_type"] if pd.notna(r.get("Client_type")) else "Other"
    direction = (
        r["Project_direction"]
        if pd.notna(r.get("Project_direction"))
        else (enums.PROJECT_DIRECTIONS[0] if enums.PROJECT_DIRECTIONS else "Outbound")
    )
    budget = float(r["budget"]) if pd.notna(r.get("budget")) else 0.0
    frr = float(r["FRR"]) if pd.notna(r.get("FRR")) else 0.2
    return {
        "name": (r["Engagement_Name"] if "Engagement_Name" in idx else "") or "",
        "ep": (r["EP"] if "EP" in idx else "") or "",
        "em": (r["EM"] if "EM" in idx else "") or "",
        "ep_staff_no": ep_no0 or "",
        "em_staff_no": em_no0 or "",
        "_db_em_staff_no": em_no0 or "",
        "budget": budget,
        "frr": frr,
        "begin": begin,
        "end": end,
        "sector": sector,
        "client": client,
        "direction": direction,
        "occ": db_occ,
        "row_version": read_row_version(r),
    }


def _clear_modify_opp_widget_keys(opp) -> None:
    """清本 Opp 相关控件 / 草稿附属 session，避免 Streamlit key 残留挡住还原。"""
    opp_s = str(opp)
    ok = _opp_key(opp)
    exact = [
        f"tsns_mp_name_{opp_s}",
        f"tsns_mp_ep_no_{opp_s}",
        f"tsns_mp_budget_{opp_s}",
        f"tsns_mp_budget_tax_{opp_s}",
        f"tsns_mp_budget_ex_{opp_s}",
        f"tsns_mp_frr_{opp_s}",
        f"tsns_mp_begin_{opp_s}",
        f"tsns_mp_end_{opp_s}",
        f"tsns_mp_sector_{opp_s}",
        f"tsns_mp_client_{opp_s}",
        f"tsns_mp_direction_{opp_s}",
        f"tsns_mp_em_no_{opp_s}",
        f"tsns_mp_em_grades_{opp_s}",
        f"tsns_mp_em_offices_{opp_s}",
        f"tsns_mp_em_pool_{opp_s}",
        f"tsns_mp_em_synced_{ok}",
        f"tsns_mp_pick_staff_radio_{ok}",
        f"tsns_mp_em_commit_flash_{opp_s}",
        f"tsns_mp_em_commit_err_{opp_s}",
        f"tsns_mp_reset_pending_{opp_s}",
        f"tsns_mp_book_focus_{ok}",
        "tsns_mp_staff_guard_err",
        "tsns_mp_show_add",
        _PANE_KEY,
        _PANE_PENDING,
        "tsns_mp_add_draw",
        "tsns_mp_add_pool_force",
        "tsns_mp_add_pending_segs",
        "tsns_mp_add_pending_proj",
        "tsns_mp_add_segs_dirty",
        "tsns_mp_pick_staff",
        "tsns_mp_budget_ok",
        "tsns_mp_budget_total",
    ]
    for k in exact:
        st.session_state.pop(k, None)
    st.session_state.pop(f"tsns_mp_add_pool_{ok}", None)
    prefixes = (
        "tsns_mp_seg_",
        "tsns_mp_book_",
        f"tsns_mp_em_seg_{opp_s}",
        f"tsns_mp_em_seg_{ok}",
    )
    for k in list(st.session_state.keys()):
        sk = str(k)
        if sk.startswith(prefixes):
            st.session_state.pop(k, None)


def _seed_modify_form_widgets(opp, form: dict) -> None:
    """把库快照写入表单控件 session，下一帧直接显示还原值。"""
    opp_s = str(opp)
    st.session_state[f"tsns_mp_name_{opp_s}"] = form.get("name") or ""
    if form.get("ep_staff_no"):
        st.session_state[f"tsns_mp_ep_no_{opp_s}"] = form["ep_staff_no"]
    # money_input 存千分位字符串；库内为不含税，含税勾选默认关
    _bud = form.get("budget") or 0
    st.session_state[f"tsns_mp_budget_{opp_s}"] = ui_common.fmt_money(_bud)
    st.session_state[f"tsns_mp_budget_tax_{opp_s}"] = False
    st.session_state[f"tsns_mp_budget_ex_{opp_s}"] = ui_common.fmt_money(_bud)
    st.session_state[f"tsns_mp_frr_{opp_s}"] = float(form.get("frr") or 0)
    if form.get("begin") is not None:
        st.session_state[f"tsns_mp_begin_{opp_s}"] = form["begin"]
    if form.get("end") is not None:
        st.session_state[f"tsns_mp_end_{opp_s}"] = form["end"]
    if form.get("sector"):
        st.session_state[f"tsns_mp_sector_{opp_s}"] = form["sector"]
    if form.get("client"):
        st.session_state[f"tsns_mp_client_{opp_s}"] = form["client"]
    if form.get("direction"):
        st.session_state[f"tsns_mp_direction_{opp_s}"] = form["direction"]
    # EM 下拉：库内 EM（可空）
    st.session_state[f"tsns_mp_em_no_{opp_s}"] = form.get("em_staff_no") or ""
    st.session_state[f"tsns_mp_em_synced_{_opp_key(opp)}"] = form.get("em_staff_no") or ""


def reset_modify_from_db(opp) -> str | None:
    """放弃本 Opp 未保存修改：表单 + 人员草稿按库重载。失败返回错误文案。"""
    if opp is None:
        return "未选择项目。"
    pl = load_project_list_fresh()
    if pl is None or pl.empty:
        return "无法读取 Project List。"
    key = _opp_key(opp)
    m = pl["Opp_code"].map(normalize_opp_code).astype(str) == str(key)
    hit = pl.loc[m]
    if hit.empty:
        hit = pl[pl["Opp_code"].astype(str) == str(opp)]
    if hit.empty:
        return f"库中未找到 Opp {opp}。"
    r = hit.iloc[0]
    form = build_form_from_db_row(opp, r)

    forms = dict(st.session_state.get("tsns_mp_form") or {})
    forms[str(opp)] = form
    forms[key] = form
    st.session_state["tsns_mp_form"] = forms

    store = dict(st.session_state.get("tsns_mp_drafts") or {})
    store.pop(key, None)
    store.pop(str(opp), None)
    st.session_state["tsns_mp_drafts"] = store
    rem = dict(st.session_state.get("tsns_mp_removed") or {})
    rem.pop(key, None)
    rem.pop(str(opp), None)
    st.session_state["tsns_mp_removed"] = rem

    _clear_modify_opp_widget_keys(opp)
    _seed_modify_form_widgets(opp, form)
    st.session_state["tsns_mp_budget_ok"] = False
    st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1
    st.session_state["_tsns_mp_rehydrate_dates"] = True
    # 下帧 _ensure_drafts 会从日历重新灌人员
    _ensure_drafts(opp, form)
    _ensure_pick_is_member(opp, form)
    return None


def rehydrate_modify_booking_widgets() -> None:
    """切回修改页时：从 form/草稿重灌日期控件（避免回落成今天）。"""
    opp = st.session_state.get("tsns_mp_selected_opp")
    if opp is None:
        return
    key = _opp_key(opp)
    form = (st.session_state.get("tsns_mp_form") or {}).get(str(opp)) or (
        st.session_state.get("tsns_mp_form") or {}
    ).get(key) or {}
    # 确保人员草稿已从日历重建（保存后 drafts 被清空）
    if form:
        _ensure_drafts(opp, form)
    pb, pe = _to_date(form.get("begin")), _to_date(form.get("end"))
    if pb is not None:
        st.session_state[f"tsns_mp_begin_{opp}"] = pb
        st.session_state["tsns_mp_add_begin"] = pb
    if pe is not None:
        st.session_state[f"tsns_mp_end_{opp}"] = pe
        st.session_state["tsns_mp_add_end"] = pe
    if pb is not None and pe is not None:
        st.session_state["tsns_mp_add_dates_tok"] = (str(pb), str(pe))
    drafts = _drafts(opp)
    ok = _opp_key(opp)
    for no, dft in (drafts or {}).items():
        segs = _norm_segments(dft)
        for i, (sb, se, sp) in enumerate(segs):
            pct = _norm_pct(sp)
            st.session_state[f"tsns_mp_seg_b_{no}_{i}"] = sb
            st.session_state[f"tsns_mp_seg_e_{no}_{i}"] = se
            st.session_state[f"tsns_mp_seg_p_{no}_{i}"] = pct
            st.session_state[f"tsns_mp_seg_tok_{ok}_{no}_{i}"] = (
                sb.isoformat(), se.isoformat(), int(pct),
            )
        db, de, _room = _bseg.suggest_next_segment_span(
            segs, project_begin=pb, project_end=pe,
        )
        last_end = max((se for _, se, _ in segs), default=None)
        st.session_state[f"tsns_mp_seg_add_b_{no}"] = db
        st.session_state[f"tsns_mp_seg_add_e_{no}"] = de
        st.session_state[f"tsns_mp_seg_add_tok_{no}"] = (
            str(pb or ""),
            str(pe or ""),
            str(last_end or ""),
            str(len(segs)),
            tuple(
                (
                    str(st.session_state.get(f"tsns_mp_seg_b_{no}_{i}") or ""),
                    str(st.session_state.get(f"tsns_mp_seg_e_{no}_{i}") or ""),
                    str(st.session_state.get(f"tsns_mp_seg_p_{no}_{i}") or ""),
                )
                for i in range(len(segs))
            ),
        )
        # 顶栏 Booking 日期（应用单段）
        st.session_state[f"tsns_mp_book_begin_{no}"] = _to_date(dft.get("begin")) or db
        st.session_state[f"tsns_mp_book_end_{no}"] = _to_date(dft.get("end")) or de
        st.session_state[f"tsns_mp_book_pct_{no}"] = _draft_pct(dft)
        staff_office = _staff_bound_office(no, dft)
        seg_token = tuple((b.isoformat(), e.isoformat(), int(p)) for b, e, p in segs)
        st.session_state[f"tsns_mp_book_sync_{ok}_{no}"] = (
            dft.get("begin"), dft.get("end"), staff_office,
            dft.get("allocation_pct"), bool(dft.get("dirty")), seg_token,
        )
    # 清 focus，下帧编辑器按当前选人再强制对齐一次
    st.session_state.pop(_book_focus_key(opp), None)


def _add_score_filters(form) -> tuple[list, list, list]:
    """Sector / Direction / Client 打分筛（新增抽屉共用）。"""
    def _as_opt(val, opts):
        return [val] if val and val in opts else []

    sync = (form.get("sector"), form.get("direction"), form.get("client"))
    if st.session_state.get("tsns_mp_add_filter_sync") != sync:
        st.session_state["tsns_mp_add_sectors"] = _as_opt(form.get("sector"), enums.SECTORS)
        st.session_state["tsns_mp_add_directions"] = _as_opt(form.get("direction"), enums.PROJECT_DIRECTIONS)
        st.session_state["tsns_mp_add_clients"] = _as_opt(form.get("client"), enums.CLIENT_TYPES)
        st.session_state["tsns_mp_add_filter_sync"] = sync

    f1, f2, f3 = st.columns(3)
    sectors = f1.multiselect("Sector（打分）", enums.SECTORS, key="tsns_mp_add_sectors")
    directions = f2.multiselect(
        "Project Direction（打分）", enums.PROJECT_DIRECTIONS, key="tsns_mp_add_directions",
    )
    clients = f3.multiselect("Client Type（打分）", enums.CLIENT_TYPES, key="tsns_mp_add_clients")
    return sectors, directions, clients


def _add_filters_row(form):
    """抽签新增：单段 Booking。返回 (grade, offices, pct, begin, end, sectors, directions, clients)。"""
    c1, c2, c3, c4, c5 = st.columns(5)
    g = c1.selectbox("需求 Grade *", enums.GRADES, key="tsns_mp_add_grade")
    if "tsns_mp_add_office" in st.session_state and not isinstance(
        st.session_state.get("tsns_mp_add_offices"), list
    ):
        old = st.session_state.get("tsns_mp_add_office")
        if isinstance(old, str) and old and old != "不限" and old in enums.LOCATIONS:
            st.session_state["tsns_mp_add_offices"] = [old]
        st.session_state.pop("tsns_mp_add_office", None)
    offices = c2.multiselect(
        "Office（可多选）",
        enums.LOCATIONS,
        key="tsns_mp_add_offices",
        placeholder="不限",
    )
    add_pct = c3.selectbox(
        "占用% *", [50, 100], index=1, key="tsns_mp_add_pct", format_func=lambda x: f"{x}%",
    )
    pb, pe = _to_date(form.get("begin")), _to_date(form.get("end"))
    add_tok = (str(pb or ""), str(pe or ""))
    if (
        st.session_state.get("tsns_mp_add_dates_tok") != add_tok
        or "tsns_mp_add_begin" not in st.session_state
        or "tsns_mp_add_end" not in st.session_state
    ):
        if pb is not None:
            st.session_state["tsns_mp_add_begin"] = pb
        if pe is not None:
            st.session_state["tsns_mp_add_end"] = pe
        st.session_state["tsns_mp_add_dates_tok"] = add_tok
    b = c4.date_input("Booking 开始", key="tsns_mp_add_begin")
    e = c5.date_input("Booking 结束", key="tsns_mp_add_end")
    sectors, directions, clients = _add_score_filters(form)
    return g, offices, add_pct, b, e, sectors, directions, clients


def _clear_admin_add_seg_widget_keys() -> None:
    for k in list(st.session_state.keys()):
        if isinstance(k, str) and k.startswith("tsns_mp_nad_"):
            del st.session_state[k]


def _norm_pending_segs(segs) -> list[tuple]:
    out: list[tuple] = []
    for item in segs or []:
        if len(item) < 2:
            continue
        b, e = _to_date(item[0]), _to_date(item[1])
        p = _norm_pct(item[2]) if len(item) >= 3 else 100
        if b and e and e >= b:
            out.append((b, e, p))
    return out


def _admin_add_segments_editor(form) -> list[tuple]:
    """管理员指定：多段 Booking 编辑（对齐新建员工）。返回当前待写入段列表。

    未改动前（dirty=False）强制第一段=项目起止，避免 date_input 默认今天写回 pending。
    """
    pb, pe = _to_date(form.get("begin")), _to_date(form.get("end"))
    proj_tok = (pb.isoformat() if pb else "", pe.isoformat() if pe else "")
    if st.session_state.get("tsns_mp_add_pending_proj") != proj_tok:
        st.session_state["tsns_mp_add_pending_proj"] = proj_tok
        st.session_state["tsns_mp_add_pending_segs"] = (
            [(pb, pe, 100)] if pb and pe and pe >= pb else []
        )
        st.session_state["tsns_mp_add_segs_dirty"] = False
        _clear_admin_add_seg_widget_keys()

    dirty = bool(st.session_state.get("tsns_mp_add_segs_dirty"))
    # 未改过：pending 固定为项目起止（纠正曾被 date_input 默认 today 写脏的情况）
    if not dirty and pb and pe and pe >= pb:
        segs = [(pb, pe, 100)]
        st.session_state["tsns_mp_add_pending_segs"] = segs
    else:
        segs = _norm_pending_segs(st.session_state.get("tsns_mp_add_pending_segs"))
        if not segs and pb and pe and pe >= pb:
            segs = [(pb, pe, 100)]
            st.session_state["tsns_mp_add_pending_segs"] = segs
            st.session_state["tsns_mp_add_segs_dirty"] = False
            dirty = False

    pct_opts = [50, 100]
    n_seg = len(segs)
    # 与既有员工「多段档期」一致：直接展示，不用 expander
    ui_common.section_title_sm(f"多段档期（共 {n_seg} 段）")

    err = st.session_state.pop("tsns_mp_nad_err", None)
    if err:
        st.warning(err)
    flash = st.session_state.pop("tsns_mp_nad_flash", None)
    if flash:
        st.success(flash)

    st.markdown(
        '<strong>① <span style="color:#c62828">已</span>有档期</strong>',
        unsafe_allow_html=True,
    )
    new_segs: list[tuple] = []
    remove_i = None
    today = date.today()
    for i, (sb, se, sp) in enumerate(segs):
        sb_d, se_d = _to_date(sb), _to_date(se)
        if not sb_d or not se_d:
            continue
        pct = int(sp) if int(sp) in pct_opts else 100
        bk, ek, pk = f"tsns_mp_nad_b_{i}", f"tsns_mp_nad_e_{i}", f"tsns_mp_nad_p_{i}"
        tok_k = f"tsns_mp_nad_tok_{i}"
        tok = (sb_d.isoformat(), se_d.isoformat(), pct)
        cur_b = _to_date(st.session_state.get(bk)) if bk in st.session_state else None
        cur_e = _to_date(st.session_state.get(ek)) if ek in st.session_state else None
        # 控件缺省/指纹变了 → 按 pending 灌入；未 dirty 且停在「今天」则纠回项目起止
        stale_today = (
            not dirty
            and cur_b is not None
            and cur_e is not None
            and cur_b == cur_e == today
            and (sb_d, se_d) != (today, today)
        )
        need_seed = (
            st.session_state.get(tok_k) != tok
            or bk not in st.session_state
            or ek not in st.session_state
            or stale_today
        )
        if need_seed:
            st.session_state[bk] = sb_d
            st.session_state[ek] = se_d
            st.session_state[pk] = pct
            st.session_state[tok_k] = tok
        r1, r2, r3, r4 = st.columns([2, 2, 1, 1])
        nb = r1.date_input(f"已有段 {i + 1} · 开始", key=bk)
        ne = r2.date_input(f"已有段 {i + 1} · 结束", key=ek)
        npct = r3.selectbox(
            f"已有段 {i + 1} · 占用%", pct_opts, key=pk, format_func=lambda x: f"{x}%",
        )
        r4.markdown(
            "<div style='font-size:0.875rem;line-height:1.6;margin-bottom:0.25rem;"
            "color:transparent;user-select:none'>.</div>",
            unsafe_allow_html=True,
        )
        if r4.button("删除", key=f"tsns_mp_nad_del_{i}"):
            remove_i = i
        if nb and ne and ne >= nb:
            new_segs.append((_to_date(nb), _to_date(ne), int(npct)))

    if remove_i is not None:
        if len(new_segs) <= 1 and len(segs) <= 1:
            st.session_state["tsns_mp_nad_err"] = "至少保留一段。"
        else:
            keep = [x for j, x in enumerate(new_segs) if j != remove_i] or new_segs[:1]
            why = _bseg.validate_segments_no_overlap(keep)
            if why:
                st.session_state["tsns_mp_nad_err"] = why
            else:
                st.session_state["tsns_mp_add_pending_segs"] = keep
                st.session_state["tsns_mp_add_segs_dirty"] = True
                _clear_admin_add_seg_widget_keys()
        st.rerun()
    elif new_segs:
        why = _bseg.validate_segments_no_overlap(new_segs)
        if why:
            st.warning(why)
        elif _norm_pending_segs(new_segs) != _norm_pending_segs(segs):
            # 拒绝把「默认今天」写回 pending（未 dirty 时）
            poison = (
                not dirty
                and len(new_segs) == 1
                and new_segs[0][0] == new_segs[0][1] == today
                and pb is not None
                and pe is not None
                and (pb, pe) != (today, today)
            )
            if poison:
                _clear_admin_add_seg_widget_keys()
                st.rerun()
            else:
                st.session_state["tsns_mp_add_segs_dirty"] = True
                st.session_state["tsns_mp_add_pending_segs"] = _norm_pending_segs(new_segs)
                segs = list(st.session_state["tsns_mp_add_pending_segs"])

    st.divider()
    st.markdown(
        '<strong>② <span style="color:#c62828">可</span>添加档期（草稿）</strong>',
        unsafe_allow_html=True,
    )
    abk, aek, apk = "tsns_mp_nad_add_b", "tsns_mp_nad_add_e", "tsns_mp_nad_add_p"
    atok_k = "tsns_mp_nad_add_tok"
    add_b, add_e, has_room = _bseg.suggest_next_segment_span(
        segs, project_begin=pb, project_end=pe,
    )
    if not has_room:
        st.info("已有档期已覆盖到项目结束日。请先缩短已有段再追加，或使用不同占用%。")
    last_end = max((se for _, se, _ in segs), default=None)
    add_tok = (
        str(pb or ""), str(pe or ""), str(last_end or ""), str(len(segs)),
        tuple((str(b), str(e), str(p)) for b, e, p in segs),
    )
    if (
        st.session_state.get(atok_k) != add_tok
        or abk not in st.session_state
        or aek not in st.session_state
    ):
        st.session_state[abk] = add_b
        st.session_state[aek] = add_e
        st.session_state[atok_k] = add_tok
    if apk not in st.session_state:
        st.session_state[apk] = 100

    with st.container(border=True):
        a1, a2, a3, a4 = st.columns([2, 2, 1, 1.1])
        a1.date_input("待添加 · 开始", key=abk)
        a2.date_input("待添加 · 结束", key=aek)
        a3.selectbox("待添加 · 占用%", pct_opts, key=apk, format_func=lambda x: f"{x}%")
        a4.markdown(
            "<div style='font-size:0.875rem;line-height:1.6;margin-bottom:0.25rem;"
            "color:transparent;user-select:none'>.</div>",
            unsafe_allow_html=True,
        )
        do_add = a4.button(
            "追加一段", type="primary", key="tsns_mp_nad_add_btn", use_container_width=True,
        )
    if do_add:
        nb = _to_date(st.session_state.get(abk))
        ne = _to_date(st.session_state.get(aek))
        npct = _norm_pct(st.session_state.get(apk))
        if not (nb and ne and ne >= nb):
            st.session_state["tsns_mp_nad_err"] = "新段结束须 ≥ 开始。"
            st.rerun()
        # 合并上方控件当前值
        live = []
        for i in range(len(segs)):
            lb = _to_date(st.session_state.get(f"tsns_mp_nad_b_{i}"))
            le = _to_date(st.session_state.get(f"tsns_mp_nad_e_{i}"))
            lp = _norm_pct(st.session_state.get(f"tsns_mp_nad_p_{i}"))
            if not (lb and le and le >= lb):
                st.session_state["tsns_mp_nad_err"] = "已有段日期无效。"
                st.rerun()
            live.append((lb, le, lp))
        trial = live + [(nb, ne, npct)]
        why = _bseg.validate_segments_no_overlap(trial)
        if why:
            st.session_state["tsns_mp_nad_err"] = why
            st.rerun()
        if _bseg.will_collapse_on_merge(trial):
            st.session_state["tsns_mp_nad_err"] = (
                "新段与已有段相接（或仅隔周末）且占用%相同，会被合并。"
                "请改已有段结束日，或改用不同占用%。"
            )
            st.rerun()
        for sb, se, _sp in trial:
            ok_rng, why_book = booking_within_project(sb, se, form.get("begin"), form.get("end"))
            if not ok_rng:
                st.session_state["tsns_mp_nad_err"] = why_book
                st.rerun()
        st.session_state["tsns_mp_add_pending_segs"] = trial
        st.session_state["tsns_mp_add_segs_dirty"] = True
        st.session_state["tsns_mp_nad_flash"] = f"已追加第 {len(trial)} 段。"
        st.session_state.pop(atok_k, None)
        _clear_admin_add_seg_widget_keys()
        st.rerun()

    return list(st.session_state.get("tsns_mp_add_pending_segs") or segs)


def _commit_new_draft(opp, no, *, office, begin=None, end=None, pct=100, segments=None) -> str | None:
    """新人：写入草稿；已在项：追加档期段。

    segments：多段 [(begin,end,pct), ...]；若提供则优先于 begin/end/pct。
    失败返回错误文案；成功返回 None。
    """
    no = normalize_staff_no(no) or str(no or "").strip()
    if not no:
        return "工号无效。"
    drafts = _rekey_drafts(_drafts(opp))
    dk = _draft_key(drafts, no)
    cur = dict(drafts.get(dk) or {}) if dk is not None else {}
    if segments:
        filled = []
        for item in segments:
            if len(item) >= 3:
                bb, ee, pp = _to_date(item[0]), _to_date(item[1]), _norm_pct(item[2])
            else:
                continue
            if bb and ee and ee >= bb:
                filled.append((bb, ee, pp))
        if not filled:
            return "无有效 Booking 段。"
    else:
        bb, ee = _to_date(begin), _to_date(end)
        if not bb or not ee:
            return "Booking 日期无效。"
        filled = [(bb, ee, _norm_pct(pct))]

    if cur:
        trial = list(_norm_segments(cur)) + filled
    else:
        trial = list(filled)
    why = _bseg.validate_segments_no_overlap(trial)
    if why:
        return why
    if _bseg.will_collapse_on_merge(trial) and len(trial) > len(_norm_segments(cur) if cur else []):
        # 仅当「追加后会丢段」才拦；全新人单段无关
        if cur:
            return (
                "新段与已有档期相接且占用%相同会被合并。"
                "请调整日期或占用%。"
            )

    # 写回草稿档期（须在 will_collapse 判断之外；否则新人/正常追加得到空草稿，甘特不更新）
    if cur:
        cur = _apply_segments_to_draft(cur, trial)
        cur["office"] = office or cur.get("office") or ""
        cur["allocation_pct"] = _norm_pct(filled[0][2])
        cur["dirty"] = True
        if "is_new" not in cur:
            cur["is_new"] = False
    else:
        cur = _apply_segments_to_draft(
            {
                "office": office or "",
                "allocation_pct": _norm_pct(filled[0][2]),
                "is_new": True,
                "dirty": True,
            },
            filled,
        )
    if dk is not None and dk != no:
        drafts.pop(dk, None)
    drafts[no] = cur
    _persist_opp_drafts(opp, drafts)
    removed = [normalize_staff_no(x) or str(x) for x in _removed(opp)]
    if no in removed:
        removed = [x for x in removed if x != no]
        _persist_removed(opp, removed)
    st.session_state.pop("tsns_mp_add_draw", None)
    st.session_state["tsns_mp_show_add"] = False
    # tabs_v2：加入成功后回到「既有员工」并选中该人（pending，避免改已实例化 widget）
    _queue_staff_pane(_PANE_EXISTING)
    st.session_state.pop("tsns_mp_add_pending_segs", None)
    st.session_state.pop("tsns_mp_add_pending_proj", None)
    st.session_state.pop("tsns_mp_add_segs_dirty", None)
    _clear_admin_add_seg_widget_keys()
    st.session_state.tsns_mp_pick_staff = no
    st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1
    return None


def _pool_sig(g, offices, segs, sectors, directions, clients, occ) -> tuple:
    seg_t = tuple(
        (str(_to_date(b) or ""), str(_to_date(e) or ""), int(_norm_pct(p)))
        for b, e, p in (segs or [])
    )
    return (
        str(g or ""),
        tuple(sorted(str(x) for x in (offices or []))),
        seg_t,
        tuple(sorted(str(x) for x in (sectors or []))),
        tuple(sorted(str(x) for x in (directions or []))),
        tuple(sorted(str(x) for x in (clients or []))),
        str(occ or ""),
    )


def _pool_sig_single(g, offices, b, e, sectors, directions, clients, occ, pct) -> tuple:
    """抽签新增仍用单段签名。"""
    return _pool_sig(
        g, offices, [(b, e, pct)], sectors, directions, clients, occ,
    )


def _admin_add_build_pool(
    opp, form, g, offices, segs, sectors, directions, clients, occ,
) -> pd.DataFrame:
    """管理员指定：按多段产能（exclude 本项目）筛可用人并打分。"""
    empty_cols = ["Staff", "StaffNo", "Grade", "Location", "score"]
    pool = active_staff()
    if g:
        pool = pool[pool["Grade"] == g]
    if offices:
        pool = pool[pool["Location"].isin(list(offices))]
    if pool is None or pool.empty:
        return pd.DataFrame(columns=empty_cols)

    # 排除本项目 EM（不可占 Member 坑）
    em_ban = normalize_staff_no((form or {}).get("em_staff_no"))
    if em_ban:
        pool = pool[pool["StaffNo"].map(normalize_staff_no) != em_ban]
        if pool.empty:
            return pd.DataFrame(columns=empty_cols)

    excl = str(normalize_opp_code(opp) or opp)
    drafts = _drafts(opp)
    pct_fallback = max(int(sp) for _sb, _se, sp in segs) if segs else 100

    cand_nos = [
        normalize_staff_no(r["StaffNo"])
        for _, r in pool.iterrows()
        if normalize_staff_no(r["StaffNo"])
    ]
    # 档期窗：新段 ∪ 已在项草稿段（追加时验产能）
    trial_span: list = list(segs)
    for sno0 in cand_nos:
        dk0 = _draft_key(drafts, sno0)
        if dk0 is not None and drafts.get(dk0):
            trial_span.extend(_norm_segments(drafts[dk0]))
    cal = _calendar_for_capacity(cand_nos, trial_span)

    rows = []
    for _, r in pool.iterrows():
        sno = normalize_staff_no(r["StaffNo"])
        if not sno:
            continue
        dk = _draft_key(drafts, sno)
        existing = drafts.get(dk) if dk is not None else None
        if existing:
            trial_segs = list(_norm_segments(existing)) + list(segs)
            if _bseg.validate_segments_no_overlap(trial_segs):
                continue
        else:
            trial_segs = list(segs)
        trial = _apply_segments_to_draft({"allocation_pct": pct_fallback}, trial_segs)
        cap = _check_segments_capacity(
            sno, trial, occ, pct_fallback, cal=cal, holidays=None, exclude_opp=excl,
        )
        if not cap.ok:
            continue
        sm, dm, cm = experience_match_counts(sno, sectors, directions, clients)
        rows.append({
            "Staff": r.get("Staff") or "",
            "StaffNo": sno,
            "Grade": r.get("Grade") or "",
            "Location": r.get("Location") or "",
            "score": int(sm) + int(dm) + int(cm),
        })
    if not rows:
        return pd.DataFrame(columns=empty_cols)
    out = pd.DataFrame(rows)
    return out.sort_values("score", ascending=False).reset_index(drop=True)


def _add_drawer_admin(opp, form) -> None:
    """管理员：available 列表点选加入草稿（不抽签）；支持多段 Booking。"""
    c1, c2 = st.columns(2)
    g = c1.selectbox("需求 Grade *", enums.GRADES, key="tsns_mp_add_grade")
    if "tsns_mp_add_office" in st.session_state and not isinstance(
        st.session_state.get("tsns_mp_add_offices"), list
    ):
        old = st.session_state.get("tsns_mp_add_office")
        if isinstance(old, str) and old and old != "不限" and old in enums.LOCATIONS:
            st.session_state["tsns_mp_add_offices"] = [old]
        st.session_state.pop("tsns_mp_add_office", None)
    offices = c2.multiselect(
        "Office（可多选）",
        enums.LOCATIONS,
        key="tsns_mp_add_offices",
        placeholder="不限",
    )
    sectors, directions, clients = _add_score_filters(form)
    segs = _admin_add_segments_editor(form)
    occ = form.get("occ") or "confirmed"
    active = {normalize_staff_no(x) or str(x) for x in _active_members(opp, form)}
    st.write("")  # 与上方多段区间隔一行

    if not segs:
        st.error("请至少配置一段有效 Booking。")
        return
    for sb, se, _sp in segs:
        if not sb or not se or se < sb:
            st.error("存在无效段（结束须 ≥ 开始）。")
            return
        ok_book, why_book = booking_within_project(sb, se, form.get("begin"), form.get("end"))
        if not ok_book:
            st.error(why_book)
            return
    why_ov = _bseg.validate_segments_no_overlap(segs)
    if why_ov:
        st.error(why_ov)
        return

    pct_max = max(int(sp) for _sb, _se, sp in segs)

    cache_key = f"tsns_mp_add_pool_{_opp_key(opp)}"
    sig = _pool_sig(g, offices, segs, sectors, directions, clients, occ)
    force = bool(st.session_state.pop("tsns_mp_add_pool_force", False))
    cache = st.session_state.get(cache_key)
    stale = bool(cache) and cache.get("sig") != sig

    br1, br2 = st.columns([1, 4])
    if br1.button("刷新可用名单", type="primary", key="tsns_mp_add_pool_refresh"):
        st.session_state["tsns_mp_add_pool_force"] = True
        st.rerun()
    if cache is None and not force:
        br2.caption("尚未加载名单，请先点「刷新可用名单」。")
    elif stale and not force:
        br2.warning("筛选或档期已变，名单可能过期，请重新刷新后再加入。")
    else:
        br2.caption("已缓存名单 · 条件未变时点其它控件不会重算产能。")

    if force:
        # 按段验产能（带 exclude_opp），避免总跨度误杀；已在项人可出现以便追加
        pool = _admin_add_build_pool(
            opp, form, g, offices, segs, sectors, directions, clients, occ,
        )
        st.session_state[cache_key] = {"sig": sig, "df": pool}
    elif cache is not None:
        pool = cache["df"]
    else:
        return

    if pool is None or pool.empty:
        st.warning("当前条件下无可用员工。")
        return

    show = pool[["Staff", "StaffNo", "Grade", "Location", "score"]].copy()
    show = show.rename(columns={"score": "得分"})
    show["备注"] = show["StaffNo"].map(normalize_staff_no).map(
        lambda n: "已在项·追加档期" if n in active else "新增"
    )
    st.dataframe(show, use_container_width=True, hide_index=True, height=min(360, 40 + 28 * len(show)))
    st.caption(f"将写入档期：{_bseg.fmt_segments_span({'segments': _segments_payload(segs)})}")

    nos = [normalize_staff_no(x) for x in pool["StaffNo"].tolist() if normalize_staff_no(x)]
    labels = {
        (normalize_staff_no(r["StaffNo"]) or ""): (
            f"{'【已在项】' if normalize_staff_no(r['StaffNo']) in active else ''}"
            f"{r.get('Staff') or ''} · {normalize_staff_no(r['StaffNo'])} · {r.get('Grade') or ''} · {r.get('Location') or ''}"
        )
        for _, r in pool.iterrows()
        if normalize_staff_no(r["StaffNo"])
    }
    pick = st.selectbox(
        "指定员工 *",
        nos,
        format_func=lambda no: labels.get(no, no),
        key="tsns_mp_add_admin_pick",
    )
    if st.button("加入草稿", type="primary", key="tsns_mp_add_admin_commit"):
        if stale:
            st.error("筛选已变且名单未刷新，请先「刷新可用名单」。")
            return
        no = normalize_staff_no(pick)
        hit = pool[pool["StaffNo"].map(normalize_staff_no) == no]
        loc = str(hit.iloc[0].get("Location") or "") if not hit.empty else ""
        excl = str(normalize_opp_code(opp) or opp)
        drafts = _drafts(opp)
        dk = _draft_key(drafts, no)
        existing = drafts.get(dk) if dk is not None else None
        if existing:
            trial_segs = list(_norm_segments(existing)) + list(segs)
        else:
            trial_segs = list(segs)
        why_ov2 = _bseg.validate_segments_no_overlap(trial_segs)
        if why_ov2:
            st.error(why_ov2)
            return
        trial_dft = _apply_segments_to_draft({"allocation_pct": pct_max}, trial_segs)
        cal = _calendar_for_capacity([no], trial_segs)
        cap = _check_segments_capacity(
            no, trial_dft, occ, pct_max, cal=cal, holidays=None, exclude_opp=excl,
        )
        if not cap.ok:
            st.error(f"产能不足：{cap.reasons[0] if cap.reasons else '区间不可订'}")
            return
        err = _commit_new_draft(opp, no, office=loc, segments=segs)
        if err:
            st.error(err)
            return
        tip = "已追加多段档期到草稿" if no in active else "已加入草稿（多段）"
        st.success(f"{tip}：{labels.get(no, no)}（尚未写入 Calendar；Step 3 预算通过后保存）。")
        st.rerun()


def _add_drawer_partner(opp, form, *, mask_identity: bool = False) -> None:
    """合伙人：加权抽签 + 接受/拒绝。"""
    st.caption(
        f"每员工仅一次抽签（刷新不可重抽）· 拒绝 {config.MAX_REJECT} 次锁死 · 同新建 Step 3"
    )

    g, offices, add_pct, b, e, sectors, directions, clients = _add_filters_row(form)
    st.caption("抽签权重 = √max(score,2)（高分优先，新人地板=2）。Office 空=不限。")

    opp_s = _opp_key(opp)
    slot_idx = 1000 + len(_active_members(opp, form))
    draw = st.session_state.get("tsns_mp_add_draw")
    occ = form.get("occ") or "confirmed"
    active = {str(x) for x in _active_members(opp, form)}

    if is_slot_locked(opp_s, slot_idx):
        st.error(f"本新增员工已拒绝满 {config.MAX_REJECT} 次，已锁死。请管理员 unlock。")
    elif draw:
        if mask_identity:
            st.success("员工匹配成功（意向项目不展示姓名/工号）")
            st.caption(
                f"Grade {draw.get('Grade')} · {draw.get('Location')} · 得分 {draw.get('score')}"
            )
        else:
            st.info(
                f"抽中：**{draw.get('Staff', '')}** "
                f"（{draw.get('Chinese') or ''}）· {draw.get('StaffNo')} · "
                f"Grade {draw.get('Grade')} · {draw.get('Location')} · 得分 {draw.get('score')}"
            )
        a1, a2 = st.columns(2)
        if a1.button("接受并加入草稿", type="primary", key="tsns_mp_add_accept"):
            no = normalize_staff_no(draw.get("StaffNo"))
            if e < b:
                st.error("结束日期须 ≥ 开始日期。")
            elif not no:
                st.error("抽中工号无效。")
            else:
                staff_idx = load_staff_list().set_index("StaffNo")
                loc = staff_idx.loc[no]["Location"] if no in staff_idx.index else draw.get("Location") or ""
                err = _commit_new_draft(opp, no, office=loc, begin=b, end=e, pct=add_pct)
                if err:
                    st.error(err)
                else:
                    st.success(f"已加入草稿：{no}（尚未写入 Calendar）。")
                    st.rerun()
        if a2.button("拒绝", key="tsns_mp_add_reject"):
            log_reject(
                opp_code=opp_s,
                slot_idx=slot_idx,
                staff_no=normalize_staff_no(draw.get("StaffNo")),
                staff_name=str(draw.get("Staff") or ""),
                operator=current_account(),
                role=current_role(),
            )
            st.session_state.pop("tsns_mp_add_draw", None)
            if is_slot_locked(opp_s, slot_idx):
                mark_project_inactive(
                    opp_s, operator=current_account(), role=current_role(),
                )
                st.warning("已记录拒绝并锁死：项目已置 inactive，须管理员解锁后才能继续改人。")
            else:
                st.warning("已记录拒绝。")
            st.rerun()
    else:
        if st.button("抽签", type="primary", key="tsns_mp_add_draw_btn"):
            if e < b:
                st.error("结束日期须 ≥ 开始日期。")
            else:
                ok_draw, why = draw_allowed(opp_s, slot_idx)
                if not ok_draw:
                    st.error(why)
                else:
                    # 已在项人允许抽中以追加档期；仅排除 EM（不可同时占 Member 坑）
                    ban: set[str] = set()
                    em_ban = normalize_staff_no((form or {}).get("em_staff_no"))
                    if em_ban:
                        ban.add(em_ban)
                    hit, pool = draw_for_slot(
                        g, offices, b, e, sectors, directions, clients,
                        occupancy_type=occ, required_pct=add_pct,
                        exclude_staff=ban,
                    )
                    if hit is None or pool.empty:
                        st.warning("无合适员工（产能不足或 tentative 已满）。")
                    else:
                        hit_no = normalize_staff_no(hit["StaffNo"])
                        log_draw(
                            opp_code=opp_s,
                            slot_idx=slot_idx,
                            staff_no=hit_no,
                            staff_name=str(hit.get("Staff") or ""),
                            operator=current_account(),
                            role=current_role(),
                            grade=str(g or ""),
                        )
                        st.session_state["tsns_mp_add_draw"] = {
                            "StaffNo": hit_no,
                            "Staff": str(hit.get("Staff") or ""),
                            "Chinese": str(hit.get("Chinese") or ""),
                            "Grade": str(hit.get("Grade") or ""),
                            "Location": str(hit.get("Location") or ""),
                            "score": hit.get("score"),
                        }
                        st.rerun()


def _add_drawer(opp, form, *, mask_identity: bool = False, in_tab: bool = False):
    """新增员工面板。in_tab=True：tabs_v2 下直接展示；False：flat_v1 用 expander。"""
    is_admin = require_admin()

    def _body():
        # 与「调整已订」一致：筛选 / 档期 / 选人 / 返回 整块边框
        with st.container(border=True):
            if is_admin:
                _add_drawer_admin(opp, form)
            else:
                _add_drawer_partner(opp, form, mask_identity=mask_identity)
            close_label = "返回既有员工" if in_tab else "关闭新增面板"
            if st.button(close_label, use_container_width=True, key="tsns_mp_add_close"):
                st.session_state["tsns_mp_show_add"] = False
                _queue_staff_pane(_PANE_EXISTING)
                st.session_state.pop("tsns_mp_add_draw", None)
                st.session_state.pop(f"tsns_mp_add_pool_{_opp_key(opp)}", None)
                st.session_state.pop("tsns_mp_add_pool_force", None)
                st.session_state.pop("tsns_mp_add_pending_segs", None)
                st.session_state.pop("tsns_mp_add_pending_proj", None)
                st.session_state.pop("tsns_mp_add_segs_dirty", None)
                _clear_admin_add_seg_widget_keys()
                st.rerun()

    if in_tab:
        ui_common.section_title_sm("新增员工")
        _body()
    else:
        # flat_v1：外层可折
        with st.expander("新增员工", expanded=True):
            _body()


def step2():
    ui_common.step_heading("Step 2 · 预算校验")
    st.caption("基于 Step 1 session 草稿计算；Partner / Admin 同一套规则，须预算通过才能保存写库。")
    opp = st.session_state.tsns_mp_selected_opp
    form = st.session_state.tsns_mp_form.get(str(opp), {}) or st.session_state.tsns_mp_form.get(_opp_key(opp), {})
    if not form:
        st.info("请先在 Step 1 选择项目。")
        return

    mask = _mask_tentative_identity(form)
    staff_df = load_staff_list()
    holidays = holidays_from_calendar()
    bookings = _project_bookings(opp)
    drafts = _ensure_drafts(opp, form)
    removed = list(_removed(opp))
    frr = float(form.get("frr", 0.2))
    rows, total = [], 0.0

    for no in removed:
        dft = drafts.get(no, {})
        if dft.get("is_new"):
            continue
        rec = staff_df[staff_df["StaffNo"] == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        sub = bookings[bookings["StaffNo"] == no]
        if sub.empty:
            continue
        b0, e0 = _to_date(sub["work_date"].min()), _to_date(sub["work_date"].max())
        # 已发生：原区间内截至今天的折合工作日（含占用%）
        e_cut = min(e0, date.today()) if e0 else date.today()
        pct = _draft_pct(dft)
        if b0 and e_cut >= b0:
            wd_raw = workdays_between(b0, e_cut, holidays)
            wd = fte_workdays(wd_raw, pct)
            hrs = fte_hours(wd_raw, pct)
            cost = slot_cost(
                rec["Grade"], derive_cn_hk(rec.get("Location")), b0, e_cut, frr, holidays,
                allocation_pct=pct,
            )
        else:
            wd, hrs, cost = 0.0, 0.0, 0.0
        total += cost
        rows.append({
            "类别": "已发生（删除）",
            "员工": "***" if mask else rec["Staff"],
            "StaffNo": "***" if mask else no,
            "Grade": _cell_str(rec.get("Grade")), "OFS": _cell_str(rec.get("Location")),
            "占用%": pct, "说明": "原 booking 截至今天",
            "工作日": round(wd, 2), "工时": round(hrs, 1), "成本": round(cost),
        })

    for no in _active_members(opp, form):
        rec = staff_df[staff_df["StaffNo"] == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        dft = drafts[no]
        segs = _norm_segments(dft)
        if not segs:
            continue
        cost = 0.0
        wd_total = 0.0
        hrs_total = 0.0
        for b0s, e0s, sp in segs:
            wd_i = workdays_between(b0s, e0s, holidays)
            wd_total += fte_workdays(wd_i, sp)
            hrs_total += fte_hours(wd_i, sp)
            cost += slot_cost(
                rec["Grade"], derive_cn_hk(rec.get("Location")), b0s, e0s, frr, holidays,
                allocation_pct=sp, workdays=wd_i,
            )
        total += cost
        tag = "新增（草稿）" if dft.get("is_new") else "在项（草稿）"
        ofs = _cell_str(dft.get("office")) or _cell_str(rec.get("Location"))
        span = _fmt_segments_span(dft)
        pct_show = "/".join(str(p) for _, _, p in segs)
        rows.append({
            "类别": tag,
            "员工": "***" if mask else rec["Staff"],
            "StaffNo": "***" if mask else no,
            "Grade": _cell_str(rec.get("Grade")), "OFS": ofs, "占用%": pct_show,
            "说明": span,
            "工作日": round(wd_total, 2), "工时": round(hrs_total, 1), "成本": round(cost),
        })

    budget = float(form.get("budget", 0))
    remain = budget - total
    ok = budget_ok(total, budget)
    if ok:
        ui_common.alert(
            "success",
            "预算校验通过",
            "精确总成本未超过修改后预算，可进入确认修改并保存。",
        )
    else:
        ui_common.alert(
            "warning", "预算不足",
            f"精确总成本超出预算 ¥ {-remain:,.0f}。请返回调整；未通过时 Step 3 不会写入 Calendar。",
        )
    ui_common.metrics(
        [{"label": "不含税预算", "value": f"¥ {budget:,.0f}", "sub": f"FRR = {frr}"},
         {"label": "精确总成本（草稿）", "value": f"¥ {total:,.0f}", "sub": "含已发生 + 在项/新增"},
         {"label": "剩余 / 超出", "value": f"¥ {remain:,.0f}", "sub": ""}],
        over_idx=set() if ok else {1, 2},
    )
    if rows:
        show = pd.DataFrame(rows)
        cols = [
            c for c in ["类别", "员工", "StaffNo", "Grade", "OFS", "占用%", "说明", "工作日", "工时", "成本"]
            if c in show.columns
        ]
        ui_common.dataframe_money(
            show[cols], ["成本"], use_container_width=True, hide_index=True,
        )
    st.caption(
        "工作日/工时按占用%折合（多段分别计，不计中间空洞）；"
        "成本 = 费率 × 折合工时 × FRR。"
    )
    st.session_state.tsns_mp_budget_ok = ok
    st.session_state.tsns_mp_budget_total = total


def step3():
    ui_common.step_heading("Step 3 · 确认修改")
    st.caption("确认后：预算已通过 → 更新 Project List / Staff Calendar / Project Experience。")
    opp = st.session_state.tsns_mp_selected_opp
    form = st.session_state.tsns_mp_form.get(str(opp), {}) or st.session_state.tsns_mp_form.get(_opp_key(opp), {})
    drafts = _ensure_drafts(opp, form) if form else {}
    removed = _removed(opp)
    active = _active_members(opp, form) if form else []
    staff_df = load_staff_list()
    mask = _mask_tentative_identity(form)

    c1, c2 = st.columns(2)
    with c1.container(border=True):
        ui_common.step_heading("项目信息变更")
        st.markdown(
            f'<div class="confirm-body">'
            f"<div><b>Engagement</b>：{form.get('name','')}</div>"
            f"<div><b>Opp. code</b>：{opp}</div>"
            f"<div><b>EP / EM</b>：{form.get('ep','')} / {form.get('em','')}</div>"
            f"<div><b>日期</b>：{form.get('begin','').strftime('%d/%m/%Y') if form.get('begin') else ''} – "
            f"{form.get('end','').strftime('%d/%m/%Y') if form.get('end') else ''}</div>"
            f"<div><b>预算 / FRR</b>：¥ {form.get('budget',0):,.0f} · {form.get('frr',0)}</div>"
            f"<div><b>占用类型</b>：{form.get('occ','')}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )
    with c2.container(border=True):
        ui_common.step_heading("人员变更摘要（草稿）")
        if mask:
            st.caption("意向项目：合伙人视图下姓名与工号已脱敏。")
        # 与写库 summary 同一套文案（确认页含「改期/保留」全员）
        plain = build_personnel_draft_lines(
            active=active,
            removed=removed,
            drafts=drafts,
            staff_df=staff_df,
            mask=mask,
            include_kept=True,
        )
        if plain:
            lis = []
            for line in plain:
                # 首词加粗：删除/新增/改期/改期/保留
                for prefix in ("删除", "新增", "改期/保留", "改期"):
                    if line.startswith(prefix + " "):
                        lis.append(f"<li><b>{prefix}</b> {line[len(prefix) + 1:]}</li>")
                        break
                else:
                    lis.append(f"<li>{line}</li>")
            body = "<ul>" + "".join(lis) + "</ul>"
        else:
            body = "<div>无人员变更</div>"
        st.markdown(f'<div class="confirm-body">{body}</div>', unsafe_allow_html=True)
        if st.session_state.get("tsns_mp_budget_ok"):
            ui_common.alert("success", "预算已通过", "点击下方「确认修改并保存」将写入 Calendar。")
        else:
            ui_common.alert("warning", "预算未通过", "请返回 Step 2 / Step 1 调整后再保存。")


def do_save(opp, form) -> str | None:
    """落库。成功返回 None，失败返回错误信息。Partner / Admin 均须预算通过。"""
    if not st.session_state.get("tsns_mp_budget_ok"):
        return "预算未通过，已阻止写入 Calendar。请返回调整人员或预算。"

    key = normalize_opp_code(opp)
    pl0 = load_project_list_fresh()
    is_admin = require_admin()
    if "status" in pl0.columns:
        hit = pl0[pl0["Opp_code"].astype(str) == str(key)]
        if not hit.empty:
            st0 = str(hit.iloc[0].get("status") or "").strip().lower()
            if st0 in ("finished", "cancelled", "expired"):
                return (
                    f"项目仍为终局状态（{st0}），已阻止写入。"
                    "请先在 Step 1「恢复项目」为进行中后再保存。"
                )
            if st0 == "inactive" and not is_admin:
                return "项目已锁定（inactive），已阻止写入。请先由管理员解锁。"
    if is_swap_locked(opp) and not is_admin:
        return "疑似换人已锁定整项目，已阻止写入。请先由管理员解锁。"
    drafts = _rekey_drafts(_ensure_drafts(opp, form))
    removed = {normalize_staff_no(x) or str(x) for x in _removed(opp)}
    removed.discard("")
    active = [normalize_staff_no(x) or str(x) for x in _active_members(opp, form)]
    active = [x for x in active if x]
    staff_df = load_staff_list()
    stamp = now_stamp()
    occ = form.get("occ") or "confirmed"
    name = form.get("name") or ""
    who = current_account() or ""
    role = current_role() or ""

    # EM：tentative / confirmed 均可换、可清；清/换时同步草稿；至少一人
    old_em_no = ""
    pl_peek = pl0
    m_peek = pl_peek["Opp_code"].map(normalize_opp_code).astype(str) == str(key)
    if m_peek.any() and "EM_StaffNo" in pl_peek.columns:
        old_em_no = normalize_staff_no(pl_peek.loc[m_peek, "EM_StaffNo"].iloc[0])
    if not old_em_no:
        old_em_no = normalize_staff_no(form.get("_db_em_staff_no"))
    new_em_no = normalize_staff_no(form.get("em_staff_no"))
    occ_l = str(occ).strip().lower()
    em_changed = bool(old_em_no and new_em_no and old_em_no != new_em_no)
    em_cleared = bool(old_em_no and not new_em_no)

    def _em_seed_draft(em_no: str) -> dict:
        srec = _staff_row(staff_df, em_no)
        office = srec["Location"] if srec is not None else ""
        seed = {
            "office": office,
            "allocation_pct": 100,
            "is_new": True,
            "dirty": True,
        }
        bb, ee = _to_date(form.get("begin")), _to_date(form.get("end"))
        if bb and ee and ee >= bb:
            return _apply_segments_to_draft(seed, [(bb, ee, 100)])
        return {**seed, "begin": form.get("begin"), "end": form.get("end")}

    # 至少一人：先校验再改草稿，避免拦截后 session 已脏
    active_after = list(active)
    if em_cleared or em_changed:
        if old_em_no:
            active_after = [x for x in active_after if x != old_em_no]
        if em_changed and new_em_no and new_em_no not in active_after:
            active_after.append(new_em_no)
    if not new_em_no and not active_after:
        return _AT_LEAST_ONE_MSG

    # 换/清 EM：旧 EM 移出草稿；新 EM 写入草稿（占产能）
    if em_changed or em_cleared:
        drafts = _rekey_drafts(drafts)
        if old_em_no:
            ok_old = _draft_key(drafts, old_em_no)
            if ok_old is not None:
                if not (drafts.get(ok_old) or {}).get("is_new"):
                    removed.add(old_em_no)
                drafts.pop(ok_old, None)
            else:
                removed.add(old_em_no)
        if em_changed and new_em_no and _draft_key(drafts, new_em_no) is None:
            drafts[new_em_no] = _em_seed_draft(new_em_no)
        if new_em_no:
            removed.discard(new_em_no)
        _persist_opp_drafts(opp, drafts)
        rem_store = dict(st.session_state.get("tsns_mp_removed") or {})
        rem_store[str(key)] = list(removed)
        st.session_state["tsns_mp_removed"] = rem_store
        active = [normalize_staff_no(x) or str(x) for x in drafts.keys() if (normalize_staff_no(x) or str(x)) not in removed]
        if new_em_no and new_em_no not in active:
            active.append(new_em_no)

    # 确保当前 EM 始终在 active（占日历）
    if new_em_no and new_em_no not in active:
        drafts = _rekey_drafts(drafts)
        drafts[new_em_no] = drafts.get(new_em_no) or _em_seed_draft(new_em_no)
        _persist_opp_drafts(opp, drafts)
        active = list(active) + [new_em_no]

    adding = [no for no in active if (drafts.get(no) or {}).get("is_new")]
    releasing = [no for no in removed if not (drafts.get(no) or {}).get("is_new")]

    # --- 写库前：切片拉最新日历，全员整段统一验产能（通过才继续写） ---
    all_segs: list = []
    for no in active:
        dk0 = _draft_key(drafts, no) or no
        all_segs.extend(_norm_segments(drafts.get(dk0) or {}))
    cal = _calendar_for_capacity(
        active, all_segs, extra_begin=form.get("begin"), extra_end=form.get("end"),
    )
    if not cal.empty and not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])

    old_spans: dict[str, tuple] = {}
    old_pcts: dict[str, int] = {}
    opp_bookings = load_staff_calendar_for_opp(key)
    if not opp_bookings.empty:
        for no, sub in opp_bookings.groupby(opp_bookings["StaffNo"].map(normalize_staff_no)):
            sno = normalize_staff_no(no) or str(no)
            if not sno:
                continue
            old_spans[sno] = (
                _to_date(sub["work_date"].min()),
                _to_date(sub["work_date"].max()),
            )
            if "allocation_pct" in sub.columns and sub["allocation_pct"].notna().any():
                old_pcts[sno] = _norm_pct(sub["allocation_pct"].dropna().iloc[0])
            else:
                old_pcts[sno] = 100

    mask_id = _mask_tentative_identity(form)
    for i, no in enumerate(active):
        dk = _draft_key(drafts, no) or no
        dft = drafts.get(dk) or {}
        segs = _norm_segments(dft)
        if not segs:
            # 有 begin/end 却解析不出段 → 阻止，避免 PL 已写、日历漏写
            if dft.get("begin") is not None or dft.get("end") is not None:
                return f"档期无效，阻止保存：{no}（begin/end 无法解析为占用日）"
            continue
        if _staff_row(staff_df, no) is None:
            return f"未找到工号 {no}，阻止保存（请检查花名册 / 工号格式）。"
        for sb, se, _sp in segs:
            ok_rng, why = booking_within_project(sb, se, form.get("begin"), form.get("end"))
            if not ok_rng:
                return f"Booking 越界，阻止保存：{no} · {why}"
        # 按段验产能（每段用自己的占用%；假日按每人 is_hard_blocked）
        # EM 只验真实产能，不跑 Member tentative 条数
        em_no_save = normalize_staff_no(form.get("em_staff_no"))
        is_em = bool(em_no_save and (normalize_staff_no(no) or str(no)) == em_no_save)
        cap = _check_segments_capacity(
            no, dft, occ, None, cal=cal, holidays=None, exclude_opp=str(key),
            for_em=is_em,
        )
        if not cap.ok:
            label = f"员工#{i + 1}" if mask_id else f"{no}"
            if not mask_id:
                hit = _staff_row(staff_df, no)
                if hit is not None:
                    label = f"{hit.get('Staff') or no}({no})"
            return (
                f"产能不足，阻止保存：{label} · {occ} · "
                f"{cap.reasons[0] if cap.reasons else '区间内不可订'}"
            )

    # --- Project List（产能已通过） ---
    pl = pl0.copy()
    mask = pl["Opp_code"] == key
    # 写盘前快照，供 summary 列出具体项目信息变更
    old_pl_row: dict = {}
    if mask.any():
        old_pl_row = pl.loc[mask].iloc[0].to_dict()
        pl.loc[mask, "Engagement_Name"] = name
        pl.loc[mask, "EP"] = form.get("ep", "")
        pl.loc[mask, "EM"] = form.get("em", "")
        for col in ("EP_StaffNo", "EM_StaffNo"):
            if col not in pl.columns:
                pl[col] = ""
            else:
                pl[col] = pl[col].astype(object)
        pl.loc[mask, "EP_StaffNo"] = normalize_staff_no(form.get("ep_staff_no")) or ""
        pl.loc[mask, "EM_StaffNo"] = normalize_staff_no(form.get("em_staff_no")) or ""
        pl.loc[mask, "budget"] = form.get("budget", 0)
        pl.loc[mask, "FRR"] = form.get("frr", 0)
        # datetime64 列须用 Timestamp，不能直接赋 date
        if form.get("begin") is not None:
            pl.loc[mask, "project_begin"] = pd.Timestamp(form["begin"])
        if form.get("end") is not None:
            pl.loc[mask, "project_end"] = pd.Timestamp(form["end"])
        pl.loc[mask, "Sector"] = form.get("sector", "")
        pl.loc[mask, "Client_type"] = form.get("client", "")
        pl.loc[mask, "Project_direction"] = form.get("direction", "")
        pl.loc[mask, "occupancy_type"] = occ
        if "updated_by" not in pl.columns:
            pl["updated_by"] = ""
        else:
            # Excel 全空时 pandas 常读成 float64，写入账号字符串会 TypeError
            pl["updated_by"] = pl["updated_by"].astype(object)
        pl.loc[mask, "updated_by"] = who

    # --- Staff Calendar：仅提交本 Opp 新占用行；merge 会清库内旧本 Opp 行 ---
    from src.capacity import is_hard_blocked
    new_rows = []
    for no in active:
        sn = normalize_staff_no(no) or str(no)
        dk = _draft_key(drafts, sn) or sn
        dft = drafts.get(dk) or {}
        day_pcts = _draft_booked_day_pcts(dft, None)
        if not day_pcts:
            continue
        rec = _staff_row(staff_df, sn)
        if rec is None:
            continue
        for cur, pct in sorted(day_pcts.items()):
            if is_hard_blocked(cal, sn, cur):
                continue
            new_rows.append({
                "staff_name": rec["Staff"], "StaffNo": sn, "work_date": pd.Timestamp(cur),
                "day_type": "workday", "occupancy_type": occ, "occupancy_ref": name,
                "Opp_code": key, "allocation_pct": int(pct),
                "is_bookable": False, "last_updated": stamp,
            })
    cal_delta = pd.DataFrame(new_rows) if new_rows else pd.DataFrame()

    # 日志：人名 + 日期区间 + 占用%
    name_by_no = {}
    for no in list(active) + list(removed):
        hit = _staff_row(staff_df, no)
        if hit is not None:
            name_by_no[normalize_staff_no(no) or str(no)] = str(hit["Staff"])

    def _person_span(no: str) -> str:
        nm = name_by_no.get(no, no)
        dft = drafts.get(no) or {}
        db, de = _to_date(dft.get("begin")), _to_date(dft.get("end"))
        pct = _draft_pct(dft)
        if db and de:
            if db == de:
                span = db.strftime("%d/%m/%Y")
            else:
                span = f"{db.strftime('%d/%m/%Y')}–{de.strftime('%d/%m/%Y')}"
            return f"{nm} {span}@{pct}%"
        return f"{nm}@{pct}%"

    active_bits = [_person_span(n) for n in active]
    removed_bits = [name_by_no.get(n, str(n)) for n in removed]
    names_txt = "；".join(active_bits) if active_bits else "（无在项成员）"
    if removed:
        names_txt = f"{names_txt}｜移除 {('、'.join(removed_bits))}"
    nos_txt = ",".join(str(n) for n in list(active) + list(removed))

    # --- 合并汇总文案（写库前算好，一并记入 bundle log） ---
    parts = []
    if em_changed and occ_l == "confirmed":
        old_nm = name_by_no.get(old_em_no) or old_em_no
        new_nm = name_by_no.get(new_em_no) or str(form.get("em") or new_em_no)
        if old_em_no not in name_by_no:
            oh = _staff_row(staff_df, old_em_no)
            if oh is not None:
                old_nm = str(oh.get("Staff") or old_em_no)
        if new_em_no not in name_by_no:
            nh = _staff_row(staff_df, new_em_no)
            if nh is not None:
                new_nm = str(nh.get("Staff") or new_em_no)
        parts.append(f"改EM {old_nm}({old_em_no})→{new_nm}({new_em_no})")

    skip_em = set()
    if em_changed:
        if new_em_no:
            skip_em.add(new_em_no)
        if old_em_no:
            skip_em.add(old_em_no)

    parts.extend(
        build_personnel_draft_lines(
            active=active,
            removed=list(releasing),
            drafts=drafts,
            staff_df=staff_df,
            mask=False,
            include_kept=False,
            old_spans=old_spans,
            old_pcts=old_pcts,
            skip_nos=skip_em,
        )
    )
    parts.extend(_project_info_change_bits(old_pl_row, form))
    change_txt = " · ".join(parts) if parts else "（无实质变更）"
    pers_add = [str(n) for n in adding if str(n) not in skip_em]
    pers_rel = [str(n) for n in releasing if str(n) not in skip_em]
    log_flags = merge_log_flags(
        build_personnel_flag(pers_add, pers_rel),
        "em_change" if em_changed else "",
    )

    # --- Experience delta ---
    exp = load_project_experience().copy()
    exp_opp = exp["Opp_code"].map(normalize_opp_code) if "Opp_code" in exp.columns and not exp.empty else pd.Series(dtype=object)
    had_exp = bool(len(exp)) and (exp_opp == key).any() if len(exp_opp) else False
    exp_delta = None
    if str(occ).strip().lower() == "tentative":
        if had_exp:
            exp_delta = pd.DataFrame()  # 清空该 Opp 误写经历
    else:
        new_exp = []
        for no in active:
            sn = normalize_staff_no(no) or str(no)
            rec = _staff_row(staff_df, sn)
            if rec is None:
                continue
            role_pe = "EM" if sn == str(new_em_no) else "Member"
            new_exp.append({
                "Staff": rec["Staff"], "StaffNo": sn, "Project_Role": role_pe,
                "Engagement name": name, "Opp_code": key,
                "EP": form.get("ep", ""), "EM": form.get("em", ""),
                "Project_direction": form.get("direction", ""),
                "Client_type": form.get("client", ""), "Sector": form.get("sector", ""),
            })
        exp_delta = pd.DataFrame(new_exp)

    exp_ver = int(form.get("row_version") or read_row_version(old_pl_row) or 1)
    try:
        write_staffing_bundle(
            project_list=pl.loc[mask].copy() if mask.any() else None,
            staff_calendar=cal_delta,
            project_experience=exp_delta,
            touched_opps=[str(key)],
            expected_versions={str(key): exp_ver},
            capacity_check=True,
            log={
                "operator": who, "role": role, "source": "ui", "action_type": "modify",
                "opp_code": str(key), "staff_no": nos_txt,
                "target_table": "project_list", "target_key": str(key),
                "summary": f"修改 · {name} · {occ} · {change_txt}",
                "flags": log_flags,
                "level": "P1",
            },
        )
    except WriteConflictError as e:
        return e.ui_message()

    # admin 修改页绝对权：增删不触发疑似换人锁；partner 仍检测
    if em_changed and occ_l == "confirmed":
        from src.em_rules import flag_em_change_lock
        old_nm = ""
        new_nm = str(form.get("em") or "")
        oh = _staff_row(staff_df, old_em_no)
        if oh is not None:
            old_nm = str(oh.get("Staff") or "")
        if not is_admin:
            lock_msg = flag_em_change_lock(
                str(key),
                old_em_no=old_em_no,
                new_em_no=new_em_no,
                old_em_name=old_nm,
                new_em_name=new_nm,
                operator=who,
                role=role,
            )
            st.warning(lock_msg)
        else:
            append_operation_log(
                operator=who, role=role, source="ui", action_type="modify",
                opp_code=str(key), staff_no=f"{old_em_no},{new_em_no}",
                target_table="project_list", target_key=str(key),
                summary=f"修改 · 管理员更换 EM {old_nm or old_em_no}→{new_nm or new_em_no}（不锁）",
                flags="em_change;admin",
                level="P1",
            )
    elif not is_admin:
        swap_msg = detect_and_flag_swap(
            str(key),
            operator=who,
            role=role,
            force_from_batch=bool(adding and releasing),
        )
        if swap_msg:
            st.warning(swap_msg)

    # 真实占用优先：confirmed 全员；tentative 仅 EM
    from src.convert import release_tentatives_for_confirmed_staff
    occ_save = str(occ).strip().lower()
    if occ_save == "confirmed" and active:
        bf = release_tentatives_for_confirmed_staff(
            list(active), exclude_opp=str(key), trigger="confirmed",
        )
        if bf:
            st.caption(f"其它意向补位：{bf}")
    elif occ_save == "tentative":
        em_rel = normalize_staff_no(form.get("em_staff_no")) or new_em_no
        if em_rel:
            bf = release_tentatives_for_confirmed_staff(
                [em_rel], exclude_opp=str(key), trigger="tentative_em",
            )
            if bf:
                st.caption(f"其它意向补位（tentative EM）：{bf}")

    clear_data_cache()
    # 清本项目草稿（顶层重写，保证持久）
    key = _opp_key(opp)
    store = dict(st.session_state.get("tsns_mp_drafts") or {})
    store.pop(key, None)
    st.session_state["tsns_mp_drafts"] = store
    rem = dict(st.session_state.get("tsns_mp_removed") or {})
    rem.pop(key, None)
    st.session_state["tsns_mp_removed"] = rem
    # 仅清档期/选人控件脏值（保留表单字段），下帧从日历重灌
    st.session_state.pop(_book_focus_key(opp), None)
    st.session_state.pop("tsns_mp_pick_staff", None)
    st.session_state.pop(f"tsns_mp_pick_staff_radio_{key}", None)
    for k in list(st.session_state.keys()):
        sk = str(k)
        if sk.startswith(("tsns_mp_seg_", "tsns_mp_book_")):
            st.session_state.pop(k, None)
    st.session_state["_tsns_mp_rehydrate_dates"] = True
    return None
