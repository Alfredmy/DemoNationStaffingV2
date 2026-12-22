"""模块：排班日历 — 骨架。"""
from __future__ import annotations

import streamlit as st


def render(data: dict):
    st.title("排班日历")
    st.info("骨架页：全员月视图着色 — 下一迭代实现。")
    st.write(f"Staff Calendar 行数：{len(data['staff_calendar'])}")
