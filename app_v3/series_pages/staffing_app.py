"""National Staffing · Series App 一页（series_pages/staffing_app.py）。

由 app_v3/main.py 的 st.navigation 挂载；业务与数据在 staffing_utils/。
"""
from __future__ import annotations

import sys
from pathlib import Path

# 将 staffing_utils 置于 sys.path 最前，使 `src` / `pages` 解析到工具包内模块
_UTILS = Path(__file__).resolve().parents[1] / "staffing_utils"
if str(_UTILS) not in sys.path:
    sys.path.insert(0, str(_UTILS))

import streamlit as st

from src import config, ui_common
from src.auth import (
    authenticate,
    current_account,
    current_name,
    current_role,
    is_authenticated,
    login_session,
    logout_session,
)
from src.data_loader import load_all, clear_data_cache
from src.data_writer import ensure_active_staff_in_calendar
from src.migrate_phase_a import run_phase_a_migration
from src.migrate_phase_b import run_phase_b_migration

# (label, module, title, roles)
PAGES = [
    ("排班日历", "pages.calendar_view", "模块三 · 项目排班日历", {"admin", "partner"}),
    ("新建项目", "pages.create_project", "模块一 · 新建项目", {"admin", "partner"}),
    ("修改项目", "pages.modify_project", "模块二 · 查询及修改项目", {"admin", "partner"}),
    ("非项目时间管理", "pages.non_project_time", "模块四 · 非项目时间管理", {"admin", "partner"}),
    ("通知中心", "pages.notify_center", "通知中心", {"admin", "partner"}),
    ("操作日志", "pages.operation_log_view", "操作日志", {"admin"}),
    ("账号管理", "pages.user_admin", "账号管理", {"admin"}),
    ("数据管理", "pages.data_admin", "模块五 · 数据管理", {"admin"}),
]


def _pages_for_role(role: str) -> list:
    r = (role or "").strip().lower()
    return [p for p in PAGES if r in p[3]]


def _render_login() -> None:
    """未登录：窄表单居中（不改全局 block-container，避免业务页被锁宽）。"""
    _l, mid, _r = st.columns([1, 1.2, 1])
    with mid:
        st.markdown("##### 登录")
        st.caption("请输入账号与密码后进入系统（原型演示）。")
        with st.form("tsns_login_form", clear_on_submit=False):
            user = st.text_input("账号", placeholder="Username", key="tsns_login_user")
            pwd = st.text_input("密码", type="password", placeholder="Password", key="tsns_login_pwd")
            submitted = st.form_submit_button("登录", type="primary", use_container_width=True)
        if submitted:
            hit = authenticate(user, pwd)
            if hit:
                login_session(hit)
                st.rerun()
            else:
                st.error("账号或密码错误。")


def main() -> None:
    # 由 main.py 统一 set_page_config；此处只渲染本 App
    ui_common.inject_global_css()
    st.markdown(
        '<div class="app-brand"><div><div class="brand-name">National Staffing</div>'
        '<div class="brand-module">员工项目管理系统 · 原型</div></div></div>',
        unsafe_allow_html=True,
    )

    if not is_authenticated():
        # 仅进入本 App 才登录；Series 侧栏仍由 main.py 绘制，可随时切走
        _render_login()
        return

    role = current_role()
    pages = _pages_for_role(role)
    if not pages:
        st.error("当前角色无可用模块。")
        if st.button("退出登录", key="tsns_logout_empty"):
            logout_session()
            st.rerun()
        return

    # 本 App 内模块（叠在 Series Apps 侧栏下方）
    st.sidebar.markdown("## National Staffing · 模块")
    choice = st.sidebar.radio(
        "模块", [p[0] for p in pages], label_visibility="collapsed", key="tsns_module",
    )

    col1, col2 = st.sidebar.columns([1, 1])
    if col1.button("刷新数据", use_container_width=True, key="tsns_refresh"):
        clear_data_cache()
        st.cache_data.clear()
        st.session_state.pop("tsns_calendar_ensured", None)
        st.session_state.pop(config.PHASE_A_MIGRATED_KEY, None)
        st.session_state.pop(config.PHASE_B_MIGRATED_KEY, None)
        st.rerun()
    if col2.button("退出登录", use_container_width=True, key="tsns_logout"):
        logout_session()
        st.rerun()

    name = current_name() or current_account()
    st.sidebar.caption(f"已登录：{name} · {role}")

    try:
        if not st.session_state.get(config.PHASE_A_MIGRATED_KEY):
            run_phase_a_migration()
            st.session_state[config.PHASE_A_MIGRATED_KEY] = True
        if not st.session_state.get(config.PHASE_B_MIGRATED_KEY):
            run_phase_b_migration()
            st.session_state[config.PHASE_B_MIGRATED_KEY] = True
        if not st.session_state.get("tsns_calendar_ensured"):
            try:
                added = ensure_active_staff_in_calendar()
                st.session_state["tsns_calendar_ensured"] = True
                if added:
                    st.sidebar.caption(f"已为 {len(added)} 名新员工补全日历至期末")
            except PermissionError as e:
                st.sidebar.warning(f"日历补全未写入：{e}")
        load_all()
    except Exception as e:  # noqa: BLE001
        st.error(f"数据加载失败：{e}")
        st.stop()

    target = next((p for p in pages if p[0] == choice), None)
    if target is None:
        st.stop()
    mod = __import__(target[1], fromlist=["render"])
    st.session_state.setdefault("tsns_page_title", target[2])
    mod.render()


main()
