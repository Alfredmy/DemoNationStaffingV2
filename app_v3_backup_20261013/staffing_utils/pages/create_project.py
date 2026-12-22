"""模块一 · 新建项目（4 步向导）。预算未通过禁止下一步 / 禁止保存。"""
from __future__ import annotations

from datetime import date, timedelta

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


def _default_dates():
    """开始=今天，结束=今天+7天。"""
    begin = date.today()
    end = begin + timedelta(days=7)
    return begin, end


def _normalize_slot_offices(office) -> list:
    """坑位 Location：list；空=不限。兼容旧版 str。"""
    if office is None or office == "":
        return []
    if isinstance(office, str):
        return [office] if office.strip() else []
    if isinstance(office, (list, tuple)):
        return [str(o).strip() for o in office if o is not None and str(o).strip()]
    return []


def _sync_slot_booking_with_project(old_begin, old_end, new_begin, new_end):
    """项目起止变更时：坑位 Booking 仍等于旧项目日期的，跟随到新日期；已手改的保留。"""
    for idx, slot in enumerate(st.session_state.get("tsns_cp_slots") or []):
        if slot.get("begin") == old_begin and new_begin != old_begin:
            slot["begin"] = new_begin
            st.session_state[f"tsns_cp_slot_b_{idx}"] = new_begin
        if slot.get("end") == old_end and new_end != old_end:
            slot["end"] = new_end
            st.session_state[f"tsns_cp_slot_e_{idx}"] = new_end


def _init():
    s = st.session_state
    begin, end = _default_dates()
    # 版本号变更时刷新默认值（避免旧 session 仍锁在示意数据）
    if s.get("tsns_cp_defaults_ver") != 8:
        s["tsns_cp_defaults_ver"] = 8
        s["tsns_cp_form"] = {
            "name": "", "opp_code": "", "ep": "", "em": "", "budget": 200000, "frr": 0.20,
            "begin": begin, "end": end, "sector": enums.SECTORS[0],
            "client_type": "Other", "direction": "Outbound", "occupancy_type": "engagement",
            "sectors": ["IM - Auto", "TMT"], "client_types": ["PEVC", "Other"], "directions": ["Outbound"]}
        s["tsns_cp_slots"] = [
            {"grade": "C", "office": ["SH"], "begin": begin, "end": end},
            {"grade": "B1", "office": [], "begin": begin, "end": end},
            {"grade": "A1", "office": ["SH"], "begin": begin, "end": end}]
        s["tsns_cp_picks"] = {}
        s["tsns_cp_dates"] = {}
        s["tsns_cp_proj_dates_ref"] = {"begin": begin, "end": end}
        s.pop("tsns_cp_rec_cache", None)
        # 清掉旧单选 Location / 共享多选 widget key
        for k in list(s.keys()):
            if isinstance(k, str) and (
                k.startswith("tsns_cp_slot_o_") or k.startswith("tsns_cp_ms_")
            ):
                del s[k]
    s.setdefault("tsns_cp_step", 1)
    s.setdefault("tsns_cp_form", {
        "name": "", "opp_code": "", "ep": "", "em": "", "budget": 200000, "frr": 0.20,
        "begin": begin, "end": end, "sector": enums.SECTORS[0],
        "client_type": "Other", "direction": "Outbound", "occupancy_type": "engagement",
        "sectors": ["IM - Auto", "TMT"], "client_types": ["PEVC", "Other"], "directions": ["Outbound"]})
    s.setdefault("tsns_cp_slots", [
        {"grade": "C", "office": ["SH"], "begin": begin, "end": end},
        {"grade": "B1", "office": [], "begin": begin, "end": end},
        {"grade": "A1", "office": ["SH"], "begin": begin, "end": end}])
    s.setdefault("tsns_cp_picks", {})
    s.setdefault("tsns_cp_dates", {})
    s.setdefault("tsns_cp_proj_dates_ref", {"begin": s["tsns_cp_form"]["begin"], "end": s["tsns_cp_form"]["end"]})
    for slot in s.get("tsns_cp_slots") or []:
        slot["office"] = _normalize_slot_offices(slot.get("office"))


def render():
    _init()
    st.session_state.tsns_page_title = "模块一 · 新建项目"
    st.caption("UI 初稿 · 示意数据 · 不含业务逻辑")
    ui_common.stepper(STEPS, st.session_state.tsns_cp_step)
    st.divider()
    {1: _step1, 2: step2, 3: step3, 4: step4}[st.session_state.tsns_cp_step]()
    _footer()


def _validate_step1() -> list[str]:
    """校验项目基本信息 12 项必填，返回缺失/非法项中文名列表。"""
    f = st.session_state.tsns_cp_form
    missing = []
    if not str(f.get("name") or "").strip():
        missing.append("项目名称 Engagement Name")
    opp = str(f.get("opp_code") or "").strip()
    if not opp:
        missing.append("Opp. code")
    else:
        # 与 Project List「Opp_code」列比对唯一性
        from src.data_loader import load_project_list
        pl = load_project_list()
        opp_norm = str(int(opp)) if opp.isdigit() else opp
        existing = set(pl["Opp_code"].dropna().astype(str).str.strip().tolist())
        if opp_norm in existing or opp in existing:
            missing.append(f"Opp. code（与 Project List Opp_code 重复：{opp}）")
    if not str(f.get("ep") or "").strip() or f.get("ep") == "请选择…":
        missing.append("EP（Engagement Partner）")
    if not str(f.get("em") or "").strip() or f.get("em") == "请选择…":
        missing.append("EM（Engagement Manager）")
    if f.get("budget") is None or (isinstance(f.get("budget"), (int, float)) and float(f["budget"]) <= 0):
        missing.append("项目预算（CNY）")
    if f.get("frr") is None:
        missing.append("FRR")
    if not f.get("begin"):
        missing.append("项目开始日期")
    if not f.get("end"):
        missing.append("项目结束日期")
    elif f.get("begin") and f["end"] < f["begin"]:
        missing.append("项目结束日期（须 ≥ 开始日期）")
    if not f.get("sector"):
        missing.append("所属行业 Sector")
    if not f.get("client_type"):
        missing.append("Client Type")
    if not f.get("direction"):
        missing.append("Project Direction")
    if not f.get("occupancy_type"):
        missing.append("Occupancy Type")
    # 至少 1 个坑位且 Grade 必填
    slots = st.session_state.get("tsns_cp_slots") or []
    if not slots:
        missing.append("个人要求 · 至少 1 个员工坑位")
    else:
        for i, s in enumerate(slots, 1):
            if not s.get("grade"):
                missing.append(f"坑位 #{i} 级别 Grade")
            if s.get("begin") and s.get("end") and s["end"] < s["begin"]:
                missing.append(f"坑位 #{i} Booking 结束（须 ≥ 开始）")
    return missing


def _footer():
    step = st.session_state.tsns_cp_step
    hints = {1: "Step 1 / 4 · 填写项目信息后进入预算校验",
             2: "Step 2 / 4 · 预算通过后方可进入推荐",
             3: "Step 3 / 4 · 为每个坑位确认人选与 Booking 日期",
             4: "Step 4 / 4 · 确认汇总后创建项目"}
    st.divider()
    # Step 1 校验失败时展示提示
    errs = st.session_state.pop("tsns_cp_step1_errors", None)
    if errs:
        st.error("请先补全以下必填项后再进入下一步：\n\n- " + "\n- ".join(errs))

    c1, c2 = st.columns([3, 2])
    c1.caption(hints[step])
    cols = c2.columns(2)
    if cols[0].button("上一步", disabled=(step == 1), use_container_width=True):
        st.session_state.tsns_cp_step = step - 1
        st.rerun()
    if step < 4:
        blocked = (step == 2 and not st.session_state.get("tsns_cp_budget_ok", False))
        if cols[1].button("下一步", type="primary", disabled=blocked, use_container_width=True):
            if step == 1:
                missing = _validate_step1()
                if missing:
                    st.session_state.tsns_cp_step1_errors = missing
                    st.rerun()
            st.session_state.tsns_cp_step = step + 1
            st.rerun()
    else:
        ok = st.session_state.get("tsns_cp_exact_ok", False)
        if cols[1].button("创建项目", type="primary", disabled=not ok, use_container_width=True):
            do_create()
            st.success("项目已创建并写入三表。")
            st.balloons()


def _step1():
    ui_common.step_heading("Step 1 · 项目基本信息与人员要求")
    f = st.session_state.tsns_cp_form
    ui_common.section_title("项目基本信息", "对应需求 4.1.1 · 12 项必填")
    c1, c2 = st.columns(2)
    f["name"] = c1.text_input("项目名称 Engagement Name *", value=f["name"])
    f["opp_code"] = c2.text_input("Opp. code *", value=f["opp_code"], help="唯一键：Opp_code + occupancy_type")
    staff_df = load_all()["staff"]
    # EP 仅 Grade=P（合伙人）；历史 EP 若不在列表中仍保留显示
    ep_partners = (
        staff_df[staff_df["Grade"].astype(str).str.strip().str.upper() == "P"]["Staff"]
        .astype(str).str.strip()
    )
    ep_names = sorted({n for n in ep_partners.tolist() if n and n.lower() != "nan"})
    cur_ep = (f.get("ep") or "").strip()
    if cur_ep and cur_ep not in ep_names:
        ep_names = [cur_ep] + ep_names
    ep_choices = ["请选择…"] + ep_names
    em_choices = ["请选择…"] + sorted(staff_df["Staff"].astype(str).str.strip().unique().tolist())
    c1, c2 = st.columns(2)
    ep_sel = c1.selectbox("EP（Engagement Partner）*", ep_choices, index=_idx(ep_choices, f["ep"] or "请选择…"))
    em_sel = c2.selectbox("EM（Engagement Manager）*", em_choices, index=_idx(em_choices, f["em"] or "请选择…"))
    f["ep"] = "" if ep_sel == "请选择…" else ep_sel
    f["em"] = "" if em_sel == "请选择…" else em_sel
    c1, c2, c3 = st.columns(3)
    f["budget"] = c1.number_input("项目预算（CNY）*", value=float(f["budget"]), step=10000.0)
    f["frr"] = c2.number_input("FRR *", min_value=0.0, max_value=1.0, value=float(f["frr"]), step=0.01)
    f["occupancy_type"] = c3.selectbox("Occupancy Type *", enums.OCCUPANCY_TYPES_PROJECT,
                                       index=_idx(enums.OCCUPANCY_TYPES_PROJECT, f["occupancy_type"]))
    c1, c2 = st.columns(2)
    f["begin"] = c1.date_input("项目开始日期 *", value=f["begin"], key="tsns_cp_proj_begin")
    f["end"] = c2.date_input("项目结束日期 *", value=f["end"], key="tsns_cp_proj_end", help="须 ≥ 开始日期")
    ref = st.session_state.tsns_cp_proj_dates_ref
    if f["begin"] != ref["begin"] or f["end"] != ref["end"]:
        _sync_slot_booking_with_project(ref["begin"], ref["end"], f["begin"], f["end"])
        ref["begin"], ref["end"] = f["begin"], f["end"]
    c1, c2, c3 = st.columns(3)
    f["sector"] = c1.selectbox("所属行业 Sector *", enums.SECTORS, index=_idx(enums.SECTORS, f["sector"]))
    f["client_type"] = c2.selectbox("Client Type *", enums.CLIENT_TYPES, index=_idx(enums.CLIENT_TYPES, f["client_type"]))
    f["direction"] = c3.selectbox("Project Direction *", enums.PROJECT_DIRECTIONS, index=_idx(enums.PROJECT_DIRECTIONS, f["direction"]))
    st.divider()
    ui_common.section_title("共享要求", "所有坑位硬性门槛 · 可多选 · 空则跳过该筛")
    # 与修改项目一致：只用稳定 key，不用 default=，避免与 widget state 互抢
    for _k, _v in (
        ("tsns_cp_ms_sectors", f.get("sectors") or []),
        ("tsns_cp_ms_client_types", f.get("client_types") or []),
        ("tsns_cp_ms_directions", f.get("directions") or []),
    ):
        if _k not in st.session_state:
            st.session_state[_k] = list(_v)
    prev = (
        tuple(f.get("sectors") or []),
        tuple(f.get("client_types") or []),
        tuple(f.get("directions") or []),
    )
    c1, c2, c3 = st.columns(3)
    f["sectors"] = c1.multiselect("所属行业 Sector（多选）", enums.SECTORS, key="tsns_cp_ms_sectors")
    f["client_types"] = c2.multiselect("Client Type（多选）", enums.CLIENT_TYPES, key="tsns_cp_ms_client_types")
    f["directions"] = c3.multiselect("Project Direction（多选）", enums.PROJECT_DIRECTIONS, key="tsns_cp_ms_directions")
    if prev != (tuple(f["sectors"]), tuple(f["client_types"]), tuple(f["directions"])):
        st.session_state.pop("tsns_cp_rec_cache", None)
    st.divider()
    ui_common.section_title("个人要求 · 坑位表", "每行一个待填坑位 · Booking 默认跟随项目起止（手改后不再覆盖）")
    _slot_editor(st.session_state.tsns_cp_slots)
    if st.button("+ 添加员工坑位", type="primary"):
        st.session_state.tsns_cp_slots.append({"grade": "C", "office": [], "begin": f["begin"], "end": f["end"]})
        st.rerun()


def _slot_editor(slots):
    if not slots:
        st.info("尚无坑位，请点击「添加员工坑位」。")
        return
    head = st.columns([0.4, 1, 1.4, 1.1, 1.1, 0.6])
    for i, t in enumerate(["#", "级别 Grade", "办公室 Location（可多选）", "Booking 开始", "Booking 结束", ""]):
        # 必填星号单独渲染，避免 **...* 被 Markdown 吃掉
        if t == "级别 Grade":
            head[i].markdown("**级别 Grade** <span style='color:#e53935'>*</span>", unsafe_allow_html=True)
        elif t:
            head[i].markdown(f"**{t}**")
        else:
            head[i].markdown("")
    for idx, slot in enumerate(slots):
        c0, c1, c2, c3, c4, c5 = st.columns([0.4, 1, 1.4, 1.1, 1.1, 0.6])
        c0.markdown(f"**#{idx + 1}**")
        slot["grade"] = c1.selectbox(
            f"g{idx}",
            enums.GRADES,
            index=_idx(enums.GRADES, slot["grade"]),
            key=f"tsns_cp_g_{idx}",
            label_visibility="collapsed",
        )
        okey = f"tsns_cp_slot_o_{idx}"
        if okey not in st.session_state:
            st.session_state[okey] = [
                o for o in _normalize_slot_offices(slot.get("office")) if o in enums.LOCATIONS
            ]
        slot["office"] = c2.multiselect(
            f"o{idx}",
            enums.LOCATIONS,
            key=okey,
            label_visibility="collapsed",
            placeholder="不限",
        )
        slot["begin"] = c3.date_input(
            f"b{idx}", value=slot["begin"], key=f"tsns_cp_slot_b_{idx}", label_visibility="collapsed")
        slot["end"] = c4.date_input(
            f"e{idx}", value=slot["end"], key=f"tsns_cp_slot_e_{idx}", label_visibility="collapsed")
        if c5.button("删除", key=f"tsns_cp_del{idx}"):
            st.session_state.tsns_cp_slots.pop(idx)
            st.rerun()
