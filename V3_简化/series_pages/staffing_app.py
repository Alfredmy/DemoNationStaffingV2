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
    record_login_success,
)
from src.create_guard import (
    busy_message,
    finish_write,
    is_write_busy,
    pending_write_kind,
    request_write,
    show_busy_banner,
)
from src.data_loader import clear_data_cache
from src.data_writer import ensure_active_staff_in_calendar
from src.lifecycle import expire_stale_tentative_projects, list_stale_tentative_projects
from src.migrate_phase_a import run_phase_a_migration
from src.migrate_phase_b import run_phase_b_migration

_EXPIRE_CONFIRM_KEY = "tsns_expire_stale_confirm"
_EXPIRE_FLASH_KEY = "tsns_expire_stale_flash"


@st.dialog("清理过期意向项目")
def _expire_stale_dialog() -> None:
    cands = list_stale_tentative_projects()
    if cands.empty:
        st.info("当前没有满足条件的项目（tentative 且开始日早于今天）。")
        if st.button("关闭", use_container_width=True, key="tsns_expire_dlg_close_s"):
            st.session_state.pop(_EXPIRE_CONFIRM_KEY, None)
            st.rerun()
        return

    st.warning(
        f"将把下列 **{len(cands)}** 个意向项目置为 `expired`，并释放全部人员占用。"
        "不可自动撤销；若需再用同 Opp，请到「修改项目」点「恢复项目」。"
    )
    show = cands.copy()
    for col in ("project_begin", "project_end"):
        if col in show.columns:
            show[col] = show[col].map(
                lambda v: v.strftime("%Y-%m-%d") if hasattr(v, "strftime") else ("" if v is None else str(v))
            )
    st.dataframe(show, use_container_width=True, hide_index=True)
    c1, c2 = st.columns(2)
    if c1.button("取消", use_container_width=True, key="tsns_expire_dlg_cancel_s"):
        st.session_state.pop(_EXPIRE_CONFIRM_KEY, None)
        st.rerun()
    if c2.button("确认执行", type="primary", use_container_width=True, key="tsns_expire_dlg_ok_s"):
        st.session_state.pop(_EXPIRE_CONFIRM_KEY, None)
        request_write("expire_stale_tentatives")
        st.rerun()


def _ask_expire_stale_confirm() -> None:
    st.session_state[_EXPIRE_CONFIRM_KEY] = True
    _expire_stale_dialog()
    st.stop()

# (label, module, title, roles)
PAGES = [
    ("排班日历", "pages.calendar_view", "模块三 · 项目排班日历", {"admin", "partner"}),
    ("新建项目", "pages.create_project", "模块一 · 新建项目", {"admin", "partner"}),
    ("修改项目", "pages.modify_project", "模块二 · 查询及修改项目", {"admin", "partner"}),  # partner：页内仅 tentative→confirmed
    ("员工管理", "pages.staff_manage", "模块四 · 员工管理", {"admin"}),
    ("收入预测", "pages.revenue_forecast", "模块六 · 收入预测", {"admin"}),
    ("数据导出", "pages.data_export", "模块七 · 数据导出", {"admin"}),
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
                record_login_success(hit)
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
    labels = [p[0] for p in pages]
    if "tsns_module" not in st.session_state or st.session_state.tsns_module not in labels:
        st.session_state["tsns_module"] = labels[0]
    choice = st.sidebar.radio(
        "模块", labels, label_visibility="collapsed", key="tsns_module",
    )

    is_admin = str(role or "").strip().lower() == "admin"
    if is_admin:
        if st.sidebar.button(
            "清理过期",
            use_container_width=True,
            key="tsns_expire_stale",
            disabled=is_write_busy(),
            help="临时过渡：tentative 且开始日早于今天 → status=expired 并释放占用。",
        ):
            _ask_expire_stale_confirm()
        if st.sidebar.button("退出登录", use_container_width=True, key="tsns_logout"):
            logout_session()
            st.rerun()
    else:
        if st.sidebar.button("退出登录", use_container_width=True, key="tsns_logout"):
            logout_session()
            st.rerun()

    name = current_name() or current_account()
    st.sidebar.caption(f"已登录：{name} · {role}")
    expire_flash = st.session_state.pop(_EXPIRE_FLASH_KEY, None)
    if expire_flash:
        level, msg = expire_flash
        if level == "success":
            st.sidebar.success(msg)
        else:
            st.sidebar.error(msg)

    if is_admin and st.session_state.get(_EXPIRE_CONFIRM_KEY):
        _expire_stale_dialog()
        st.stop()

    if is_admin and pending_write_kind() == "expire_stale_tentatives":
        show_busy_banner("expire_stale_tentatives")
        succeeded = False
        ok, msg = False, "清理未完成"
        with st.spinner(busy_message("expire_stale_tentatives")):
            try:
                ok, msg, _keys = expire_stale_tentative_projects()
                succeeded = True
            except Exception as e:  # noqa: BLE001
                ok, msg = False, f"清理失败：{e}"
            finally:
                if not succeeded:
                    finish_write()
        if succeeded:
            finish_write()
            clear_data_cache()
            st.cache_data.clear()
            st.session_state[_EXPIRE_FLASH_KEY] = ("success" if ok else "error", msg)
            st.rerun()
        else:
            st.session_state[_EXPIRE_FLASH_KEY] = ("error", msg)
            st.rerun()

    try:
        if not st.session_state.get(config.PHASE_A_MIGRATED_KEY):
            run_phase_a_migration()
            st.session_state[config.PHASE_A_MIGRATED_KEY] = True
        if not st.session_state.get(config.PHASE_B_MIGRATED_KEY):
            run_phase_b_migration()
            st.session_state[config.PHASE_B_MIGRATED_KEY] = True
        if not st.session_state.get("tsns_calendar_ensured"):
            try:
                pending = ensure_active_staff_in_calendar()
                st.session_state["tsns_calendar_ensured"] = True
                if pending:
                    st.sidebar.warning(
                        f"有 {len(pending)} 名员工日历缺失，请到「员工管理 → 花名册」用入职/改档补齐"
                    )
            except Exception as e:  # noqa: BLE001
                st.sidebar.warning(f"日历同步检查失败：{e}")
    except Exception as e:  # noqa: BLE001
        st.error(f"数据加载失败：{e}")
        st.stop()

    # 切换模块时 Streamlit 会清掉未渲染的 date_input 状态；回来时从 form/slots 重灌
    prev_mod = st.session_state.get("_tsns_last_module")
    if prev_mod != choice:
        if choice in ("新建项目", "人员预定申请"):
            st.session_state["_tsns_cp_rehydrate_dates"] = True
        if choice == "修改项目":
            st.session_state["_tsns_mp_rehydrate_dates"] = True
        st.session_state["_tsns_last_module"] = choice

    target = next((p for p in pages if p[0] == choice), None)
    if target is None:
        st.stop()
    mod = __import__(target[1], fromlist=["render"])
    st.session_state.setdefault("tsns_page_title", target[2])
    mod.render()


main()
