"""通知中心：近 N 天 P0 操作日志（需人工介入）；支持筛选。"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

from src import config, ui_common
from src.auth import current_account, current_role, current_staff_no
from src.data_loader import load_project_list
from src.visibility import filter_by_visibility
from src.write_gateway import load_operation_log

# 通知中心关注的人工介入类型（均为 P0 语义）
_NOTIFY_ACTIONS = [
    "capacity_warning",
    "slot_pending",
    "suspected_swap",
    "reject",
]


def render():
    st.session_state.tsns_page_title = "通知中心"
    ui_common.section_title(
        "通知中心",
        f"仅 P0（需人工介入）· 近 {config.NOTIFY_WINDOW_DAYS} 天默认窗",
    )

    df = load_operation_log()
    if df.empty:
        st.info("暂无通知。")
        return

    now = datetime.now()
    default_end = now.date()
    default_begin = (now - timedelta(days=config.NOTIFY_WINDOW_DAYS)).date()

    ui_common.section_title("筛选", "action_type · Opp · 日期")
    c1, c2, c3, c4 = st.columns([2, 2, 2, 2])
    pick_actions = c1.multiselect(
        "动作类型",
        options=_NOTIFY_ACTIONS,
        default=list(_NOTIFY_ACTIONS),
        key="tsns_nc_actions",
        help="留空=不限类型",
    )
    opp_q = c2.text_input("Opp. code", value="", key="tsns_nc_opp", placeholder="模糊匹配")
    d_begin = c3.date_input("开始日期", value=default_begin, key="tsns_nc_begin")
    d_end = c4.date_input("结束日期", value=default_end, key="tsns_nc_end")
    if isinstance(d_begin, date) and isinstance(d_end, date) and d_end < d_begin:
        st.error("结束日期须 ≥ 开始日期。")
        return

    view = df[df["level"].astype(str).str.upper() == "P0"].copy()
    if view.empty:
        st.info("暂无 P0 通知。")
        return

    view["_ts"] = pd.to_datetime(view["created_at"], errors="coerce")
    view = view[view["_ts"].notna()]
    if isinstance(d_begin, date):
        view = view[view["_ts"] >= pd.Timestamp(d_begin)]
    if isinstance(d_end, date):
        view = view[view["_ts"] < pd.Timestamp(d_end) + pd.Timedelta(days=1)]

    if pick_actions:
        view = view[view["action_type"].astype(str).isin(pick_actions)]
    opp_s = (opp_q or "").strip()
    if opp_s:
        view = view[view["opp_code"].astype(str).str.contains(opp_s, case=False, na=False)]

    role = current_role()
    if role != "admin":
        view = _filter_for_partner(view)

    if view.empty:
        st.info("当前筛选下无 P0 通知。")
        return

    view = view.sort_values("_ts", ascending=False).drop(columns=["_ts"])
    st.caption(f"共 {len(view)} 条 · 角色 {role} · 仅 P0 · 窗口 {d_begin}–{d_end}")
    show_cols = [
        c for c in (
            "created_at", "level", "action_type", "opp_code", "staff_no",
            "operator", "summary", "target_table",
        )
        if c in view.columns
    ]
    st.dataframe(view[show_cols], use_container_width=True, hide_index=True)


def _filter_for_partner(df: pd.DataFrame) -> pd.DataFrame:
    """按 operator 或本人项目（EP/EM StaffNo / created_by）过滤，与 visibility 一致。"""
    account = current_account()
    mask = df["operator"].astype(str) == account

    try:
        pl = load_project_list()
        if not pl.empty:
            own = filter_by_visibility(
                pl,
                "partner",
                table="project_list",
                viewer_staff_no=current_staff_no(),
                viewer_account=account,
            )
            if not own.empty and "Opp_code" in own.columns:
                related = set(own["Opp_code"].astype(str).tolist())
                mask = mask | df["opp_code"].astype(str).isin(related)
    except Exception:
        pass

    return df.loc[mask].copy()
