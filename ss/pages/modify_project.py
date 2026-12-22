"""模块二：查询及修改项目 — 骨架（后续按 02 UI 补全）。"""
from __future__ import annotations

import streamlit as st


def render(data: dict):
    st.title("查询及修改项目")
    st.info("骨架页：筛选 / 甘特 / 预算阻断 / 保存 — 下一迭代实现。数据已加载 Project List "
            f"{len(data['project_list'])} 条。")
    st.dataframe(data["project_list"].head(20), use_container_width=True)
