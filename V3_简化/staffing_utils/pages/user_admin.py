"""账号管理（admin）。CRUD app_user / user.csv。"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from src import config, ui_common
from src.auth import current_account, load_users, require_admin, save_users


_ROLES = ["admin", "partner"]


def render():
    st.session_state.tsns_page_title = "账号管理"
    if not require_admin():
        st.error("仅管理员可访问账号管理。")
        return

    src_label = (
        "app_user · 直读库"
        if config.DB_BACKEND == "sqlite"
        else "user.csv"
    )
    ui_common.section_title(
        "账号列表",
        f"{src_label} · account / password / role / name / staff_no",
    )
    users = load_users()
    show = users.copy()
    if "staff_no" not in show.columns:
        show["staff_no"] = ""
    show["选择"] = False
    edited = st.data_editor(
        show[["选择", "account", "password", "role", "name", "staff_no"]],
        use_container_width=True,
        hide_index=True,
        key="tsns_ua_editor",
        disabled=["account"],
        column_config={
            "role": st.column_config.SelectboxColumn("role", options=_ROLES),
            "staff_no": st.column_config.TextColumn("staff_no", help="合伙人用工号匹配本人 EP/EM 项目"),
        },
    )

    c1, c2, c3 = st.columns(3)
    if c1.button("保存修改", type="primary", key="tsns_ua_save"):
        out = edited.drop(columns=["选择"], errors="ignore").copy()
        out["account"] = out["account"].astype(str).str.strip()
        out["password"] = out["password"].astype(str)
        out["role"] = out["role"].astype(str).str.strip().str.lower()
        out["name"] = out["name"].astype(str).str.strip()
        out["staff_no"] = out["staff_no"].astype(str).str.strip() if "staff_no" in out.columns else ""
        if out["account"].duplicated().any() or (out["account"] == "").any():
            st.error("账号不能为空或重复。")
        else:
            save_users(out)
            st.success("已保存账号表。")
            st.rerun()

    if c2.button("删除所选", key="tsns_ua_del"):
        sel = edited[edited["选择"] == True]  # noqa: E712
        if sel.empty:
            st.warning("请先勾选要删除的账号。")
        else:
            me = current_account()
            if me and me in sel["account"].astype(str).tolist():
                st.error("不能删除当前登录账号。")
            else:
                remain = edited[edited["选择"] != True].drop(columns=["选择"], errors="ignore")  # noqa: E712
                save_users(remain)
                st.success(f"已删除 {len(sel)} 个账号。")
                st.rerun()

    st.divider()
    ui_common.section_title("新增账号")
    with st.form("tsns_ua_add_form", clear_on_submit=True):
        a1, a2 = st.columns(2)
        account = a1.text_input("账号 *")
        password = a2.text_input("密码 *", type="password")
        b1, b2 = st.columns(2)
        role = b1.selectbox("角色 *", _ROLES, index=1)
        name = b2.text_input("显示名 *")
        staff_no = st.text_input("工号 staff_no（partner 必填，用于 EP/EM 归属）")
        submitted = st.form_submit_button("新增", type="primary")
    if submitted:
        account = (account or "").strip()
        name = (name or "").strip()
        staff_no = (staff_no or "").strip()
        if not account or not password or not name:
            st.error("账号、密码、显示名均为必填。")
        elif role == "partner" and not staff_no:
            st.error("partner 必须填写 staff_no。")
        elif account in set(users["account"].tolist()):
            st.error(f"账号 {account} 已存在。")
        else:
            row = pd.DataFrame([{
                "account": account, "password": password, "role": role, "name": name,
                "staff_no": staff_no,
            }])
            save_users(pd.concat([users, row], ignore_index=True))
            st.success(f"已新增账号 {account}。")
            st.rerun()
