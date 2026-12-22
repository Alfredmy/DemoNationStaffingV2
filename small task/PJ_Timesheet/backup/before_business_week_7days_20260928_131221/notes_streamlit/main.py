#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TS 工时分析工具 — 导航首页。从左侧栏进入各功能页面。"""

import streamlit as st

st.set_page_config(page_title="TS 工时分析工具", page_icon="🏠", layout="wide")

st.title("TS 工时分析工具")
st.caption("请从左侧导航栏选择功能。")

st.markdown("""
### 可用功能

- **App** — 同一页两个 Tab：
  - **初次核对**（模块一）
  - **复核**（模块二：用最新 Timesheet 回查少 charge 名单）
""")
