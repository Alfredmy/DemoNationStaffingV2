"""模块三 · 排班日历。只读视图：员工 × 日期矩阵；项目格显示项目名（100% 不写占比，50% 写 (50)）。"""
from __future__ import annotations

import calendar as _cal
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from src import enums, ui_common
from src.auth import current_role, require_admin
from src.create_guard import (
    busy_message,
    finish_write,
    is_write_busy,
    pending_write_kind,
    request_write,
    show_busy_banner,
)
from src.data_loader import (
    load_project_list,
    load_staff_calendar_range,
    load_staff_list,
    normalize_opp_code,
    search_staff,
)
from src.staff_roster import sync_staff_calendar_employment
from src.visibility import em_staff_by_opp, filter_by_visibility, is_staff_em_of_opp

# 格子很窄：超长项目名截断，完整名放 title 悬停
_CELL_NAME_MAX = 10

# Partner / Director / Managing（P/E/M）不做项目：日历矩阵与 Grade 筛选项均排除
_CALENDAR_EXCLUDED_GRADES = frozenset({"P", "E", "M"})


def _calendar_grade_options() -> list[str]:
    return [g for g in enums.GRADES if str(g).strip().upper() not in _CALENDAR_EXCLUDED_GRADES]


def _exclude_non_project_grades(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty or "Grade" not in df.columns:
        return df
    g = df["Grade"].astype(str).str.strip().str.upper()
    return df[~g.isin(_CALENDAR_EXCLUDED_GRADES)].copy()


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


def _engagement_by_opp(pl: pd.DataFrame | None) -> dict[str, str]:
    """Opp_code → Engagement_Name（后写覆盖先写）。"""
    out: dict[str, str] = {}
    if pl is None or pl.empty or "Opp_code" not in pl.columns:
        return out
    name_col = "Engagement_Name" if "Engagement_Name" in pl.columns else None
    if not name_col:
        return out
    for _, r in pl.iterrows():
        opp = _opp_label(r.get("Opp_code"))
        if not opp:
            continue
        nm = _norm_ot(r.get(name_col))
        if nm:
            out[opp] = nm
    return out


def _project_name(ref: str, opp: str, name_map: dict[str, str]) -> str:
    """格子展示用：occupancy_ref → Project List 名 → Opp 兜底。"""
    if ref:
        return ref
    if opp and opp in name_map:
        return name_map[opp]
    return opp or "?"


def _short_name(name: str) -> str:
    s = str(name or "").strip() or "?"
    if len(s) <= _CELL_NAME_MAX:
        return s
    return s[: _CELL_NAME_MAX - 1] + "…"


def _confirmed_cell_text(name: str, pct: int | None, *, is_em: bool = False) -> str:
    """格子：项目名；EM 加 E: 前缀；默认 100% 不写占比，仅 50 写 (50)。"""
    base = _short_name(name)
    if pct == 50:
        base = f"{base}(50)"
    return f"E:{base}" if is_em else base


def _tentative_cell_html(name: str, pct: int | None, *, is_em: bool = False) -> str:
    """tentative 格内文案：T:项目名 / EM 用 ET:项目名 · 斜体 + 青色字。"""
    label = escape(_confirmed_cell_text(name, pct, is_em=False))
    prefix = "ET" if is_em else "T"
    return f'<span class="tent-txt">{prefix}:{label}</span>'


def _confirmed_tip(name: str, opp: str, pct: int | None, *, is_em: bool = False) -> str:
    nm = name or "—"
    opp_s = opp or "?"
    pct_s = f"{pct}%" if pct is not None else "?"
    role = "EM" if is_em else "C"
    return f"{role}: {nm} · Opp {opp_s} · {pct_s}"


def _fmt_ym(year: int, month: int) -> str:
    return f"{int(year):04d}-{int(month):02d}"


def _add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    idx = int(year) * 12 + (int(month) - 1) + int(delta)
    return idx // 12, idx % 12 + 1


def _parse_ym(v) -> tuple[int, int] | None:
    s = str(v or "").strip()
    if len(s) >= 7 and s[4] == "-":
        try:
            y, m = int(s[:4]), int(s[5:7])
            if 1 <= m <= 12:
                return y, m
        except ValueError:
            return None
    return None


def _ym_options() -> list[str]:
    """可选起止年月：当前月 −3 ～ +6（含首尾，共 10 个月）。"""
    t = date.today()
    return [_fmt_ym(*_add_months(t.year, t.month, d)) for d in range(-3, 7)]


def _iter_year_months(start_ym: str, end_ym: str) -> list[tuple[int, int]]:
    a, b = _parse_ym(start_ym), _parse_ym(end_ym)
    if not a or not b:
        return []
    y, m = a
    y1, m1 = b
    out: list[tuple[int, int]] = []
    while (y, m) <= (y1, m1):
        out.append((y, m))
        if m >= 12:
            y, m = y + 1, 1
        else:
            m += 1
        if len(out) > 36:  # 防呆
            break
    return out


def _ym_span_months(start_ym: str, end_ym: str) -> int:
    return len(_iter_year_months(start_ym, end_ym))


def _validate_ym_range(start_ym: str, end_ym: str) -> str | None:
    """合法返回 None；否则返回错误文案。含首尾最多 3 个月。"""
    a, b = _parse_ym(start_ym), _parse_ym(end_ym)
    if not a or not b:
        return "请选择有效的开始/结束年月。"
    if (b[0], b[1]) < (a[0], a[1]):
        return "结束年月不能早于开始年月。"
    n = _ym_span_months(start_ym, end_ym)
    if n < 1:
        return "请选择有效的开始/结束年月。"
    if n > 3:
        return f"最长显示 3 个月（含首尾），当前为 {n} 个月，请缩短结束年月。"
    return None


def _days_for_ym_range(start_ym: str, end_ym: str) -> list[date]:
    days: list[date] = []
    for y, m in _iter_year_months(start_ym, end_ym):
        for d in range(1, _cal.monthrange(y, m)[1] + 1):
            days.append(date(y, m, d))
    return days


def _default_filter():
    today = date.today()
    ym = _fmt_ym(today.year, today.month)
    return {
        "start_ym": ym,
        "end_ym": ym,
        "offices": ["SH"], "grades": [], "name": "", "staffno": "",
    }


def _as_str_list(v) -> list[str]:
    """兼容旧版单选 str / 新版多选 list。"""
    if v is None or v == "":
        return []
    if isinstance(v, str):
        s = v.strip()
        return [s] if s else []
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if x is not None and str(x).strip()]
    return []


def _migrate_filter_ym(old: dict, base: dict) -> dict:
    """旧 year/month 或已有 start/end_ym → 统一为起止年月。"""
    out = dict(base)
    if isinstance(old, dict):
        out["name"] = str(old.get("name") or "") or ""
        out["staffno"] = str(old.get("staffno") or "") or ""
        if "offices" in old or "grades" in old:
            out["offices"] = _as_str_list(old.get("offices"))
            out["grades"] = _as_str_list(old.get("grades"))
        else:
            out["offices"] = _as_str_list(old.get("office", "SH"))
            out["grades"] = _as_str_list(old.get("grade", ""))
        sy = old.get("start_ym")
        ey = old.get("end_ym")
        if _parse_ym(sy) and _parse_ym(ey):
            out["start_ym"], out["end_ym"] = str(sy), str(ey)
        else:
            y = int(old.get("year") or date.today().year)
            m = int(old.get("month") or date.today().month)
            ym = _fmt_ym(y, m)
            out["start_ym"] = ym
            out["end_ym"] = ym
    return out


def _init():
    s = st.session_state
    # v3：单月 → 起止年月（最长 3 个月，可跨年）
    if s.get("tsns_cv_defaults_ver") != 3:
        s["tsns_cv_defaults_ver"] = 3
        old = s.get("tsns_cv_filter") or {}
        s["tsns_cv_filter"] = _migrate_filter_ym(old if isinstance(old, dict) else {}, _default_filter())
        for k in (
            "tsns_cv_office", "tsns_cv_grade", "tsns_cv_offices", "tsns_cv_grades",
            "tsns_cv_year", "tsns_cv_month", "tsns_cv_prev_month", "tsns_cv_next_month",
            "tsns_cv_start_ym", "tsns_cv_end_ym",
        ):
            s.pop(k, None)
        s.pop("tsns_cv_applied", None)
        s.pop("tsns_cv_matrix_cache", None)
    s.setdefault("tsns_cv_filter", _default_filter())
    f = s["tsns_cv_filter"]
    f["offices"] = _as_str_list(f.get("offices", f.get("office")))
    f["grades"] = _as_str_list(f.get("grades", f.get("grade")))
    f.pop("office", None)
    f.pop("grade", None)
    f.pop("year", None)
    f.pop("month", None)
    # 兜底起止
    today_ym = _fmt_ym(date.today().year, date.today().month)
    if not _parse_ym(f.get("start_ym")):
        f["start_ym"] = today_ym
    if not _parse_ym(f.get("end_ym")):
        f["end_ym"] = f["start_ym"]


def _filter_snapshot(f: dict) -> dict:
    """可哈希对比 / 写入 applied 的筛选快照。"""
    today_ym = _fmt_ym(date.today().year, date.today().month)
    start = str(f.get("start_ym") or today_ym)
    end = str(f.get("end_ym") or start)
    if not _parse_ym(start):
        start = today_ym
    if not _parse_ym(end):
        end = start
    return {
        "start_ym": start,
        "end_ym": end,
        "offices": list(_as_str_list(f.get("offices"))),
        "grades": list(_as_str_list(f.get("grades"))),
        "name": str(f.get("name") or ""),
        "staffno": str(f.get("staffno") or ""),
    }


def _filter_sig(f: dict) -> tuple:
    s = _filter_snapshot(f)
    return (
        s["start_ym"], s["end_ym"],
        tuple(s["offices"]), tuple(s["grades"]),
        s["name"], s["staffno"],
    )


def _apply_current_filters() -> None:
    """把草稿筛选写入 applied，矩阵按此渲染。起止非法时不应用。"""
    f = st.session_state.get("tsns_cv_filter") or _default_filter()
    snap = _filter_snapshot(f)
    err = _validate_ym_range(snap["start_ym"], snap["end_ym"])
    if err:
        st.session_state["tsns_cv_ym_err"] = err
        return
    st.session_state.pop("tsns_cv_ym_err", None)
    st.session_state["tsns_cv_applied"] = snap
    st.session_state.pop("tsns_cv_matrix_cache", None)
    st.session_state.pop("tsns_cv_rate_pivot_cache", None)


def _build_cal_index(sub: pd.DataFrame) -> dict[tuple[str, date], list[dict]]:
    """(StaffNo, date) → 当日占用行列表；格子 O(1) 取。

    用列 to_list + 单次扫描，避免 groupby().to_dict('records')（千行级可慢 1s+）。
    """
    if sub is None or sub.empty:
        return {}
    frame = sub
    if "_sn" not in frame.columns or "_d" not in frame.columns:
        frame = frame.copy()
        frame["_sn"] = frame["StaffNo"].astype(str)
        frame["_d"] = pd.to_datetime(frame["work_date"]).dt.date
    cols = [
        c for c in (
            "occupancy_type", "day_type", "occupancy_ref", "Opp_code", "allocation_pct",
        ) if c in frame.columns
    ]
    out: dict[tuple[str, date], list[dict]] = {}
    sns = frame["_sn"].tolist()
    ds = frame["_d"].tolist()
    if not cols:
        for sn, d in zip(sns, ds):
            out.setdefault((str(sn), d), []).append({})
        return out
    col_lists = [frame[c].tolist() for c in cols]
    for i, (sn, d) in enumerate(zip(sns, ds)):
        out.setdefault((str(sn), d), []).append(
            {cols[j]: col_lists[j][i] for j in range(len(cols))}
        )
    return out


def render():
    _init()
    st.session_state.tsns_page_title = "模块三 · 项目排班日历"
    st.divider()
    st.subheader("全员排班日历")
    st.caption(
        "点「查询」后按筛选从库拉取日历切片并刷新矩阵（改下拉/打字不重算）；"
        "项目格显示项目名（100% 省略占比，50% 显示 (50)）；悬停看全名与 Opp。"
    )
    _filters()
    _booking_rate_pivot()
    st.divider()
    _matrix()


def _booking_rate_pivot() -> None:
    """查询后：Grade × Office L2 合计预定率 %（跟年月/Office/Grade，不含姓名工号）。"""
    applied = st.session_state.get("tsns_cv_applied")
    if not applied:
        return
    start_ym = str(applied.get("start_ym") or "")
    end_ym = str(applied.get("end_ym") or "")
    if _validate_ym_range(start_ym, end_ym):
        return
    days = _days_for_ym_range(start_ym, end_ym)
    if not days:
        return
    offices = _as_str_list(applied.get("offices"))
    grades = [
        g for g in _as_str_list(applied.get("grades"))
        if str(g).strip().upper() not in _CALENDAR_EXCLUDED_GRADES
    ]

    from src import revenue_forecast as rf

    cache_key = (
        start_ym, end_ym, tuple(offices), tuple(grades),
    )
    cached = st.session_state.get("tsns_cv_rate_pivot_cache")
    if not isinstance(cached, dict) or cached.get("key") != cache_key:
        with st.spinner("计算 Office × Grade 预定率…"):
            piv = rf.office_grade_l2_booking_pivot(
                days[0], days[-1], offices=offices or None, grades=grades or None,
            )
        st.session_state["tsns_cv_rate_pivot_cache"] = {"key": cache_key, "piv": piv}
    else:
        piv = cached.get("piv")

    ui_common.section_title("预订率", "tentative+confirmed")
    if piv is None or (isinstance(piv, pd.DataFrame) and piv.empty):
        st.caption("当前筛选下无可汇总的预定率。")
        return
    show = piv.copy()
    show = show.map(
        lambda v: "—" if v is None or (isinstance(v, float) and pd.isna(v))
        else f"{float(v):.1f}%"
    )
    show = show.reset_index()
    st.dataframe(show, use_container_width=True, hide_index=True)


def _filters():
    ui_common.section_title(
        "筛选条件",
        "开始/结束年月（默认同月 · 最长 3 个月可跨年）· Office / Grade / 姓名 / 工号 · "
        "改完点「查询」（按条件从库拉切片，无需先点侧栏刷新）",
    )
    f = st.session_state.tsns_cv_filter
    ym_opts = _ym_options()
    today_ym = _fmt_ym(date.today().year, date.today().month)
    start0 = str(f.get("start_ym") or today_ym)
    end0 = str(f.get("end_ym") or start0)
    if start0 not in ym_opts:
        start0 = today_ym if today_ym in ym_opts else ym_opts[0]
    if end0 not in ym_opts:
        end0 = start0

    if "tsns_cv_start_ym" not in st.session_state:
        st.session_state["tsns_cv_start_ym"] = start0
    elif st.session_state.get("tsns_cv_start_ym") not in ym_opts:
        st.session_state["tsns_cv_start_ym"] = start0
    if "tsns_cv_end_ym" not in st.session_state:
        st.session_state["tsns_cv_end_ym"] = end0
    elif st.session_state.get("tsns_cv_end_ym") not in ym_opts:
        st.session_state["tsns_cv_end_ym"] = end0

    cols = st.columns(6)
    f["start_ym"] = cols[0].selectbox(
        "开始年月",
        ym_opts,
        key="tsns_cv_start_ym",
        help="含该月 1 日；默认可与结束同月（只看 1 个月）。",
    )
    f["end_ym"] = cols[1].selectbox(
        "结束年月",
        ym_opts,
        key="tsns_cv_end_ym",
        help="含该月最后一天；须 ≥ 开始，且含首尾最多 3 个月（可跨年，如 2026-12～2027-01）。",
    )
    offices_opts = list(enums.LOCATIONS)
    grades_opts = _calendar_grade_options()
    f["offices"] = cols[2].multiselect(
        "办公室 Office",
        options=offices_opts,
        default=[x for x in _as_str_list(f.get("offices")) if x in offices_opts],
        key="tsns_cv_offices",
        help="可多选；留空=不限办公室",
    )
    f["grades"] = cols[3].multiselect(
        "职级 Grade",
        options=grades_opts,
        default=[x for x in _as_str_list(f.get("grades")) if x in grades_opts],
        key="tsns_cv_grades",
        help="可多选；留空=不限职级（不含 P/E/M）",
    )
    f["name"] = cols[4].text_input("姓名", value=f["name"], placeholder="英文或中文", key="tsns_cv_name")
    f["staffno"] = cols[5].text_input("工号 StaffNo", value=f["staffno"], placeholder="如 SHOFS4", key="tsns_cv_staffno")

    ym_err = _validate_ym_range(f["start_ym"], f["end_ym"])
    if ym_err:
        st.warning(ym_err)
    else:
        n = _ym_span_months(f["start_ym"], f["end_ym"])
        st.caption(f"当前窗口：{f['start_ym']} → {f['end_ym']}（共 {n} 个月）")

    applied = st.session_state.get("tsns_cv_applied")
    draft_sig = _filter_sig(f)
    applied_sig = _filter_sig(applied) if applied else None
    stale = applied is not None and draft_sig != applied_sig

    is_admin = require_admin()
    if is_admin:
        msg_col, apply_col, sync_col = st.columns([4.2, 1.2, 1.4])
    else:
        msg_col, apply_col = st.columns([5, 1.2])
        sync_col = None

    flash = st.session_state.pop("tsns_cv_sync_flash", None)
    apply_err = st.session_state.pop("tsns_cv_ym_err", None)
    if flash:
        kind, msg = flash if isinstance(flash, tuple) else ("success", flash)
        if kind == "error":
            msg_col.error(msg)
        else:
            msg_col.success(msg)
    elif apply_err:
        msg_col.error(apply_err)
    elif applied is None:
        msg_col.caption("尚未生成矩阵，请点「查询」。")
    elif stale:
        msg_col.warning("筛选已变，矩阵仍是上次结果；点「查询」后刷新。")

    if apply_col.button(
        "查询",
        type="primary",
        key="tsns_cv_apply",
        use_container_width=True,
        disabled=bool(ym_err),
    ):
        _apply_current_filters()
        st.rerun()

    if sync_col is not None:
        busy = is_write_busy()
        if sync_col.button(
            "清理已离职",
            type="secondary",
            key="tsns_cv_sync_leave",
            use_container_width=True,
            disabled=busy,
            help="离职日已过 → Status 变为 inactive，排班不再显示；花名册保留不删人。仅 Admin。",
        ):
            request_write("staff_sync_leave")
            st.rerun()
        if pending_write_kind() == "staff_sync_leave":
            show_busy_banner("staff_sync_leave")
            succeeded = False
            ok, msg = False, "清理未完成"
            with st.spinner(busy_message("staff_sync_leave")):
                try:
                    ok, msg, _ = sync_staff_calendar_employment()
                    succeeded = True
                finally:
                    if not succeeded:
                        finish_write()
            if succeeded:
                finish_write()
                st.session_state["tsns_cv_sync_flash"] = ("success" if ok else "error", msg)
                st.session_state.pop("tsns_cv_matrix_cache", None)
                st.session_state.pop("tsns_cv_rate_pivot_cache", None)
                st.rerun()
        st.markdown(
            '<div class="note-banner" style="margin-top:6px;">'
            '「清理已离职」按钮用于清理已离职但仍在日历中的员工'
            '</div>',
            unsafe_allow_html=True,
        )


_CAL_CSS = """
<style>
/* 表体自带滚动：才能同时冻住表头行 + 员工列（类 Excel freeze） */
/* 格线粗细：改 --tsns-cal-border-w（如 1px / 0.5px）即可 */
#tsns-cal-wrap{
  --tsns-cal-border-w:0.5px;
  max-height:min(70vh, 720px);
  overflow:auto;
  border:var(--tsns-cal-border-w) solid #eef0f4;
  background:#fff;
}
#tsns-cal-wrap .cal{border-collapse:separate;border-spacing:0;font-size:0.55rem;width:max-content;min-width:100%}
#tsns-cal-wrap .cal th,#tsns-cal-wrap .cal td{
  border:var(--tsns-cal-border-w) solid #f0f1f5;padding:1px;text-align:center;vertical-align:top;
}
#tsns-cal-wrap .cal th{
  background:#f7f8fa;color:#11233b;min-width:32px;
  position:sticky;top:0;z-index:3;
  box-shadow:0 var(--tsns-cal-border-w) 0 #e8eaef;
}
#tsns-cal-wrap .cal td.sc{
  text-align:left;min-width:160px;max-width:200px;background:#fff;
  position:sticky;left:0;z-index:2;
  box-shadow:var(--tsns-cal-border-w) 0 0 #e8eaef;
}
#tsns-cal-wrap .cal thead th:first-child{
  left:0;z-index:4;
  box-shadow:var(--tsns-cal-border-w) 0 0 #e8eaef, 0 var(--tsns-cal-border-w) 0 #e8eaef;
  min-width:160px;max-width:200px;text-align:left;
}
#tsns-cal-wrap .cal .sn{font-weight:700;color:#11233b}
#tsns-cal-wrap .cal .ss{color:#6b7280;font-size:0.58rem}
#tsns-cal-wrap .cd{min-width:32px;height:28px;position:relative;line-height:1.1}
#tsns-cal-wrap .cd.free{background:#fff}
#tsns-cal-wrap .cd.weekend{background:#969696}
#tsns-cal-wrap .cd.confirmed100{background:#00c853;color:#fff;font-weight:600}
#tsns-cal-wrap .cd.confirmed50{background:#69f0ae;color:#11233b;font-weight:600}
#tsns-cal-wrap .cd.tentative100{background:#00bcd4;color:#fff;font-weight:600}
#tsns-cal-wrap .cd.tentative50{background:#80deea;color:#11233b;font-weight:600}
#tsns-cal-wrap .cd.leave100{background:#ffc107;color:#11233b}
#tsns-cal-wrap .cd.leave50{background:#ffe082;color:#11233b}
#tsns-cal-wrap .cd.training100{background:#ff9800;color:#fff}
#tsns-cal-wrap .cd.training50{background:#ffcc80;color:#11233b}
#tsns-cal-wrap .cd .tent-txt{color:#006064;font-style:italic;font-weight:600}
#tsns-cal-wrap .cd.confirmed100 .tent-txt,#tsns-cal-wrap .cd.tentative100 .tent-txt,#tsns-cal-wrap .cd.training100 .tent-txt{color:#e0f7fa}
</style>
"""


def _render_matrix_html(
    pool: pd.DataFrame,
    days: list[date],
    cal_index: dict[tuple[str, date], list[dict]],
    *,
    em_map: dict,
    name_map: dict[str, str],
) -> str:
    """拼月矩阵 HTML（不含外层 caption）。"""
    # 多月窗口用 DD/MM，避免只看日号混淆
    th = "<th>员工 · Office · StaffNo · Grade</th>" + "".join(
        f"<th>{d.strftime('%d/%m')}<br/>{['一','二','三','四','五','六','日'][d.weekday()]}</th>"
        for d in days
    )
    body_parts: list[str] = []
    for _, r in pool.iterrows():
        staff_no = str(r["StaffNo"])
        cells_parts: list[str] = []
        for d in days:
            day_rows = cal_index.get((staff_no, d))
            if not day_rows:
                cells_parts.append('<td class="cd free"></td>')
                continue
            hard = False
            for row in day_rows:
                ot = _norm_ot(row.get("occupancy_type"))
                dt = _norm_ot(row.get("day_type"))
                if ot in ("weekend", "holiday") or dt in ("weekend", "holiday"):
                    hard = True
                    break
            if hard:
                cells_parts.append('<td class="cd weekend"></td>')
                continue

            items: list[tuple[int, str, str, str]] = []
            bg_cls = "free"
            tent_max_pct = 0
            for row in day_rows:
                ot = _norm_ot(row.get("occupancy_type"))
                ref = _norm_ot(row.get("occupancy_ref"))
                opp = _opp_label(row.get("Opp_code"))
                pname = _project_name(ref, opp, name_map)
                pct = _cell_pct(row.get("allocation_pct"))
                if ot == "tentative":
                    if pct is not None and pct > tent_max_pct:
                        tent_max_pct = pct
                    is_em_t = is_staff_em_of_opp(staff_no, row.get("Opp_code"), em_map=em_map)
                    tip_prefix = "ET" if is_em_t else "T"
                    tip_em = "EM · " if is_em_t else ""
                    items.append((
                        3, pname.lower(),
                        _tentative_cell_html(pname, pct, is_em=is_em_t),
                        f"{tip_prefix}: {tip_em}{pname} · Opp {opp or '?'} · {pct if pct is not None else '?'}%",
                    ))
                    continue
                if ot == "confirmed":
                    is_em = is_staff_em_of_opp(staff_no, row.get("Opp_code"), em_map=em_map)
                    bg_cls = "confirmed100" if pct == 100 else "confirmed50"
                    items.append((
                        0, pname.lower(),
                        escape(_confirmed_cell_text(pname, pct, is_em=is_em)),
                        _confirmed_tip(pname, opp, pct, is_em=is_em),
                    ))
                elif ot == "leave":
                    bg_cls = "leave100" if pct == 100 else "leave50"
                    items.append((1, ref or "", escape(ref or "L"), f"L:{ref}({pct}%)"))
                elif ot == "training":
                    bg_cls = "training100" if pct == 100 else "training50"
                    items.append((2, ref or "", escape(ref or "T"), f"Tr:{ref}({pct}%)"))
            items.sort(key=lambda x: (x[0], x[1]))
            if bg_cls == "free" and tent_max_pct:
                bg_cls = "tentative100" if tent_max_pct >= 100 else "tentative50"
            if not items:
                cells_parts.append('<td class="cd free"></td>')
            else:
                txt = "<br/>".join(t for _, _, t, _ in items[:2])
                tip = escape(" | ".join(tp for _, _, _, tp in items))
                cells_parts.append(f'<td class="cd {bg_cls}" title="{tip}">{txt}</td>')
        cells = "".join(cells_parts)
        body_parts.append(
            f'<tr><td class="sc"><div class="sn">{escape(str(r["Staff"]))} / '
            f'{escape(str(r.get("Chinese") or ""))}</div>'
            f'<div class="ss">{escape(str(r["Location"]))} · {escape(staff_no)} · '
            f'Grade {escape(str(r["Grade"]))}</div></td>{cells}</tr>'
        )
    body = "".join(body_parts)
    return (
        f'{_CAL_CSS}<div id="tsns-cal-wrap"><table class="cal">'
        f"<thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def _matrix():
    # 按需：必须先点「查询」；未应用时不建表（避免一进页就全量渲染拖垮界面）
    f = st.session_state.get("tsns_cv_applied")
    if not f:
        st.info("请设置筛选条件后点击「查询」生成排班矩阵。")
        return
    role = (current_role() or "").strip().lower()
    is_admin = role == "admin"
    # v3：起止年月窗口 + 职级序
    cache_key = (_filter_sig(f), role, "ym_range_v3")
    cached = st.session_state.get("tsns_cv_matrix_cache")
    if cached and cached.get("key") == cache_key:
        if cached.get("empty"):
            st.info("无匹配员工。")
            return
        st.markdown(cached["title_md"])
        st.caption(cached["caption"])
        st.markdown(cached["html"], unsafe_allow_html=True)
        ui_common.legend(cached["legend"])
        return

    start_ym = str(f.get("start_ym") or "")
    end_ym = str(f.get("end_ym") or start_ym)
    ym_bad = _validate_ym_range(start_ym, end_ym)
    if ym_bad:
        st.error(ym_bad)
        return
    days = _days_for_ym_range(start_ym, end_ym)
    if not days:
        st.error("年月窗口无有效日期。")
        return

    # 2.2：先定人，再按年月窗口从库切片拉日历（每次查询打库，不吃全表缓存）
    staff = load_staff_list()
    # inactive（已同步离职落地）默认不在排班日历展示；历史行仍保留在库中
    pool = staff.copy()
    if "Status" in pool.columns:
        pool = pool[pool["Status"].astype(str).str.strip().str.lower() != "inactive"]
    pool = _exclude_non_project_grades(pool)
    offices = _as_str_list(f.get("offices"))
    grades = [
        g for g in _as_str_list(f.get("grades"))
        if str(g).strip().upper() not in _CALENDAR_EXCLUDED_GRADES
    ]
    if offices:
        pool = pool[pool["Location"].astype(str).isin(offices)]
    if grades:
        pool = pool[pool["Grade"].astype(str).isin(grades)]
    pool = search_staff(f.get("name") or "", pool)
    if f.get("staffno"):
        pool = pool[pool["StaffNo"].astype(str).str.contains(str(f["staffno"]), case=False, na=False)]
    if pool.empty:
        st.info("无匹配员工。")
        st.session_state["tsns_cv_matrix_cache"] = {
            "key": cache_key, "title_md": "", "caption": "", "html": "", "legend": [], "empty": True,
        }
        return
    # 职级高→低（enums.GRADE_DISPLAY_ORDER）；同级按姓名、工号稳定排序
    pool = pool.copy()
    pool["_grade_rank"] = pool["Grade"].map(enums.grade_display_rank)
    pool["_name_cf"] = pool["Staff"].astype(str).str.casefold()
    pool["_sno"] = pool["StaffNo"].astype(str)
    pool = pool.sort_values(
        ["_grade_rank", "_name_cf", "_sno"], kind="mergesort",
    ).drop(columns=["_grade_rank", "_name_cf", "_sno"]).reset_index(drop=True)
    nos = pool["StaffNo"].astype(str).tolist()
    cal = load_staff_calendar_range(days[0], days[-1], staff_nos=nos)
    cal = filter_by_visibility(cal, current_role(), table="staff_calendar")
    sub = cal.copy()
    if not sub.empty:
        sub["_sn"] = sub["StaffNo"].astype(str)
        sub["_d"] = pd.to_datetime(sub["work_date"]).dt.date
    cal_index = _build_cal_index(sub)

    pl = load_project_list()
    em_map = em_staff_by_opp(pl)
    name_map = _engagement_by_opp(pl)
    n_months = _ym_span_months(start_ym, end_ym)
    if start_ym == end_ym:
        title_md = f"##### {start_ym} · {len(pool)} 名员工 · 横轴日期 DD/MM"
    else:
        title_md = (
            f"##### {start_ym} → {end_ym}（{n_months} 个月）· "
            f"{len(pool)} 名员工 · 横轴日期 DD/MM"
        )
    caption = (
        "只读 · confirmed EM=E:项目名 · tentative EM=ET:项目名 · 其他 tentative=T:项目名；"
        "100% 省略占比 / 50% 写 (50)；悬停看全名与 Opp；"
        "底色：confirmed 绿 / tentative 青 / leave 黄 / training 橙（100% 深 / 50% 浅）；"
        + (
            "管理员可见全部 tentative。"
            if is_admin
            else "合伙人仅见 EM 的 tentative（ET:）；Member 意向仍隐藏。"
        )
    )
    html = _render_matrix_html(pool, days, cal_index, em_map=em_map, name_map=name_map)
    legend = [
        ("#00c853", "confirmed 100%"), ("#69f0ae", "confirmed 50%"),
        ("#00bcd4", "tentative 100%"), ("#80deea", "tentative 50%"),
        ("#ffc107", "leave 100%"), ("#ffe082", "leave 50%"),
        ("#ff9800", "training 100%"), ("#ffcc80", "training 50%"),
        ("#969696", "周末 / 假日"), ("#fff", "空闲"),
    ]
    legend.append(("#11233b", "E:名 = confirmed EM · ET:名 = tentative EM · T:名 = tentative Member（悬停见 Opp）"))
    if not is_admin:
        legend.append(("#006064", "合伙人：仅显示 EM 的 tentative（ET:）"))

    st.session_state["tsns_cv_matrix_cache"] = {
        "key": cache_key,
        "title_md": title_md,
        "caption": caption,
        "html": html,
        "legend": legend,
        "empty": False,
    }
    st.markdown(title_md)
    st.caption(caption)
    st.markdown(html, unsafe_allow_html=True)
    ui_common.legend(legend)
