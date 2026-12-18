import streamlit as st
from pathlib import Path

_ROOT = Path(__file__).resolve().parent

st.set_page_config(
    page_title="D&A Hub AI Development",
    layout="wide",
    page_icon="👋",
)

_css = _ROOT / "tools" / "styles.css"
if _css.exists():
    with open(_css, encoding="utf-8") as css:
        st.markdown(f"<style>{css.read()}</style>", unsafe_allow_html=True)

_logo = _ROOT / "K_NoCP_Blue_RGB_V2_280.png"
_logo_icon = _ROOT / "K_NoCP_White_RGB_V2_277.png"
if _logo.exists() and _logo_icon.exists():
    st.logo(str(_logo), icon_image=str(_logo_icon), size="large")

home = st.Page("pages/home.py", title="Introduction", default=True)
page_1 = st.Page("pages/Sample1.py", title="Sample 1", icon="⭐")
page_2 = st.Page("pages/Sample2.py", title="Sample 2", icon="⭐")
page_8 = st.Page("pages/staffing_app.py", title="TS national staffing", icon="⭐")

_NAV = {
    "Home": [home],
    "Valuation Modeling": [page_1],
    "Transaction Services": [page_2, page_8],
}

# 官方 sidebar 导航在本环境经常不渲染；hidden + 手写链接更稳
pg = st.navigation(_NAV, position="hidden")


def _draw_apps_nav() -> None:
    """侧栏 Apps：用路径字符串 page_link（比 Page 对象更稳）。"""
    st.sidebar.header("Apps")
    st.sidebar.markdown("**Home**")
    st.sidebar.page_link("pages/home.py", label="Introduction")
    st.sidebar.markdown("**Valuation Modeling**")
    st.sidebar.page_link("pages/Sample1.py", label="Sample 1", icon="⭐")
    st.sidebar.markdown("**Transaction Services**")
    st.sidebar.page_link("pages/Sample2.py", label="Sample 2", icon="⭐")
    st.sidebar.page_link("pages/staffing_app.py", label="TS national staffing", icon="⭐")


_draw_apps_nav()
st.sidebar.header("About")
st.sidebar.write("Feel free to contact D&A Hub if any questions.")

pg.run()
