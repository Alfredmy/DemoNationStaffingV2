"""新建 / 申请成功：通知中心 P0 + 成功页人选表（Summary 真名；弹窗 tentative 脱敏）。

Partner 申请成功后附带 confirmation letter（纯文本，可下载；日后可复用为邮件正文）。
"""
from __future__ import annotations

import base64
from datetime import date, datetime
from typing import Any

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from .auth import current_account, current_role, require_admin
from .write_gateway import append_operation_log

_FLASH_KEY = "tsns_cp_success_flash"
FLASH_KEY = _FLASH_KEY  # Partner 申请回执步用于探测是否有待确认回执
_NOTIFY_ACTION = "apply_success"
_AUTODL_KEY = "tsns_cp_confirm_autodl_done"

# 修改页 · tentative→confirmed 转化回执
_CONVERT_FLASH_KEY = "tsns_mp_convert_flash"
CONVERT_FLASH_KEY = _CONVERT_FLASH_KEY
_CONVERT_AUTODL_KEY = "tsns_mp_confirm_autodl_done"
_CONVERT_NOTIFY_ACTION = "convert_success"


def collect_people_rows(
    *,
    em_no: str = "",
    em_name: str = "",
    em_grade: str = "",
    slots: list | None = None,
    picks_map: dict | None = None,
    ranks_map: dict | None = None,
    staff_df: pd.DataFrame | None = None,
    form: dict | None = None,
) -> list[dict[str, str]]:
    """真实人选行（供 Summary / 弹窗 / confirmation；弹窗侧再决定是否脱敏）。

    ranks_map: 员工 idx → `{rank}/{total}`（得分降序名次；测试过渡）。
    Booking：EM 用 form 多段；Member 用对应员工 segments。
    """
    from .booking_segments import fmt_em_span, fmt_segments_span

    rows: list[dict[str, str]] = []
    ranks_map = ranks_map or {}
    picks_map = picks_map or {}
    staff_df = staff_df if staff_df is not None else pd.DataFrame()
    em = str(em_no or "").strip()

    def _loc_of(sno: str) -> str:
        if staff_df.empty or "StaffNo" not in staff_df.columns:
            return ""
        hit = staff_df[staff_df["StaffNo"].astype(str) == str(sno)]
        if hit.empty:
            return ""
        return str(hit.iloc[0].get("Location") or "").strip()

    if em:
        em_book = fmt_em_span(form) if form else ""
        if not em_book or em_book == "?":
            em_book = ""
        rows.append({
            "角色": "EM",
            "姓名": str(em_name or em),
            "工号": em,
            "Grade": str(em_grade or "").strip(),
            "Office": _loc_of(em),
            "员工": "EM",
            "排名": "",
            "Booking": em_book,
        })
    for idx, s in enumerate(slots or []):
        no = str(picks_map.get(idx) or "").strip()
        if not no:
            continue
        if em and no == em:
            continue
        name, grade = no, str((s or {}).get("grade") or "")
        office = ""
        if not staff_df.empty and "StaffNo" in staff_df.columns:
            hit = staff_df[staff_df["StaffNo"].astype(str) == no]
            if not hit.empty:
                name = str(hit.iloc[0].get("Staff") or no)
                grade = str(hit.iloc[0].get("Grade") or grade or "")
                office = str(hit.iloc[0].get("Location") or "").strip()
        book = fmt_segments_span(s) or ""
        if book == "?":
            book = ""
        rows.append({
            "角色": "Member",
            "姓名": name,
            "工号": no,
            "Grade": grade,
            "Office": office,
            "员工": f"#{idx + 1}",
            "排名": str(ranks_map.get(idx) or ranks_map.get(str(idx)) or ""),
            "Booking": book,
        })
    return rows


def _headline(day: str, user: str, opp: str) -> str:
    return f"{day} * {user} * {opp} 申请成功，凭 {opp} 找管理员查看状态"


def _people_summary_bit(rows: list[dict[str, str]]) -> str:
    if not rows:
        return "人选：（无）"
    bits = []
    for r in rows:
        g = f"/{r['Grade']}" if r.get("Grade") else ""
        rank = str(r.get("排名") or "").strip()
        rank_bit = f" · 排名{rank}" if rank else ""
        bits.append(f"{r['角色']} {r['姓名']}({r['工号']}{g}) · 员工{r['员工']}{rank_bit}")
    return "人选表：" + "；".join(bits)


def format_apply_success_summary(
    *,
    day: str,
    user: str,
    opp: str,
    occ: str,
    project_name: str = "",
    rows: list[dict[str, str]] | None = None,
) -> str:
    """通知 / 操作日志 Summary（一律真名）。"""
    head = _headline(day, user, opp)
    name_bit = f" · {project_name}" if project_name else ""
    occ_bit = f" · {occ}" if occ else ""
    return f"{head}{name_bit}{occ_bit} · {_people_summary_bit(rows or [])}"


def render_people_table_html(df: pd.DataFrame) -> None:
    """人选表：比默认 dataframe 小一号字，左对齐；Booking 列值标红（表头不红）。"""
    if df is None or df.empty:
        return
    cols = list(df.columns)
    th = "".join(
        f"<th style='text-align:left;padding:4px 10px;border-bottom:1px solid #e2e5ee;"
        f"font-weight:600;white-space:nowrap;color:#11233b'>{_esc_html(c)}</th>"
        for c in cols
    )
    body = []
    for _, r in df.iterrows():
        tds = []
        for c in cols:
            raw = r.get(c, "")
            txt = _esc_html(raw)
            if str(c) == "Booking":
                cell = (
                    f"<td style='text-align:left;padding:4px 10px;border-bottom:1px solid #f0f1f5;"
                    f"white-space:nowrap;color:#c62828'>{txt}</td>"
                )
            else:
                cell = (
                    f"<td style='text-align:left;padding:4px 10px;border-bottom:1px solid #f0f1f5;"
                    f"white-space:nowrap'>{txt}</td>"
                )
            tds.append(cell)
        body.append(f"<tr>{''.join(tds)}</tr>")
    st.markdown(
        "<div style='overflow-x:auto;margin:0.15rem 0 0.25rem'>"
        "<table style='font-size:0.75rem;border-collapse:collapse;width:100%;"
        "color:#11233b;line-height:1.35'>"
        f"<thead><tr>{th}</tr></thead>"
        f"<tbody>{''.join(body)}</tbody>"
        "</table></div>",
        unsafe_allow_html=True,
    )


def _esc_html(s: object) -> str:
    return (
        str(s if s is not None else "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def render_project_confirm_html(form: dict | None) -> None:
    """提交前「项目确认」：两列表（字段 | 值）；是否含税标红。"""
    from .booking_segments import fmt_em_span

    f = form or {}
    tax_on = bool(f.get("budget_tax_inclusive"))
    tax_html = (
        "<span style='color:#c62828;font-weight:700'>含税</span>（入库 = 录入 ÷ 1.06）"
        if tax_on
        else "<span style='color:#c62828;font-weight:700'>非含税</span>（入库 = 录入）"
    )
    try:
        bud = float(f.get("budget") or 0)
        bud_s = f"¥ {bud:,.2f}" if bud > 0 else "—"
    except (TypeError, ValueError):
        bud_s = "—"
    # 含税价：仅用户勾选含税并录入时有值；非含税录入则留空
    gross_s = ""
    if tax_on and f.get("budget_gross") is not None:
        try:
            g = float(f.get("budget_gross") or 0)
            if g > 0:
                gross_s = f"¥ {g:,.2f}"
        except (TypeError, ValueError):
            gross_s = ""
    try:
        frr = f.get("frr")
        frr_s = f"{float(frr):.2f}" if frr is not None and frr != "" else "—"
    except (TypeError, ValueError):
        frr_s = "—"
    em_span = fmt_em_span(f) if f else ""
    if not em_span or em_span == "?":
        em_span = str(f.get("em_booking_display") or "").strip() or (
            f"{_fmt_form_date(f.get('begin'))} – {_fmt_form_date(f.get('end'))}"
        )
    occ = str(f.get("occupancy_type") or f.get("occ") or "").strip() or "—"
    rows = [
        ("Engagement", f.get("name") or "—"),
        ("Opp. code", f.get("opp_code") or "—"),
        ("Occupancy", occ),
        ("项目日期", f"{_fmt_form_date(f.get('begin'))} – {_fmt_form_date(f.get('end'))}"),
        ("是否含税", None),  # special: use tax_html
        ("含税价", gross_s if gross_s else ""),
        ("入库不含税预算", bud_s),
        ("FRR", frr_s),
        ("Sector", f.get("sector") or "—"),
        ("Client Type", f.get("client_type") or f.get("client") or "—"),
        ("Direction", f.get("direction") or "—"),
        ("EP / EM", f"{f.get('ep') or '—'} / {f.get('em') or '—'}"),
        ("EM booking", em_span or "—"),
    ]
    body = []
    for lab, val in rows:
        if lab == "是否含税":
            val_cell = tax_html
        else:
            val_cell = _esc_html(val)
        if lab == "Occupancy":
            val_cell = (
                f"<span style='color:#c62828;font-weight:700'>{_esc_html(val)}</span>"
            )
        body.append(
            "<tr>"
            f"<td style='text-align:left;padding:4px 10px;border-bottom:1px solid #f0f1f5;"
            f"font-weight:600;white-space:nowrap;width:28%'>{_esc_html(lab)}</td>"
            f"<td style='text-align:left;padding:4px 10px;border-bottom:1px solid #f0f1f5'>"
            f"{val_cell}</td>"
            "</tr>"
        )
    st.markdown(
        "<div style='overflow-x:auto;margin:0.15rem 0 0.25rem'>"
        "<table style='font-size:0.75rem;border-collapse:collapse;width:100%;"
        "color:#11233b;line-height:1.35'>"
        f"<tbody>{''.join(body)}</tbody>"
        "</table></div>",
        unsafe_allow_html=True,
    )


def render_info_confirm_panel(
    *,
    people_rows: list[dict[str, str]] | None,
    form: dict | None,
    occ: str = "",
    include_rank: bool = False,
    mask_members: bool | None = None,
    show_mask_hint: bool = False,
) -> None:
    """人选确认 + 项目确认（Partner 新建提交前 / 修改概览）。

    mask_members：
      - True：Member 姓名/工号打码，仅 EM 全量（新建提交前：confirmed/tentative 一律）
      - False：全员真名（修改页已 confirmed）
      - None：按 occupancy——confirmed 全显，tentative 打码（修改页默认）
    show_mask_hint：仅新建提交前展示「何时可见」说明。
    """
    f = dict(form or {})
    occ_s = str(occ or f.get("occupancy_type") or f.get("occ") or "").strip().lower()
    f.setdefault("occupancy_type", occ_s or "—")
    if mask_members is None:
        mask_members = occ_s != "confirmed"
    with st.container(border=True):
        st.markdown(
            "<div style='font-size:0.95rem;font-weight:700;color:#11233b;"
            "line-height:1.35;margin:0.1rem 0 0.35rem'>信息确认</div>",
            unsafe_allow_html=True,
        )
        rows = list(people_rows or [])
        if rows:
            st.markdown(
                "<div style='font-size:0.82rem;font-weight:700;color:#11233b;"
                "line-height:1.35;margin:0.2rem 0 0.2rem'>*人选确认</div>",
                unsafe_allow_html=True,
            )
            _occ_show = (occ_s or "—").replace("&", "&amp;").replace("<", "&lt;")
            st.markdown(
                "<div style='font-size:0.75rem;line-height:1.3;margin:0.1rem 0 0.25rem'>"
                "项目类型: "
                f"<span style='color:#c62828;font-weight:700;font-size:0.8rem'>"
                f"[{_occ_show}]</span></div>",
                unsafe_allow_html=True,
            )
            render_people_table_html(
                display_people_df(
                    rows,
                    mask=bool(mask_members),
                    mask_except_em=True,
                    include_rank=include_rank,
                )
            )
            if show_mask_hint and mask_members:
                st.markdown(
                    "<div style='font-size:0.75rem;line-height:1.35;color:#6b7280;"
                    "margin:0.15rem 0 0.2rem'>"
                    "Member 姓名与工号已打码：confirmed 项目在创建成功后可见；"
                    "tentative 项目在转为 confirmed 后可见。"
                    "</div>",
                    unsafe_allow_html=True,
                )
        else:
            st.caption("暂无在项人员。")
        st.markdown(
            "<div style='font-size:0.82rem;font-weight:700;color:#11233b;"
            "line-height:1.35;margin:0.45rem 0 0.2rem'>*项目确认</div>",
            unsafe_allow_html=True,
        )
        render_project_confirm_html(f)


def display_people_df(
    rows: list[dict[str, str]],
    *,
    mask: bool,
    mask_except_em: bool = True,
    include_rank: bool = True,
) -> pd.DataFrame:
    """人选表：mask 时 Member 姓名/工号/排名用 ***。

    mask_except_em：打码时 EM 仍显示真名/工号/排名（默认 True）。
    include_rank：页面预览可关；confirmation TXT / 成功页默认保留排名列。
    Booking 不脱敏。
    """
    out = []
    for r in rows:
        is_em = str(r.get("角色") or "").strip().upper() == "EM"
        hide = bool(mask) and not (mask_except_em and is_em)
        row = {
            "角色": r.get("角色") or "",
            "姓名": "***" if hide else (r.get("姓名") or ""),
            "工号": "***" if hide else (r.get("工号") or ""),
            "Grade": r.get("Grade") or "",
            "Office": r.get("Office") or "",
            "员工": r.get("员工") or "",
            "Booking": r.get("Booking") or "",
        }
        if include_rank:
            row["排名"] = "***" if hide else (r.get("排名") or "")
        out.append(row)
    cols = ["角色", "姓名", "工号", "Grade", "Office", "员工", "Booking"]
    if include_rank:
        cols.append("排名")
    return pd.DataFrame(out) if out else pd.DataFrame(columns=cols)


def _fmt_form_date(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    try:
        ts = pd.Timestamp(v)
        if pd.isna(ts):
            return "—"
        return ts.date().isoformat()
    except Exception:
        s = str(v).strip()
        return s or "—"


def _slot_lines(
    slots: list | None,
    *,
    form: dict | None = None,
    em_grade: str = "",
    em_office: str = "",
    include_em: bool = False,
) -> list[str]:
    from .booking_segments import fmt_em_span, fmt_segments_span

    lines: list[str] = []
    if include_em:
        em_span = fmt_em_span(form) if form else ""
        if not em_span or em_span == "?":
            em_span = "—"
        g = str(em_grade or "").strip() or "—"
        off = str(em_office or "").strip() or "—"
        lines.append(f"  · EM: Grade {g} · Office {off} · {em_span}")
    for idx, s in enumerate(slots or []):
        s = s or {}
        grade = str(s.get("grade") or "—")
        offs = s.get("office") if isinstance(s.get("office"), list) else []
        off_txt = "、".join(str(o) for o in offs if o) or "不限"
        span = fmt_segments_span(s) or "—"
        lines.append(f"  · Member #{idx + 1}: Grade {grade} · Office {off_txt} · {span}")
    return lines


def _confirm_kv(label: str, value: str, *, width: int = 14) -> str:
    """函件正文键值行：左对齐标签 + 空格对齐。"""
    return f"  {label:<{width}}{value}"


def build_confirmation_txt(
    *,
    day: str,
    user: str,
    role: str,
    opp: str,
    occ: str,
    project_name: str = "",
    begin=None,
    end=None,
    budget=None,
    frr=None,
    sector: str = "",
    client_type: str = "",
    direction: str = "",
    ep: str = "",
    em: str = "",
    slots: list | None = None,
    people_rows: list[dict[str, str]] | None = None,
    mask_people: bool = False,
    form: dict | None = None,
    kind: str = "apply",
) -> str:
    """生成 confirmation letter 正文（UTF-8 纯文本；日后可复用为邮件 body）。

    kind: ``apply`` 新建/申请回执；``convert`` 意向转正回执。
    """
    from .booking_segments import fmt_em_span

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        bud = f"¥ {float(budget):,.0f}" if budget is not None and budget != "" else "—"
    except (TypeError, ValueError):
        bud = "—"
    try:
        frr_s = f"{float(frr):.2f}" if frr is not None and frr != "" else "—"
    except (TypeError, ValueError):
        frr_s = "—"

    people = display_people_df(list(people_rows or []), mask=mask_people)
    people_lines: list[str] = []
    if people.empty:
        people_lines.append("  · （无成员名单）")
    else:
        for _, r in people.iterrows():
            rank = str(r.get("排名") or "").strip()
            rank_bit = f" · rank {rank}" if rank else ""
            book = str(r.get("Booking") or "").strip() or "—"
            ofs = str(r.get("Office") or "").strip() or "—"
            people_lines.append(
                f"  · {r.get('角色') or ''} · {r.get('姓名') or ''} · {r.get('工号') or ''}"
                f" · Grade {r.get('Grade') or '—'} · Office {ofs}"
                f" · 员工 {r.get('员工') or '—'} · Booking {book}{rank_bit}"
            )

    # Slots 段：有 EM 人选则带一行 EM 要求（Grade/Office 来自已选人；档期来自 form）
    em_row = next((r for r in (people_rows or []) if str(r.get("角色") or "") == "EM"), None)
    em_g = str((em_row or {}).get("Grade") or "").strip()
    em_off = str((em_row or {}).get("Office") or "").strip()
    slot_lines = _slot_lines(
        slots,
        form=form,
        em_grade=em_g,
        em_office=em_off,
        include_em=bool(em_row) or bool(em and str(em).strip()),
    )
    em_span = fmt_em_span(form) if form else ""
    if not em_span or em_span == "?":
        # 转化后优先用人选表 EM Booking；再退回项目起止
        em_book = str((em_row or {}).get("Booking") or "").strip()
        em_span = em_book if em_book and em_book != "?" else (
            f"{_fmt_form_date(begin)} – {_fmt_form_date(end)}"
        )

    is_convert = (kind or "apply").strip().lower() == "convert"
    title = (
        "Booking Confirmation Letter · 意向转正（tentative → confirmed）回执"
        if is_convert
        else "Booking Confirmation Letter · 人员预定申请成功回执"
    )
    notes = (
        [
            "  · 本文件为意向转正成功回执，请妥善保存。",
            f"  · Opp. code「{opp or '—'}」Occupancy 已为 confirmed。",
            "  · 凭 Opp. code 联系管理员查询项目状态。",
        ]
        if is_convert
        else [
            "  · 本文件为申请成功回执，请妥善保存。",
            f"  · 凭 Opp. code「{opp or '—'}」联系管理员查询项目状态。",
            "  · Partner 端不提供已预定项目列表浏览。",
        ]
    )

    lines = [
        "National Staffing",
        title,
        "",
        _confirm_kv("Generated", stamp),
        _confirm_kv("Submitted", f"{user} ({role or '—'})"),
        _confirm_kv("Business day", day),
        "",
        "PROJECT",
        _confirm_kv("Engagement", project_name or "—"),
        _confirm_kv("Opp. code", opp or "—"),
        _confirm_kv("Occupancy", occ or "—"),
        _confirm_kv("Project dates", f"{_fmt_form_date(begin)} – {_fmt_form_date(end)}"),
        _confirm_kv("Budget (ex-tax) / FRR", f"{bud} / {frr_s}"),
        _confirm_kv("Sector", sector or "—"),
        _confirm_kv("Client Type", client_type or "—"),
        _confirm_kv("Direction", direction or "—"),
        _confirm_kv("EP / EM", f"{ep or '—'} / {em or '—'}"),
        _confirm_kv("EM booking", em_span or "—"),
        "",
        "REQUIREMENTS",
    ]
    lines.extend(slot_lines or ["  · （无员工要求）"])
    lines.extend(["", "ASSIGNED PEOPLE"])
    lines.extend(people_lines)
    lines.extend(["", "NOTES", *notes, ""])
    return "\n".join(lines)


def confirmation_filename(opp: str, day: str | None = None) -> str:
    d = (day or date.today().isoformat()).replace("-", "")
    safe_opp = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(opp or "OPP"))
    return f"Staffing_Confirmation_{safe_opp}_{d}.txt"


def collect_people_rows_from_opp(
    opp_code: str,
    *,
    em_staff_no: str = "",
) -> list[dict[str, str]]:
    """从日历汇总某 Opp 在项人员（转化成功后写回执用；confirmed 全量真名）。"""
    from .booking_segments import fmt_segments_span, segments_from_calendar_sub
    from .data_loader import load_all, load_project_list, normalize_opp_code, normalize_staff_no

    key = normalize_opp_code(opp_code)
    if not key:
        return []
    data = load_all()
    cal = data.get("calendar")
    staff_df = data.get("staff")
    if cal is None or getattr(cal, "empty", True):
        return []
    if "Opp_code" not in cal.columns or "StaffNo" not in cal.columns:
        return []

    mine = cal[cal["Opp_code"].map(normalize_opp_code) == key].copy()
    if "occupancy_type" in mine.columns:
        occ_s = mine["occupancy_type"].astype(str).str.strip().str.lower()
        mine = mine.loc[occ_s.isin(["confirmed", "tentative"])].copy()
    if mine.empty:
        return []

    em = normalize_staff_no(em_staff_no)
    if not em:
        pl = load_project_list()
        hit = pl[pl["Opp_code"].map(normalize_opp_code) == key] if not pl.empty else pl
        if not hit.empty and "EM_StaffNo" in hit.columns:
            em = normalize_staff_no(hit.iloc[0].get("EM_StaffNo"))

    staff_df = staff_df if staff_df is not None else pd.DataFrame()
    name_by_no: dict[str, str] = {}
    grade_by_no: dict[str, str] = {}
    loc_by_no: dict[str, str] = {}
    if not staff_df.empty and "StaffNo" in staff_df.columns:
        for _, sr in staff_df.iterrows():
            sno = normalize_staff_no(sr.get("StaffNo"))
            if not sno:
                continue
            name_by_no[sno] = str(sr.get("Staff") or sno)
            grade_by_no[sno] = str(sr.get("Grade") or "").strip()
            loc_by_no[sno] = str(sr.get("Location") or "").strip()

    nos = []
    seen: set[str] = set()
    for raw in mine["StaffNo"].tolist():
        no = normalize_staff_no(raw)
        if no and no not in seen:
            seen.add(no)
            nos.append(no)
    ordered = ([em] if em and em in seen else []) + [n for n in nos if n != em]

    rows: list[dict[str, str]] = []
    member_i = 0
    for no in ordered:
        sub = mine[mine["StaffNo"].map(normalize_staff_no) == no]
        segs = segments_from_calendar_sub(sub) if not sub.empty else []
        book = fmt_segments_span({"segments": segs}) if segs else ""
        if book == "?":
            book = ""
        is_em = bool(em) and no == em
        if is_em:
            role_pe, emp_lbl = "EM", "EM"
        else:
            member_i += 1
            role_pe, emp_lbl = "Member", f"#{member_i}"
        rows.append({
            "角色": role_pe,
            "姓名": name_by_no.get(no, no),
            "工号": no,
            "Grade": grade_by_no.get(no, ""),
            "Office": loc_by_no.get(no, ""),
            "员工": emp_lbl,
            "排名": "",
            "Booking": book,
        })
    return rows


def _convert_headline(day: str, user: str, opp: str) -> str:
    return f"{day} * {user} * {opp} 已转化为 confirmed"


def record_convert_success(
    *,
    opp_code: str,
    result_msg: str = "",
    people_rows: list[dict[str, str]] | None = None,
    form: dict | None = None,
    em_staff_no: str = "",
) -> dict[str, Any]:
    """转化写库成功后：P0 通知 + session 回执（TXT + 自动下载）。"""
    from .data_loader import load_project_list, normalize_opp_code, normalize_staff_no

    day = date.today().strftime("%Y-%m-%d")
    user = current_account() or "unknown"
    role = current_role() or ""
    opp = str(normalize_opp_code(opp_code) or opp_code or "").strip()
    f = dict(form or {})
    em_no = normalize_staff_no(em_staff_no or f.get("em_staff_no") or "")

    # 表单缺字段时用 Project List 补齐
    pl = load_project_list()
    row = None
    if not pl.empty and "Opp_code" in pl.columns:
        hit = pl[pl["Opp_code"].map(normalize_opp_code) == normalize_opp_code(opp)]
        if not hit.empty:
            row = hit.iloc[0]
    if row is not None:
        f.setdefault("name", str(row.get("Engagement_Name") or ""))
        f.setdefault("ep", str(row.get("EP") or ""))
        f.setdefault("em", str(row.get("EM") or ""))
        f.setdefault("budget", row.get("budget"))
        f.setdefault("frr", row.get("FRR"))
        f.setdefault("sector", str(row.get("Sector") or ""))
        f.setdefault("client", str(row.get("Client_type") or ""))
        f.setdefault("direction", str(row.get("Project_direction") or ""))
        if f.get("begin") is None and pd.notna(row.get("project_begin")):
            pb = row.get("project_begin")
            f["begin"] = pb.date() if hasattr(pb, "date") else pb
        if f.get("end") is None and pd.notna(row.get("project_end")):
            pe = row.get("project_end")
            f["end"] = pe.date() if hasattr(pe, "date") else pe
        if not em_no and "EM_StaffNo" in getattr(row, "index", []):
            em_no = normalize_staff_no(row.get("EM_StaffNo"))

    rows = list(people_rows) if people_rows is not None else collect_people_rows_from_opp(
        opp, em_staff_no=em_no,
    )
    project_name = str(f.get("name") or "")
    staff_nos = ",".join(
        str(r.get("工号") or "").strip() for r in rows if str(r.get("工号") or "").strip()
    )
    summary = (
        f"{day} * {user} * {opp} 转化为 confirmed"
        + (f" · {project_name}" if project_name else "")
        + " · "
        + _people_summary_bit(rows)
    )
    append_operation_log(
        operator=user,
        role=role,
        source="ui",
        action_type=_CONVERT_NOTIFY_ACTION,
        opp_code=opp,
        staff_no=staff_nos,
        target_table="project_list",
        target_key=opp,
        summary=summary,
        level="P0",
        flags="convert_success;occ=confirmed",
    )

    # 已是 confirmed：全员真名
    confirm_txt = build_confirmation_txt(
        day=day,
        user=user,
        role=role,
        opp=opp,
        occ="confirmed",
        project_name=project_name,
        begin=f.get("begin"),
        end=f.get("end"),
        budget=f.get("budget"),
        frr=f.get("frr"),
        sector=str(f.get("sector") or ""),
        client_type=str(f.get("client_type") or f.get("client") or ""),
        direction=str(f.get("direction") or ""),
        ep=str(f.get("ep") or ""),
        em=str(f.get("em") or ""),
        slots=[],
        people_rows=rows,
        mask_people=False,
        form=f,
        kind="convert",
    )
    flash = {
        "date": day,
        "user": user,
        "opp": opp,
        "occ": "confirmed",
        "name": project_name,
        "headline": _convert_headline(day, user, opp),
        "result_msg": str(result_msg or ""),
        "rows": rows,
        "confirm_txt": confirm_txt,
        "confirm_filename": confirmation_filename(opp, day),
        "confirm_mask": False,
    }
    st.session_state[_CONVERT_FLASH_KEY] = flash
    st.session_state.pop(_CONVERT_AUTODL_KEY, None)
    # 兼容旧成功提示键
    st.session_state.pop("tsns_mp_conv_flash", None)
    return flash


def record_apply_success(
    *,
    opp_code: str,
    occupancy_type: str,
    project_name: str = "",
    people_rows: list[dict[str, str]] | None = None,
    staff_nos: str = "",
    form: dict | None = None,
    slots: list | None = None,
) -> dict[str, Any]:
    """写 P0 通知 + 写入 session 供成功页弹窗 / confirmation 下载。返回 flash 字典。"""
    day = date.today().strftime("%Y-%m-%d")
    user = current_account() or "unknown"
    role = current_role() or ""
    opp = str(opp_code or "").strip()
    occ = str(occupancy_type or "").strip().lower()
    rows = list(people_rows or [])
    f = form or {}
    slot_list = list(slots if slots is not None else [])
    summary = format_apply_success_summary(
        day=day, user=user, opp=opp, occ=occ,
        project_name=project_name, rows=rows,
    )
    append_operation_log(
        operator=user,
        role=role,
        source="ui",
        action_type=_NOTIFY_ACTION,
        opp_code=opp,
        staff_no=str(staff_nos or ""),
        target_table="project_list",
        target_key=opp,
        summary=summary,
        level="P0",
        flags=f"apply_success;occ={occ}",
    )
    # Partner + tentative：Member 姓名/工号打码，EM 全量；Admin / confirmed：全员真名
    mask_people = (not require_admin()) and occ != "confirmed"
    confirm_txt = build_confirmation_txt(
        day=day,
        user=user,
        role=role,
        opp=opp,
        occ=occ,
        project_name=project_name or "",
        begin=f.get("begin"),
        end=f.get("end"),
        budget=f.get("budget"),
        frr=f.get("frr"),
        sector=str(f.get("sector") or ""),
        client_type=str(f.get("client_type") or ""),
        direction=str(f.get("direction") or ""),
        ep=str(f.get("ep") or ""),
        em=str(f.get("em") or ""),
        slots=slot_list,
        people_rows=rows,
        mask_people=mask_people,
        form=f,
    )
    flash = {
        "date": day,
        "user": user,
        "opp": opp,
        "occ": occ,
        "name": project_name or "",
        "headline": _headline(day, user, opp),
        "rows": rows,
        "confirm_txt": confirm_txt,
        "confirm_filename": confirmation_filename(opp, day),
        "confirm_mask": mask_people,
    }
    st.session_state[_FLASH_KEY] = flash
    st.session_state.pop(_AUTODL_KEY, None)
    return flash


def _try_auto_download(
    txt: str,
    filename: str,
    *,
    done_key: str | None = None,
    anchor_id: str = "tsns-confirm-dl",
) -> None:
    """浏览器允许时自动点下载；多数环境需用户再点一次按钮。"""
    key = done_key or _AUTODL_KEY
    if st.session_state.get(key):
        return
    st.session_state[key] = True
    raw = txt.encode("utf-8-sig")
    b64 = base64.b64encode(raw).decode("ascii")
    safe_name = filename.replace('"', "").replace("\\", "_")
    aid = "".join(c if c.isalnum() or c in "-_" else "_" for c in anchor_id) or "tsns-confirm-dl"
    components.html(
        f"""
        <a id="{aid}" href="data:text/plain;charset=utf-8;base64,{b64}"
           download="{safe_name}" style="display:none"></a>
        <script>
        (function() {{
          var a = document.getElementById("{aid}");
          if (a) {{ a.click(); }}
        }})();
        </script>
        """,
        height=0,
    )


def render_success_flash(*, partner_receipt: bool = False) -> None:
    """成功回执：人选表 + confirmation TXT。

    Admin：仍盖在页顶。Partner：仅在第 4 步「申请回执」调用（partner_receipt=True）。
    """
    flash = st.session_state.get(_FLASH_KEY)
    if not flash:
        return
    occ = str(flash.get("occ") or "").strip().lower()
    # Partner tentative：EM 全量 + Member 姓名/工号打码；Admin / confirmed：全员真名
    mask = bool(flash.get("confirm_mask")) if "confirm_mask" in flash else (
        (not require_admin()) and occ != "confirmed"
    )
    with st.container(border=True):
        st.success(flash.get("headline") or "申请成功")
        meta = []
        if flash.get("name"):
            meta.append(str(flash["name"]))
        if occ:
            meta.append(occ)
        if meta:
            meta_txt = " · ".join(meta).replace("&", "&amp;").replace("<", "&lt;")
            st.markdown(
                f"<div style='font-size:1.15rem;font-weight:700;color:#11233b;"
                f"line-height:1.4;margin:0.15rem 0 0.35rem'>{meta_txt}</div>",
                unsafe_allow_html=True,
            )
        rows = flash.get("rows") or []
        if rows:
            st.caption(
                "人选一览（排名 = 得分降序名次/可选人数）"
                if not mask
                else "人选一览（tentative · EM 全量；Member 姓名/工号/排名已打码）"
            )
            st.dataframe(
                display_people_df(rows, mask=mask, mask_except_em=True, include_rank=True),
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.caption("本次无成员名单。")

        confirm_txt = str(flash.get("confirm_txt") or "")
        confirm_name = str(flash.get("confirm_filename") or confirmation_filename(flash.get("opp") or ""))
        if confirm_txt:
            st.caption("已生成 Confirmation Letter。若未自动下载，请点击下方按钮。")
            _try_auto_download(confirm_txt, confirm_name)
            st.download_button(
                "下载 Confirmation Letter",
                data=confirm_txt.encode("utf-8-sig"),
                file_name=confirm_name,
                mime="text/plain; charset=utf-8",
                type="primary",
                key="tsns_cp_confirm_dl",
                use_container_width=True,
            )

        ack_label = "开始新申请" if partner_receipt else "知道了"
        if st.button(ack_label, key="tsns_cp_success_ack"):
            st.session_state.pop(_FLASH_KEY, None)
            st.session_state.pop(_AUTODL_KEY, None)
            if partner_receipt:
                st.session_state.tsns_cp_step = 1
            st.rerun()


def render_convert_success_flash() -> None:
    """修改页 · 转化成功回执：人选表 + Confirmation Letter（自动下载）。"""
    flash = st.session_state.get(_CONVERT_FLASH_KEY)
    if not flash:
        return
    with st.container(border=True):
        st.success(flash.get("headline") or "已转化为 confirmed")
        result_msg = str(flash.get("result_msg") or "").strip()
        if result_msg:
            if "补位失败" in result_msg:
                st.warning(result_msg)
            else:
                st.caption(result_msg)
        meta = []
        if flash.get("name"):
            meta.append(str(flash["name"]))
        meta.append("confirmed")
        meta_txt = " · ".join(meta).replace("&", "&amp;").replace("<", "&lt;")
        st.markdown(
            f"<div style='font-size:1.15rem;font-weight:700;color:#11233b;"
            f"line-height:1.4;margin:0.15rem 0 0.35rem'>{meta_txt}</div>",
            unsafe_allow_html=True,
        )
        rows = flash.get("rows") or []
        if rows:
            st.caption("人选一览（转化后 · confirmed 全量真名）")
            st.dataframe(
                display_people_df(rows, mask=False, include_rank=True),
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.caption("本次无成员名单。")

        confirm_txt = str(flash.get("confirm_txt") or "")
        confirm_name = str(
            flash.get("confirm_filename") or confirmation_filename(flash.get("opp") or "")
        )
        if confirm_txt:
            st.caption("已生成 Confirmation Letter。若未自动下载，请点击下方按钮。")
            _try_auto_download(
                confirm_txt,
                confirm_name,
                done_key=_CONVERT_AUTODL_KEY,
                anchor_id="tsns-mp-confirm-dl",
            )
            st.download_button(
                "下载 Confirmation Letter",
                data=confirm_txt.encode("utf-8-sig"),
                file_name=confirm_name,
                mime="text/plain; charset=utf-8",
                type="primary",
                key="tsns_mp_confirm_dl",
                use_container_width=True,
            )

        if st.button("知道了", key="tsns_mp_convert_ack"):
            st.session_state.pop(_CONVERT_FLASH_KEY, None)
            st.session_state.pop(_CONVERT_AUTODL_KEY, None)
            st.rerun()
