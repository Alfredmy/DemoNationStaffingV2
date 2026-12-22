"""模块五 · 数据管理。枚举值管理 + 数据勾稽校验。"""
from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from src import enums, ui_common
from src.config import ENUMS_JSON
from src.data_loader import load_all, load_project_list


def _init():
    s = st.session_state
    s.setdefault("da_enum_cat", "Location")
    s.setdefault("da_enums", _load_enums())


def _load_enums():
    if ENUMS_JSON.exists():
        try:
            with open(ENUMS_JSON, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            pass
    return {k: list(v) for k, v in enums.ENUM_CATEGORIES.items()}


def _save_enums():
    with open(ENUMS_JSON, "w", encoding="utf-8") as f:
        json.dump(st.session_state.da_enums, f, ensure_ascii=False, indent=2)


def render():
    _init()
    st.session_state.page_title = "模块五 · 数据管理"
    tab_enum, tab_check = st.tabs(["枚举值管理", "数据勾稽校验"])
    with tab_enum:
        _enum_tab()
    with tab_check:
        _check_tab()


def _enum_tab():
    st.subheader("枚举值管理")
    st.caption("集中维护第三章枚举；支持新增 / 修改 / 停用。变更后各模块下拉选项同步读取（原型：内存 + enums.json）。")
    cats = list(enums.ENUM_CATEGORIES.keys())
    c1, c2 = st.columns([1, 3])
    cat = c1.radio("枚举类别", cats, index=cats.index(st.session_state.da_enum_cat), label_visibility="collapsed")
    st.session_state.da_enum_cat = cat
    with c2:
        _enum_table(cat)
    ui_common.note_banner("停用后：各模块下拉不再展示该值，但历史数据中已写入的值仍保留展示。Location 等可维护 CN_HK / Region 映射列。")


def _enum_table(cat):
    vals = st.session_state.da_enums.get(cat, list(enums.ENUM_CATEGORIES[cat]))
    c1, _ = st.columns([1, 3])
    if c1.button("+ 新增枚举值", type="primary"):
        st.session_state["da_add_open"] = True
        st.rerun()
    df = pd.DataFrame([{"代码 / 取值": v, "含义说明": v, "状态": "启用"} for v in vals])
    st.dataframe(df, use_container_width=True, hide_index=True)
    if st.session_state.get("da_add_open"):
        with st.container(border=True):
            st.markdown("#### 新增 / 编辑枚举值")
            c1, c2, c3, c4 = st.columns(4)
            code = c1.text_input("代码 / 取值 *", placeholder="如 SZ")
            label = c2.text_input("含义说明 *", placeholder="如 深圳")
            extra = c3.text_input("附加映射（可选）", placeholder="如 CN_HK=CN；Region=SCN")
            status = c4.selectbox("状态", ["启用", "停用"])
            bc1, bc2 = st.columns([4, 1])
            if bc2.button("保存（演示）", type="primary", use_container_width=True):
                if code:
                    st.session_state.da_enums.setdefault(cat, list(enums.ENUM_CATEGORIES[cat]))
                    if code not in st.session_state.da_enums[cat]:
                        st.session_state.da_enums[cat].append(code)
                    _save_enums()
                    st.session_state["da_add_open"] = False
                    st.success(f"已新增 {code}。")
                    st.rerun()
            if bc1.button("取消", use_container_width=True):
                st.session_state["da_add_open"] = False
                st.rerun()


def _check_tab():
    st.subheader("数据勾稽校验")
    st.caption("新建/修改项目后系统可自动跑校验；本页支持手动全量检查，并按「警告 / 阻止」展示结果。")
    if st.button("运行全量校验", type="primary"):
        st.session_state["da_check_ran"] = True
        st.rerun()
    if not st.session_state.get("da_check_ran"):
        st.info("点击「运行全量校验」开始检查。")
        return
    warns, blocks = _run_checks()
    if blocks:
        ui_common.alert("danger", f"发现 {len(blocks)} 项阻止性问题", "需修复后才能正常使用。")
        for b in blocks:
            st.error(f"【阻止】{b}")
    else:
        ui_common.alert("success", "无阻止性问题", "全部关键校验通过。")
    if warns:
        ui_common.alert("warning", f"发现 {len(warns)} 项警告", "建议修复但不阻断使用。")
        for w in warns:
            st.warning(f"【警告】{w}")
    else:
        st.success("无警告。")


def _run_checks():
    warns, blocks = [], []
    try:
        all_data = load_all()
    except Exception as e:  # noqa: BLE001
        blocks.append(f"数据加载失败：{e}")
        return warns, blocks
    staff = all_data["staff"]
    cal = all_data["calendar"]
    exp = all_data["experience"]
    pl = load_project_list()

    # 1. Calendar StaffNo 是否都在 Staff List
    unknown = set(cal["StaffNo"]) - set(staff["StaffNo"])
    if unknown:
        warns.append(f"Staff Calendar 存在未登记员工工号：{sorted(unknown)[:5]}")

    # 2. Calendar 中 engagement 的 Opp_code 是否在 Project List
    eng = cal[cal["occupancy_type"] == "engagement"]
    opp_in_cal = set(eng["Opp_code"].dropna().unique())
    opp_in_pl = set(pl["Opp_code"].dropna().unique())
    orphan = opp_in_cal - opp_in_pl
    if orphan:
        warns.append(f"Staff Calendar 引用了不存在的 Opp_code：{sorted(orphan)[:5]}")

    # 3. Project Experience StaffNo 是否在 Staff List
    unknown_exp = set(exp["StaffNo"]) - set(staff["StaffNo"])
    if unknown_exp:
        warns.append(f"Project Experience 存在未登记员工工号：{sorted(unknown_exp)[:5]}")

    # 4. Project List 日期合法性
    bad_dates = pl[pl["project_begin"] > pl["project_end"]]
    if not bad_dates.empty:
        blocks.append(f"Project List 存在开始日期晚于结束日期：Opp {bad_dates['Opp_code'].tolist()[:5]}")

    # 5. Project List Opp_code 唯一
    dup = pl["Opp_code"].duplicated().sum()
    if dup:
        blocks.append(f"Project List 存在重复 Opp_code：{dup} 条")

    # 6. Staff List 必填字段
    for col in ["Staff", "StaffNo", "Grade", "Location"]:
        if col in staff.columns and staff[col].isna().any():
            warns.append(f"Staff List 字段 {col} 存在空值")

    return warns, blocks
