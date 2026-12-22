"""模块一 · 新建项目（4 步向导）。预算未通过禁止下一步 / 禁止保存。"""
from __future__ import annotations

import uuid
from datetime import date, timedelta

import streamlit as st

from src import enums, ui_common
from src.create_steps import do_create, step2, step3, step4
from src.data_loader import load_all
from src.em_rules import EM_GRADES, list_em_candidates

STEPS = [("项目信息", "基本信息 + 坑位要求"), ("预算初校验", "按坑位估算成本"),
         ("加权抽签", "自动/接受拒绝 + Booking"), ("确认创建", "二次校验 + 汇总写入")]
# 升版本会清掉坑位 widget key，避免旧状态卡死 Location/删除/添加
_DEFAULTS_VER = 17  # Occupancy 强制显式选择（不再默认 confirmed）


def _stable_enums() -> dict:
    """enums.* 每次返回新 list，会导致 multiselect/selectbox 选项被当成变更而回滚。"""
    ss = st.session_state
    if ss.get("_tsns_enum_ver") != _DEFAULTS_VER:
        ss["_tsns_enum_ver"] = _DEFAULTS_VER
        ss["_tsns_enum_grades"] = list(enums.GRADES)
        ss["_tsns_enum_locations"] = list(enums.LOCATIONS)
        ss["_tsns_enum_sectors"] = list(enums.SECTORS)
        ss["_tsns_enum_clients"] = list(enums.CLIENT_TYPES)
        ss["_tsns_enum_dirs"] = list(enums.PROJECT_DIRECTIONS)
        ss["_tsns_enum_occ"] = list(enums.OCCUPANCY_TYPES_PROJECT)
    return {
        "grades": ss["_tsns_enum_grades"],
        "locations": ss["_tsns_enum_locations"],
        "sectors": ss["_tsns_enum_sectors"],
        "clients": ss["_tsns_enum_clients"],
        "dirs": ss["_tsns_enum_dirs"],
        "occ": ss["_tsns_enum_occ"],
    }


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
    """项目起止变更时：坑位 / EM Booking 仍等于旧项目日期的，跟随到新日期；已手改的保留。"""
    for slot in st.session_state.get("tsns_cp_slots") or []:
        sid = slot.get("id")
        if slot.get("begin") == old_begin and new_begin != old_begin:
            slot["begin"] = new_begin
            if sid:
                st.session_state[f"tsns_cp_slot_b_{sid}"] = new_begin
        if slot.get("end") == old_end and new_end != old_end:
            slot["end"] = new_end
            if sid:
                st.session_state[f"tsns_cp_slot_e_{sid}"] = new_end
    f = st.session_state.get("tsns_cp_form") or {}
    if f.get("em_begin") == old_begin and new_begin != old_begin:
        f["em_begin"] = new_begin
        st.session_state["tsns_cp_em_begin"] = new_begin
    if f.get("em_end") == old_end and new_end != old_end:
        f["em_end"] = new_end
        st.session_state["tsns_cp_em_end"] = new_end


def _blank_form(begin, end):
    return {
        "name": "", "opp_code": "", "ep": "", "em": "",
        "ep_staff_no": "", "em_staff_no": "",
        "em_grade": "", "em_filter_grade": "C", "em_offices": [],
        "em_pct": 100, "em_begin": begin, "em_end": end,
        "budget": 200000, "frr": 0.20,
        "begin": begin, "end": end, "sector": enums.SECTORS[0],
        "client_type": "Other", "direction": "Outbound", "occupancy_type": "",
        "sectors": ["IM - Auto", "TMT"], "client_types": ["PEVC", "Other"], "directions": ["Outbound"],
    }


def _new_slot_id() -> str:
    return uuid.uuid4().hex[:10]


def _blank_slots(begin, end):
    return [
        {"id": _new_slot_id(), "grade": "C", "office": ["SH"], "begin": begin, "end": end, "allocation_pct": 100},
        {"id": _new_slot_id(), "grade": "B1", "office": [], "begin": begin, "end": end, "allocation_pct": 100},
        {"id": _new_slot_id(), "grade": "A1", "office": ["SH"], "begin": begin, "end": end, "allocation_pct": 100},
    ]


def _ensure_slot_ids(slots: list) -> None:
    for slot in slots or []:
        if not slot.get("id"):
            slot["id"] = _new_slot_id()


def _clear_slot_widget_keys(slot_id: str | None = None) -> None:
    """清坑位相关 widget key。slot_id=None 时清全部坑位 key。"""
    s = st.session_state
    prefixes = (
        "tsns_cp_slot_o_", "tsns_cp_g_", "tsns_cp_pct_",
        "tsns_cp_slot_b_", "tsns_cp_slot_e_", "tsns_cp_del_",
    )
    for k in list(s.keys()):
        if not isinstance(k, str):
            continue
        if slot_id is not None:
            if any(k == f"{p}{slot_id}" for p in prefixes):
                del s[k]
            continue
        if k.startswith(prefixes):
            del s[k]


def _clear_create_widget_keys():
    """只清 widget key；勿用过短前缀（曾用 tsns_cp_de 误删 tsns_cp_defaults_ver，导致每轮重置坑位）。"""
    s = st.session_state
    _clear_slot_widget_keys(None)
    prefix_ok = (
        "tsns_cp_ms_",
        "tsns_cp_draw_",       # 抽签按钮，勿匹配 tsns_cp_draws 数据字典
        "tsns_cp_accept_",
        "tsns_cp_reject_",
        "tsns_cp_redraw_",
        "tsns_cp_tent_",
        "tsns_cp_unlock_",
    )
    exact = {
        "tsns_cp_proj_begin", "tsns_cp_proj_end", "tsns_cp_file_uploader",
        "tsns_cp_ep_no", "tsns_cp_em_no",
        "tsns_cp_em_begin", "tsns_cp_em_end", "tsns_cp_em_pct",
        "tsns_cp_em_g", "tsns_cp_em_offices",
        "tsns_cp_name", "tsns_cp_opp", "tsns_cp_budget", "tsns_cp_frr",
        "tsns_cp_occ", "tsns_cp_sector", "tsns_cp_client", "tsns_cp_direction",
        "tsns_cp_add_slot", "tsns_cp_clear_uploads",
        "tsns_cp_confirm_occ_confirmed",
    }
    for k in list(s.keys()):
        if not isinstance(k, str):
            continue
        if k.startswith(prefix_ok) or k in exact:
            del s[k]


def _add_slot_row() -> None:
    """直接改 session（勿用 on_click：st.Page 嵌套下经常不触发）。"""
    f = st.session_state.get("tsns_cp_form") or {}
    begin, end = f.get("begin"), f.get("end")
    if begin is None or end is None:
        begin, end = _default_dates()
    slots = list(st.session_state.get("tsns_cp_slots") or [])
    slots.append({
        "id": _new_slot_id(),
        "grade": "C",
        "office": [],
        "begin": begin,
        "end": end,
        "allocation_pct": 100,
    })
    st.session_state.tsns_cp_slots = slots


def _del_slot_row(slot_id: str) -> None:
    slots = list(st.session_state.get("tsns_cp_slots") or [])
    st.session_state.tsns_cp_slots = [s for s in slots if s.get("id") != slot_id]
    _clear_slot_widget_keys(slot_id)


def reset_create_session():
    """创建成功后清空向导，避免下一单残留上一项目。"""
    begin, end = _default_dates()
    s = st.session_state
    s["tsns_cp_defaults_ver"] = _DEFAULTS_VER
    s["tsns_cp_step"] = 1
    s["tsns_cp_form"] = _blank_form(begin, end)
    s["tsns_cp_slots"] = _blank_slots(begin, end)
    s["tsns_cp_picks"] = {}
    s["tsns_cp_dates"] = {}
    s["tsns_cp_draws"] = {}
    s["tsns_cp_uploads"] = []
    s["tsns_cp_proj_dates_ref"] = {"begin": begin, "end": end}
    s.pop("tsns_cp_rec_cache", None)
    s.pop("tsns_cp_budget_ok", None)
    s.pop("tsns_cp_exact_ok", None)
    _clear_create_widget_keys()


def _init():
    s = st.session_state
    begin, end = _default_dates()
    if s.get("tsns_cp_defaults_ver") != _DEFAULTS_VER:
        s["tsns_cp_defaults_ver"] = _DEFAULTS_VER
        s["tsns_cp_form"] = _blank_form(begin, end)
        s["tsns_cp_slots"] = _blank_slots(begin, end)
        s["tsns_cp_picks"] = {}
        s["tsns_cp_dates"] = {}
        s["tsns_cp_draws"] = {}
        s["tsns_cp_uploads"] = []
        s["tsns_cp_proj_dates_ref"] = {"begin": begin, "end": end}
        s.pop("tsns_cp_rec_cache", None)
        _clear_create_widget_keys()
    s.setdefault("tsns_cp_step", 1)
    s.setdefault("tsns_cp_form", _blank_form(begin, end))
    s.setdefault("tsns_cp_slots", _blank_slots(begin, end))
    s.setdefault("tsns_cp_picks", {})
    s.setdefault("tsns_cp_dates", {})
    s.setdefault("tsns_cp_draws", {})
    s.setdefault("tsns_cp_uploads", [])
    s.setdefault("tsns_cp_proj_dates_ref", {"begin": s["tsns_cp_form"]["begin"], "end": s["tsns_cp_form"]["end"]})
    f = s["tsns_cp_form"]
    f.setdefault("ep_staff_no", "")
    f.setdefault("em_staff_no", "")
    _ensure_slot_ids(s.get("tsns_cp_slots") or [])
    for slot in s.get("tsns_cp_slots") or []:
        # 仅规范化类型；勿覆盖 widget 尚未写回的值
        if "allocation_pct" not in slot:
            slot["allocation_pct"] = 100
        if not isinstance(slot.get("office"), list):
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
        # 终局 Opp 可 confirmed 复用；在跑/锁定仍拦截（与 do_create / resolve_opp_for_create 一致）
        from src.lifecycle import resolve_opp_for_create
        mode, mode_msg = resolve_opp_for_create(opp)
        occ = str(f.get("occupancy_type") or "").strip().lower()
        if mode == "block":
            missing.append(f"Opp. code（{mode_msg}）")
        elif mode == "reuse_confirmed" and occ != "confirmed":
            missing.append(
                f"Opp. code（{opp} 已有终局记录，复用新建仅允许 Occupancy Type = confirmed；"
                "请改选 confirmed 或换新 Opp）"
            )
    if not str(f.get("ep_staff_no") or "").strip():
        missing.append("EP（Engagement Partner）")
    if not str(f.get("em_staff_no") or "").strip():
        missing.append("EM（Engagement Manager）")
    else:
        from src.em_rules import is_em_grade
        from src.capacity import check_capacity
        eg = str(f.get("em_grade") or "")
        if not eg:
            staff_df = load_all()["staff"]
            hit = staff_df[staff_df["StaffNo"].astype(str) == str(f["em_staff_no"])]
            if not hit.empty:
                eg = str(hit.iloc[0].get("Grade") or "")
                f["em_grade"] = eg
        if not is_em_grade(eg):
            missing.append(f"EM 职级须为 {'/'.join(EM_GRADES)}（当前 {eg or '空'}）")
        eb, ee = f.get("em_begin") or f.get("begin"), f.get("em_end") or f.get("end")
        if eb and ee and ee < eb:
            missing.append("EM Booking 结束（须 ≥ 开始）")
        elif eb and ee:
            occ = str(f.get("occupancy_type") or "confirmed").strip().lower()
            pct = int(f.get("em_pct") or 100)
            if pct not in (50, 100):
                pct = 100
            cap = check_capacity(str(f["em_staff_no"]), eb, ee, occ, pct)
            if not cap.ok:
                missing.append(
                    f"EM 产能不足（{cap.reasons[0] if cap.reasons else '区间不可订'}）"
                )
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
             3: "Step 3 / 4 · 各坑位抽签接受/拒绝并确认 Booking",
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
            reset_create_session()
            st.success("项目已创建并写入三表。表单已清空，可继续新建。")
            st.balloons()
            st.rerun()


def _em_picker_section(f: dict, staff_df, name_by_no: dict) -> None:
    """独立于坑位表：指定 EM。筛选行 layout 与「个人要求」坑位行一致。"""
    from src.em_rules import is_em_grade

    ui_common.section_title(
        "EM 指定",
        f"职级限 {' / '.join(EM_GRADES)} · 筛选项同个人要求坑位 · 按经历得分排序 · 占产能/进预算",
    )
    occ = str(f.get("occupancy_type") or "confirmed").strip().lower()
    en = _stable_enums()
    em_grades = list(EM_GRADES)
    locations = en["locations"]
    pct_opts = [50, 100]

    f.setdefault("em_pct", 100)
    f.setdefault("em_begin", f.get("begin"))
    f.setdefault("em_end", f.get("end"))
    f.setdefault("em_filter_grade", "C" if "C" in em_grades else em_grades[0])
    f.setdefault("em_offices", [])

    # 与坑位表同一套列宽
    head = st.columns([0.35, 0.9, 1.2, 0.7, 1.0, 1.0, 0.55])
    for i, t in enumerate(["#", "级别 Grade", "办公室 Location", "占用%", "Booking 开始", "Booking 结束", ""]):
        if t == "级别 Grade":
            head[i].markdown("**级别 Grade** <span style='color:#e53935'>*</span>", unsafe_allow_html=True)
        elif t:
            head[i].markdown(f"**{t}**")
        else:
            head[i].markdown("")

    gkey, okey, pkey = "tsns_cp_em_g", "tsns_cp_em_offices", "tsns_cp_em_pct"
    bkey, ekey = "tsns_cp_em_begin", "tsns_cp_em_end"
    if gkey not in st.session_state:
        g0 = f.get("em_filter_grade") or f.get("em_grade") or "C"
        st.session_state[gkey] = g0 if g0 in em_grades else em_grades[0]
    if okey not in st.session_state:
        st.session_state[okey] = [
            o for o in (f.get("em_offices") or []) if o in locations
        ]
    if pkey not in st.session_state:
        p0 = int(f.get("em_pct") or 100)
        st.session_state[pkey] = p0 if p0 in pct_opts else 100
    if bkey not in st.session_state:
        st.session_state[bkey] = f.get("em_begin") or f.get("begin") or date.today()
    if ekey not in st.session_state:
        st.session_state[ekey] = f.get("em_end") or f.get("end") or date.today()

    c0, c1, c2, c3, c4, c5, c6 = st.columns([0.35, 0.9, 1.2, 0.7, 1.0, 1.0, 0.55])
    c0.markdown("**EM**")
    f["em_filter_grade"] = c1.selectbox(
        "em_g", em_grades, key=gkey, label_visibility="collapsed",
    )
    f["em_offices"] = c2.multiselect(
        "em_o", locations, key=okey, label_visibility="collapsed",
        placeholder="不限",
    )
    f["em_pct"] = c3.selectbox(
        "em_pct", pct_opts, key=pkey, label_visibility="collapsed",
    )
    f["em_begin"] = c4.date_input("em_b", key=bkey, label_visibility="collapsed")
    f["em_end"] = c5.date_input("em_e", key=ekey, label_visibility="collapsed")
    c6.markdown("")

    cand = list_em_candidates(
        f["em_begin"], f["em_end"], occ, f["em_pct"],
        grades=[f["em_filter_grade"]] if f.get("em_filter_grade") else [],
        offices=f.get("em_offices") or [],
        sectors=f.get("sectors") or [],
        directions=f.get("directions") or [],
        client_types=f.get("client_types") or [],
        include_staff_no=str(f.get("em_staff_no") or ""),
    )
    em_nos = cand["StaffNo"].astype(str).tolist() if not cand.empty else []
    cur = str(f.get("em_staff_no") or "").strip()
    if cur and cur not in em_nos:
        em_nos = [cur] + em_nos
    choices = [""] + em_nos

    def _fmt_em(no):
        if not no:
            return "请选择…"
        hit = cand[cand["StaffNo"].astype(str) == str(no)] if not cand.empty else None
        if hit is not None and not hit.empty:
            r = hit.iloc[0]
            sc = int(r.get("score") or 0)
            return (
                f"{r.get('Staff') or no} · {no} · Grade {r.get('Grade') or ''} · "
                f"{r.get('Location') or ''} · 得分 {sc}"
            )
        return f"{name_by_no.get(no, no)} · {no}"

    if "tsns_cp_em_no" not in st.session_state:
        st.session_state.tsns_cp_em_no = cur if cur in choices else ""
    if st.session_state.get("tsns_cp_em_no") not in choices:
        st.session_state.tsns_cp_em_no = ""

    em_sel = st.selectbox(
        "EM（Engagement Manager）*",
        choices,
        format_func=_fmt_em,
        key="tsns_cp_em_no",
        help="按共享要求经历得分降序；筛选项同个人要求坑位行。",
    )
    f["em_staff_no"] = em_sel or ""
    f["em"] = name_by_no.get(f["em_staff_no"], f.get("em") or "")
    if f["em_staff_no"]:
        hit = staff_df[staff_df["StaffNo"].astype(str) == str(f["em_staff_no"])]
        if not hit.empty:
            f["em_grade"] = str(hit.iloc[0].get("Grade") or "")
            if not is_em_grade(f["em_grade"]):
                st.warning(f"当前 EM 职级 {f['em_grade']} 不在允许范围 {'/'.join(EM_GRADES)}。")
    else:
        f["em_grade"] = ""
    if cand.empty:
        st.caption("无可用 EM：请调整 Grade / Location / 日期 / 占用% 或 Occupancy Type。")
    else:
        top = int(cand.iloc[0].get("score") or 0)
        st.caption(
            f"可选 {len(em_nos)} 人（按得分降序，最高 {top}）。"
            "得分来自共享要求 Sector / Direction / Client。"
        )


def _step1():
    ui_common.step_heading("Step 1 · 项目基本信息与人员要求")
    f = st.session_state.tsns_cp_form
    en = _stable_enums()
    ui_common.section_title("项目基本信息", "对应需求 4.1.1 · 12 项必填")
    c1, c2 = st.columns(2)
    if "tsns_cp_name" not in st.session_state:
        st.session_state.tsns_cp_name = f.get("name") or ""
    if "tsns_cp_opp" not in st.session_state:
        st.session_state.tsns_cp_opp = f.get("opp_code") or ""
    f["name"] = c1.text_input("项目名称 Engagement Name *", key="tsns_cp_name")
    f["opp_code"] = c2.text_input(
        "Opp. code *",
        key="tsns_cp_opp",
        help="在跑项目不可重复；已撤销/结束后可用同 Opp 新建 confirmed（复用）。",
    )
    staff_df = load_all()["staff"].copy()
    staff_df["StaffNo"] = staff_df["StaffNo"].astype(str).str.strip()
    staff_df["Staff"] = staff_df["Staff"].astype(str).str.strip()
    ep_df = staff_df[staff_df["Grade"].astype(str).str.strip().str.upper() == "P"]
    ep_nos = ep_df["StaffNo"].tolist()
    name_by_no = dict(zip(staff_df["StaffNo"], staff_df["Staff"]))

    def _fmt(no, _m=name_by_no):
        if no == "":
            return "请选择…"
        return f"{_m.get(no, no)} · {no}"

    cur_ep_no = (f.get("ep_staff_no") or "").strip()
    if cur_ep_no and cur_ep_no not in ep_nos:
        ep_nos = [cur_ep_no] + ep_nos
    ep_choices = [""] + ep_nos
    if "tsns_cp_ep_no" not in st.session_state:
        st.session_state.tsns_cp_ep_no = cur_ep_no if cur_ep_no in ep_choices else ""
    ep_sel = st.selectbox(
        "EP（Engagement Partner）*",
        ep_choices,
        format_func=_fmt,
        key="tsns_cp_ep_no",
        help="按工号唯一标识；可见性也用工号匹配",
    )
    f["ep_staff_no"] = ep_sel or ""
    f["ep"] = name_by_no.get(f["ep_staff_no"], f.get("ep") or "")

    if "tsns_cp_budget" not in st.session_state:
        st.session_state.tsns_cp_budget = float(f.get("budget") or 200000)
    if "tsns_cp_frr" not in st.session_state:
        st.session_state.tsns_cp_frr = float(f.get("frr") or 0.2)
    # Occupancy：禁止默认 confirmed（用户常漏改）；强制显式选择
    _occ_ordered = [x for x in ("tentative", "confirmed") if x in en["occ"]]
    for x in en["occ"]:
        if x not in _occ_ordered:
            _occ_ordered.append(x)
    occ_opts = [""] + _occ_ordered
    if "tsns_cp_occ" not in st.session_state:
        occ0 = str(f.get("occupancy_type") or "").strip()
        st.session_state.tsns_cp_occ = occ0 if occ0 in en["occ"] else ""
    elif st.session_state.get("tsns_cp_occ") not in occ_opts:
        st.session_state.tsns_cp_occ = ""
    c1, c2, c3 = st.columns(3)
    f["budget"] = c1.number_input("项目预算（CNY）*", step=10000.0, key="tsns_cp_budget")
    f["frr"] = c2.number_input("FRR *", min_value=0.0, max_value=1.0, step=0.01, key="tsns_cp_frr")
    f["occupancy_type"] = c3.selectbox(
        "Occupancy Type *",
        occ_opts,
        key="tsns_cp_occ",
        format_func=lambda x: "请选择…" if not x else x,
        help="多数新项目应选 tentative。仅已敲定、要实占产能时选 confirmed。",
    )
    if str(f.get("occupancy_type") or "").strip().lower() == "confirmed":
        ui_common.alert(
            "warning",
            "当前为 confirmed（已确认）",
            "将立即实占产能、写入经历，且不可改回 tentative。"
            "若仍是意向项目，请改选「tentative · 意向」。",
        )
    elif not str(f.get("occupancy_type") or "").strip():
        st.caption("请选择占用类型：意向选 tentative；已敲定选 confirmed。")

    if "tsns_cp_proj_begin" not in st.session_state:
        st.session_state.tsns_cp_proj_begin = f.get("begin") or date.today()
    if "tsns_cp_proj_end" not in st.session_state:
        st.session_state.tsns_cp_proj_end = f.get("end") or (date.today() + timedelta(days=7))
    c1, c2 = st.columns(2)
    f["begin"] = c1.date_input("项目开始日期 *", key="tsns_cp_proj_begin")
    f["end"] = c2.date_input("项目结束日期 *", key="tsns_cp_proj_end", help="须 ≥ 开始日期")
    ref = st.session_state.tsns_cp_proj_dates_ref
    if f["begin"] != ref["begin"] or f["end"] != ref["end"]:
        _sync_slot_booking_with_project(ref["begin"], ref["end"], f["begin"], f["end"])
        ref["begin"], ref["end"] = f["begin"], f["end"]

    if "tsns_cp_sector" not in st.session_state:
        st.session_state.tsns_cp_sector = f.get("sector") if f.get("sector") in en["sectors"] else en["sectors"][0]
    if "tsns_cp_client" not in st.session_state:
        st.session_state.tsns_cp_client = f.get("client_type") if f.get("client_type") in en["clients"] else en["clients"][0]
    if "tsns_cp_direction" not in st.session_state:
        st.session_state.tsns_cp_direction = f.get("direction") if f.get("direction") in en["dirs"] else en["dirs"][0]
    c1, c2, c3 = st.columns(3)
    f["sector"] = c1.selectbox("所属行业 Sector *", en["sectors"], key="tsns_cp_sector")
    f["client_type"] = c2.selectbox("Client Type *", en["clients"], key="tsns_cp_client")
    f["direction"] = c3.selectbox("Project Direction *", en["dirs"], key="tsns_cp_direction")

    # 顺序：项目资料 → 共享要求 → EM 指定 → 个人要求（EM 及以下为选人）
    st.divider()
    ui_common.section_title("项目资料（可选）", "上传至 staffing_utils/uploads/{YYYYMMDD}_{Opp}_{Name}/")
    up = st.file_uploader(
        "项目资料（可选）",
        accept_multiple_files=True,
        key="tsns_cp_file_uploader",
    )
    if up:
        st.session_state.tsns_cp_uploads = [
            {"name": fobj.name, "bytes": fobj.getvalue()} for fobj in up
        ]
    n_up = len(st.session_state.get("tsns_cp_uploads") or [])
    if n_up:
        names = "、".join(x.get("name", "") for x in st.session_state.tsns_cp_uploads)
        st.caption(f"已暂存 {n_up} 个文件（{names}），创建时写入 uploads/。")
    if n_up and st.button("清除已暂存资料", key="tsns_cp_clear_uploads"):
        st.session_state.tsns_cp_uploads = []
        st.rerun()

    st.divider()
    ui_common.section_title("共享要求", "所有坑位硬性门槛 · 可多选 · 空则跳过该筛")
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
    f["sectors"] = c1.multiselect("所属行业 Sector（多选）", en["sectors"], key="tsns_cp_ms_sectors")
    f["client_types"] = c2.multiselect("Client Type（多选）", en["clients"], key="tsns_cp_ms_client_types")
    f["directions"] = c3.multiselect("Project Direction（多选）", en["dirs"], key="tsns_cp_ms_directions")
    if prev != (tuple(f["sectors"]), tuple(f["client_types"]), tuple(f["directions"])):
        st.session_state.pop("tsns_cp_rec_cache", None)

    st.divider()
    _em_picker_section(f, staff_df, name_by_no)

    st.divider()
    ui_common.section_title("个人要求 · 坑位表", "每行一个待填坑位 · Booking 默认跟随项目起止（手改后不再覆盖）")
    _slot_editor()
    if st.button("+ 添加员工坑位", type="primary", key="tsns_cp_add_slot"):
        _add_slot_row()
        st.rerun()


def _slot_editor():
    slots = list(st.session_state.get("tsns_cp_slots") or [])
    if not slots:
        st.info("尚无坑位，请点击「添加员工坑位」。")
        return
    _ensure_slot_ids(slots)
    en = _stable_enums()
    grades, locations = en["grades"], en["locations"]
    pct_opts = [50, 100]
    head = st.columns([0.35, 0.9, 1.2, 0.7, 1.0, 1.0, 0.55])
    for i, t in enumerate(["#", "级别 Grade", "办公室 Location", "占用%", "Booking 开始", "Booking 结束", ""]):
        if t == "级别 Grade":
            head[i].markdown("**级别 Grade** <span style='color:#e53935'>*</span>", unsafe_allow_html=True)
        elif t:
            head[i].markdown(f"**{t}**")
        else:
            head[i].markdown("")

    del_id = None
    for idx, slot in enumerate(slots):
        sid = slot["id"]
        c0, c1, c2, c3, c4, c5, c6 = st.columns([0.35, 0.9, 1.2, 0.7, 1.0, 1.0, 0.55])
        c0.markdown(f"**#{idx + 1}**")

        gkey, okey, pkey = f"tsns_cp_g_{sid}", f"tsns_cp_slot_o_{sid}", f"tsns_cp_pct_{sid}"
        bkey, ekey = f"tsns_cp_slot_b_{sid}", f"tsns_cp_slot_e_{sid}"

        if gkey not in st.session_state:
            g0 = slot.get("grade")
            st.session_state[gkey] = g0 if g0 in grades else grades[0]
        if okey not in st.session_state:
            st.session_state[okey] = [
                o for o in _normalize_slot_offices(slot.get("office")) if o in locations
            ]
        if pkey not in st.session_state:
            cur_pct = int(slot.get("allocation_pct") or 100)
            st.session_state[pkey] = cur_pct if cur_pct in pct_opts else 100
        if bkey not in st.session_state:
            st.session_state[bkey] = slot.get("begin") or date.today()
        if ekey not in st.session_state:
            st.session_state[ekey] = slot.get("end") or date.today()

        slot["grade"] = c1.selectbox(
            f"g_{sid}", grades, key=gkey, label_visibility="collapsed",
        )
        slot["office"] = c2.multiselect(
            f"o_{sid}", locations, key=okey, label_visibility="collapsed", placeholder="不限",
        )
        slot["allocation_pct"] = c3.selectbox(
            f"pct_{sid}", pct_opts, key=pkey, label_visibility="collapsed",
            format_func=lambda x: f"{x}%",
        )
        slot["begin"] = c4.date_input(f"b_{sid}", key=bkey, label_visibility="collapsed")
        slot["end"] = c5.date_input(f"e_{sid}", key=ekey, label_visibility="collapsed")
        if c6.button("删除", key=f"tsns_cp_del_{sid}"):
            del_id = sid

    # 写回整表，避免引用被后续逻辑弄丢
    st.session_state.tsns_cp_slots = slots
    if del_id:
        _del_slot_row(del_id)
        st.rerun()