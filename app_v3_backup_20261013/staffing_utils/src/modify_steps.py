"""修改项目 · 人员 Booking 甘特、调整、新增抽屉、Step 2/3。

人员变更写入 session 草稿（tsns_mp_drafts / tsns_mp_removed）；甘特与预算基于草稿。
仅 Step 3「确认修改并保存」且预算通过后，才写回 Staff Calendar（及 Project List / Experience）。
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import streamlit as st

from src import enums, ui_common
from src.budget import budget_ok, holidays_from_calendar, slot_cost, workdays_between
from src.data_loader import clear_data_cache, load_all, load_project_list, normalize_opp_code
from src.data_writer import now_stamp, save_project_experience, save_project_list, save_staff_calendar
from src.recommend import recommend_for_slot

_PROJECT_OCC = {"engagement", "opportunity", "opportunity_tentative"}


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
    cal = load_all()["calendar"]
    key = normalize_opp_code(opp)
    return cal[(cal["Opp_code"] == key) & (cal["occupancy_type"].isin(_PROJECT_OCC))].copy()


def _ensure_drafts(opp, form) -> dict:
    """用 Calendar 现有占用种子草稿。
    未「应用日期」的在项员工（dirty=False）每次从 Calendar 同步起止，避免被项目默认日期污染。
    """
    drafts = dict(_drafts(opp))
    changed = False
    removed = set(_removed(opp))
    bookings = _project_bookings(opp)
    staff_df = load_all()["staff"]
    for no in bookings["StaffNo"].unique():
        if no in removed:
            continue
        sub = bookings[bookings["StaffNo"] == no]
        b, e = _to_date(sub["work_date"].min()), _to_date(sub["work_date"].max())
        srec = staff_df[staff_df["StaffNo"] == no]
        office = srec.iloc[0]["Location"] if not srec.empty else ""
        if no not in drafts:
            drafts[no] = {
                "office": office,
                "begin": b or form.get("begin"),
                "end": e or form.get("end"),
                "is_new": False,
                "dirty": False,
            }
            changed = True
        elif not drafts[no].get("is_new") and not drafts[no].get("dirty"):
            cur = dict(drafts[no])
            nb = b or cur.get("begin") or form.get("begin")
            ne = e or cur.get("end") or form.get("end")
            noff = cur.get("office") or office
            if (cur.get("begin"), cur.get("end"), cur.get("office")) != (nb, ne, noff):
                cur["begin"], cur["end"], cur["office"] = nb, ne, noff
                drafts[no] = cur
                changed = True
            elif not cur.get("office") and office:
                cur["office"] = office
                drafts[no] = cur
                changed = True
    if changed:
        _persist_opp_drafts(opp, drafts)
    return _drafts(opp)


def _active_members(opp, form) -> list[str]:
    drafts = _ensure_drafts(opp, form)
    removed = set(_removed(opp))
    return [no for no in drafts.keys() if no not in removed]


def staffing(opp, form):
    ui_common.section_title(
        "人员 Booking · 甘特图",
        "横轴 = 项目开始前 1 周 ～ 结束后 2 周（草稿超窗则自动扩展）",
    )
    c1, c2 = st.columns([3, 2])
    if c1.button("+ 新增员工", type="primary", key="tsns_mp_add_staff_btn"):
        st.session_state["tsns_mp_show_add"] = True
        st.rerun()
    if c2.button("删除所选", key="tsns_mp_del_staff_btn"):
        no = st.session_state.get("tsns_mp_pick_staff")
        if no:
            drafts = dict(_drafts(opp))
            removed = list(_removed(opp))
            if drafts.get(no, {}).get("is_new"):
                drafts.pop(no, None)
                _persist_opp_drafts(opp, drafts)
            elif no not in removed:
                removed.append(no)
                _persist_removed(opp, removed)
            st.rerun()
    st.caption("绿色 = 本项目占用（草稿）；灰 = 周末/假日。改期 / 新增仅写入 session，确认保存后才落库。")
    _gantt(opp, form)
    _booking_editor(opp, form)
    if st.session_state.get("tsns_mp_show_add"):
        _add_drawer(opp, form)


def _gantt(opp, form):
    drafts = _ensure_drafts(opp, form)
    members = _active_members(opp, form)
    staff_df = load_all()["staff"]
    cal = load_all()["calendar"]
    opp_key = normalize_opp_code(opp)
    if not members:
        st.info("本项目暂无在项人员（可点「+ 新增员工」）。")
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
    for no in members:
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
    for no in members:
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
            # 本项目：仅按草稿区间标绿；区间外同 Opp 日历视为将释放，不再标绿
            if db and de and db <= d <= de:
                cells.append(("booked", "G"))
                continue
            rec = sub[sub["work_date"] == ts]
            if not rec.empty:
                r0 = rec.iloc[0]
                ot = _cell_str(r0.get("occupancy_type"))
                ref = _cell_str(r0.get("occupancy_ref"))
                row_opp = normalize_opp_code(r0.get("Opp_code"))
                same_opp = (row_opp == opp_key) if row_opp is not None and not pd.isna(row_opp) else False
                if ot and ot not in ("weekend", "holiday"):
                    if same_opp and ot in _PROJECT_OCC:
                        # 草稿未覆盖的日子：预览为空闲（保存时释放）
                        pass
                    elif ot == "leave":
                        cells.append(("leave", (ref or "L")[:2]))
                        continue
                    elif ot == "training":
                        cells.append(("training", (ref or "T")[:2]))
                        continue
                    else:
                        cells.append(("other", (ref or ot)[:1] or "O"))
                        continue
            if d < begin or d > end:
                cells.append(("out", ""))
            else:
                cells.append(("free", ""))
        rows.append({
            "StaffNo": no,
            "name": srec["Staff"] if srec is not None else no,
            "grade": _cell_str(srec["Grade"]) if srec is not None else "",
            "ofs": _cell_str(dft.get("office")) or (_cell_str(srec["Location"]) if srec is not None else ""),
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
        meta = " · ".join(x for x in [r["ofs"], r["grade"]] if x)
        cells_html = "".join(f'<td class="gc {cls}">{txt}</td>' for cls, txt in r["cells"])
        row_cls = "sel" if r["StaffNo"] == pick else ""
        body += (
            f'<tr class="{row_cls}"><td class="sc"><b>{r["name"]}</b><br/>'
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
    .gc.booked{{background:#00c853;color:#fff}}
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
        ("#00c853", "本项目（草稿）"), ("#00bcd4", "其他项目占用"),
        ("#ffc107", "leave"), ("#ff9800", "training"),
        ("#969696", "周末 / 假日"), ("#fff", "空闲"), ("#f0f1f5", "项目期外"),
    ])


def _booking_editor(opp, form):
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

    begin_key = f"tsns_mp_book_begin_{no}"
    end_key = f"tsns_mp_book_end_{no}"
    office_key = f"tsns_mp_book_office_{no}"
    sync_key = f"tsns_mp_book_sync_{_opp_key(opp)}_{no}"
    err = st.session_state.pop("tsns_mp_book_apply_err", None)
    if err:
        st.error(err)
    elif st.session_state.pop("tsns_mp_book_apply_ok", None):
        st.success("草稿已更新，甘特已按新区间刷新。")

    # 控件初始值与草稿对齐（草稿来自 Calendar 或上次应用）
    sync_token = (d.get("begin"), d.get("end"), d.get("office"), bool(d.get("dirty")))
    if st.session_state.get(sync_key) != sync_token:
        st.session_state[begin_key] = d["begin"]
        st.session_state[end_key] = d["end"]
        off = d.get("office") or ""
        st.session_state[office_key] = off if off in ([""] + enums.LOCATIONS) else ""
        st.session_state[sync_key] = sync_token

    def _on_apply_dates():
        b = _to_date(st.session_state.get(begin_key))
        e = _to_date(st.session_state.get(end_key))
        if b is None or e is None:
            st.session_state["tsns_mp_book_apply_err"] = "请选择开始与结束日期。"
            return
        if e < b:
            st.session_state["tsns_mp_book_apply_err"] = "结束日期须 ≥ 开始日期。"
            return
        office = st.session_state.get(office_key) or d.get("office") or ""
        _set_staff_draft(opp, no, begin=b, end=e, office=office, dirty=True)
        st.session_state[sync_key] = (b, e, office, True)
        st.session_state["tsns_mp_book_apply_ok"] = True
        st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.text_input(
        "当前员工",
        value=f"{srec['Staff']} ({no})" if srec is not None else no,
        disabled=True,
        key=f"tsns_mp_book_staff_{no}",
    )
    c2.selectbox("Office", [""] + enums.LOCATIONS, key=office_key)
    c3.date_input("Booking 开始", key=begin_key)
    c4.date_input("Booking 结束", key=end_key)
    # 与 date_input 上方 label 对齐
    c5.markdown(
        "<div style='font-size:0.875rem;line-height:1.6;margin-bottom:0.25rem;"
        "color:transparent;user-select:none'>.</div>",
        unsafe_allow_html=True,
    )
    c5.button(
        "应用日期",
        use_container_width=True,
        key=f"tsns_mp_book_apply_{no}",
        on_click=_on_apply_dates,
    )


def _add_radio_label(cand, staff_no):
    r = cand[cand["StaffNo"] == staff_no]
    if r.empty:
        return staff_no
    r = r.iloc[0]
    zh = r.get("Chinese", "") or ""
    name = f"{r['Staff']} / {zh}".rstrip(" /")
    return f"{name} · {r['score']}分"


def _add_drawer(opp, form):
    with st.container(border=True):
        ui_common.section_title("新增员工 · 智能推荐", "同模块一 Step 3")
        c1, c2, c3, c4 = st.columns(4)
        g = c1.selectbox("需求 Grade *", enums.GRADES, key="tsns_mp_add_grade")
        # 旧版单选 key 可能仍是 str，换用 tsns_mp_add_offices 避免冲突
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
        b = c3.date_input("Booking 开始", value=form["begin"], key="tsns_mp_add_begin")
        e = c4.date_input("Booking 结束", value=form["end"], key="tsns_mp_add_end")

        # 打分筛选项：默认带上当前项目 Sector / Direction / Client，可多选放宽
        def _as_opt(val, opts):
            return [val] if val and val in opts else []

        sync = (_opp_key(opp), form.get("sector"), form.get("direction"), form.get("client"))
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
        st.caption("得分 = Experience 中 Sector / Direction / Client 匹配次数；空则该项记 0。默认=当前项目信息。Office 空=不限。")

        active = set(_active_members(opp, form))
        cand = recommend_for_slot(g, offices, b, e, sectors, directions, clients)
        if not cand.empty:
            cand = cand[~cand["StaffNo"].isin(active)].reset_index(drop=True)
        if cand.empty:
            st.warning("无合适员工。")
        else:
            show = cand.rename(columns={
                "Staff": "员工",
                "Chinese": "中文",
                "Location": "Office",
                "score": "得分",
                "direction_match": "Direction",
                "sector_match": "Sector",
                "client_match": "Client",
            })
            st.dataframe(
                show[["员工", "中文", "Grade", "Office", "得分", "Direction", "Sector", "Client"]],
                use_container_width=True,
                hide_index=True,
            )
            st.radio(
                "选择员工",
                cand["StaffNo"].tolist(),
                format_func=lambda no: _add_radio_label(cand, no),
                key="tsns_mp_add_pick",
            )
        bc1, bc2 = st.columns([4, 1])
        if bc2.button("确认加入项目", type="primary", use_container_width=True, key="tsns_mp_add_confirm"):
            no = st.session_state.get("tsns_mp_add_pick")
            if not no:
                st.warning("请先选择员工。")
            elif e < b:
                st.error("结束日期须 ≥ 开始日期。")
            else:
                staff_idx = load_all()["staff"].set_index("StaffNo")
                loc = ""
                if no in staff_idx.index:
                    loc = staff_idx.loc[no]["Location"]
                # 草稿 OFS 用员工本人 Location（筛选仅为推荐条件）
                _set_staff_draft(
                    opp, no,
                    office=loc,
                    begin=b, end=e, is_new=True, dirty=True,
                )
                removed = list(_removed(opp))
                if no in removed:
                    removed.remove(no)
                    _persist_removed(opp, removed)
                st.session_state["tsns_mp_show_add"] = False
                st.session_state.tsns_mp_pick_staff = no
                st.session_state["tsns_mp_gantt_rev"] = int(st.session_state.get("tsns_mp_gantt_rev") or 0) + 1
                st.success(f"已加入草稿：{no}（尚未写入 Calendar）。")
                st.rerun()
        if bc1.button("关闭", use_container_width=True, key="tsns_mp_add_close"):
            st.session_state["tsns_mp_show_add"] = False
            st.rerun()


def step2():
    ui_common.step_heading("Step 2 · 预算校验")
    st.caption("基于 Step 1 session 草稿计算；超预算仅警告。确认保存前须预算通过才会写 Calendar。")
    opp = st.session_state.tsns_mp_selected_opp
    form = st.session_state.tsns_mp_form.get(str(opp), {}) or st.session_state.tsns_mp_form.get(_opp_key(opp), {})
    if not form:
        st.info("请先在 Step 1 选择项目。")
        return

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
        if b0 and e_cut >= b0:
            wd = workdays_between(b0, e_cut, holidays)
            cost = slot_cost(rec["Grade"], rec.get("CN_HK", "CN"), b0, e_cut, frr, holidays)
        else:
            wd, cost = 0, 0.0
        total += cost
        rows.append({
            "类别": "已发生（删除）", "员工": rec["Staff"], "StaffNo": no,
            "Grade": _cell_str(rec.get("Grade")), "OFS": _cell_str(rec.get("Location")),
            "说明": "原 booking 截至今天", "工作日": wd, "成本": round(cost),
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
        wd = workdays_between(db, de, holidays)
        cost = slot_cost(rec["Grade"], rec.get("CN_HK", "CN"), db, de, frr, holidays)
        total += cost
        tag = "新增（草稿）" if dft.get("is_new") else "在项（草稿）"
        ofs = _cell_str(dft.get("office")) or _cell_str(rec.get("Location"))
        rows.append({
            "类别": tag, "员工": rec["Staff"], "StaffNo": no,
            "Grade": _cell_str(rec.get("Grade")), "OFS": ofs,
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
        cols = [c for c in ["类别", "员工", "StaffNo", "Grade", "OFS", "说明", "工作日", "成本"] if c in show.columns]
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
        lines = []
        for no in removed:
            if not drafts.get(no, {}).get("is_new"):
                rec = staff_df[staff_df["StaffNo"] == no]
                name = rec.iloc[0]["Staff"] if not rec.empty else no
                lines.append(f"<li><b>删除</b> {name} · {no}</li>")
        for no in active:
            d = drafts[no]
            tag = "新增" if d.get("is_new") else "改期/保留"
            rec = staff_df[staff_df["StaffNo"] == no]
            name = rec.iloc[0]["Staff"] if not rec.empty else no
            grade = _cell_str(rec.iloc[0]["Grade"]) if not rec.empty else ""
            ofs = _cell_str(d.get("office")) or (_cell_str(rec.iloc[0]["Location"]) if not rec.empty else "")
            lines.append(
                f"<li><b>{tag}</b> {name} · {ofs} · {grade} · {d['begin']}–{d['end']}</li>"
            )
        body = "<ul>" + "".join(lines) + "</ul>" if lines else "<div>无人员变更</div>"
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
    drafts = _ensure_drafts(opp, form)
    removed = set(_removed(opp))
    active = _active_members(opp, form)
    staff_df = load_all()["staff"]
    holidays = holidays_from_calendar()
    stamp = now_stamp()
    occ = form.get("occ") or "engagement"
    name = form.get("name") or ""

    # --- Project List ---
    pl = load_project_list()
    mask = pl["Opp_code"] == key
    if mask.any():
        pl.loc[mask, "Engagement_Name"] = name
        pl.loc[mask, "EP"] = form.get("ep", "")
        pl.loc[mask, "EM"] = form.get("em", "")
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
        save_project_list(pl)

    # --- Staff Calendar：清掉本 Opp 全部项目占用，再按草稿重写 ---
    cal = load_all()["calendar"].copy()
    if not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])
    cal_mask = (cal["Opp_code"] == key) & (cal["occupancy_type"].isin(_PROJECT_OCC))
    # 被清掉的行先恢复为空闲工作日（同 StaffNo+work_date）
    cleared = cal.loc[cal_mask, ["StaffNo", "work_date", "staff_name"]].copy()
    cal = cal.loc[~cal_mask].copy()

    # 对 cleared 中不在新写入范围内的工作日，补回空闲行（若该日已无其它行）
    free_rows = []
    for _, r in cleared.iterrows():
        no, wd = r["StaffNo"], pd.Timestamp(r["work_date"])
        exists = ((cal["StaffNo"] == no) & (cal["work_date"] == wd)).any()
        if not exists:
            free_rows.append({
                "staff_name": r["staff_name"], "StaffNo": no, "work_date": wd,
                "day_type": "workday", "occupancy_type": None, "occupancy_ref": None,
                "Opp_code": None, "is_bookable": True, "last_updated": stamp,
            })
    if free_rows:
        cal = pd.concat([cal, pd.DataFrame(free_rows)], ignore_index=True)
        cal["work_date"] = pd.to_datetime(cal["work_date"])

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
        cur = db
        while cur <= de:
            if cur.weekday() < 5 and cur not in holidays:
                ts = pd.Timestamp(cur)
                # 去掉同人同日旧行，再写占用
                cal = cal[~((cal["StaffNo"] == no) & (cal["work_date"] == ts))]
                new_rows.append({
                    "staff_name": rec["Staff"], "StaffNo": no, "work_date": ts,
                    "day_type": "workday", "occupancy_type": occ, "occupancy_ref": name,
                    "Opp_code": key, "is_bookable": False, "last_updated": stamp,
                })
            cur += timedelta(days=1)
    if new_rows:
        cal = pd.concat([cal, pd.DataFrame(new_rows)], ignore_index=True)
        cal["work_date"] = pd.to_datetime(cal["work_date"])
    save_staff_calendar(cal)

    # --- Project Experience：删旧本 Opp 成员，按草稿重写 ---
    exp = load_all()["experience"].copy()
    exp_opp = exp["Opp_code"].map(normalize_opp_code)
    exp = exp[exp_opp != key].copy()
    new_exp = []
    for no in active:
        rec = staff_df[staff_df["StaffNo"] == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        role = "EM" if rec["Staff"] == form.get("em") else "Member"
        new_exp.append({
            "Staff": rec["Staff"], "StaffNo": no, "Project_Role": role,
            "Engagement name": name, "Opp_code": key,
            "EP": form.get("ep", ""), "EM": form.get("em", ""),
            "Project_direction": form.get("direction", ""),
            "Client_type": form.get("client", ""), "Sector": form.get("sector", ""),
        })
    if new_exp:
        exp = pd.concat([exp, pd.DataFrame(new_exp)], ignore_index=True)
    save_project_experience(exp)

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
