"""操作日志（admin）。默认近一周；按日期窗口直读库后再筛。"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import streamlit as st

from src import config, ui_common
from src.auth import require_admin
from src.write_gateway import load_operation_log


def render():
    st.session_state.tsns_page_title = "操作日志"
    if not require_admin():
        st.error("仅管理员可查看操作日志。")
        return

    ui_common.section_title(
        "操作日志",
        f"operation_log · 默认近 {config.NOTIFY_WINDOW_DAYS} 天 · 直读库",
    )

    today = date.today()
    default_begin = today - timedelta(days=int(config.NOTIFY_WINDOW_DAYS))
    c0, c1, c2 = st.columns(3)
    d_begin = c0.date_input("开始日期", value=default_begin, key="tsns_ol_begin")
    d_end = c1.date_input("结束日期", value=today, key="tsns_ol_end")
    opp_q = c2.text_input("Opp. code", value="", key="tsns_ol_opp", placeholder="模糊匹配")
    if isinstance(d_begin, date) and isinstance(d_end, date) and d_end < d_begin:
        st.error("结束日期须 ≥ 开始日期。")
        return

    begin = d_begin if isinstance(d_begin, date) else None
    end = d_end if isinstance(d_end, date) else None
    opp_s = (opp_q or "").strip()
    view = load_operation_log(
        begin=begin,
        end=end,
        opp_contains=opp_s or None,
    )
    if view.empty:
        st.info("该时间范围内暂无操作日志。")
        return

    c1, c2, c3, c4 = st.columns(4)
    levels = [""] + sorted({str(x) for x in view["level"].tolist() if str(x).strip()})
    sources = [""] + sorted({str(x) for x in view["source"].tolist() if str(x).strip()})
    actions = [""] + sorted({str(x) for x in view["action_type"].tolist() if str(x).strip()})
    operators = [""] + sorted({str(x) for x in view["operator"].tolist() if str(x).strip()})

    level = c1.selectbox("Level", levels, key="tsns_ol_level")
    source = c2.selectbox("Source", sources, key="tsns_ol_source")
    action = c3.selectbox("Action", actions, key="tsns_ol_action")
    operator = c4.selectbox("Operator", operators, key="tsns_ol_op")

    if level:
        view = view[view["level"] == level]
    if source:
        view = view[view["source"] == source]
    if action:
        view = view[view["action_type"] == action]
    if operator:
        view = view[view["operator"] == operator]

    if view.empty:
        st.info("当前筛选下暂无操作日志。")
        return

    # SQL 已按 created_at DESC；再稳一次
    ts = pd.to_datetime(view["created_at"], errors="coerce")
    view = view.assign(_ts=ts).sort_values("_ts", ascending=False, na_position="last")
    view = view.drop(columns=["_ts"]).reset_index(drop=True)
    opp_bit = f" · Opp「{opp_s}」" if opp_s else ""
    st.caption(f"共 {len(view)} 条 · 窗口 {d_begin}–{d_end}{opp_bit}（按条件直读库）")
    st.dataframe(view, use_container_width=True, hide_index=True)
