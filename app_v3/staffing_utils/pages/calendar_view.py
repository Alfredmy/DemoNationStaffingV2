"""模块三 · 排班日历。只读视图：员工 × 日期矩阵；项目格显示 Opp（100% 不写占比，50% 写 (50)）。"""
from __future__ import annotations

import calendar as _cal
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from src import enums, ui_common
from src.auth import current_role
from src.data_loader import load_all, normalize_opp_code, search_staff
from src.visibility import em_staff_by_opp, filter_by_visibility, is_staff_em_of_opp


def _cell_pct(v) -> int | None:
    try:
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return None
        p = int(float(v))
        return p if p in (50, 100) else None
    except (TypeError, ValueError):
        return None


def _norm_ot(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "<na>") else s


def _opp_label(v) -> str:
    opp = normalize_opp_code(v)
    if opp is None or (isinstance(opp, float) and pd.isna(opp)):
        return ""
    s = str(opp).strip()
    return "" if not s or s.lower() in ("nan", "none", "<na>") else s


def _confirmed_cell_text(opp: str, pct: int | None, *, is_em: bool = False) -> str:
    """格子：Opp；EM 加 E: 前缀；默认 100% 不写占比，仅 50 写 (50)。"""
    base = opp or "?"
    if pct == 50:
        base = f"{base}(50)"
    return f"E:{base}" if is_em else base


def _tentative_cell_html(opp: str, pct: int | None, *, is_em: bool = False) -> str:
    """tentative 格内文案：T:Opp / EM 用 ET:Opp · 斜体 + 青色字。"""
    label = escape(_confirmed_cell_text(opp, pct, is_em=False))
    prefix = "ET" if is_em else "T"
    return f'<span class="tent-txt">{prefix}:{label}</span>'


def _confirmed_tip(ref: str, opp: str, pct: int | None, *, is_em: bool = False) -> str:
    name = ref or "—"
    opp_s = opp or "?"
    pct_s = f"{pct}%" if pct is not None else "?"
    role = "EM" if is_em else "C"
    return f"{role}: {name} · Opp {opp_s} · {pct_s}"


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
    st.caption(
        "默认展示当月全部员工；项目格显示 Opp（100% 省略占比，50% 显示 (50)）；"
        "悬停看全名。颜色由 occupancy_type / 占比决定。"
    )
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
    data = load_all()
    staff = data["staff"]
    cal = filter_by_visibility(data["calendar"], current_role(), table="staff_calendar")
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

    role = (current_role() or "").strip().lower()
    is_admin = role == "admin"
    em_map = em_staff_by_opp(data.get("project_list"))
    # 数据层已按角色过滤：admin 含全部 tentative；partner 仅含 EM tentative
    st.markdown(f"##### {year} 年 {month} 月 · {len(pool)} 名员工 · 横轴日期 DD/MM")
    st.caption(
        "只读 · confirmed EM=E:Opp · tentative EM=ET:Opp · 其他 tentative=T:Opp；"
        "100% 省略占比 / 50% 写 (50)；悬停看全名；"
        "底色：confirmed 绿 / tentative 青 / leave 黄 / training 橙（100% 深 / 50% 浅）；"
        + (
            "管理员可见全部 tentative。"
            if is_admin
            else "合伙人仅见 EM 的 tentative（ET:）；Member 意向仍隐藏。"
        )
    )

    th = "<th>员工 · Office · StaffNo · Grade</th>" + "".join(
        f"<th>{d.strftime('%d')}<br/>{['一','二','三','四','五','六','日'][d.weekday()]}</th>" for d in days)
    body = ""
    for _, r in pool.iterrows():
        cells = ""
        for d in days:
            day_rows = sub[(sub["StaffNo"] == r["StaffNo"]) & (sub["work_date"] == pd.Timestamp(d))]
            if day_rows.empty:
                cells += '<td class="cd free"></td>'
                continue
            # weekend / holiday
            hard = False
            for _, row in day_rows.iterrows():
                ot = _norm_ot(row.get("occupancy_type"))
                dt = _norm_ot(row.get("day_type"))
                if ot in ("weekend", "holiday") or dt in ("weekend", "holiday"):
                    hard = True
                    break
            if hard:
                cells += '<td class="cd weekend"></td>'
                continue

            # (kind, opp, txt, tip)：kind 0=confirmed 1=leave 2=training 3=tentative
            # 多条按 kind → Opp 稳定排序，避免 CSV 行序导致 10/23 与 10/26 文字颠倒
            items: list[tuple[int, str, str, str]] = []
            bg_cls = "free"
            tent_max_pct = 0
            staff_no = str(r["StaffNo"])
            for _, row in day_rows.iterrows():
                ot = _norm_ot(row.get("occupancy_type"))
                ref = _norm_ot(row.get("occupancy_ref"))
                opp = _opp_label(row.get("Opp_code"))
                pct = _cell_pct(row.get("allocation_pct"))
                if ot == "tentative":
                    if pct is not None and pct > tent_max_pct:
                        tent_max_pct = pct
                    is_em_t = is_staff_em_of_opp(staff_no, row.get("Opp_code"), em_map=em_map)
                    tip_prefix = "ET" if is_em_t else "T"
                    tip_em = "EM · " if is_em_t else ""
                    items.append((
                        3, opp or "",
                        _tentative_cell_html(opp, pct, is_em=is_em_t),
                        f"{tip_prefix}: {tip_em}{ref or '—'} · Opp {opp or '?'} · {pct if pct is not None else '?'}%",
                    ))
                    continue
                if ot == "confirmed":
                    is_em = is_staff_em_of_opp(staff_no, row.get("Opp_code"), em_map=em_map)
                    bg_cls = "confirmed100" if pct == 100 else "confirmed50"
                    items.append((
                        0, opp or "",
                        escape(_confirmed_cell_text(opp, pct, is_em=is_em)),
                        _confirmed_tip(ref, opp, pct, is_em=is_em),
                    ))
                elif ot == "leave":
                    bg_cls = "leave100" if pct == 100 else "leave50"
                    items.append((1, ref or "", escape(ref or "L"), f"L:{ref}({pct}%)"))
                elif ot == "training":
                    bg_cls = "training100" if pct == 100 else "training50"
                    items.append((2, ref or "", escape(ref or "T"), f"Tr:{ref}({pct}%)"))
            items.sort(key=lambda x: (x[0], x[1].lower()))
            if bg_cls == "free" and tent_max_pct:
                bg_cls = "tentative100" if tent_max_pct >= 100 else "tentative50"
            txt = "<br/>".join(t for _, _, t, _ in items[:2]) if items else ""
            tip = escape(" | ".join(tp for _, _, _, tp in items))
            if not items:
                cells += '<td class="cd free"></td>'
            else:
                cells += f'<td class="cd {bg_cls}" title="{tip}">{txt}</td>'
        body += (f'<tr><td class="sc"><div class="sn">{r["Staff"]} / {r.get("Chinese","")}</div>'
                 f'<div class="ss">{r["Location"]} · {r["StaffNo"]} · Grade {r["Grade"]}</div></td>{cells}</tr>')
    st.markdown(f"""
    <style>.cal{{border-collapse:collapse;font-size:0.55rem;width:100%}}
    .cal th,.cal td{{border:1px solid #e2e5ee;padding:1px;text-align:center;vertical-align:top}}
    .cal th{{background:#f0f1f5;color:#11233b;min-width:28px}}
    .cal td.sc{{text-align:left;min-width:160px;background:#fff}}
    .cal .sn{{font-weight:700;color:#11233b}}
    .cal .ss{{color:#6b7280;font-size:0.58rem}}
    .cd{{min-width:28px;height:28px;position:relative;line-height:1.1}}
    .cd.free{{background:#fff}}
    .cd.weekend{{background:#969696}}
    .cd.confirmed100{{background:#00c853;color:#fff;font-weight:600}}
    .cd.confirmed50{{background:#69f0ae;color:#11233b;font-weight:600}}
    .cd.tentative100{{background:#00bcd4;color:#fff;font-weight:600}}
    .cd.tentative50{{background:#80deea;color:#11233b;font-weight:600}}
    .cd.leave100{{background:#ffc107;color:#11233b}}
    .cd.leave50{{background:#ffe082;color:#11233b}}
    .cd.training100{{background:#ff9800;color:#fff}}
    .cd.training50{{background:#ffcc80;color:#11233b}}
    .cd .tent-txt{{color:#006064;font-style:italic;font-weight:600}}
    .cd.confirmed100 .tent-txt,.cd.tentative100 .tent-txt,.cd.training100 .tent-txt{{color:#e0f7fa}}
    </style>
    <div style="overflow-x:auto"><table class="cal"><thead><tr>{th}</tr></thead>
    <tbody>{body}</tbody></table></div>""", unsafe_allow_html=True)
    legend = [
        ("#00c853", "confirmed 100%"), ("#69f0ae", "confirmed 50%"),
        ("#00bcd4", "tentative 100%"), ("#80deea", "tentative 50%"),
        ("#ffc107", "leave 100%"), ("#ffe082", "leave 50%"),
        ("#ff9800", "training 100%"), ("#ffcc80", "training 50%"),
        ("#969696", "周末 / 假日"), ("#fff", "空闲"),
    ]
    legend.append(("#11233b", "E:Opp = confirmed EM · ET:Opp = tentative EM · T:Opp = tentative Member"))
    if not is_admin:
        legend.append(("#006064", "合伙人：仅显示 EM 的 tentative（ET:）"))
    ui_common.legend(legend)
