"""修改项目 · 人员 Booking 甘特、调整、新增抽屉、Step 2/3。"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import streamlit as st

from src import enums, ui_common
from src.budget import budget_ok, holidays_from_calendar, slot_cost, workdays_between
from src.data_loader import load_all
from src.recommend import recommend_for_slot


def _idx(opts, val, default=0):
    try:
        return opts.index(val)
    except (ValueError, AttributeError, TypeError):
        return default


def _project_bookings(opp) -> pd.DataFrame:
    cal = load_all()["calendar"]
    return cal[(cal["Opp_code"] == opp) & (cal["occupancy_type"] == "engagement")].copy()


def staffing(opp, form):
    ui_common.section_title("人员 Booking · 甘特图", "横轴 = 项目期 ± 各 1 周")
    c1, c2 = st.columns([3, 2])
    if c1.button("+ 新增员工", type="primary"):
        st.session_state["mp_show_add"] = True
        st.rerun()
    if c2.button("删除所选"):
        if st.session_state.get("mp_pick_staff"):
            st.session_state.mp_removed.append(st.session_state.mp_pick_staff)
            st.rerun()
    st.caption("绿色 = 本项目占用；青 = 他项；灰 = 周末/假日。调整日期请用下方表单。")
    _gantt(opp, form)
    _booking_editor(opp, form)
    if st.session_state.get("mp_show_add"):
        _add_drawer(opp, form)


def _gantt(opp, form):
    bookings = _project_bookings(opp)
    staff_df = load_all()["staff"]
    removed = set(st.session_state.get("mp_removed", []))
    members = bookings[~bookings["StaffNo"].isin(removed)]["StaffNo"].unique().tolist()
    if not members:
        st.info("本项目暂无在项人员。")
        return
    begin, end = form["begin"], form["end"]
    start = begin - timedelta(days=7)
    finish = end + timedelta(days=7)
    days = []
    cur = start
    while cur <= finish:
        days.append(cur)
        cur += timedelta(days=1)
    holidays = holidays_from_calendar()
    pick = st.session_state.get("mp_pick_staff", members[0])
    pick = pick if pick in members else members[0]
    st.session_state.mp_pick_staff = pick
    rows = []
    for no in members:
        srec = staff_df[staff_df["StaffNo"] == no]
        srec = srec.iloc[0] if not srec.empty else None
        cells = []
        sub = bookings[bookings["StaffNo"] == no]
        for d in days:
            rec = sub[sub["work_date"] == pd.Timestamp(d)]
            if d.weekday() >= 5 or d in holidays:
                cells.append("wknd")
            elif not rec.empty:
                cells.append("booked")
            elif d < begin or d > end:
                cells.append("out")
            else:
                cells.append("free")
        rows.append({"StaffNo": no, "name": srec["Staff"] if srec is not None else no, "cells": cells})
    th = "".join(f"<th>{d.strftime('%d')}<br/>{['一','二','三','四','五','六','日'][d.weekday()]}</th>" for d in days)
    body = ""
    for r in rows:
        sel = "checked" if r["StaffNo"] == pick else ""
        sub = bookings[bookings["StaffNo"] == r["StaffNo"]]
        b, e = sub["work_date"].min(), sub["work_date"].max()
        rng = f"{b.strftime('%d/%m')}–{e.strftime('%d/%m')}" if pd.notna(b) else ""
        cells_html = ""
        for c in r["cells"]:
            cls = c
            txt = "G" if c == "booked" else ""
            cells_html += f'<td class="gc {cls}">{txt}</td>'
        body += (f'<tr><td class="sc"><label><input type="radio" name="mpPick" {sel} '
                 f'onchange="document.getElementById(\'mpPickInput\').value=\'{r["StaffNo"]}\';">'
                 f'<span><b>{r["name"]}</b><br/><span class="ss">{r["StaffNo"]} · {rng}</span></span></label></td>{cells_html}</tr>')
    st.markdown(f"""
    <style>.gantt{{border-collapse:collapse;font-size:0.62rem;width:100%}}
    .gantt th,.gantt td{{border:1px solid #e2e5ee;padding:2px;text-align:center}}
    .gantt th{{background:#f0f1f5;color:#11233b}}
    .gantt td.sc{{text-align:left;min-width:140px;background:#fff}}
    .gantt .ss{{color:#6b7280;font-size:0.6rem}}
    .gc{{width:14px;height:18px}}
    .gc.booked{{background:#00c853;color:#fff;font-weight:700}}
    .gc.other{{background:#00bcd4;color:#fff}}
    .gc.wknd{{background:#969696}}
    .gc.free{{background:#fff}}
    .gc.out{{background:#f0f1f5}}
    </style>
    <input type="hidden" id="mpPickInput">
    <div style="overflow-x:auto"><table class="gantt"><thead><tr><th>员工</th>{th}</tr></thead>
    <tbody>{body}</tbody></table></div>""", unsafe_allow_html=True)
    ui_common.legend([("#00c853", "本项目 engagement"), ("#00bcd4", "其他占用"),
                      ("#969696", "周末 / 公共假日"), ("#fff", "可预订"), ("#f0f1f5", "项目期外")])


def _booking_editor(opp, form):
    st.markdown("#### 调整所选员工 Booking 日期")
    st.caption("「应用日期」仅刷新本页甘特预览（session 草稿），不写数据库；待 Step 3 确认保存后才落库。")
    no = st.session_state.get("mp_pick_staff")
    if not no:
        return
    staff_df = load_all()["staff"]
    srec = staff_df[staff_df["StaffNo"] == no]
    srec = srec.iloc[0] if not srec.empty else None
    drafts = st.session_state.mp_drafts
    d = drafts.setdefault(no, {"office": srec["Location"] if srec is not None else "",
                              "begin": form["begin"], "end": form["end"]})
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.text_input("当前员工", value=f"{srec['Staff']} ({no})" if srec is not None else no, disabled=True)
    d["office"] = c2.selectbox("Office", [""] + enums.LOCATIONS,
                                index=_idx([""] + enums.LOCATIONS, d["office"]))
    d["begin"] = c3.date_input("Booking 开始", value=d["begin"])
    d["end"] = c4.date_input("Booking 结束", value=d["end"])
    if c5.button("应用日期", use_container_width=True):
        st.rerun()


def _add_drawer(opp, form):
    with st.container(border=True):
        st.markdown("#### 新增员工 · 智能推荐（同模块一 Step 3）")
        c1, c2, c3, c4 = st.columns(4)
        g = c1.selectbox("需求 Grade *", enums.GRADES)
        off = c2.selectbox("Office", ["不限"] + enums.LOCATIONS)
        b = c3.date_input("Booking 开始", value=form["begin"])
        e = c4.date_input("Booking 结束", value=form["end"])
        office = "" if off == "不限" else off
        cand = recommend_for_slot(g, office, b, e, [], [], [])
        if cand.empty:
            st.warning("无合适员工。")
        else:
            cand["label"] = cand.apply(lambda r: f"{r['Staff']} / {r.get('Chinese','')} · {r['StaffNo']} · {r['Grade']} · {r['Location']} · 分 {r['score']}", axis=1)
            st.radio("选择员工", cand["StaffNo"].tolist(), format_func=lambda no: cand[cand["StaffNo"] == no].iloc[0]["label"], key="mp_add_pick")
        bc1, bc2 = st.columns([4, 1])
        if bc2.button("确认加入项目", type="primary", use_container_width=True):
            st.session_state["mp_show_add"] = False
            st.success("已将所选员工加入本项目 Booking（演示，未写数据）。")
            st.rerun()
        if bc1.button("关闭", use_container_width=True):
            st.session_state["mp_show_add"] = False
            st.rerun()


def step2():
    st.subheader("Step 2 · 预算校验")
    st.caption("精确总成本 = 删除员工已发生成本 + 当前在项员工成本。超预算仅警告，不阻止保存。")
    opp = st.session_state.mp_selected_opp
    form = st.session_state.mp_form.get(str(opp), {})
    if not form:
        st.info("请先在 Step 1 选择项目。")
        return
    cal = load_all()["calendar"]
    staff_df = load_all()["staff"]
    holidays = holidays_from_calendar()
    bookings = _project_bookings(opp)
    removed = set(st.session_state.get("mp_removed", []))
    rows, total = [], 0.0
    for no in removed:
        rec = staff_df[staff_df["StaffNo"] == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        sub = bookings[bookings["StaffNo"] == no]
        wd = int(sub["work_date"].dt.date.apply(lambda d: d.weekday() < 5 and d not in holidays).sum())
        cost = slot_cost(rec["Grade"], rec.get("CN_HK", "CN"), form.get("begin", date(2026, 7, 2)), form.get("begin", date(2026, 7, 2)), form.get("frr", 0.2), holidays)
        cost = slot_cost(rec["Grade"], rec.get("CN_HK", "CN"), sub["work_date"].min() if not sub.empty else form["begin"], sub["work_date"].max() if not sub.empty else form["begin"], form.get("frr", 0.2), holidays)
        total += cost
        rows.append({"类别": "已发生（删除）", "员工": rec["Staff"], "说明": "原始起至操作日已工作天数", "工作日": wd, "成本": round(cost)})
    for no in bookings[~bookings["StaffNo"].isin(removed)]["StaffNo"].unique():
        rec = staff_df[staff_df["StaffNo"] == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        sub = bookings[bookings["StaffNo"] == no]
        wd = workdays_between(sub["work_date"].min(), sub["work_date"].max(), holidays)
        cost = slot_cost(rec["Grade"], rec.get("CN_HK", "CN"), sub["work_date"].min(), sub["work_date"].max(), form.get("frr", 0.2), holidays)
        total += cost
        rows.append({"类别": "在项", "员工": rec["Staff"], "说明": "修改后 Booking", "工作日": wd, "成本": round(cost)})
    remain = float(form.get("budget", 0)) - total
    ok = budget_ok(total, float(form.get("budget", 0)))
    if ok:
        ui_common.alert("success", "预算校验通过", "精确总成本未超过修改后预算，可进入确认修改。")
    else:
        ui_common.alert("warning", "预算不足（警告）", f"精确总成本超出预算 ¥ {-remain:,.0f}。可返回调整，或继续强制保存（不阻断写入）。")
    ui_common.metrics(
        [{"label": "修改后预算", "value": f"¥ {form.get('budget', 0):,.0f}", "sub": f"FRR = {form.get('frr', 0)}"},
         {"label": "精确总成本", "value": f"¥ {total:,.0f}", "sub": "含已发生 + 在项"},
         {"label": "剩余 / 超出", "value": f"¥ {remain:,.0f}", "sub": ""}],
        over_idx=set() if ok else {1, 2})
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption("精确总成本 = Σ(删除员工：费率 × 已工作工作日 × 8 × FRR) + Σ(在项员工：费率 × 修改后 booking 工作日 × 8 × FRR)")
    st.session_state.mp_budget_ok = ok


def step3():
    st.subheader("Step 3 · 确认修改")
    st.caption("确认后更新 Project List / Staff Calendar / Project Experience。")
    opp = st.session_state.mp_selected_opp
    form = st.session_state.mp_form.get(str(opp), {})
    c1, c2 = st.columns(2)
    with c1.container(border=True):
        st.markdown("#### 项目信息变更")
        st.markdown(f"- **Engagement**：{form.get('name','')}\n- **Opp. code**：{opp}\n"
                    f"- **EP / EM**：{form.get('ep','')} / {form.get('em','')}\n"
                    f"- **日期**：{form.get('begin','').strftime('%d/%m/%Y') if form.get('begin') else ''} – {form.get('end','').strftime('%d/%m/%Y') if form.get('end') else ''}\n"
                    f"- **预算 / FRR**：¥ {form.get('budget',0):,.0f} · {form.get('frr',0)}\n"
                    f"- **占用类型**：{form.get('occ','')}")
    with c2.container(border=True):
        st.markdown("#### 人员变更摘要")
        removed = st.session_state.get("mp_removed", [])
        st.markdown("".join(f"- **删除** {no}" for no in removed) or "- 无删除")
        ui_common.note_banner("Calendar：新增写入占用；删除释放剩余占用；改期时范围外恢复为空闲，范围内写入 booking。")
