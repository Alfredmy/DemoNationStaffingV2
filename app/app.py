"""National Staffing · Streamlit 入口。

侧边栏导航 + 全局样式；各模块渲染函数位于 pages/。
"""
from __future__ import annotations

import streamlit as st

from src import ui_common
from src.data_loader import load_all, clear_data_cache
from src.data_writer import ensure_active_staff_in_calendar

PAGES = [
    ("新建项目", "pages.create_project", "模块一 · 新建项目"),
    ("修改项目", "pages.modify_project", "模块二 · 查询及修改项目"),
    ("排班日历", "pages.calendar_view", "模块三 · 项目排班日历"),
    ("非项目时间管理", "pages.non_project_time", "模块四 · 非项目时间管理"),
    ("数据管理", "pages.data_admin", "模块五 · 数据管理"),
]


def main() -> None:
    st.set_page_config(
        page_title="National Staffing",
        page_icon="📋",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    ui_common.inject_global_css()

    st.sidebar.markdown("## 导航")
    choice = st.sidebar.radio("模块", [p[0] for p in PAGES], label_visibility="collapsed")

    # 数据加载与刷新
    col1, col2 = st.sidebar.columns([1, 1])
    if col1.button("刷新数据", use_container_width=True):
        clear_data_cache()
        st.cache_data.clear()
        st.session_state.pop("_calendar_ensured", None)
        st.rerun()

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
