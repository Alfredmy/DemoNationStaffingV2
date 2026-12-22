"""Sample 2 · 示意页。"""
import streamlit as st

st.subheader("Sample 2")
st.write("这是 Sample 2 示意页，后续可替换为具体服务功能。")
n = st.slider("Pick a number", 0, 10, 3)
st.write(f"Selected: **{n}**")
