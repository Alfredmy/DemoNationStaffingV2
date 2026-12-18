"""收入预测（todo/T05 · Admin 只读看板）。

薄页面：筛选 → 调 src.revenue_forecast 引擎 → plotly 展示 → 导出。
计算口径一律在 src/revenue_forecast.py；视觉对齐 docs/prototypes 模板。
"""
from __future__ import annotations

import io
from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src import revenue_forecast as rf
from src import ui_common
from src.auth import require_admin
from src.data_loader import load_staff_list


def _partner_stats_only() -> bool:
    """Partner：仅开放筛选 + Office/Grade L2 预定率。"""
    return not require_admin()

# 色板（蓝色系 + 灰 + 紫）
C_PRIMARY = "#00338D"
C_COBALT = "#1E49E2"
C_PACIFIC = "#1CA9C9"
C_SKY = "#ACEAFF"
C_IDLE = "#E4E9F2"
C_INK = "#0C233C"
C_PURPLE = "#7213EA"
C_GRAY = "#79808F"
C_TENT_GRAY = "#B6BECE"  # Opp 图 tentative
C_L1LINE = "#0C233C"
C_BRAND = "#364add"  # 与页头 National Staffing 同色
_GRID = "#EDF0F6"
_FONT = dict(family="Segoe UI, Microsoft YaHei, sans-serif", size=13, color=C_INK)
_PANEL_H = 340  # Office / Grade 等高
_MAIN_H = 300  # 收入构成 / 小时构成 同高（外置图例另占一行）

_CSS = """
<style>
.rf-kpi-row{display:flex; gap:10px; flex-wrap:nowrap; margin:2px 0 6px;}
.rf-kpi{flex:1 1 0; min-width:0; background:#fff; border:1px solid #E4E8F0;
  border-radius:14px; padding:12px 12px 10px; position:relative; overflow:hidden;
  box-shadow:0 1px 2px rgba(12,35,60,.05),0 6px 20px rgba(12,35,60,.06);}
.rf-kpi::before{content:""; position:absolute; top:0; left:0; right:0; height:3px;}
.rf-kpi .lbl{font-size:.68rem; color:#5B6470; font-weight:700; text-transform:uppercase;
  letter-spacing:.04em; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;}
.rf-kpi .val{font-size:1.35rem; font-weight:800; color:#0C233C; margin:4px 0 2px;
  font-variant-numeric:tabular-nums; white-space:nowrap;}
.rf-kpi .sub{font-size:.7rem; color:#6B7280; font-variant-numeric:tabular-nums;
  line-height:1.35; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;}
.rf-kpi .sub b{color:#0C233C; font-weight:700;}
.rf-kpi.l1::before{background:#0C233C;}
.rf-kpi.l2::before{background:#1E49E2;}
.rf-kpi.l3::before{background:#1CA9C9;}
.rf-kpi.idle::before{background:#9AA3B2;} .rf-kpi.idle .val{color:#5F6880;}
.rf-kpi.tent::before{background:#7213EA;} .rf-kpi.tent .val{color:#7213EA;}
@media (max-width:1100px){.rf-kpi-row{flex-wrap:wrap;}.rf-kpi{flex:1 1 160px;}}
.rf-sec{display:flex; align-items:baseline; gap:10px; margin:6px 0 2px;
  border-left:3px solid #00338D; padding-left:10px;}
.rf-sec > b{font-size:1rem; color:#0C233C;}
.rf-sec span{font-size:.68rem; color:#6B7280; line-height:1.35;}
.rf-sec span b{font-size:inherit; color:#0C233C; font-weight:600;}
.rf-cap{font-size:.68rem; color:#6B7280; margin:0 0 4px; line-height:1.35;}
.rf-cap b{font-size:inherit; color:#0C233C; font-weight:600;}
.rf-def{display:flex; flex-wrap:wrap; gap:8px; margin:0 0 8px;}
.rf-def span{display:inline-flex; align-items:baseline; gap:6px;
  background:#F5F7FB; border:1px solid #E8ECF3; border-radius:999px;
  padding:4px 10px; font-size:.72rem; color:#5B6470; line-height:1.3;}
.rf-def b{color:#0C233C; font-weight:700; font-size:.72rem;}
.rf-def i{font-style:normal; color:#79808F;}
.rf-leg{display:flex; flex-wrap:wrap; gap:14px; align-items:center;
  font-size:.78rem; color:#5B6470; margin:2px 0 4px; padding-left:2px;
  min-height:28px;}
.rf-leg i{display:inline-block; width:10px; height:10px; border-radius:2px;
  margin-right:5px; vertical-align:-1px;}
.rf-leg .ln{display:inline-block; width:16px; height:0; border-top:2.5px solid #0C233C;
  margin-right:5px; vertical-align:2px;}
.rf-leg .ln.dash{border-top-style:dashed;}
/* 分析口径 radio：加大加粗（按 widget key 精确命中） */
.st-key-tsns_rf_lvl_v3 p,
.st-key-tsns_rf_lvl_v3 label,
.st-key-tsns_rf_lvl_v3 span{
  font-size:1rem !important; font-weight:400 !important; color:#0C233C !important;
}
</style>
"""


def _wan(v: float) -> str:
    return f"¥ {v / 10000:,.1f} 万" if pd.notna(v) else "—"


def _cny(v: float) -> str:
    return f"¥ {v:,.0f}"


def _sec(title: str, hint: str = "") -> None:
    st.markdown(f"<div class='rf-sec'><b>{title}</b><span>{hint}</span></div>",
                unsafe_allow_html=True)


def _kpi_row(k: dict) -> None:
    def card(cls, label, value, sub):
        return (f'<div class="rf-kpi {cls}"><div class="lbl">{label}</div>'
                f'<div class="val">{value}</div><div class="sub">{sub}</div></div>')

    tent_h = k["l2h"] - k["l3h"]
    st.markdown(
        '<div class="rf-kpi-row">'
        + card("l1", "L1 理论收入", _wan(k["l1r"]),
               f"<b>{k['l1h']:,.0f}</b> h · NPT {k['npt']:,.0f}")
        + card("l2", "L2 预期收入", _wan(k["l2r"]),
               f"<b>{k['l2h']:,.0f}</b> h · confirmed+tentative")
        + card("l3", "L3 确认收入", _wan(k["l3r"]),
               f"<b>{k['l3h']:,.0f}</b> h confirmed")
        + card("idle", "空闲损失 L1−L2", _wan(k["idle_r"]),
               f"<b>{k['idle_h']:,.0f}</b> h · FRR {k['ufrr']:g}")
        + card("tent", "Tentative L2−L3", _wan(k["tent_r"]),
               f"<b>{tent_h:,.0f}</b> h tentative")
        + "</div>",
        unsafe_allow_html=True,
    )


def _base_layout(**extra) -> dict:
    """统一图表布局：大字号、无白底悬停框。"""
    lay = dict(
        font=_FONT,
        plot_bgcolor="#fff", paper_bgcolor="#fff",
        hoverlabel=dict(bgcolor="rgba(12,35,60,0.92)", font=dict(size=13, color="#fff"),
                        bordercolor="rgba(0,0,0,0)"),
        dragmode=False,
    )
    lay.update(extra)
    return lay


def _rev_composition(psum: pd.DataFrame) -> None:
    """按期堆叠柱（conf / tent / 未订出）+ L1 虚线顶；图例外置，避免 legend 白底挡图。"""
    x = psum["period"].tolist()
    conf = (psum["l3r"] / 10000).tolist()
    tent = (psum["tent_r"] / 10000).tolist()
    idle = (psum["idle_r"] / 10000).tolist()
    l1 = (psum["l1r"] / 10000).tolist()
    l2 = [c + t for c, t in zip(conf, tent)]

    st.markdown(
        '<div class="rf-leg">'
        f'<span><i style="background:{C_COBALT}"></i>confirmed</span>'
        f'<span><i style="background:{C_PACIFIC}"></i>tentative</span>'
        f'<span><i style="background:{C_IDLE}"></i>未订出</span>'
        '<span style="color:#C5CAD3">｜</span>'
        '<span><span class="ln dash"></span><b style="color:#0C233C">L1 理论可预定</b></span>'
        '</div>',
        unsafe_allow_html=True,
    )

    fig = go.Figure()
    # x unified 已显示期间作标题，各 trace 不再重复 %{x}
    fig.add_trace(go.Bar(
        x=x, y=conf, name="confirmed", marker_color=C_COBALT,
        hovertemplate="confirmed %{y:,.1f}万<extra></extra>"))
    fig.add_trace(go.Bar(
        x=x, y=tent, name="tentative", marker_color=C_PACIFIC,
        hovertemplate="tentative %{y:,.1f}万<extra></extra>"))
    fig.add_trace(go.Bar(
        x=x, y=idle, name="未订出", marker_color=C_IDLE,
        hovertemplate="未订出 %{y:,.1f}万<extra></extra>"))
    # L1 顶线；悬停下半段固定三行 L1/L2/L3
    fig.add_trace(go.Scatter(
        x=x, y=l1, mode="lines+markers", name="L1",
        line=dict(color=C_L1LINE, width=2.2, dash="dash"),
        marker=dict(size=7, color=C_L1LINE, symbol="diamond-open"),
        hovertemplate=(
            "L1理论 %{y:,.1f}万<br>"
            "L2预期 %{customdata[0]:,.1f}万<br>"
            "L3确认 %{customdata[1]:,.1f}万"
            "<extra></extra>"
        ),
        customdata=list(zip(l2, conf)),
    ))
    fig.update_layout(**_base_layout(
        barmode="stack", showlegend=False,
        margin=dict(l=8, r=8, t=8, b=8), height=_MAIN_H,
        xaxis=dict(showgrid=False, tickfont=dict(size=12, color=C_GRAY)),
        yaxis=dict(ticksuffix="万", tickfont=dict(size=12, color=C_GRAY),
                   gridcolor=_GRID, zeroline=False, rangemode="tozero"),
        hovermode="x unified",
        bargap=0.28,
    ))
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


def _donut(daily: pd.DataFrame) -> None:
    c, t = daily["l3h"].sum(), daily["l2h"].sum() - daily["l3h"].sum()
    i, np_ = daily["idle_h"].sum(), daily["npt_h"].sum()
    # 图例外置，与左侧收入构成同结构，保证两图同高对齐
    st.markdown(
        '<div class="rf-leg">'
        f'<span><i style="background:{C_COBALT}"></i>confirmed</span>'
        f'<span><i style="background:{C_PACIFIC}"></i>tentative</span>'
        f'<span><i style="background:{C_IDLE}"></i>未订出</span>'
        f'<span><i style="background:{C_SKY}"></i>NPT</span>'
        '</div>',
        unsafe_allow_html=True,
    )
    fig = go.Figure(go.Pie(
        labels=["confirmed", "tentative", "未订出", "NPT"],
        values=[c, t, i, np_], hole=0.66, sort=False,
        marker=dict(colors=[C_COBALT, C_PACIFIC, "#DCE3EF", C_SKY],
                    line=dict(width=1, color="#fff")),
        textinfo="percent", textfont=dict(size=13, color="#fff"),
        textposition="inside",
        insidetextorientation="horizontal",
        hovertemplate="%{label}<br>%{value:,.0f} h (%{percent})<extra></extra>",
        showlegend=False,
    ))
    fig.update_layout(**_base_layout(
        showlegend=False,
        margin=dict(l=8, r=8, t=8, b=8), height=_MAIN_H,
    ))
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


def _hbar(labels: list, values: list, fmt="{:.0f}%", height: int = _PANEL_H,
          color: str = C_COBALT) -> None:
    """横条；统一钴蓝；长柱标签内置、短柱外置，避免裁切。labels[0] 在顶部。"""
    mx = max(values + [1])
    thresh = mx * 0.18  # 相对太短则放到柱外
    positions = ["inside" if v >= thresh else "outside" for v in values]
    tcolors = ["#fff" if v >= thresh else C_INK for v in values]
    has_out = any(p == "outside" for p in positions)
    fig = go.Figure(go.Bar(
        x=values, y=labels, orientation="h",
        marker=dict(color=color),
        text=[fmt.format(v) for v in values],
        textposition=positions,
        insidetextanchor="end",
        textfont=dict(size=12, color=tcolors),
        constraintext="none",
        cliponaxis=False,
        hovertemplate="%{y}<br>%{x:.1f}<extra></extra>",
    ))
    fig.update_layout(**_base_layout(
        margin=dict(l=4, r=48 if has_out else 12, t=8, b=4), height=height,
        # 已有柱上数值标签，隐藏横坐标刻度
        xaxis=dict(showticklabels=False, ticks="", showgrid=False, zeroline=False,
                   rangemode="nonnegative", range=[0, mx * (1.14 if has_out else 1.02)]),
        yaxis=dict(autorange="reversed", tickfont=dict(size=12, color=C_INK)),
    ))
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


def _hbar_l2_stack(
    labels: list,
    conf_pct: list,
    tent_pct: list,
    *,
    height: int = _PANEL_H,
) -> None:
    """L2 预定率横条：confirmed + tentative 堆叠分色（相对 L1 %）。"""
    conf = [float(v or 0) for v in conf_pct]
    tent = [float(v or 0) for v in tent_pct]
    total = [c + t for c, t in zip(conf, tent)]
    mx = max(total + [1.0])
    st.markdown(
        '<div class="rf-leg">'
        f'<span><i style="background:{C_COBALT}"></i>confirmed</span>'
        f'<span><i style="background:{C_PACIFIC}"></i>tentative</span>'
        '</div>',
        unsafe_allow_html=True,
    )
    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=conf, y=labels, orientation="h", name="confirmed",
        marker=dict(color=C_COBALT),
        hovertemplate="%{y}<br>confirmed %{x:.0f}%<extra></extra>",
    ))
    fig.add_trace(go.Bar(
        x=tent, y=labels, orientation="h", name="tentative",
        marker=dict(color=C_PACIFIC),
        text=[f"{t:.0f}%" for t in total],
        textposition="outside",
        textfont=dict(size=12, color=C_INK),
        cliponaxis=False,
        hovertemplate="%{y}<br>tentative %{x:.0f}%<extra></extra>",
    ))
    fig.update_layout(**_base_layout(
        barmode="stack", showlegend=False,
        margin=dict(l=4, r=48, t=8, b=4), height=height,
        xaxis=dict(showticklabels=False, ticks="", showgrid=False, zeroline=False,
                   rangemode="nonnegative", range=[0, mx * 1.16]),
        yaxis=dict(autorange="reversed", tickfont=dict(size=12, color=C_INK)),
    ))
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


def _render_office_grade_booking_rates(ssum: pd.DataFrame, *, l2_split: bool) -> None:
    """Office / Grade 预定率双栏；l2_split 时 confirmed+tentative 分色堆叠。"""
    g1, g2 = st.columns([1.2, 1])
    with g1:
        _sec("Office 预定率")
        by_off = ssum.groupby("office", as_index=False).agg(
            l1h=("l1h", "sum"), l2h=("l2h", "sum"), l3h=("l3h", "sum"),
        )
        if l2_split:
            by_off = rf.l2_booking_rate_parts(by_off)
            by_off = by_off.dropna(subset=["conf_pct", "tent_pct"])
            by_off["_tot"] = by_off["conf_pct"].fillna(0) + by_off["tent_pct"].fillna(0)
            by_off = by_off.sort_values("_tot", ascending=False)
            if not by_off.empty:
                _hbar_l2_stack(
                    by_off["office"].tolist(),
                    by_off["conf_pct"].fillna(0).round(1).tolist(),
                    by_off["tent_pct"].fillna(0).round(1).tolist(),
                )
        else:
            by_off["u"] = by_off["l2h"] / by_off["l1h"].replace(0, pd.NA)
            by_off = by_off.dropna(subset=["u"]).sort_values("u", ascending=False)
            if not by_off.empty:
                _hbar(by_off["office"].tolist(), (by_off["u"] * 100).round(1).tolist(),
                      fmt="{:.0f}%", height=_PANEL_H)
    with g2:
        _sec("Grade 预定率")
        by_grade = ssum.groupby("grade", as_index=False).agg(
            l1h=("l1h", "sum"), l2h=("l2h", "sum"), l3h=("l3h", "sum"),
        )
        by_grade["_ord"] = by_grade["grade"].map(lambda g: rf.grade_sort_key(g))
        if l2_split:
            by_grade = rf.l2_booking_rate_parts(by_grade)
            by_grade = by_grade.dropna(subset=["conf_pct", "tent_pct"]).sort_values("_ord")
            if not by_grade.empty:
                _hbar_l2_stack(
                    by_grade["grade"].tolist(),
                    by_grade["conf_pct"].fillna(0).round(1).tolist(),
                    by_grade["tent_pct"].fillna(0).round(1).tolist(),
                )
        else:
            by_grade["u"] = by_grade["l2h"] / by_grade["l1h"].replace(0, pd.NA)
            by_grade = by_grade.dropna(subset=["u"]).sort_values("_ord")
            if not by_grade.empty:
                _hbar(by_grade["grade"].tolist(), (by_grade["u"] * 100).round(1).tolist(),
                      fmt="{:.0f}%", height=_PANEL_H)


def render():
    partner_only = _partner_stats_only()
    if partner_only:
        st.session_state.tsns_page_title = "统计分析"
        ui_common.section_title(
            "统计分析",
            "筛选区间 · Office / Grade 预定率（L2：confirmed + tentative 分色）",
        )
    else:
        st.session_state.tsns_page_title = "模块六 · 收入预测"
        ui_common.section_title(
            "收入预测",
            "Revenue = hours × FRR × hourly rate · CNY（HKD×0.92）· 仅 A/B/C/D · 只读",
        )
    st.markdown(_CSS, unsafe_allow_html=True)

    cal_min, cal_max = rf.calendar_range()
    if cal_min is None:
        st.info("日历无数据，无法计算。" if partner_only else "日历无数据，无法计算收入。")
        return

    today = date.today()
    # 默认从「本周一」起：周标签按周一，若 start=today 则 11/09 周只含周四起数据，首周小时会偏低
    week_mon = today - timedelta(days=today.weekday())
    d_start = max(min(week_mon, cal_max), cal_min)
    d_end = min(today + timedelta(days=90), cal_max)

    staff_all = load_staff_list()
    offices = sorted(staff_all["Location"].dropna().astype(str).unique().tolist())
    grades = sorted(
        (g for g in staff_all["Grade"].dropna().astype(str).str.strip().unique()
         if g and g in rf.INCLUDED_GRADES),
        key=rf.grade_sort_key,
    )

    dim = "按周"
    query = ""
    ufrr = float(rf.DEFAULT_UNBOOKED_FRR)
    if partner_only:
        c2, c3, c4, c5 = st.columns([1, 1, 1, 1])
        with c2:
            start = st.date_input("起始", value=d_start, min_value=cal_min, max_value=cal_max,
                                  key="tsns_rf_start")
        with c3:
            end = st.date_input("截止", value=d_end, min_value=cal_min, max_value=cal_max,
                                key="tsns_rf_end")
        with c4:
            office = st.multiselect("Office", offices, default=[],
                                    placeholder="全部", key="tsns_rf_office_ms")
        with c5:
            grade = st.multiselect("Grade", grades, default=[],
                                   placeholder="全部", key="tsns_rf_grade_ms")
    else:
        with st.container():
            c1, c2, c3, c4, c5, c6, c7 = st.columns([1.1, 1, 1, 1, 1, 1, 0.8])
            with c1:
                dim = st.radio("时间维度", ["按周", "按月"], horizontal=True, key="tsns_rf_dim")
            with c2:
                start = st.date_input("起始", value=d_start, min_value=cal_min, max_value=cal_max,
                                      key="tsns_rf_start")
            with c3:
                end = st.date_input("截止", value=d_end, min_value=cal_min, max_value=cal_max,
                                    key="tsns_rf_end")
            with c4:
                office = st.multiselect("Office", offices, default=[],
                                        placeholder="全部", key="tsns_rf_office_ms")
            with c5:
                grade = st.multiselect("Grade", grades, default=[],
                                       placeholder="全部", key="tsns_rf_grade_ms")
            with c6:
                query = st.text_input("员工（中英名/工号）", key="tsns_rf_staff")
            with c7:
                ufrr = st.number_input("未订出 FRR", min_value=0.0, max_value=1.0,
                                       value=rf.DEFAULT_UNBOOKED_FRR, step=0.01, key="tsns_rf_frr")

    if end < start:
        end = start
    if (end - start).days > rf.SPAN_LIMIT_DAYS:
        end = start + timedelta(days=rf.SPAN_LIMIT_DAYS)
        if end > cal_max:
            end = cal_max
        st.toast(f"时间跨度超过半年，截止已截断为 {end:%Y/%m/%d}")
    if end > cal_max:
        end = cal_max

    daily, booked = rf.daily_detail(start, end, float(ufrr))
    daily = rf.filter_frame(daily, office=office, grade=grade, query=query)
    booked = rf.filter_frame(booked, office=office, grade=grade,
                              query=query) if not booked.empty else booked

    if daily.empty:
        st.warning("所选条件下没有可分析的数据（员工 / 日期 / 筛选）。")
        return

    # Partner：仅 L2 分色预定率
    if partner_only:
        st.divider()
        ssum = rf.staff_summary(daily)
        st.markdown(
            "<div class='rf-cap'>期间内 预订率 = 已预订小时 / 可预定小时</div>",
            unsafe_allow_html=True,
        )
        _render_office_grade_booking_rates(ssum, l2_split=True)
        return

    daily_p = rf.add_period(daily, "week" if dim == "按周" else "month")
    psum_all = rf.period_summary(daily_p)
    period_opts = psum_all["period"].tolist()
    period_pick = st.multiselect("期间", period_opts, default=[],
                                 placeholder="全部期间", key="tsns_rf_period_ms")
    if period_pick:
        daily_p = daily_p[daily_p["period"].isin(period_pick)]
        daily = daily_p.drop(columns=["period", "period_start"])
        if not booked.empty:
            booked = booked[booked["work_date"].isin(set(daily["work_date"]))]
        psum = rf.period_summary(daily_p)
    else:
        psum = psum_all
    st.divider()

    # ---------- KPI ----------
    k = dict(
        l1h=daily["l1h"].sum(), l2h=daily["l2h"].sum(), l3h=daily["l3h"].sum(),
        npt=daily["npt_h"].sum(), idle_h=daily["idle_h"].sum(),
        l1r=daily["l1r"].sum(), l2r=daily["l2r"].sum(), l3r=daily["l3r"].sum(),
        idle_r=daily["idle_r"].sum(), tent_r=daily["tent_r"].sum(), ufrr=float(ufrr),
    )
    _kpi_row(k)
    _bits = []
    if office:
        _bits.append("Office " + "、".join(office))
    if grade:
        _bits.append("Grade " + "、".join(grade))
    if period_pick:
        _bits.append("期间 " + "、".join(period_pick))
    st.markdown(
        f"<div class='rf-cap'>范围 {start:%Y/%m/%d} – {end:%Y/%m/%d}"
        f" · {daily['StaffNo'].nunique()} 人（仅 A/B/C/D）"
        + ((" · " + " · ".join(_bits)) if _bits else "")
        + "</div>"
        "<div class='rf-def'>"
        "<span><b>L1</b> 理论收入 <i>理论可预定 = 8h − NPT</i></span>"
        "<span><b>L2</b> 预期收入 <i>confirmed + tentative</i></span>"
        "<span><b>L3</b> 确认收入 <i>仅 confirmed</i></span>"
        "</div>",
        unsafe_allow_html=True,
    )

    st.divider()

    # ---------- 主图 ----------
    left, right = st.columns([1.55, 1])
    with left:
        _sec("收入构成（CNY）")
        _rev_composition(psum)
    with right:
        _sec("小时构成（h）")
        _donut(daily)

    _sec("期间汇总")
    if psum.empty:
        st.caption("无期间数据")
    else:
        pt = psum.copy()
        pt["idle_h"] = pt["l1h"] - pt["l2h"]  # 与引擎一致，可负
        pt["tent_h"] = (pt["l2h"] - pt["l3h"]).clip(lower=0)
        tot = {c: pt[c].sum() for c in
               ["npt_h", "l1h", "l1r", "idle_h", "idle_r", "l2h", "l2r",
                "tent_h", "tent_r", "l3h", "l3r"]}
        pt2 = pd.concat([pt, pd.DataFrame([{"period": "合计", **tot}])], ignore_index=True)
        # 金额单位用 CNY（中英通用，避免 ￥ 编码问题）；后期整表英文化时只改「期间/未订出」等文案
        show_a = pt2.rename(columns={
            "period": "期间",
            "npt_h": "NPT(h)",
            "l1h": "L1(h)", "l1r": "L1(CNY)",
            "idle_h": "未订出(h)", "idle_r": "未订出(CNY)",
            "l2h": "L2(h)", "l2r": "L2(CNY)",
            "tent_h": "Tent(h)", "tent_r": "Tent(CNY)",
            "l3h": "L3(h)", "l3r": "L3(CNY)",
        })[["期间",
            "NPT(h)", "L1(h)", "L1(CNY)", "未订出(h)", "未订出(CNY)",
            "L2(h)", "L2(CNY)", "Tent(h)", "Tent(CNY)",
            "L3(h)", "L3(CNY)"]].copy()
        _h_cols = ["NPT(h)", "L1(h)", "未订出(h)", "L2(h)", "Tent(h)", "L3(h)"]
        _r_cols = ["L1(CNY)", "未订出(CNY)", "L2(CNY)", "Tent(CNY)", "L3(CNY)"]
        # Streamlit NumberColumn 千分位不稳定，小时/金额统一预格式化为字符串
        for c in _h_cols + _r_cols:
            show_a[c] = pd.to_numeric(show_a[c], errors="coerce").fillna(0).map(
                lambda v: f"{v:,.0f}")
        st.dataframe(
            show_a, use_container_width=True, hide_index=True,
            height=min(360, 42 + 34 * len(show_a)),
            column_config={
                c: st.column_config.TextColumn(c, width="small")
                for c in _h_cols + _r_cols
            },
        )

    st.divider()

    # ---------- 分析口径 ----------
    _sec("分析口径")
    _LVL_OPTS = {
        "L1 理论可预定": "L1",
        "L2 confirmed+tentative": "L2",
        "L3 confirmed": "L3",
    }
    lvl_label = st.radio(
        "分析口径",
        list(_LVL_OPTS.keys()),
        horizontal=True, index=1, key="tsns_rf_lvl_v3",
        label_visibility="collapsed",
        help="预定率 = 所选口径小时 ÷ L1可预订小时；L2 可因 tentative 重叠超过 100%",
    )
    lvl = _LVL_OPTS[lvl_label]
    util_num = {"L1": "L1可预订小时", "L2": "L2预期小时", "L3": "L3确认小时"}[lvl]
    _cap_extra = {
        "L1": "（始终 100%）",
        "L2": (f" · <b style='color:{C_BRAND}'>超过 100%</b>"
               "表示同一天被多次 tentative 预订"),
        "L3": "",
    }[lvl]
    _util_cap = f"预定率 = <b>{util_num} ÷ L1可预订小时</b>{_cap_extra}"
    st.markdown(f"<div class='rf-cap'>{_util_cap}</div>", unsafe_allow_html=True)

    ssum = rf.staff_summary(daily)
    ur = rf.util_rate(ssum, lvl)

    def _lvl_hours(df: pd.DataFrame) -> pd.Series:
        if lvl == "L1":
            return df["l1h"]
        if lvl == "L3":
            return df["l3h"]
        return df["l2h"]

    # L2：confirmed + tentative 分色堆叠；L1/L3：单色条（按所选口径）
    if lvl == "L2":
        _render_office_grade_booking_rates(ssum, l2_split=True)
    else:
        g1, g2 = st.columns([1.2, 1])
        with g1:
            _sec("Office 预定率")
            by_off = ssum.groupby("office", as_index=False).agg(
                l1h=("l1h", "sum"), l2h=("l2h", "sum"), l3h=("l3h", "sum"))
            by_off["u"] = _lvl_hours(by_off) / by_off["l1h"].replace(0, pd.NA)
            by_off = by_off.dropna(subset=["u"]).sort_values("u", ascending=False)
            if not by_off.empty:
                _hbar(by_off["office"].tolist(), (by_off["u"] * 100).round(1).tolist(),
                      fmt="{:.0f}%", height=_PANEL_H)
        with g2:
            _sec("Grade 预定率")
            by_grade = ssum.groupby("grade", as_index=False).agg(
                l1h=("l1h", "sum"), l2h=("l2h", "sum"), l3h=("l3h", "sum"))
            by_grade["u"] = _lvl_hours(by_grade) / by_grade["l1h"].replace(0, pd.NA)
            by_grade["_ord"] = by_grade["grade"].map(lambda g: rf.grade_sort_key(g))
            by_grade = by_grade.dropna(subset=["u"]).sort_values("_ord")
            if not by_grade.empty:
                _hbar(by_grade["grade"].tolist(), (by_grade["u"] * 100).round(1).tolist(),
                      fmt="{:.0f}%", height=_PANEL_H)

    st.divider()

    # ---------- 项目 / FRR（不含未订出行） ----------
    include_tent = lvl != "L3"
    g4, g5 = st.columns([1.2, 1])  # 与上方 Office/Grade 同宽比
    with g4:
        _sec("项目收入 Top10 · by 项目")
        opps = rf.opp_summary(booked, include_tent, with_idle=False)
        if not opps.empty:
            fig = go.Figure()
            # 纵轴用项目名；过长截断；金额按「万」画柱
            def _ylab(s: str, n: int = 18) -> str:
                s = str(s or "").strip() or "（未命名）"
                return s if len(s) <= n else s[: n - 1] + "…"

            y_labs = [_ylab(n) for n in opps["name"].tolist()]
            # 截断后仍可能撞名：补零宽序号，类别轴保持唯一且视觉不变
            seen: dict[str, int] = {}
            y_unique: list[str] = []
            for lab in y_labs:
                k = seen.get(lab, 0)
                seen[lab] = k + 1
                y_unique.append(lab if k == 0 else lab + ("\u200b" * k))
            y_labs = y_unique
            conf_w = (opps["conf_rev"] / 10000.0).tolist()
            tent_w = (opps["tent_rev"] / 10000.0).tolist()
            tot_w = (opps["total"] / 10000.0).tolist()
            hover_full = opps["name"].astype(str).tolist()
            fig.add_trace(go.Bar(
                y=y_labs, x=conf_w, orientation="h", name="confirmed",
                marker_color=C_COBALT,
                customdata=hover_full,
                hovertemplate="%{customdata}<br>confirmed ¥%{x:,.1f} 万<extra></extra>"))
            if include_tent:
                fig.add_trace(go.Bar(
                    y=y_labs, x=tent_w, orientation="h", name="tentative",
                    marker_color=C_TENT_GRAY,
                    customdata=hover_full,
                    hovertemplate="%{customdata}<br>tentative ¥%{x:,.1f} 万<extra></extra>"))
            mx = max(tot_w + [1.0])
            thresh = mx * 0.22
            has_out = any(v < thresh for v in tot_w)
            fig.update_layout(**_base_layout(
                barmode="stack", height=_PANEL_H,
                margin=dict(l=8, r=72 if has_out else 16, t=8, b=4), showlegend=True,
                legend=dict(orientation="h", font=dict(size=12, color=C_GRAY)),
                xaxis=dict(showticklabels=False, ticks="", showgrid=False, zeroline=False,
                           range=[0, mx * (1.24 if has_out else 1.02)]),
                yaxis=dict(
                    type="category",
                    categoryorder="array",
                    categoryarray=list(reversed(y_labs)),
                    tickfont=dict(size=11, color=C_INK),
                ),
            ))
            for name, tv in zip(y_labs, tot_w):
                inside = tv >= thresh
                fig.add_annotation(
                    x=tv, y=name, text=f"¥ {tv:,.1f} 万", showarrow=False,
                    xanchor="right" if inside else "left",
                    xshift=-6 if inside else 6,
                    font=dict(size=12, color="#fff" if inside else C_INK),
                )
            st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
    with g5:
        _sec("FRR 分布")
        fdist = rf.frr_summary(booked, include_tent, with_idle=False)
        if not fdist.empty:
            _hbar(fdist["label"].tolist(), (fdist["share"] * 100).round(1).tolist(),
                  fmt="{:.1f}%", height=_PANEL_H)

    st.divider()

    # ---------- 明细表（表头与期间汇总对齐） ----------
    # ProgressColumn 的 format 不会把 0–1 自动 ×100，故展示列用 0–100
    tbl = ssum.copy()
    tbl["idle_h"] = tbl["l1h"] - tbl["l2h"]  # 可负，与期间汇总一致
    tbl["tent_h"] = (tbl["l2h"] - tbl["l3h"]).clip(lower=0)
    # l1h=0 时 util 为 NA；ProgressColumn 需要 float，不能对 NA 做 round
    tbl["util_pct"] = pd.to_numeric(ur * 100, errors="coerce").fillna(0).round(0)
    show = tbl.rename(columns={
        "staff": "员工", "chinese": "中文名", "office": "Office",
        "grade": "Grade", "cn_hk": "CN/HK",
        "npt_h": "NPT(h)",
        "l1h": "L1(h)", "l1r": "L1(CNY)",
        "idle_h": "未订出(h)", "idle_r": "未订出(CNY)",
        "l2h": "L2(h)", "l2r": "L2(CNY)",
        "tent_h": "Tent(h)", "tent_r": "Tent(CNY)",
        "l3h": "L3(h)", "l3r": "L3(CNY)",
    })
    _metric_cols = [
        "NPT(h)", "L1(h)", "L1(CNY)", "未订出(h)", "未订出(CNY)",
        "L2(h)", "L2(CNY)", "Tent(h)", "Tent(CNY)", "L3(h)", "L3(CNY)",
    ]
    show = show[["员工", "中文名", "StaffNo", "Office", "CN/HK", "Grade",
                 *_metric_cols, "util_pct"]]
    _sec("员工明细", _util_cap)
    st.dataframe(
        show,
        use_container_width=True, hide_index=True, height=340,
        column_config={
            "StaffNo": st.column_config.TextColumn("工号"),
            **{
                c: st.column_config.NumberColumn(c, format="%.0f")
                for c in _metric_cols
            },
            "util_pct": st.column_config.ProgressColumn(
                f"利用率({lvl}/L1)", min_value=0, max_value=100, format="%.0f%%"),
        },
    )

    # ---------- 导出 ----------
    export = show.rename(columns={"util_pct": f"利用率({lvl}/L1)%"})
    e1, e2, _ = st.columns([1, 1, 6])
    with e1:
        st.download_button("⬇ CSV", export.to_csv(index=False).encode("utf-8-sig"),
                           file_name=f"收入预测_{start:%Y%m%d}_{end:%Y%m%d}.csv",
                           mime="text/csv", use_container_width=True)
    with e2:
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as w:
            export.to_excel(w, index=False, sheet_name="收入预测")
        st.download_button("⬇ Excel", buf.getvalue(),
                           file_name=f"收入预测_{start:%Y%m%d}_{end:%Y%m%d}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           use_container_width=True)

    st.caption(
        "口径：L1 理论收入（理论可预定 = 8h−NPT）· L2 预期收入（conf+tent）· "
        "L3 确认收入（confirmed）；利用率分子随口径变、分母恒为 L1可预定；"
        "已订出按 Opp FRR、未订出按可调 FRR；项目收入图不含未订出；仅 A/B/C/D；"
        "cancelled 以日历 hours 为准（不按 PL status 剔除）。"
    )