"""National Staffing · Streamlit 入口（app_v2）。

主文件：app_v2/pages/app.py（本目录仅此入口，避免 Streamlit 自动多页收集其它脚本）。
业务与数据：app_v2/staffing_utils/。
"""
from __future__ import annotations

import sys
from pathlib import Path

# 将 staffing_utils 置于 sys.path 最前，使 `src` / `pages` 解析到工具包内模块
_UTILS = Path(__file__).resolve().parents[1] / "staffing_utils"
if str(_UTILS) not in sys.path:
    sys.path.insert(0, str(_UTILS))

import streamlit as st

from src import ui_common
from src.data_loader import load_all, clear_data_cache
from src.data_writer import ensure_active_staff_in_calendar

# Prototype 写死账号（仅演示用）
_AUTH_USER = "KPMG001"
_AUTH_PASS = "Kpmg123456789"

PAGES = [
    ("新建项目", "pages.create_project", "模块一 · 新建项目"),
    ("修改项目", "pages.modify_project", "模块二 · 查询及修改项目"),
    ("排班日历", "pages.calendar_view", "模块三 · 项目排班日历"),
    ("非项目时间管理", "pages.non_project_time", "模块四 · 非项目时间管理"),
    ("数据管理", "pages.data_admin", "模块五 · 数据管理"),
]


def _render_login() -> None:
    """未登录：隐藏侧边栏，仅显示登录表单。"""
    st.markdown(
        """
        <style>
        [data-testid="stSidebar"] { display: none !important; }
        section.main .block-container { max-width: 420px; padding-top: 1rem; }
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.markdown("##### 登录")
    st.caption("请输入账号与密码后进入系统（原型演示）。")
    with st.form("login_form", clear_on_submit=False):
        user = st.text_input("账号", placeholder="Username", key="login_user")
        pwd = st.text_input("密码", type="password", placeholder="Password", key="login_pwd")
        submitted = st.form_submit_button("登录", type="primary", use_container_width=True)
    if submitted:
        if user.strip() == _AUTH_USER and pwd == _AUTH_PASS:
            st.session_state["authenticated"] = True
            st.session_state["auth_user"] = user.strip()
            st.rerun()
        else:
            st.error("账号或密码错误。")


def main() -> None:
    st.set_page_config(
        page_title="National Staffing",
        page_icon="📋",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    ui_common.inject_global_css()

    if not st.session_state.get("authenticated"):
        _render_login()
        return

    st.sidebar.markdown("## 导航")
    choice = st.sidebar.radio("模块", [p[0] for p in PAGES], label_visibility="collapsed")

    # 数据加载与刷新
    col1, col2 = st.sidebar.columns([1, 1])
    if col1.button("刷新数据", use_container_width=True):
        clear_data_cache()
        st.cache_data.clear()
        st.session_state.pop("_calendar_ensured", None)
        st.rerun()
    if col2.button("退出登录", use_container_width=True):
        for k in ("authenticated", "auth_user"):
            st.session_state.pop(k, None)
        st.rerun()

    who = st.session_state.get("auth_user") or _AUTH_USER
    st.sidebar.caption(f"已登录：{who}")

    try:
        if not st.session_state.get("_calendar_ensured"):
            try:
                added = ensure_active_staff_in_calendar()
                st.session_state["_calendar_ensured"] = True
                if added:
                    st.sidebar.caption(f"已为 {len(added)} 名新员工补全日历至期末")
            except PermissionError as e:
                st.sidebar.warning(f"日历补全未写入：{e}")
        load_all()
    except Exception as e:  # noqa: BLE001
        st.error(f"数据加载失败：{e}")
        st.stop()

    # 路由
    target = next((p for p in PAGES if p[0] == choice), None)
    if target is None:
        st.stop()
    mod = __import__(target[1], fromlist=["render"])
    st.session_state.setdefault("page_title", target[2])
    mod.render()


if __name__ == "__main__":
    main()
