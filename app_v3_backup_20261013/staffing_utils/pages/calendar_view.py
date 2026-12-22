"""模块三 · 排班日历。只读视图：员工 × 日期矩阵，单元格文本=occupancy_ref，颜色由 occupancy_type 决定。"""
from __future__ import annotations

import calendar as _cal
from datetime import date

import pandas as pd
import streamlit as st

from src import enums, ui_common
from src.data_loader import load_all, search_staff


def _years():
    y = date.today().year
    return list(range(y - 1, y + 2))


def _default_filter():
    today = date.today()
    return {
        "year": today.year, "month": today.month,
        "office": "SH", "grade": "", "name": "", "staffno": "",
    }


def _init():
    s = st.session_state
    # 刷新旧 session 里写死的示意年月，默认跟当前月
    if s.get("tsns_cv_defaults_ver") != 1:
        s["tsns_cv_defaults_ver"] = 1
        s["tsns_cv_filter"] = _default_filter()
    s.setdefault("tsns_cv_filter", _default_filter())


def render():
    _init()
    st.session_state.tsns_page_title = "模块三 · 项目排班日历"
    st.divider()
    st.subheader("全员排班日历")
    st.caption("默认展示当月全部员工；单元格文本为 occupancy_ref，颜色由 occupancy_type（及 leave 子类型）决定。")
    _filters()
    st.divider()
    _matrix()


def _shift_calendar_month(delta: int) -> None:
    """上月/下月：在 widget 实例化前由 on_click 调用；年月钳在年份下拉范围内。"""
    f = st.session_state.tsns_cv_filter
    years = _years()
    y_min, y_max = min(years), max(years)
    y, m = f["year"], f["month"]
    if delta < 0:
        if (y, m) <= (y_min, 1):
            return
        if m <= 1:
            y, m = y - 1, 12
        else:
            m -= 1
    else:
        if (y, m) >= (y_max, 12):
            return
        if m >= 12:
            y, m = y + 1, 1
        else:
            m += 1
    f["year"], f["month"] = y, m
    st.session_state.tsns_cv_filter = f
    st.session_state["tsns_cv_year"] = y
    st.session_state["tsns_cv_month"] = m


def _filters():
    ui_common.section_title("筛选条件", "年 / 月 / Office / Grade / 姓名 / 工号")
    f = st.session_state.tsns_cv_filter
    years = _years()
    if f["year"] not in years:
        f["year"] = date.today().year
    # 与 widget 对齐（on_click 可能已写入）
    if "tsns_cv_year" in st.session_state:
        f["year"] = st.session_state["tsns_cv_year"]
    if "tsns_cv_month" in st.session_state:
        f["month"] = st.session_state["tsns_cv_month"]

    cols = st.columns(6)
    f["year"] = cols[0].selectbox("年份", years, index=years.index(f["year"]), key="tsns_cv_year")
    f["month"] = cols[1].selectbox("月份", list(range(1, 13)), index=f["month"] - 1, key="tsns_cv_month")
    f["office"] = cols[2].selectbox(
        "办公室 Office", [""] + enums.LOCATIONS,
        index=([""] + enums.LOCATIONS).index(f["office"]) if f["office"] else 0,
        key="tsns_cv_office",
    )
    f["grade"] = cols[3].selectbox(
        "职级 Grade", [""] + enums.GRADES,
        index=([""] + enums.GRADES).index(f["grade"]) if f["grade"] else 0,
        key="tsns_cv_grade",
    )
    f["name"] = cols[4].text_input("姓名", value=f["name"], placeholder="英文或中文", key="tsns_cv_name")
    f["staffno"] = cols[5].text_input("工号 StaffNo", value=f["staffno"], placeholder="如 SHOFS4", key="tsns_cv_staffno")
    if st.button("重置", key="tsns_cv_reset"):
        today = date.today()
        st.session_state.tsns_cv_filter = {
            "year": today.year, "month": today.month,
            "office": "", "grade": "", "name": "", "staffno": "",
        }
        for k in ("tsns_cv_year", "tsns_cv_month", "tsns_cv_office", "tsns_cv_grade", "tsns_cv_name", "tsns_cv_staffno"):
            st.session_state.pop(k, None)
        st.rerun()

    # 重置下一行：右对齐「上月 / 下月」；边界禁用
    y_min, y_max = min(years), max(years)
    at_min = (f["year"], f["month"]) <= (y_min, 1)
    at_max = (f["year"], f["month"]) >= (y_max, 12)
    _, nav1, nav2 = st.columns([6, 1, 1])
    nav1.button(
        "上月", use_container_width=True, disabled=at_min, key="tsns_cv_prev_month",
        on_click=_shift_calendar_month, args=(-1,),
    )
    nav2.button(
        "下月", use_container_width=True, disabled=at_max, key="tsns_cv_next_month",
        on_click=_shift_calendar_month, args=(1,),
    )


def _matrix():
    f = st.session_state.tsns_cv_filter
    staff = load_all()["staff"]
    cal = load_all()["calendar"]
    pool = staff.copy()
    if f["office"]:
        pool = pool[pool["Location"] == f["office"]]
    if f["grade"]:
        pool = pool[pool["Grade"] == f["grade"]]
    pool = search_staff(f["name"], pool)
    if f["staffno"]:
        pool = pool[pool["StaffNo"].str.contains(f["staffno"], case=False, na=False)]
    if pool.empty:
        st.info("无匹配员工。")
        return
    year, month = f["year"], f["month"]
    days = [date(year, month, d) for d in range(1, _cal.monthrange(year, month)[1] + 1)]
    sub = cal[(cal["work_date"] >= pd.Timestamp(days[0])) & (cal["work_date"] <= pd.Timestamp(days[-1]))]

    st.markdown(f"##### {year} 年 {month} 月 · 示意 {len(pool)} 名员工 · 横轴日期 DD/MM")
    st.caption("只读视图 · 修改请前往「修改项目」或「非项目时间管理」")

    th = "<th>员工 · Office · StaffNo · Grade</th>" + "".join(
        f"<th>{d.strftime('%d')}<br/>{['一','二','三','四','五','六','日'][d.weekday()]}</th>" for d in days)
    body = ""
    for _, r in pool.iterrows():
        cells = ""
        for d in days:
            rec = sub[(sub["StaffNo"] == r["StaffNo"]) & (sub["work_date"] == pd.Timestamp(d))]
            if rec.empty:
                cells += '<td class="cd free"></td>'
                continue
            rec = rec.iloc[0]
            ot = rec.get("occupancy_type") or ""
            dt = rec.get("day_type") or ""
            ref = rec.get("occupancy_ref") or ""
            if dt == "weekend":
                cells += '<td class="cd weekend"></td>'
            elif ot == "engagement":
                cells += f'<td class="cd engagement" title="{ref}">{ref[:6]}</td>'
            elif ot in ("opportunity", "opportunity_tentative"):
                cells += f'<td class="cd opportunity" title="{ref}">{ref[:6]}</td>'
            elif ot == "leave":
                cells += f'<td class="cd leave" title="{ref}">{ref}</td>'
            elif ot == "training":
                cells += f'<td class="cd training" title="{ref}">{ref}</td>'
            else:
                cells += '<td class="cd free"></td>'
        body += (f'<tr><td class="sc"><div class="sn">{r["Staff"]} / {r.get("Chinese","")}</div>'
                 f'<div class="ss">{r["Location"]} · {r["StaffNo"]} · Grade {r["Grade"]}</div></td>{cells}</tr>')
    st.markdown(f"""
    <style>.cal{{border-collapse:collapse;font-size:0.6rem;width:100%}}
    .cal th,.cal td{{border:1px solid #e2e5ee;padding:2px;text-align:center}}
    .cal th{{background:#f0f1f5;color:#11233b;min-width:26px}}
    .cal td.sc{{text-align:left;min-width:160px;background:#fff}}
    .cal .sn{{font-weight:700;color:#11233b}}
    .cal .ss{{color:#6b7280;font-size:0.58rem}}
    .cd{{min-width:26px;height:20px}}
    .cd.free{{background:#fff}}
    .cd.weekend{{background:#969696}}
    .cd.engagement{{background:#00c853;color:#fff;font-weight:600}}
    .cd.opportunity{{background:#00bcd4;color:#fff}}
    .cd.leave{{background:#ffc107;color:#11233b}}
    .cd.training{{background:#ff9800;color:#fff}}
    </style>
    <div style="overflow-x:auto"><table class="cal"><thead><tr>{th}</tr></thead>
    <tbody>{body}</tbody></table></div>""", unsafe_allow_html=True)
    ui_common.legend([("#00c853", "engagement"), ("#00bcd4", "opportunity"),
                      ("#ffc107", "leave"), ("#ff9800", "training"),
                      ("#969696", "周末 / 公共假日"), ("#fff", "空闲")])
