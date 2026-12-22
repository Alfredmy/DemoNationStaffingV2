"""模块一 · 新建项目（4 步向导）。预算未通过禁止下一步 / 禁止保存。"""
from __future__ import annotations

from datetime import date

import streamlit as st

from src import enums, ui_common
from src.data_loader import load_all
from src.create_steps import step2, step3, step4, do_create

STEPS = [("项目信息", "基本信息 + 坑位要求"), ("预算初校验", "按坑位估算成本"),
         ("智能推荐", "选人 + Booking 日期"), ("确认创建", "二次校验 + 汇总写入")]


def _idx(opts, val, default=0):
    try:
        return opts.index(val)
    except (ValueError, AttributeError):
        return default


def _init():
    s = st.session_state
    s.setdefault("cp_step", 1)
    s.setdefault("cp_form", {
        "name": "PJ Galaxy", "opp_code": "", "ep": "", "em": "", "budget": 200000, "frr": 0.20,
        "begin": date(2026, 7, 2), "end": date(2026, 7, 31), "sector": enums.SECTORS[0],
        "client_type": "Other", "direction": "Outbound", "occupancy_type": "engagement",
        "sectors": ["IM - Auto", "TMT"], "client_types": ["PEVC", "Other"], "directions": ["Outbound"]})
    s.setdefault("cp_slots", [
        {"grade": "C", "office": "SH", "begin": date(2026, 7, 2), "end": date(2026, 7, 16)},
        {"grade": "B1", "office": "", "begin": date(2026, 7, 6), "end": date(2026, 7, 24)},
        {"grade": "A1", "office": "SH", "begin": date(2026, 7, 2), "end": date(2026, 7, 31)}])
    s.setdefault("cp_picks", {})
    s.setdefault("cp_dates", {})


def render():
    _init()
    st.session_state.page_title = "模块一 · 新建项目"
    st.caption("UI 初稿 · 示意数据 · 不含业务逻辑")
    ui_common.stepper(STEPS, st.session_state.cp_step)
    {1: _step1, 2: step2, 3: step3, 4: step4}[st.session_state.cp_step]()
    _footer()


def _footer():
    step = st.session_state.cp_step
    hints = {1: "Step 1 / 4 · 填写项目信息后进入预算校验",
             2: "Step 2 / 4 · 预算通过后方可进入推荐",
             3: "Step 3 / 4 · 为每个坑位确认人选与 Booking 日期",
             4: "Step 4 / 4 · 确认汇总后创建项目"}
    st.divider()
    c1, c2 = st.columns([3, 2])
    c1.caption(hints[step])
    cols = c2.columns(2)
    if cols[0].button("上一步", disabled=(step == 1), use_container_width=True):
        st.session_state.cp_step = step - 1
        st.rerun()
    if step < 4:
        blocked = (step == 2 and not st.session_state.get("cp_budget_ok", False))
        if cols[1].button("下一步", type="primary", disabled=blocked, use_container_width=True):
            st.session_state.cp_step = step + 1
            st.rerun()
    else:
        ok = st.session_state.get("cp_exact_ok", False)
        if cols[1].button("创建项目", type="primary", disabled=not ok, use_container_width=True):
            do_create()
            st.success("项目已创建并写入三表。")
            st.balloons()


def _step1():
    st.subheader("Step 1 · 项目基本信息与人员要求")
    f = st.session_state.cp_form
    ui_common.section_title("项目基本信息", "对应需求 4.1.1 · 12 项必填")
    c1, c2 = st.columns([2, 1])
    f["name"] = c1.text_input("项目名称 Engagement Name *", value=f["name"])
    f["opp_code"] = c2.text_input("Opp. code *", value=f["opp_code"], help="唯一键：Opp_code + occupancy_type")
    staff_df = load_all()["staff"]
    ep_choices = sorted(staff_df["Staff"].unique().tolist())
    f["ep"] = st.selectbox("EP（Engagement Partner）*", ep_choices, index=_idx(ep_choices, f["ep"]))
    f["em"] = st.selectbox("EM（Engagement Manager）*", ep_choices, index=_idx(ep_choices, f["em"]))
    c1, c2, c3 = st.columns(3)
    f["budget"] = c1.number_input("项目预算（CNY）*", value=float(f["budget"]), step=10000.0)
    f["frr"] = c2.number_input("FRR *", min_value=0.0, max_value=1.0, value=float(f["frr"]), step=0.01)
    f["occupancy_type"] = c3.selectbox("occupancy_type *", enums.OCCUPANCY_TYPES_PROJECT,
                                       index=_idx(enums.OCCUPANCY_TYPES_PROJECT, f["occupancy_type"]))
    c1, c2 = st.columns(2)
    f["begin"] = c1.date_input("项目开始日期 *", value=f["begin"])
    f["end"] = c2.date_input("项目结束日期 *", value=f["end"], help="须 ≥ 开始日期")
    c1, c2, c3 = st.columns(3)
    f["sector"] = c1.selectbox("所属行业 Sector *", enums.SECTORS, index=_idx(enums.SECTORS, f["sector"]))
    f["client_type"] = c2.selectbox("Client Type *", enums.CLIENT_TYPES, index=_idx(enums.CLIENT_TYPES, f["client_type"]))
    f["direction"] = c3.selectbox("Project Direction *", enums.PROJECT_DIRECTIONS, index=_idx(enums.PROJECT_DIRECTIONS, f["direction"]))
    st.divider()
    ui_common.section_title("共享要求", "所有坑位硬性门槛 · 可多选 · 空则跳过该筛")
    c1, c2, c3 = st.columns(3)
    f["sectors"] = c1.multiselect("所属行业 Sector（多选）", enums.SECTORS, default=f["sectors"])
    f["client_types"] = c2.multiselect("Client Type（多选）", enums.CLIENT_TYPES, default=f["client_types"])
    f["directions"] = c3.multiselect("Project Direction（多选）", enums.PROJECT_DIRECTIONS, default=f["directions"])
    st.divider()
    ui_common.section_title("个人要求 · 坑位表", "每行一个待填坑位")
    _slot_editor(st.session_state.cp_slots)
    if st.button("+ 添加员工坑位", type="primary"):
        st.session_state.cp_slots.append({"grade": "C", "office": "", "begin": f["begin"], "end": f["end"]})
        st.rerun()


def _slot_editor(slots):
    if not slots:
        st.info("尚无坑位，请点击「添加员工坑位」。")
        return
    head = st.columns([0.4, 1, 1, 1.2, 1.2, 0.6])
    for i, t in enumerate(["#", "级别 Grade *", "办公室 Location", "Booking 开始", "Booking 结束", ""]):
        head[i].markdown(f"**{t}**")
    for idx, slot in enumerate(slots):
        c0, c1, c2, c3, c4, c5 = st.columns([0.4, 1, 1, 1.2, 1.2, 0.6])
        c0.markdown(f"**#{idx + 1}**")
        slot["grade"] = c1.selectbox(f"g{idx}", enums.GRADES, index=_idx(enums.GRADES, slot["grade"]), label_visibility="collapsed")
        off = ["不限"] + enums.LOCATIONS
        cur = "不限" if not slot["office"] else slot["office"]
        sel = c2.selectbox(f"o{idx}", off, index=_idx(off, cur), label_visibility="collapsed")
        slot["office"] = "" if sel == "不限" else sel
        slot["begin"] = c3.date_input(f"b{idx}", value=slot["begin"], label_visibility="collapsed")
        slot["end"] = c4.date_input(f"e{idx}", value=slot["end"], label_visibility="collapsed")
        if c5.button("删除", key=f"del{idx}"):
            st.session_state.cp_slots.pop(idx)
            st.rerun()
