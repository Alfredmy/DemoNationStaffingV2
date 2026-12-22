"""Series App 入口 · 通过 st.navigation 挂载各页。"""
from __future__ import annotations

from pathlib import Path

import streamlit as st

_ROOT = Path(__file__).resolve().parent

st.set_page_config(
    page_title="AI Development",
    layout="wide",
    page_icon="👋",
)

_css = _ROOT / "tools" / "styles.css"
if _css.exists():
    st.markdown(f"<style>{_css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)

home = st.Page("pages/home.py", title="Introduction")
page_staffing = st.Page("pages/staffing_app.py", title="National Staffing", icon="📋")
page_2 = st.Page("pages/Sample2.py", title="Sample 2", icon="⭐")

pg = st.navigation({
    "Home": [home],
    "Modeling": [page_staffing],
    "Services": [page_2],
})

st.markdown(
    """
<div class="main-header">
<h1>Welcome to Series App!</h1>
</div>
""",
    unsafe_allow_html=True,
)
st.divider()

st.sidebar.header("About")
st.sidebar.write("Feel free to contact D&A Hub if any questions.")

pg.run()
