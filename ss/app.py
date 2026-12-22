"""
National Staffing · Streamlit 入口
运行（在 04 Coding 目录下）:
    streamlit run app.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config import LOGO_PATH, PROJECT_ROOT
from src.data_loader import clear_data_cache, load_all

st.set_page_config(
    page_title="National Staffing",
    page_icon="📋",
    layout="wide",
    initial_sidebar_state="expanded",
)

# —— 侧栏导航 ——
with st.sidebar:
    if LOGO_PATH.exists():
        st.image(str(LOGO_PATH), width=160)
    st.markdown("### National Staffing")
    st.caption("原型 · 数据源 `0 Input`")
    page = st.radio(
        "功能模块",
        [
            "新建项目",
            "查询及修改项目",
            "排班日历",
            "非项目时间管理",
            "数据管理",
        ],
        label_visibility="collapsed",
    )
    st.divider()
    if st.button("刷新数据缓存", use_container_width=True):
        clear_data_cache()
        st.success("已刷新")
        st.rerun()

# 预加载（失败时提示）
try:
    data = load_all()
    st.session_state["data_ok"] = True
except Exception as e:
    st.session_state["data_ok"] = False
    st.error(f"加载 `0 Input` 失败：{e}")
    st.stop()

# 路由
if page == "新建项目":
    from pages import create_project

    create_project.render(data)
elif page == "查询及修改项目":
    from pages import modify_project

    modify_project.render(data)
elif page == "排班日历":
    from pages import calendar_view

    calendar_view.render(data)
elif page == "非项目时间管理":
    from pages import non_project_time

    non_project_time.render(data)
else:
    from pages import data_admin

    data_admin.render(data)
