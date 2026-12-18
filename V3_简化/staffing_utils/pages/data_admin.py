"""模块五 · 数据管理：日历按年延长 / 假日·调休修订（Admin）。"""
from __future__ import annotations

from datetime import date

import streamlit as st

from src import ui_common
from src.auth import require_admin
from src.calendar_year import (
    extend_calendar_year,
    occupied_hit_keys,
    parse_holiday_workbook,
    patch_holidays_force,
    preview_extend,
    preview_patch,
    template_path,
    year_already_present,
    year_end_present,
)
from src.create_guard import (
    busy_message,
    finish_write,
    is_write_busy,
    pending_write_kind,
    request_write,
    show_busy_banner,
)
from src.data_loader import staff_calendar_date_bounds


_PAYLOAD = "tsns_da_cal_payload"
_CONFIRM = "tsns_da_cal_confirm"
_PLAN = "tsns_da_cal_plan"
_PLAN_SIG = "tsns_da_cal_plan_sig"
_PREV = "tsns_da_cal_prev"
_PREV_MODE = "tsns_da_cal_prev_mode"
_FLASH = "tsns_da_cal_flash"


def render():
    if not require_admin():
        st.warning("仅 Admin 可使用数据管理。")
        return
    st.session_state.tsns_page_title = "模块五 · 数据管理"
    ui_common.step_heading("数据管理")
    st.divider()
    ui_common.section_title("日历更新")
    st.caption("请下载节假日及调休模版后，按照当年实际情况填写并上传")

    _run_pending_write()
    if st.session_state.get(_CONFIRM):
        _confirm_dialog()
        st.stop()

    flash = st.session_state.pop(_FLASH, None)
    if flash:
        kind, msg = flash if isinstance(flash, tuple) else ("success", flash)
        if kind == "error":
            st.error(msg)
        else:
            st.success(msg)

    # columns(border=True) 两列自动等高
    c_tpl, c_form = st.columns([1, 1.6], border=True)
    with c_tpl:
        _template_block()
    with c_form:
        year = _year_input()
        ui_common.section_title_sm("上传填写好的假日/调休 Excel")
        uploaded = st.file_uploader(
            "上传填写好的假日/调休 Excel",
            type=["xlsx"],
            key="tsns_da_cal_xlsx",
            help="须含 CN_holiday / CN_workday / HK_holiday。",
            label_visibility="collapsed",
        )

    sig = (
        f"{int(year)}|{uploaded.name}|{getattr(uploaded, 'size', 0)}"
        if uploaded is not None
        else ""
    )
    # 换文件/改年份后清空旧预览，需重新点解析
    if not sig or st.session_state.get(_PLAN_SIG) != sig:
        st.session_state.pop(_PLAN, None)
        st.session_state.pop(_PREV, None)
        st.session_state.pop(_PREV_MODE, None)
        if not sig:
            st.session_state.pop(_PLAN_SIG, None)

    _, c_parse = st.columns([5, 1])
    with c_parse:
        parse_clicked = st.button(
            "解析并预览",
            type="primary",
            key="tsns_da_cal_parse",
            disabled=is_write_busy() or uploaded is None,
            use_container_width=True,
        )
    if parse_clicked:
        if uploaded is None:
            st.session_state[_FLASH] = ("error", "请先上传 Excel。")
            st.rerun()
        with st.spinner("正在解析并生成预览…"):
            plan, errs = parse_holiday_workbook(uploaded.getvalue(), year=int(year))
            if errs or plan is None:
                st.session_state.pop(_PLAN, None)
                st.session_state.pop(_PLAN_SIG, None)
                st.session_state.pop(_PREV, None)
                st.session_state.pop(_PREV_MODE, None)
                st.session_state[_FLASH] = (
                    "error",
                    "解析失败：\n- " + "\n- ".join(errs or ["未知错误"]),
                )
            else:
                # 预览扫日历较慢：算一次缓存，勾选/点按钮不再重算
                if year_already_present(plan.year):
                    prev = preview_patch(plan)
                    mode = "patch"
                else:
                    prev = preview_extend(plan)
                    mode = "extend"
                st.session_state[_PLAN] = plan
                st.session_state[_PLAN_SIG] = sig
                st.session_state[_PREV] = prev
                st.session_state[_PREV_MODE] = mode
                st.session_state.pop(_FLASH, None)
        st.rerun()

    plan = st.session_state.get(_PLAN)
    if plan is None or st.session_state.get(_PLAN_SIG) != sig:
        st.info("上传 Excel 后点击「解析并预览」，将显示写库预览。")
        return

    with st.container(border=True):
        st.markdown(
            f"**已解析 {plan.year}**：CN 假日 {len(plan.cn_holiday)} 天 · "
            f"CN 调休 {len(plan.cn_workday)} 天 · HK 假日 {len(plan.hk_holiday)} 天"
        )
        _unified_write_block(plan)


def _template_block() -> None:
    path = template_path()
    ui_common.section_title_sm("假日模板")
    if path.is_file():
        st.download_button(
            "下载 Excel 模板",
            data=path.read_bytes(),
            file_name=path.name,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="tsns_da_cal_dl",
            use_container_width=True,
        )
    else:
        st.error(f"找不到模板：{path}")


def _default_calendar_year() -> int:
    """默认目标年：最大年若已有 12-31 则 +1；否则仍用最大年以便补齐半截年。"""
    cached = st.session_state.get("tsns_da_cal_year_default")
    if isinstance(cached, int) and 2020 <= cached <= 2100:
        return cached
    default = date.today().year + 1
    _, end_d = staff_calendar_date_bounds()
    if end_d is not None:
        y_max = int(end_d.year)
        default = y_max + 1 if year_end_present(y_max) else y_max
    st.session_state["tsns_da_cal_year_default"] = int(default)
    return int(default)


def _year_input() -> int:
    ui_common.section_title_sm("目标年份")
    # 只在首次进入时写入默认年；不要每轮传 value=，否则点「解析」rerun 会把手动改的年份盖回默认（如 2028）
    if "tsns_da_cal_year" not in st.session_state:
        st.session_state["tsns_da_cal_year"] = _default_calendar_year()
    return int(
        st.number_input(
            "目标年份",
            min_value=2020,
            max_value=2100,
            step=1,
            key="tsns_da_cal_year",
            label_visibility="collapsed",
        )
    )


_KIND_LABEL = {"holiday": "假日", "weekend": "周末", "workday": "工作日"}
_REASON_LABEL = {"template": "按模板", "unholiday": "撤销假日"}


def _escape_html(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _patch_summary_lines(prev) -> list[str]:
    n_occ = len(getattr(prev, "occupied_hits", None) or [])
    return [
        f"将修改 {prev.rows_to_force} 行（{prev.staff_touched} 人）",
        f"原有项目/NPT 占用 {n_occ} 行将被清空",
    ]


def _patch_change_tag(from_kind: str, to_kind: str, reason: str) -> str:
    """假日/调休写入为 [新增]，撤销假日或取消调休为 [删除]。"""
    if reason == "unholiday" or (from_kind == "holiday" and to_kind != "holiday"):
        return "[删除]"
    if from_kind == "workday" and to_kind == "weekend":
        return "[删除]"
    return "[新增]"


def _patch_date_lines(prev) -> list[str]:
    lines: list[str] = []
    for ch in getattr(prev, "date_changes", None) or []:
        fk = _KIND_LABEL.get(ch.from_kind, ch.from_kind)
        tk = _KIND_LABEL.get(ch.to_kind, ch.to_kind)
        reason = _REASON_LABEL.get(ch.reason, ch.reason)
        tag = _patch_change_tag(ch.from_kind, ch.to_kind, ch.reason)
        lines.append(
            f"{tag} {ch.work_date.isoformat()}：{fk} → {tk}（{reason} · {ch.staff_count} 人）"
        )
    return lines


def _render_patch_date_bullets(prev) -> None:
    if prev.rows_to_force <= 0:
        st.markdown(prev.message or "无需修订。")
        return
    summary = _patch_summary_lines(prev)
    dates = _patch_date_lines(prev)
    show_dates = dates if len(dates) <= 30 else dates[:30]
    # 日期差异置顶并标红，摘要在后
    # 字号与 section-title-sm（0.82rem）一致
    date_html = "".join(
        f'<li style="color:#c62828;font-weight:600;">{_escape_html(x)}</li>'
        for x in show_dates
    )
    summary_html = "".join(f"<li>{_escape_html(x)}</li>" for x in summary)
    st.markdown(
        f'<ul style="font-size:0.82rem;margin:0.25rem 0 0.5rem;padding-left:1.2rem;">'
        f"{date_html}{summary_html}</ul>",
        unsafe_allow_html=True,
    )
    if len(dates) > 30:
        with st.expander(f"其余 {len(dates) - 30} 个日期", expanded=False):
            more = "".join(
                f'<li style="color:#c62828;font-weight:600;">{_escape_html(x)}</li>'
                for x in dates[30:]
            )
            st.markdown(
                f'<ul style="font-size:0.82rem;margin:0;padding-left:1.2rem;">{more}</ul>',
                unsafe_allow_html=True,
            )


def _unified_write_block(plan) -> None:
    """单按钮：无该年 12-31 → 延长（只补缺失日）；已有 12-31 → 按差异修订。"""
    mode = st.session_state.get(_PREV_MODE)
    prev = st.session_state.get(_PREV)
    if mode not in ("extend", "patch") or prev is None:
        mode = "patch" if year_already_present(plan.year) else "extend"
        prev = preview_patch(plan) if mode == "patch" else preview_extend(plan)
        st.session_state[_PREV] = prev
        st.session_state[_PREV_MODE] = mode

    if mode == "extend":
        ui_common.section_title_sm("将执行：延长年度")
        st.caption(
            f"判定：日历尚无 {plan.year}-12-31 → 延长；仅追加缺失的（员工×日期），不覆盖已有行。"
        )
        st.caption(prev.message)
        st.write(
            f"active {prev.active_staff}（CN {prev.cn_staff} / HK {prev.hk_staff}）· "
            f"将写入缺失 {prev.new_rows} 行"
        )
        can_run = prev.active_staff > 0 and (not prev.already_present) and prev.new_rows > 0
        force_label = "我确认将按模板写入该年日历"
    else:
        ui_common.section_title_sm("将执行：修订假日 / 调休")
        st.caption(f"判定：已存在 {plan.year}-12-31 → 修订（不整年重建）。")
        _render_patch_date_bullets(prev)
        if prev.occupied_hits:
            st.warning(f"将清空已有项目/NPT 占用 {len(prev.occupied_hits)} 行。")
            with st.expander("占用摘要（最多 20 条）", expanded=False):
                for h in prev.occupied_hits[:20]:
                    st.text(
                        f"{h.staff_no} · {h.work_date.isoformat()} · "
                        f"{h.occupancy_type}"
                        + (f" · {h.opp_code}" if h.opp_code else "")
                    )
        can_run = prev.rows_to_force > 0
        force_label = "我确认修改上述不一致日期（若有 booking / NPT 将被清空）"

    force_ok = st.checkbox(force_label, key="tsns_da_write_force", value=False)
    _, c_go = st.columns([3, 1])
    with c_go:
        go = st.button(
            "确认写库",
            type="primary",
            key="tsns_da_write_go",
            disabled=is_write_busy() or not can_run or not force_ok,
            use_container_width=True,
        )
    if not go:
        return

    if mode == "extend":
        _ask_confirm(
            "calendar_extend",
            (
                f"<p><strong>确认延长 {plan.year} 年日历？</strong></p>"
                f"<ul><li>{_escape_html(prev.message)}</li>"
                f"<li>仅追加缺失的（员工×日期）；已有行不覆盖。"
                f"有 {plan.year}-12-31 后将改走修订。</li></ul>"
            ),
            {"mode": "extend", "year": plan.year},
        )
        return

    n_occ = len(prev.occupied_hits)
    date_lis = "".join(
        f'<li style="color:#c62828;font-weight:600;">{_escape_html(line)}</li>'
        for line in _patch_date_lines(prev)
    )
    summary_lis = "".join(
        f"<li>{_escape_html(line)}</li>" for line in _patch_summary_lines(prev)
    )
    body_lis = date_lis + summary_lis
    warn = (
        f"<li style='color:#c62828'><strong>警告：</strong>"
        f"被清空的占用不可自动恢复；事后如有需要请到「修改项目」调整。</li>"
        if n_occ
        else ""
    )
    occ_keys = sorted(occupied_hit_keys(prev.occupied_hits))
    _ask_confirm(
        "calendar_patch",
        (
            f"<p><strong>确认修订 {plan.year} 假日/调休？</strong></p>"
            f"<ul>{body_lis}"
            f"<li>只会改不一致日期；并从假日表移除的日子会改回周末/工作日。</li>"
            f"{warn}</ul>"
        ),
        {
            "mode": "patch",
            "year": plan.year,
            # 二次确认时的占用指纹；写库时若出现未确认的新占用则中止
            "expected_occupied_keys": occ_keys,
        },
    )


@st.dialog("请确认")
def _confirm_dialog() -> None:
    meta = st.session_state.get(_CONFIRM) or {}
    st.markdown(meta.get("body") or "确认执行？", unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    if c1.button("取消", use_container_width=True, key="tsns_da_dlg_cancel"):
        st.session_state.pop(_CONFIRM, None)
        st.session_state.pop(_PAYLOAD, None)
        st.rerun()
    if c2.button("确认执行", type="primary", use_container_width=True, key="tsns_da_dlg_ok"):
        kind = str(meta.get("kind") or "").strip()
        st.session_state.pop(_CONFIRM, None)
        if kind:
            request_write(kind)
        else:
            st.session_state.pop(_PAYLOAD, None)
        st.rerun()


def _ask_confirm(kind: str, body: str, payload: dict) -> None:
    st.session_state[_PAYLOAD] = payload
    st.session_state[_CONFIRM] = {"kind": kind, "body": body}
    _confirm_dialog()
    st.stop()


def _run_pending_write() -> None:
    kind = pending_write_kind()
    if kind not in ("calendar_extend", "calendar_patch"):
        return
    plan = st.session_state.get(_PLAN)
    payload = st.session_state.get(_PAYLOAD) or {}
    show_busy_banner(kind)
    succeeded = False
    ok, msg = False, "写入未完成"
    with st.spinner(busy_message(kind)):
        try:
            if plan is None:
                ok, msg = False, "缺少已解析的假日计划，请重新解析。"
            elif kind == "calendar_extend":
                ok, msg, _ = extend_calendar_year(plan, commit=True, operator="admin", role="admin")
            else:
                raw_keys = payload.get("expected_occupied_keys")
                expected_keys = None
                if isinstance(raw_keys, (list, tuple, set, frozenset)):
                    parsed: list[tuple[str, str, str, str, str, str]] = []
                    for item in raw_keys:
                        if not isinstance(item, (list, tuple)) or len(item) < 2:
                            continue
                        # 兼容旧 2 元组；现为 (sn, day, occ, opp, pct, ref)
                        parts = [str(x or "") for x in item]
                        while len(parts) < 6:
                            parts.append("")
                        sn, day = parts[0], parts[1]
                        if sn and day:
                            parsed.append(
                                (sn, day, parts[2], parts[3], parts[4], parts[5])
                            )
                    expected_keys = frozenset(parsed)
                ok, msg, _ = patch_holidays_force(
                    plan,
                    commit=True,
                    operator="admin",
                    role="admin",
                    expected_occupied_keys=expected_keys,
                )
            succeeded = True
        finally:
            if not succeeded:
                finish_write()
                st.session_state.pop(_PAYLOAD, None)
    if succeeded:
        finish_write()
        st.session_state.pop(_PAYLOAD, None)
        st.session_state.pop("tsns_da_cal_year_default", None)
        st.session_state.pop(_PREV, None)
        st.session_state.pop(_PREV_MODE, None)
        st.session_state.pop(_PLAN, None)
        st.session_state.pop(_PLAN_SIG, None)
        st.session_state[_FLASH] = ("success" if ok else "error", msg)
        st.rerun()
