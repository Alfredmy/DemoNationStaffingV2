import streamlit as st
from pathlib import Path

# import sys
# import streamlit as st
# st.write("Python 路径:", sys.executable)
# st.write("模块搜索路径:", sys.path)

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

home = st.Page("pages/home.py", title="Introduction")
page_1 = st.Page("pages/Sample1.py", title="Sample 1", icon="⭐")
page_2 = st.Page("pages/Sample2.py", title="Sample 2", icon="⭐")
page_8 = st.Page("pages/staffing_app.py", title="TS national staffing", icon="⭐")

_NAV = {
    "Home": [home],
    "Valuation Modeling": [page_1],
    "Transaction Services": [page_2, page_8],
}

# position="hidden"：路由仍走 st.navigation，侧栏菜单用 page_link 自绘
# （部分环境下默认 sidebar 导航不渲染，只会剩 About）
pg = st.navigation(_NAV, position="hidden")

# st.image('logo.png', width=100)
st.markdown(
    """
<div class="main-header">
<h1>Welcome to the D&A Hub AI Series App!</h1>
</div>
""",
    unsafe_allow_html=True,
)
st.divider()

st.sidebar.header("Apps")
for section, pages in _NAV.items():
    st.sidebar.markdown(f"**{section}**")
    for p in pages:
        icon = getattr(p, "icon", None)
        if icon:
            st.sidebar.page_link(p, label=p.title, icon=icon)
        else:
            st.sidebar.page_link(p, label=p.title)

st.sidebar.header("About")
st.sidebar.write("Feel free to contact D&A Hub if any questions.")

pg.run()
