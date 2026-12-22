"""修改项目 · 人员 Booking 甘特、调整、新增抽屉、Step 2/3。

人员变更写入 session 草稿（tsns_mp_drafts / tsns_mp_removed）；甘特与预算基于草稿。
仅 Step 3「确认修改并保存」且预算通过后，才写回 Staff Calendar（及 Project List / Experience）。
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import streamlit as st

from src import config, enums, ui_common
from src.auth import current_account, current_role, require_admin
from src.booking_diff import booking_within_project
from src.budget import budget_ok, holidays_from_calendar, slot_cost, workdays_between
from src.capacity import check_capacity
from src.data_loader import clear_data_cache, load_all, load_project_list, normalize_opp_code
from src.data_writer import now_stamp
from src.lottery import (
    draw_allowed,
    draw_for_slot,
    is_slot_locked,
    log_draw,
    log_reject,
    mark_project_inactive,
)
from src.recommend import recommend_for_slot
from src.swap_guard import (
    build_personnel_flag,
    detect_and_flag_swap,
    is_swap_locked,
    merge_log_flags,
)
from src.visibility import filter_by_visibility
from src.write_gateway import (
    append_operation_log,
    write_project_experience,
    write_project_list,
    write_staff_calendar,
)

_PROJECT_OCC = {"confirmed", "tentative"}


def _visible_calendar() -> pd.DataFrame:
    return filter_by_visibility(load_all()["calendar"], current_role(), table="staff_calendar")


def _norm_pct(v) -> int:
    try:
        p = int(float(v))
    except (TypeError, ValueError):
        return 100
    return p if p in (50, 100) else 100


def _draft_pct(dft: dict) -> int:
    return _norm_pct(dft.get("allocation_pct") if dft else 100)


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
    store[key] = {no: dict(d) for no, d in drafts.items()}
    st.session_state["tsns_mp_drafts"] = store


def _set_staff_draft(opp, no: str, **fields) -> dict:
    drafts = dict(_drafts(opp))
    cur = dict(drafts.get(no) or {})
    cur.update(fields)
    if "begin" in cur:
        cur["begin"] = _to_date(cur["begin"])
    if "end" in cur:
        cur["end"] = _to_date(cur["end"])
    drafts[no] = cur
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
    if staff_df is None or staff_df.empty:
        return None
    hit = staff_df[staff_df["StaffNo"].astype(str) == str(no)]
    return hit.iloc[0] if not hit.empty else None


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
        if dft.get("begin") is not None:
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
        span = _person_span_pct(dft.get("begin"), dft.get("end"), pct)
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
    cal = load_all()["calendar"]
    key = normalize_opp_code(opp)
    return cal[(cal["Opp_code"] == key) & (cal["occupancy_type"].isin(_PROJECT_OCC))].copy()


def _ensure_drafts(opp, form) -> dict:
    """用 Calendar 现有占用种子草稿。
    未「应用日期」的在项员工（dirty=False）每次从 Calendar 同步起止，避免被项目默认日期污染。
    已不在日历上的非新增草稿会剔除（避免同 Opp 重建/外部补位后 session 残留幽灵行）。
    """
    drafts = dict(_drafts(opp))
    changed = False
    removed = [str(x) for x in _removed(opp)]
    removed_set = set(removed)
    bookings = _project_bookings(opp)
    staff_df = load_all()["staff"]
    booking_nos: set[str] = set()
    if not bookings.empty and "StaffNo" in bookings.columns:
        booking_nos = {str(x) for x in bookings["StaffNo"].astype(str).unique()}

    for no in list(booking_nos):
        if no in removed_set:
            continue
        sub = bookings[bookings["StaffNo"].astype(str) == no]
        b, e = _to_date(sub["work_date"].min()), _to_date(sub["work_date"].max())
        pct_series = sub["allocation_pct"] if "allocation_pct" in sub.columns else None
        pct = 100
        if pct_series is not None and not pct_series.dropna().empty:
            pct = _norm_pct(pct_series.dropna().iloc[0])
        srec = staff_df[staff_df["StaffNo"].astype(str) == no]
        office = srec.iloc[0]["Location"] if not srec.empty else ""
        # 兼容旧草稿键类型
        draft_key = no if no in drafts else next((k for k in drafts if str(k) == no), no)
        if draft_key not in drafts:
            drafts[no] = {
                "office": office,
                "begin": b or form.get("begin"),
                "end": e or form.get("end"),
                "allocation_pct": pct,
                "is_new": False,
                "dirty": False,
            }
            changed = True
        elif not drafts[draft_key].get("is_new") and not drafts[draft_key].get("dirty"):
            cur = dict(drafts[draft_key])
            nb = b or cur.get("begin") or form.get("begin")
            ne = e or cur.get("end") or form.get("end")
            noff = cur.get("office") or office
            npct = cur.get("allocation_pct") or pct
            if (cur.get("begin"), cur.get("end"), cur.get("office"), cur.get("allocation_pct")) != (nb, ne, noff, npct):
                cur["begin"], cur["end"], cur["office"], cur["allocation_pct"] = nb, ne, noff, _norm_pct(npct)
                drafts[draft_key] = cur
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
        no = str(key)
        d = drafts.get(key) or {}
        if d.get("is_new"):
            continue
        if no in booking_nos:
            continue
        drafts.pop(key, None)
        changed = True
        if no in removed_set:
            removed_set.discard(no)

    new_removed = [n for n in removed if n in removed_set and n in booking_nos]
    if new_removed != removed:
        _persist_removed(opp, new_removed)

    if changed:
        _persist_opp_drafts(opp, drafts)
    return _drafts(opp)


def _active_members(opp, form) -> list[str]:
    drafts = _ensure_drafts(opp, form)
    removed = set(_removed(opp))
    return [no for no in drafts.keys() if no not in removed]


def _draft_key(drafts: dict, no: str):
    if no in drafts:
        return no
    return next((k for k in drafts if str(k) == str(no)), None)


def _sync_em_draft_for_gantt(opp, form) -> None:
    """换 EM 下拉后立刻同步甘特草稿（旧 EM→removed，新 EM→is_new；改回则还原）。

    与 do_save 同一套语义；仅 confirmed 可换。用 session 记忆已同步工号，避免每帧重写。
    """
    if str((form or {}).get("occ") or "").strip().lower() != "confirmed":
        return
    key = _opp_key(opp)
    db_em = str((form or {}).get("_db_em_staff_no") or "").strip()
    new_em = str((form or {}).get("em_staff_no") or "").strip()
    if not new_em:
        return
    sync_key = f"tsns_mp_em_synced_{key}"
    prev = str(st.session_state.get(sync_key) or db_em or "").strip()
    if new_em == prev:
        return

    drafts = dict(_ensure_drafts(opp, form))
    rem_set = {str(x) for x in _removed(opp)}
    staff_df = load_all()["staff"]
    changed = False

    # 清掉上一次「临时换入」的 is_new EM（若不是本次所选、也不是库内 EM）
    if prev and prev != new_em and prev != db_em:
        pk = _draft_key(drafts, prev)
        if pk is not None and (drafts.get(pk) or {}).get("is_new"):
            drafts.pop(pk, None)
            rem_set.discard(str(prev))
            changed = True

    if new_em == db_em:
        # 改回原 EM：移出 removed，让 _ensure_drafts 从日历补回
        if db_em and db_em in rem_set:
            rem_set.discard(db_em)
            changed = True
        _persist_removed(opp, [n for n in rem_set])
        _persist_opp_drafts(opp, drafts)
        _ensure_drafts(opp, form)
        st.session_state[sync_key] = new_em
        st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1
        return

    # 新 EM ≠ 库内：旧 EM 标记移除；新 EM 写入草稿
    if db_em and db_em != new_em:
        dk = _draft_key(drafts, db_em)
        if dk is not None:
            if not (drafts.get(dk) or {}).get("is_new"):
                rem_set.add(str(db_em))
            drafts.pop(dk, None)
            changed = True
        else:
            rem_set.add(str(db_em))
            changed = True

    nk = _draft_key(drafts, new_em)
    if nk is None:
        srec = staff_df[staff_df["StaffNo"].astype(str) == str(new_em)]
        office = srec.iloc[0]["Location"] if not srec.empty else ""
        begin = (form or {}).get("begin")
        end = (form or {}).get("end")
        # 默认沿用旧 EM 在日历上的 Booking 区间
        bookings = _project_bookings(opp)
        if db_em and not bookings.empty:
            sub = bookings[bookings["StaffNo"].astype(str) == str(db_em)]
            if not sub.empty:
                begin = _to_date(sub["work_date"].min()) or begin
                end = _to_date(sub["work_date"].max()) or end
        drafts[new_em] = {
            "office": office,
            "begin": begin,
            "end": end,
            "allocation_pct": 100,
            "is_new": True,
            "dirty": True,
        }
        changed = True
    rem_set.discard(str(new_em))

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


def staffing(opp, form):
    _sync_em_draft_for_gantt(opp, form)
    mask = _mask_tentative_identity(form)
    ui_common.section_title(
        "人员 Booking · 甘特图",
        "横轴 = 项目开始前 1 周 ～ 结束后 2 周（草稿超窗则自动扩展）"
        + (" · 意向项目：姓名/工号已脱敏（合伙人）" if mask else ""),
    )
    c1, c2 = st.columns([3, 2])
    if c1.button("+ 新增员工", type="primary", key="tsns_mp_add_staff_btn"):
        st.session_state["tsns_mp_show_add"] = True
        st.rerun()
    if c2.button("删除所选", key="tsns_mp_del_staff_btn"):
        no = st.session_state.get("tsns_mp_pick_staff")
        em_no = str((form or {}).get("em_staff_no") or "").strip()
        if no and em_no and str(no) == em_no:
            st.warning("不可删除 EM。更换 EM 请在上方「项目信息」中修改（confirmed）；tentative 须先转化。")
        elif no:
            drafts = dict(_drafts(opp))
            removed = list(_removed(opp))
            if drafts.get(no, {}).get("is_new"):
                drafts.pop(no, None)
                _persist_opp_drafts(opp, drafts)
            elif no not in removed:
                removed.append(no)
                _persist_removed(opp, removed)
            st.rerun()
    st.caption(
        "绿色 = 本项目占用（草稿）；灰 = 周末/假日。改期 / 新增仅写入 session，确认保存后才落库。"
        " Booking 须在项目期内；应用时仅校验新增工作日产能。"
        + (" 意向项目仅显示 ***，内部仍按真实工号写草稿。" if mask else "")
    )
    _gantt(opp, form, mask_identity=mask)
    _booking_editor(opp, form, mask_identity=mask)
    if st.session_state.get("tsns_mp_show_add"):
        _add_drawer(opp, form, mask_identity=mask)


def _gantt(opp, form, *, mask_identity: bool = False):
    drafts = _ensure_drafts(opp, form)
    members = _active_members(opp, form)
    staff_df = load_all()["staff"]
    cal = _visible_calendar()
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

    # 预取各员工在展示窗内的日历占用
    day0, day1 = pd.Timestamp(start), pd.Timestamp(finish)
    cal_win = cal[
        (cal["StaffNo"].isin(members))
        & (cal["work_date"] >= day0)
        & (cal["work_date"] <= day1)
    ]

    labels = {}
    for i, no in enumerate(members, 1):
        if mask_identity:
            labels[no] = f"员工#{i} · ***"
        else:
            srec = staff_df[staff_df["StaffNo"] == no]
            name = srec.iloc[0]["Staff"] if not srec.empty else no
            labels[no] = f"{name}（{no}）"
    cur_pick = st.session_state.get("tsns_mp_pick_staff")
    if cur_pick not in members:
        cur_pick = members[0]
    pick = st.radio(
        "选择员工（甘特图同步高亮）",
        members,
        index=members.index(cur_pick),
        format_func=lambda no: labels.get(no, no),
        horizontal=True,
        key=f"tsns_mp_pick_staff_radio_{_opp_key(opp)}",
    )
    st.session_state.tsns_mp_pick_staff = pick

    rows = []
    for i, no in enumerate(members, 1):
        srec = staff_df[staff_df["StaffNo"] == no]
        srec = srec.iloc[0] if not srec.empty else None
        dft = drafts[no]
        db, de = _to_date(dft["begin"]), _to_date(dft["end"])
        sub = cal_win[cal_win["StaffNo"] == no]
        cells = []  # list of (cls, txt)
        for d in days:
            ts = pd.Timestamp(d)
            if d.weekday() >= 5 or d in holidays:
                cells.append(("wknd", ""))
                continue
            pct = _draft_pct(dft)
            # 本项目：草稿区间按占用%着色；区间外同 Opp 视为将释放
            if db and de and db <= d <= de:
                cls = "booked100" if pct == 100 else "booked50"
                cells.append((cls, f"{pct}"))
                continue
            day_rows = sub[sub["work_date"] == ts]
            painted = False
            if not day_rows.empty:
                for _, r0 in day_rows.iterrows():
                    ot = _cell_str(r0.get("occupancy_type"))
                    ref = _cell_str(r0.get("occupancy_ref"))
                    row_opp = normalize_opp_code(r0.get("Opp_code"))
                    same_opp = (row_opp == opp_key) if row_opp is not None and not pd.isna(row_opp) else False
                    rp = _norm_pct(r0.get("allocation_pct"))
                    if ot and ot not in ("weekend", "holiday"):
                        if same_opp and ot in _PROJECT_OCC:
                            # 草稿未覆盖的日子：预览为空闲（保存时释放）
                            continue
                        if ot == "leave":
                            cells.append(("leave", f"L{int(rp)}" if rp else (ref or "L")[:2]))
                            painted = True
                            break
                        if ot == "training":
                            cells.append(("training", f"T{int(rp)}" if rp else (ref or "T")[:2]))
                            painted = True
                            break
                        cells.append(("other", f"{(ref or ot)[:1] or 'O'}{int(rp) if rp else ''}"))
                        painted = True
                        break
            if painted:
                continue
            if d < begin or d > end:
                cells.append(("out", ""))
            else:
                cells.append(("free", ""))
        disp_name = f"员工#{i}" if mask_identity else (srec["Staff"] if srec is not None else no)
        rows.append({
            "StaffNo": no,
            "name": disp_name,
            "grade": _cell_str(srec["Grade"]) if srec is not None else "",
            "ofs": _cell_str(dft.get("office")) or (_cell_str(srec["Location"]) if srec is not None else ""),
            "pct": _draft_pct(dft),
            "cells": cells,
            "begin": db,
            "end": de,
        })

    th = "".join(
        f"<th>{d.strftime('%d/%m')}<br/>{['一','二','三','四','五','六','日'][d.weekday()]}</th>"
        for d in days
    )
    body = ""
    for r in rows:
        rng = ""
        if r["begin"] and r["end"]:
            rng = f"{r['begin'].strftime('%d/%m')}–{r['end'].strftime('%d/%m')}"
        meta = " · ".join(x for x in [r["ofs"], r["grade"], f"{r.get('pct', 100)}%"] if x)
        cells_html = "".join(f'<td class="gc {cls}">{txt}</td>' for cls, txt in r["cells"])
        row_cls = "sel" if r["StaffNo"] == pick else ""
        name_html = f'<b>{r["name"]}</b>' + ("<br/><span class='ss'>***</span>" if mask_identity else "")
        body += (
            f'<tr class="{row_cls}"><td class="sc">{name_html}<br/>'
            f'<span class="ss">{meta}</span><br/><span class="ss">{rng}</span></td>'
            f"{cells_html}</tr>"
        )
    st.markdown(f"""
    <style>
    .gantt{{border-collapse:collapse;font-size:0.62rem;width:max-content;min-width:100%;table-layout:fixed}}
    .gantt th,.gantt td{{border:1px solid #e2e5ee;padding:2px;text-align:center}}
    .gantt th{{background:#f0f1f5;color:#11233b}}
    .gantt th.sc,.gantt td.sc{{width:96px;max-width:96px;min-width:96px;text-align:left;background:#fff;
        white-space:normal;word-break:break-word;padding:3px 4px;vertical-align:middle}}
    .gantt tr.sel td.sc{{background:#eef0ff;outline:2px solid #364add}}
    .gantt th:not(.sc),.gantt td.gc{{width:32px;min-width:32px;max-width:32px}}
    .gantt th:not(.sc){{font-size:0.55rem;line-height:1.15;padding:2px 1px}}
    .gantt .ss{{color:#6b7280;font-size:0.55rem;line-height:1.2}}
    .gc{{height:20px;font-size:0.55rem;font-weight:700}}
    .gc.booked100{{background:#00c853;color:#fff}}
    .gc.booked50{{background:#69f0ae;color:#11233b}}
    .gc.other{{background:#00bcd4;color:#fff}}
    .gc.leave{{background:#ffc107;color:#11233b}}
    .gc.training{{background:#ff9800;color:#fff}}
    .gc.wknd{{background:#969696}}
    .gc.free{{background:#fff}}
    .gc.out{{background:#f0f1f5}}
    </style>
    <div style="overflow-x:auto"><table class="gantt"><thead><tr><th class="sc">员工</th>{th}</tr></thead>
    <tbody>{body}</tbody></table></div>""", unsafe_allow_html=True)
    ui_common.legend([
        ("#00c853", "本项目 100%"), ("#69f0ae", "本项目 50%"), ("#00bcd4", "其他项目占用"),
        ("#ffc107", "leave"), ("#ff9800", "training"),
        ("#969696", "周末 / 假日"), ("#fff", "空闲"), ("#f0f1f5", "项目期外"),
    ])
    st.caption("格子内数字为本项目草稿占用%（50/100）；左侧员工信息亦显示占用%。")


def _booking_editor(opp, form, *, mask_identity: bool = False):
    ui_common.section_title("调整所选员工 Booking 日期")
    st.caption("日期默认=该员工本项目原 booking；点「应用日期」写入草稿并刷新甘特。")
    no = st.session_state.get("tsns_mp_pick_staff")
    members = _active_members(opp, form)
    if not no or no not in members:
        return
    staff_df = load_all()["staff"]
    srec = staff_df[staff_df["StaffNo"] == no]
    srec = srec.iloc[0] if not srec.empty else None
    drafts = _ensure_drafts(opp, form)
    d = drafts.get(no)
    if not d:
        return
    seq = members.index(no) + 1 if no in members else 0

    begin_key = f"tsns_mp_book_begin_{no}"
    end_key = f"tsns_mp_book_end_{no}"
    office_key = f"tsns_mp_book_office_{no}"
    pct_key = f"tsns_mp_book_pct_{no}"
    sync_key = f"tsns_mp_book_sync_{_opp_key(opp)}_{no}"
    err = st.session_state.pop("tsns_mp_book_apply_err", None)
    if err:
        st.error(err)
    elif st.session_state.pop("tsns_mp_book_apply_ok", None):
        st.success("草稿已更新，甘特已按新区间刷新。")

    # 控件初始值与草稿对齐（草稿来自 Calendar 或上次应用）
    sync_token = (d.get("begin"), d.get("end"), d.get("office"), d.get("allocation_pct"), bool(d.get("dirty")))
    if st.session_state.get(sync_key) != sync_token:
        st.session_state[begin_key] = d["begin"]
        st.session_state[end_key] = d["end"]
        off = d.get("office") or ""
        allowed_offices = [""] + list(enums.LOCATIONS)
        st.session_state[office_key] = off if off in allowed_offices else ""
        st.session_state[pct_key] = _draft_pct(d)
        st.session_state[sync_key] = sync_token

    def _on_apply_dates():
        b = _to_date(st.session_state.get(begin_key))
        e = _to_date(st.session_state.get(end_key))
        ok_rng, why = booking_within_project(b, e, form.get("begin"), form.get("end"))
        if not ok_rng:
            st.session_state["tsns_mp_book_apply_err"] = why
            return
        office = st.session_state.get(office_key) or d.get("office") or ""
        pct = _norm_pct(st.session_state.get(pct_key))
        holidays = holidays_from_calendar()
        occ = str(form.get("occ") or "confirmed").strip().lower()
        # 应用草稿时整段验产能（与 Step3 写库闸一致）；最终仍以保存时最新日历为准
        clear_data_cache()
        cal = load_all()["calendar"]
        excl = str(normalize_opp_code(opp) or opp)
        cap = check_capacity(no, b, e, occ, pct, cal=cal, holidays=holidays, exclude_opp=excl)
        if not cap.ok:
            st.session_state["tsns_mp_book_apply_err"] = (
                f"产能不足：{cap.reasons[0] if cap.reasons else '区间不可订'}"
            )
            return
        _set_staff_draft(opp, no, begin=b, end=e, office=office, allocation_pct=pct, dirty=True)
        st.session_state[sync_key] = (b, e, office, pct, True)
        st.session_state["tsns_mp_book_apply_ok"] = True
        st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    if mask_identity:
        staff_val = f"员工#{seq} · ***"
    else:
        staff_val = f"{srec['Staff']} ({no})" if srec is not None else no
    c1.text_input(
        "当前员工",
        value=staff_val,
        disabled=True,
        key=f"tsns_mp_book_staff_{no}",
    )
    c2.selectbox("Office", [""] + enums.LOCATIONS, key=office_key)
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


def _add_filters_row(form):
    """新增抽屉共用筛选行。返回 (grade, offices, pct, begin, end, sectors, directions, clients)。"""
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
    b = c4.date_input("Booking 开始", value=form["begin"], key="tsns_mp_add_begin")
    e = c5.date_input("Booking 结束", value=form["end"], key="tsns_mp_add_end")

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
    return g, offices, add_pct, b, e, sectors, directions, clients


def _commit_new_draft(opp, no, *, office, begin, end, pct) -> None:
    _set_staff_draft(
        opp, no,
        office=office, begin=begin, end=end, allocation_pct=pct, is_new=True, dirty=True,
    )
    removed = list(_removed(opp))
    if no in removed:
        removed.remove(no)
        _persist_removed(opp, removed)
    st.session_state.pop("tsns_mp_add_draw", None)
    st.session_state["tsns_mp_show_add"] = False
    st.session_state.tsns_mp_pick_staff = no
    st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1


def _add_drawer_admin(opp, form) -> None:
    """管理员：available 列表点选加入草稿（不抽签）；产能已在推荐池内校验。"""
    ui_common.section_title(
        "新增员工 · 管理员指定",
        "从可订名单直接选择 · 不走抽签 · 保存时仍做预算校验",
    )
    g, offices, add_pct, b, e, sectors, directions, clients = _add_filters_row(form)
    occ = form.get("occ") or "confirmed"
    active = {str(x) for x in _active_members(opp, form)}
    st.caption("列表 = 筛选条件下产能可订员工（已排除本项目在项人）。点选后加入草稿。")

    if e < b:
        st.error("结束日期须 ≥ 开始日期。")
        return
    ok_book, why_book = booking_within_project(b, e, form.get("begin"), form.get("end"))
    if not ok_book:
        st.error(why_book)
        return

    pool = recommend_for_slot(
        g, offices, b, e, sectors, directions, clients,
        occupancy_type=occ, required_pct=add_pct,
    )
    if not pool.empty and active:
        pool = pool[~pool["StaffNo"].astype(str).isin(active)].reset_index(drop=True)
    if pool.empty:
        st.warning("当前条件下无可用员工。")
        return

    show = pool[["Staff", "StaffNo", "Grade", "Location", "score"]].copy()
    show = show.rename(columns={"score": "得分"})
    st.dataframe(show, use_container_width=True, hide_index=True, height=min(360, 40 + 28 * len(show)))

    nos = [str(x) for x in pool["StaffNo"].tolist()]
    labels = {
        str(r["StaffNo"]): f"{r.get('Staff') or ''} · {r['StaffNo']} · {r.get('Grade') or ''} · {r.get('Location') or ''}"
        for _, r in pool.iterrows()
    }
    pick = st.selectbox(
        "指定员工 *",
        nos,
        format_func=lambda no: labels.get(no, no),
        key="tsns_mp_add_admin_pick",
    )
    if st.button("加入草稿", type="primary", key="tsns_mp_add_admin_commit"):
        no = str(pick)
        hit = pool[pool["StaffNo"].astype(str) == no]
        loc = str(hit.iloc[0].get("Location") or "") if not hit.empty else ""
        _commit_new_draft(opp, no, office=loc, begin=b, end=e, pct=add_pct)
        st.success(f"已加入草稿：{labels.get(no, no)}（尚未写入 Calendar；Step 3 预算通过后保存）。")
        st.rerun()


def _add_drawer_partner(opp, form, *, mask_identity: bool = False) -> None:
    """合伙人：加权抽签 + 接受/拒绝。"""
    ui_common.section_title(
        "新增员工 · 加权抽签",
        f"每坑位仅一次抽签（刷新不可重抽）· 拒绝 {config.MAX_REJECT} 次锁死 · 同新建 Step 3",
    )
    g, offices, add_pct, b, e, sectors, directions, clients = _add_filters_row(form)
    st.caption("抽签权重 = √max(score,2)（高分优先，新人地板=2）。Office 空=不限。")

    opp_s = _opp_key(opp)
    slot_idx = 1000 + len(_active_members(opp, form))
    draw = st.session_state.get("tsns_mp_add_draw")
    occ = form.get("occ") or "confirmed"
    active = {str(x) for x in _active_members(opp, form)}

    if is_slot_locked(opp_s, slot_idx):
        st.error(f"本新增坑位已拒绝满 {config.MAX_REJECT} 次，已锁死。请管理员 unlock。")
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
            no = str(draw["StaffNo"])
            if e < b:
                st.error("结束日期须 ≥ 开始日期。")
            else:
                staff_idx = load_all()["staff"].set_index("StaffNo")
                loc = staff_idx.loc[no]["Location"] if no in staff_idx.index else draw.get("Location") or ""
                _commit_new_draft(opp, no, office=loc, begin=b, end=e, pct=add_pct)
                st.success(f"已加入草稿：{no}（尚未写入 Calendar）。")
                st.rerun()
        if a2.button("拒绝", key="tsns_mp_add_reject"):
            log_reject(
                opp_code=opp_s,
                slot_idx=slot_idx,
                staff_no=str(draw["StaffNo"]),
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
                    ban = set(active)
                    em_ban = str((form or {}).get("em_staff_no") or "").strip()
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
                        log_draw(
                            opp_code=opp_s,
                            slot_idx=slot_idx,
                            staff_no=str(hit["StaffNo"]),
                            staff_name=str(hit.get("Staff") or ""),
                            operator=current_account(),
                            role=current_role(),
                        )
                        st.session_state["tsns_mp_add_draw"] = {
                            "StaffNo": str(hit["StaffNo"]),
                            "Staff": str(hit.get("Staff") or ""),
                            "Chinese": str(hit.get("Chinese") or ""),
                            "Grade": str(hit.get("Grade") or ""),
                            "Location": str(hit.get("Location") or ""),
                            "score": hit.get("score"),
                        }
                        st.rerun()


def _add_drawer(opp, form, *, mask_identity: bool = False):
    with st.container(border=True):
        if require_admin():
            _add_drawer_admin(opp, form)
        else:
            _add_drawer_partner(opp, form, mask_identity=mask_identity)
        if st.button("关闭", use_container_width=True, key="tsns_mp_add_close"):
            st.session_state["tsns_mp_show_add"] = False
            st.session_state.pop("tsns_mp_add_draw", None)
            st.rerun()


def step2():
    ui_common.step_heading("Step 2 · 预算校验")
    st.caption("基于 Step 1 session 草稿计算；超预算仅警告。确认保存前须预算通过才会写 Calendar。")
    opp = st.session_state.tsns_mp_selected_opp
    form = st.session_state.tsns_mp_form.get(str(opp), {}) or st.session_state.tsns_mp_form.get(_opp_key(opp), {})
    if not form:
        st.info("请先在 Step 1 选择项目。")
        return

    mask = _mask_tentative_identity(form)
    staff_df = load_all()["staff"]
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
        # 已发生：原区间内截至今天的工作日
        e_cut = min(e0, date.today()) if e0 else date.today()
        pct = _draft_pct(dft)
        if b0 and e_cut >= b0:
            wd = workdays_between(b0, e_cut, holidays)
            cost = slot_cost(
                rec["Grade"], rec.get("CN_HK", "CN"), b0, e_cut, frr, holidays, allocation_pct=pct,
            )
        else:
            wd, cost = 0, 0.0
        total += cost
        rows.append({
            "类别": "已发生（删除）",
            "员工": "***" if mask else rec["Staff"],
            "StaffNo": "***" if mask else no,
            "Grade": _cell_str(rec.get("Grade")), "OFS": _cell_str(rec.get("Location")),
            "占用%": pct, "说明": "原 booking 截至今天", "工作日": wd, "成本": round(cost),
        })

    for no in _active_members(opp, form):
        rec = staff_df[staff_df["StaffNo"] == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        dft = drafts[no]
        db, de = _to_date(dft["begin"]), _to_date(dft["end"])
        if not db or not de:
            continue
        pct = _draft_pct(dft)
        wd = workdays_between(db, de, holidays)
        cost = slot_cost(
            rec["Grade"], rec.get("CN_HK", "CN"), db, de, frr, holidays, allocation_pct=pct,
        )
        total += cost
        tag = "新增（草稿）" if dft.get("is_new") else "在项（草稿）"
        ofs = _cell_str(dft.get("office")) or _cell_str(rec.get("Location"))
        rows.append({
            "类别": tag,
            "员工": "***" if mask else rec["Staff"],
            "StaffNo": "***" if mask else no,
            "Grade": _cell_str(rec.get("Grade")), "OFS": ofs, "占用%": pct,
            "说明": f"{db.strftime('%d/%m/%Y')}–{de.strftime('%d/%m/%Y')}",
            "工作日": wd, "成本": round(cost),
        })

    budget = float(form.get("budget", 0))
    remain = budget - total
    ok = budget_ok(total, budget)
    if ok:
        ui_common.alert("success", "预算校验通过", "精确总成本未超过修改后预算，可进入确认修改并保存。")
    else:
        ui_common.alert(
            "warning", "预算不足",
            f"精确总成本超出预算 ¥ {-remain:,.0f}。请返回调整；未通过时 Step 3 不会写入 Calendar。",
        )
    ui_common.metrics(
        [{"label": "修改后预算", "value": f"¥ {budget:,.0f}", "sub": f"FRR = {frr}"},
         {"label": "精确总成本（草稿）", "value": f"¥ {total:,.0f}", "sub": "含已发生 + 在项/新增"},
         {"label": "剩余 / 超出", "value": f"¥ {remain:,.0f}", "sub": ""}],
        over_idx=set() if ok else {1, 2},
    )
    if rows:
        show = pd.DataFrame(rows)
        cols = [c for c in ["类别", "员工", "StaffNo", "Grade", "OFS", "占用%", "说明", "工作日", "成本"] if c in show.columns]
        st.dataframe(show[cols], use_container_width=True, hide_index=True)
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
    staff_df = load_all()["staff"]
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
    """预算通过后落库。成功返回 None，失败返回错误信息。"""
    if not st.session_state.get("tsns_mp_budget_ok"):
        return "预算未通过，已阻止写入 Calendar。请返回调整人员或预算。"

    key = normalize_opp_code(opp)
    pl0 = load_project_list()
    is_admin = require_admin()
    if "status" in pl0.columns:
        hit = pl0[pl0["Opp_code"].astype(str) == str(key)]
        if (
            not hit.empty
            and str(hit.iloc[0].get("status") or "").strip().lower() == "inactive"
            and not is_admin
        ):
            return "项目已锁定（inactive），已阻止写入。请先由管理员解锁。"
    if is_swap_locked(opp) and not is_admin:
        return "疑似换人已锁定整项目，已阻止写入。请先由管理员解锁。"
    drafts = _ensure_drafts(opp, form)
    removed = set(str(x) for x in _removed(opp))
    active = [str(x) for x in _active_members(opp, form)]
    staff_df = load_all()["staff"]
    holidays = holidays_from_calendar()
    stamp = now_stamp()
    occ = form.get("occ") or "confirmed"
    name = form.get("name") or ""
    who = current_account() or ""
    role = current_role() or ""

    # EM：tentative 禁止改；confirmed 换人则日历同步 + 硬锁
    old_em_no = ""
    pl_peek = load_project_list()
    m_peek = pl_peek["Opp_code"].map(normalize_opp_code).astype(str) == str(key)
    if m_peek.any() and "EM_StaffNo" in pl_peek.columns:
        old_em_no = str(pl_peek.loc[m_peek, "EM_StaffNo"].iloc[0] or "").strip()
    if not old_em_no:
        old_em_no = str(form.get("_db_em_staff_no") or "").strip()
    new_em_no = str(form.get("em_staff_no") or "").strip()
    occ_l = str(occ).strip().lower()
    if occ_l == "tentative" and new_em_no and old_em_no and new_em_no != old_em_no:
        return "意向项目不可更换 EM。请先转化为 confirmed 后再指定。"
    em_changed = bool(old_em_no and new_em_no and old_em_no != new_em_no)

    # 换 EM：旧 EM 移出草稿、新 EM 写入草稿（占产能）
    if em_changed and occ_l == "confirmed":
        drafts = dict(drafts)
        removed = set(removed)
        if old_em_no in drafts and not (drafts.get(old_em_no) or {}).get("is_new"):
            removed.add(old_em_no)
        drafts.pop(old_em_no, None)
        if new_em_no not in drafts:
            srec = staff_df[staff_df["StaffNo"].astype(str) == str(new_em_no)]
            office = srec.iloc[0]["Location"] if not srec.empty else ""
            drafts[new_em_no] = {
                "office": office,
                "begin": form.get("begin"),
                "end": form.get("end"),
                "allocation_pct": 100,
                "is_new": True,
                "dirty": True,
            }
        removed.discard(new_em_no)
        _persist_opp_drafts(opp, drafts)
        rem_store = dict(st.session_state.get("tsns_mp_removed") or {})
        rem_store[str(key)] = list(removed)
        st.session_state["tsns_mp_removed"] = rem_store
        active = [str(x) for x in drafts.keys() if str(x) not in removed]
        if new_em_no not in active:
            active.append(new_em_no)

    # 确保当前 EM 始终在 active（占日历）
    if new_em_no and new_em_no not in active:
        drafts = dict(drafts)
        srec = staff_df[staff_df["StaffNo"].astype(str) == str(new_em_no)]
        office = srec.iloc[0]["Location"] if not srec.empty else ""
        drafts[new_em_no] = drafts.get(new_em_no) or {
            "office": office,
            "begin": form.get("begin"),
            "end": form.get("end"),
            "allocation_pct": 100,
            "is_new": True,
            "dirty": True,
        }
        _persist_opp_drafts(opp, drafts)
        active = list(active) + [new_em_no]

    adding = [no for no in active if (drafts.get(no) or {}).get("is_new")]
    releasing = [no for no in removed if not (drafts.get(no) or {}).get("is_new")]

    # --- 写库前：拉最新日历，全员整段统一验产能（通过才继续写） ---
    clear_data_cache()
    cal = load_all()["calendar"].copy()
    if not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])

    old_spans: dict[str, tuple] = {}
    old_pcts: dict[str, int] = {}
    cal_mask0 = (cal["Opp_code"].map(normalize_opp_code).astype(str) == str(key)) & (
        cal["occupancy_type"].isin(_PROJECT_OCC)
    )
    if cal_mask0.any():
        for no, sub in cal.loc[cal_mask0].groupby(cal.loc[cal_mask0, "StaffNo"].astype(str)):
            old_spans[str(no)] = (
                _to_date(sub["work_date"].min()),
                _to_date(sub["work_date"].max()),
            )
            if "allocation_pct" in sub.columns and sub["allocation_pct"].notna().any():
                old_pcts[str(no)] = _norm_pct(sub["allocation_pct"].dropna().iloc[0])
            else:
                old_pcts[str(no)] = 100

    mask_id = _mask_tentative_identity(form)
    for i, no in enumerate(active):
        dft = drafts.get(no) or {}
        db, de = _to_date(dft.get("begin")), _to_date(dft.get("end"))
        if not db or not de:
            continue
        ok_rng, why = booking_within_project(db, de, form.get("begin"), form.get("end"))
        if not ok_rng:
            return f"Booking 越界，阻止保存：{no} · {why}"
        pct = _draft_pct(dft)
        # 排除本 Opp 旧占用后，按草稿起止+% 整段验（含改占比、改期、新增）
        cap = check_capacity(
            no, db, de, occ, pct, cal=cal, holidays=holidays, exclude_opp=str(key),
        )
        if not cap.ok:
            label = f"员工#{i + 1}" if mask_id else f"{no}"
            if not mask_id:
                hit = staff_df[staff_df["StaffNo"].astype(str) == str(no)]
                if not hit.empty:
                    label = f"{hit.iloc[0].get('Staff') or no}({no})"
            return (
                f"产能不足，阻止保存：{label} · {pct}% · {occ} · "
                f"{cap.reasons[0] if cap.reasons else '区间内不可订'}"
            )

    # --- Project List（产能已通过） ---
    pl = load_project_list()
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
        pl.loc[mask, "EP_StaffNo"] = form.get("ep_staff_no") or ""
        pl.loc[mask, "EM_StaffNo"] = form.get("em_staff_no") or ""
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
        pl.loc[mask, "updated_by"] = who
        write_project_list(
            pl,
            action_type="modify",
            source="ui",
            opp_code=str(key),
            summary="",
            level="P1",
            skip_log=True,
        )

    # --- Staff Calendar：清掉本 Opp 全部项目占用，再按草稿重写 ---
    cal_mask = (cal["Opp_code"].map(normalize_opp_code).astype(str) == str(key)) & (
        cal["occupancy_type"].isin(_PROJECT_OCC)
    )
    # 被清掉的行：仅当该日再无其它占用时补回空闲模板
    cleared = cal.loc[cal_mask, ["StaffNo", "work_date", "staff_name"]].copy()
    cal = cal.loc[~cal_mask].copy()

    # 已有占用键（StaffNo, work_date），避免逐行 .any() 扫全表
    occupied = set(
        zip(
            cal["StaffNo"].astype(str),
            pd.to_datetime(cal["work_date"]),
        )
    ) if not cal.empty else set()
    free_rows = []
    for _, r in cleared.iterrows():
        no, wd = str(r["StaffNo"]), pd.Timestamp(r["work_date"])
        if (no, wd) not in occupied:
            free_rows.append({
                "staff_name": r["staff_name"], "StaffNo": no, "work_date": wd,
                "day_type": "workday", "occupancy_type": None, "occupancy_ref": None,
                "Opp_code": None, "allocation_pct": None, "is_bookable": True, "last_updated": stamp,
            })
            occupied.add((no, wd))
    if free_rows:
        cal = pd.concat([cal, pd.DataFrame(free_rows)], ignore_index=True)
        cal["work_date"] = pd.to_datetime(cal["work_date"])

    # 先收集全部新占用行，再一次性去掉同人同日的空闲/本 Opp 旧行（避免按天反复过滤全表）
    new_rows = []
    for no in active:
        dft = drafts[no]
        db, de = _to_date(dft["begin"]), _to_date(dft["end"])
        if not db or not de:
            continue
        rec = staff_df[staff_df["StaffNo"] == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        pct = _draft_pct(dft)
        cur = db
        while cur <= de:
            if cur.weekday() < 5 and cur not in holidays:
                new_rows.append({
                    "staff_name": rec["Staff"], "StaffNo": no, "work_date": pd.Timestamp(cur),
                    "day_type": "workday", "occupancy_type": occ, "occupancy_ref": name,
                    "Opp_code": key, "allocation_pct": pct,
                    "is_bookable": False, "last_updated": stamp,
                })
            cur += timedelta(days=1)
    if new_rows:
        new_df = pd.DataFrame(new_rows)
        write_keys = pd.MultiIndex.from_arrays([
            new_df["StaffNo"].astype(str),
            pd.to_datetime(new_df["work_date"]),
        ])
        cal_keys = pd.MultiIndex.from_arrays([
            cal["StaffNo"].astype(str),
            pd.to_datetime(cal["work_date"]),
        ])
        in_write = cal_keys.isin(write_keys)
        ot = cal["occupancy_type"]
        is_free = (
            ot.isna()
            | (ot.astype(str).str.strip() == "")
            | (ot.astype(str).str.lower().isin(["nan", "none", "<na>"]))
        )
        is_same_opp = (
            cal["Opp_code"].map(normalize_opp_code).astype(str) == str(key)
        ) & (cal["occupancy_type"].isin(_PROJECT_OCC))
        cal = cal.loc[~(in_write & (is_free | is_same_opp))].copy()
        cal = pd.concat([cal, new_df], ignore_index=True)
        cal["work_date"] = pd.to_datetime(cal["work_date"])

    # 日志：人名 + 日期区间 + 占用%
    name_by_no = {}
    for no in list(active) + list(removed):
        hit = staff_df[staff_df["StaffNo"] == no]
        if not hit.empty:
            name_by_no[no] = str(hit.iloc[0]["Staff"])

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

    write_staff_calendar(
        cal,
        action_type="modify",
        source="ui",
        opp_code=str(key),
        staff_no=nos_txt,
        summary="",
        level="P1",
        skip_log=True,
    )

    # --- 合并汇总：与 Step3「人员变更摘要」同文案（日志不含无改动的「改期/保留」） ---
    parts = []
    if em_changed and occ_l == "confirmed":
        old_nm = name_by_no.get(old_em_no) or old_em_no
        new_nm = name_by_no.get(new_em_no) or str(form.get("em") or new_em_no)
        if old_em_no not in name_by_no:
            oh = staff_df[staff_df["StaffNo"].astype(str) == str(old_em_no)]
            if not oh.empty:
                old_nm = str(oh.iloc[0].get("Staff") or old_em_no)
        if new_em_no not in name_by_no:
            nh = staff_df[staff_df["StaffNo"].astype(str) == str(new_em_no)]
            if not nh.empty:
                new_nm = str(nh.iloc[0].get("Staff") or new_em_no)
        parts.append(f"改EM {old_nm}({old_em_no})→{new_nm}({new_em_no})")

    skip_em = set()
    if em_changed:
        if new_em_no:
            skip_em.add(str(new_em_no))
        if old_em_no:
            skip_em.add(str(old_em_no))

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

    # 项目信息字段变更
    parts.extend(_project_info_change_bits(old_pl_row, form))

    change_txt = " · ".join(parts) if parts else "（无实质变更）"
    # 结构化人事加减（供 swap 窗口扫描；不含本次换 EM 的工号，避免与 em_change 混信号）
    pers_add = [str(n) for n in adding if str(n) not in skip_em]
    pers_rel = [str(n) for n in releasing if str(n) not in skip_em]
    log_flags = merge_log_flags(
        build_personnel_flag(pers_add, pers_rel),
        "em_change" if em_changed else "",
    )
    append_operation_log(
        operator=who, role=role, source="ui", action_type="modify",
        opp_code=str(key), staff_no=nos_txt, target_table="project_list",
        target_key=str(key),
        summary=f"修改 · {name} · {occ} · {change_txt}",
        flags=log_flags,
        level="P1",
    )

    # admin 修改页绝对权：增删不触发疑似换人锁；partner 仍检测
    # 换 EM：专用硬锁（即便 admin 也写审计；admin 不锁 inactive——与 swap 一致仅 partner 锁）
    if em_changed and occ_l == "confirmed":
        from src.em_rules import flag_em_change_lock
        old_nm = ""
        new_nm = str(form.get("em") or "")
        oh = staff_df[staff_df["StaffNo"].astype(str) == str(old_em_no)]
        if not oh.empty:
            old_nm = str(oh.iloc[0].get("Staff") or "")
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
            # 使用模块顶部 import 的 append_operation_log（勿在此再 from，否则整函数变局部变量）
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

    # confirmed 优先：本项目确认占用的人，从其它 tentative 让出并补位
    if str(occ).strip().lower() == "confirmed" and active:
        from src.convert import release_tentatives_for_confirmed_staff
        bf = release_tentatives_for_confirmed_staff(list(active), exclude_opp=str(key))
        if bf:
            st.caption(f"其它意向补位：{bf}")

    # --- Project Experience ---
    # tentative：不写经历；若历史误写过则清除该 Opp 行
    # confirmed：删旧本 Opp 成员，按草稿重写
    exp = load_all()["experience"].copy()
    exp_opp = exp["Opp_code"].map(normalize_opp_code) if "Opp_code" in exp.columns and not exp.empty else pd.Series(dtype=object)
    had_exp = bool(len(exp)) and (exp_opp == key).any() if len(exp_opp) else False
    exp = exp[exp_opp != key].copy() if len(exp_opp) else exp

    if str(occ).strip().lower() == "tentative":
        if had_exp:
            write_project_experience(
                exp,
                action_type="modify",
                source="ui",
                opp_code=str(key),
                staff_no=nos_txt,
                summary="",
                level="P1",
                skip_log=True,
            )
    else:
        new_exp = []
        for no in active:
            rec = staff_df[staff_df["StaffNo"] == no]
            if rec.empty:
                continue
            rec = rec.iloc[0]
            role = "EM" if str(no) == str(new_em_no) else "Member"
            new_exp.append({
                "Staff": rec["Staff"], "StaffNo": no, "Project_Role": role,
                "Engagement name": name, "Opp_code": key,
                "EP": form.get("ep", ""), "EM": form.get("em", ""),
                "Project_direction": form.get("direction", ""),
                "Client_type": form.get("client", ""), "Sector": form.get("sector", ""),
            })
        if new_exp:
            exp = pd.concat([exp, pd.DataFrame(new_exp)], ignore_index=True)
        exp_names = "、".join(name_by_no[n] for n in active if n in name_by_no) or "（无成员）"
        write_project_experience(
            exp,
            action_type="modify",
            source="ui",
            opp_code=str(key),
            staff_no=nos_txt,
            summary="",
            level="P1",
            skip_log=True,
        )

    clear_data_cache()
    # 清本项目草稿（顶层重写，保证持久）
    key = _opp_key(opp)
    store = dict(st.session_state.get("tsns_mp_drafts") or {})
    store.pop(key, None)
    st.session_state["tsns_mp_drafts"] = store
    rem = dict(st.session_state.get("tsns_mp_removed") or {})
    rem.pop(key, None)
    st.session_state["tsns_mp_removed"] = rem
    return None
