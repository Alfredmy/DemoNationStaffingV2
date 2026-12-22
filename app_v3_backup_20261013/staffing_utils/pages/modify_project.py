"""模块二 · 修改项目（3 步）。预算仅警告，不阻断。"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from src import enums, ui_common
from src.data_loader import load_all, load_project_list
from src.modify_steps import do_save, step2, step3, staffing


STEPS = [("筛选与修改", "项目信息 + 人员 Booking"), ("预算校验", "草稿核算"), ("确认修改", "通过后写入")]


def _init():
    s = st.session_state
    s.setdefault("tsns_mp_step", 1)
    s.setdefault("tsns_mp_filter", {"name": "PJ", "opp": "", "ep": "", "sector": "IM - Auto",
                               "direction": "Outbound", "client": "", "occ": "engagement"})
    s.setdefault("tsns_mp_selected_opp", None)
    s.setdefault("tsns_mp_form", {})
    s.setdefault("tsns_mp_drafts", {})
    # 按 Opp 分桶；兼容旧版 list
    if "tsns_mp_removed" not in s or isinstance(s.get("tsns_mp_removed"), list):
        s["tsns_mp_removed"] = {}
    s.setdefault("tsns_mp_budget_ok", False)


def render():
    _init()
    st.session_state.tsns_page_title = "模块二 · 查询及修改项目"
    st.caption("UI 初稿 · 示意数据 · 不含业务逻辑")
    ui_common.stepper(STEPS, st.session_state.tsns_mp_step)
    {1: _step1, 2: step2, 3: step3}[st.session_state.tsns_mp_step]()
    _footer()


def _footer():
    step = st.session_state.tsns_mp_step
    hints = {1: "Step 1 / 3 · 改期/新增写入草稿，不落库",
             2: "Step 2 / 3 · 按草稿核算预算；须通过才能保存",
             3: "Step 3 / 3 · 预算通过后确认写入 Calendar"}
    st.divider()
    c1, c2 = st.columns([3, 2])
    c1.caption(hints[step])
    cols = c2.columns(2)
    if cols[0].button("上一步", disabled=(step == 1), use_container_width=True, key="tsns_mp_prev"):
        st.session_state.tsns_mp_step = step - 1
        st.rerun()
    if step < 3:
        if cols[1].button("下一步", type="primary", use_container_width=True, key="tsns_mp_next"):
            st.session_state.tsns_mp_step = step + 1
            st.rerun()
    else:
        if cols[1].button("确认修改并保存", type="primary", use_container_width=True, key="tsns_mp_save"):
            opp = st.session_state.tsns_mp_selected_opp
            form = st.session_state.tsns_mp_form.get(str(opp), {})
            err = do_save(opp, form)
            if err:
                st.error(err)
            else:
                st.success("已写入 Project List / Staff Calendar / Project Experience。")
                st.session_state.tsns_mp_step = 1
                st.rerun()


def _step1():
    ui_common.step_heading("Step 1 · 筛选并修改项目")
    st.caption("筛选项目 → 编辑基本信息 → 在甘特图中新增 / 删除 / 调整 Booking。")
    _filters()
    st.divider()
    proj = _filtered_projects()
    if proj.empty:
        st.info("无匹配项目。")
        return
    c1, c2 = st.columns([1, 3.2])
    with c1:
        ui_common.section_title("筛选结果")
        opts = proj["Opp_code"].tolist()
        cur = st.session_state.tsns_mp_selected_opp or opts[0]
        cur = cur if cur in opts else opts[0]
        st.session_state.tsns_mp_selected_opp = st.radio(
            "选择项目", opts, format_func=lambda o: _proj_label(proj, o),
            index=opts.index(cur), key="tsns_mp_proj_radio",
        )
        st.caption(f"共 {len(proj)} 个项目")
    with c2:
        _info_editor(proj)


def _filters():
    ui_common.section_title("筛选条件", "st.columns + selectbox / text_input")
    f = st.session_state.tsns_mp_filter
    cols = st.columns(3)
    f["name"] = cols[0].text_input("项目名称", value=f["name"], placeholder="关键词，如 Galaxy", key="tsns_mp_f_name")
    f["opp"] = cols[1].text_input("Opp. code", value=f["opp"], placeholder="如 652", key="tsns_mp_f_opp")
    f["ep"] = cols[2].text_input("EP", value=f["ep"], placeholder="如 Michael Johnson", key="tsns_mp_f_ep")
    cols = st.columns(4)
    f["sector"] = cols[0].selectbox(
        "Sector", [""] + enums.SECTORS,
        index=_idx([""] + enums.SECTORS, f.get("sector", "")), key="tsns_mp_f_sector",
    )
    f["direction"] = cols[1].selectbox(
        "Project Direction", [""] + enums.PROJECT_DIRECTIONS,
        index=_idx([""] + enums.PROJECT_DIRECTIONS, f.get("direction", "")), key="tsns_mp_f_direction",
    )
    f["client"] = cols[2].selectbox(
        "Client Type", [""] + enums.CLIENT_TYPES,
        index=_idx([""] + enums.CLIENT_TYPES, f.get("client", "")), key="tsns_mp_f_client",
    )
    f["occ"] = cols[3].selectbox(
        "Occupancy Type", [""] + enums.OCCUPANCY_TYPES_PROJECT,
        index=_idx([""] + enums.OCCUPANCY_TYPES_PROJECT, f.get("occ", "")), key="tsns_mp_f_occ",
    )


def _idx(opts, val, default=0):
    try:
        return opts.index(val)
    except (ValueError, AttributeError, TypeError):
        return default


def _filtered_projects() -> pd.DataFrame:
    pl = load_project_list()
    f = st.session_state.tsns_mp_filter
    df = pl.copy()
    if f["name"]:
        df = df[df["Engagement_Name"].str.contains(f["name"], case=False, na=False)]
    if f["opp"]:
        df = df[df["Opp_code"].astype(str).str.contains(f["opp"], na=False)]
    if f["ep"]:
        df = df[df["EP"].str.contains(f["ep"], case=False, na=False)]
    if f["sector"]:
        df = df[df["Sector"].astype(str).str.contains(f["sector"], case=False, na=False)]
    if f["direction"]:
        df = df[df["Project_direction"] == f["direction"]]
    if f["client"]:
        df = df[df["Client_type"] == f["client"]]
    if f["occ"]:
        df = df[df["occupancy_type"] == f["occ"]]
    return df.reset_index(drop=True)


def _proj_label(proj, opp):
    r = proj[proj["Opp_code"] == opp].iloc[0]
    return f"{r['Engagement_Name']} · Opp {opp} · {r['EP']}"


def _info_editor(proj):
    opp = st.session_state.tsns_mp_selected_opp
    if opp is None:
        return
    r = proj[proj["Opp_code"] == opp].iloc[0]
    form = st.session_state.tsns_mp_form.setdefault(str(opp), {})
    form.setdefault("name", r["Engagement_Name"])
    form.setdefault("ep", r["EP"])
    form.setdefault("em", r["EM"])
    form.setdefault("budget", float(r["budget"]) if pd.notna(r["budget"]) else 200000)
    form.setdefault("frr", float(r["FRR"]) if pd.notna(r["FRR"]) else 0.2)
    form.setdefault("begin", r["project_begin"].date() if pd.notna(r["project_begin"]) else __import__("datetime").date(2026, 7, 2))
    form.setdefault("end", r["project_end"].date() if pd.notna(r["project_end"]) else __import__("datetime").date(2026, 7, 31))
    form.setdefault("sector", r["Sector"] if pd.notna(r["Sector"]) else enums.SECTORS[0])
    form.setdefault("client", r["Client_type"] if pd.notna(r["Client_type"]) else "Other")
    form.setdefault("direction", r["Project_direction"] if pd.notna(r["Project_direction"]) else "Outbound")
    form.setdefault("occ", r["occupancy_type"] if pd.notna(r["occupancy_type"]) else "engagement")

    ui_common.section_title("项目信息修改", "字段同新建 · 可编辑")
    c1, c2 = st.columns(2)
    form["name"] = c1.text_input("项目名称 Engagement Name *", value=form["name"], key=f"tsns_mp_name_{opp}")
    c2.text_input("Opp. code *", value=str(opp), disabled=True, help="主键一般不可改（UI 示意锁定）", key=f"tsns_mp_opp_{opp}")
    staff_df = load_all()["staff"]
    # EP 仅 Grade=P（合伙人）；历史 EP 若不在列表中仍保留显示
    ep_partners = (
        staff_df[staff_df["Grade"].astype(str).str.strip().str.upper() == "P"]["Staff"]
        .astype(str).str.strip()
    )
    ep_choices = sorted({n for n in ep_partners.tolist() if n and n.lower() != "nan"})
    cur_ep = (form.get("ep") or "").strip()
    if cur_ep and cur_ep not in ep_choices:
        ep_choices = [cur_ep] + ep_choices
    if not ep_choices:
        ep_choices = [cur_ep] if cur_ep else [""]
    em_choices = sorted(staff_df["Staff"].astype(str).str.strip().unique().tolist())
    c1, c2 = st.columns(2)
    form["ep"] = c1.selectbox("EP *", ep_choices, index=_idx(ep_choices, form["ep"]), key=f"tsns_mp_ep_{opp}")
    form["em"] = c2.selectbox(
        "EM *", em_choices, index=_idx(em_choices, form["em"]),
        help="变更时可用「、」追加历史负责人", key=f"tsns_mp_em_{opp}",
    )
    c1, c2, c3 = st.columns(3)
    form["budget"] = c1.number_input(
        "项目预算（CNY）*", value=float(form["budget"]), step=10000.0, key=f"tsns_mp_budget_{opp}",
    )
    form["frr"] = c2.number_input(
        "FRR *", min_value=0.0, max_value=1.0, value=float(form["frr"]), step=0.01, key=f"tsns_mp_frr_{opp}",
    )
    form["occ"] = c3.selectbox(
        "Occupancy Type *", enums.OCCUPANCY_TYPES_PROJECT,
        index=_idx(enums.OCCUPANCY_TYPES_PROJECT, form["occ"]), key=f"tsns_mp_occ_{opp}",
    )
    c1, c2 = st.columns(2)
    form["begin"] = c1.date_input("项目开始日期 *", value=form["begin"], key=f"tsns_mp_begin_{opp}")
    form["end"] = c2.date_input("项目结束日期 *", value=form["end"], key=f"tsns_mp_end_{opp}")
    c1, c2, c3 = st.columns(3)
    form["sector"] = c1.selectbox(
        "Sector *", enums.SECTORS, index=_idx(enums.SECTORS, form["sector"]), key=f"tsns_mp_sector_{opp}",
    )
    form["client"] = c2.selectbox(
        "Client Type *", enums.CLIENT_TYPES, index=_idx(enums.CLIENT_TYPES, form["client"]), key=f"tsns_mp_client_{opp}",
    )
    form["direction"] = c3.selectbox(
        "Project Direction *", enums.PROJECT_DIRECTIONS,
        index=_idx(enums.PROJECT_DIRECTIONS, form["direction"]), key=f"tsns_mp_direction_{opp}",
    )
    st.divider()
    staffing(opp, form)
