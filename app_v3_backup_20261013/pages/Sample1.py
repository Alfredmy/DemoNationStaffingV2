"""Sample 1 · 示意页。"""
import streamlit as st

st.subheader("Sample 1")
st.write("这是 Sample 1 示意页，后续可替换为具体建模功能。")
name = st.text_input("Your name", placeholder="可选")
if name:
    st.success(f"Hello, {name}!")
