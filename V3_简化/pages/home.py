"""Introduction · 首页。"""
import streamlit as st

st.markdown(
    """
<div class="main-header">
<h1>Welcome to the D&A Hub AI Series App!</h1>
</div>
""",
    unsafe_allow_html=True,
)
st.divider()
st.subheader("Introduction")
st.write(
    "这是 Series App 首页。后续将从这里进入 National Staffing 等业务模块。"
)
st.info("请从左侧导航打开 Sample 1 / Sample 2 / TS national staffing。")
