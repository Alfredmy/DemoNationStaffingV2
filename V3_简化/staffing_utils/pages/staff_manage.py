"""模块四 · 员工管理：花名册（入职/离职/改档）与非项目时间。"""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from src import enums, ui_common
from src.auth import require_admin
from src.create_guard import (
    busy_message,
    finish_write,
    is_write_busy,
    pending_write_kind,
    request_write,
    show_busy_banner,
)
from src.data_loader import load_staff_list, normalize_staff_no, search_staff, staff_display_name
from src.staff_roster import (
    add_staff,
    occupancy_before,
    occupancy_on_or_after,
    occupancy_summary_lines,
    set_leave_date,
    update_staff,
    validate_join_before_leave,
)
from pages.non_project_time import render_npt_only

_PAYLOAD_KEY = "tsns_sm_pending_payload"
_CONFIRM_KEY = "tsns_sm_confirm"


def render():
    if not require_admin():
        st.warning("仅 Admin 可使用员工管理。")
        return
    st.session_state.tsns_page_title = "模块四 · 员工管理"
    ui_common.step_heading("员工管理")
    st.caption(
        "入职 / 登记离职会立即更新日历；"
        "离职日已过后请到「排班日历」清理（Status→inactive，花名册保留不删人）。"
    )

    # 写库须先跑；确认弹窗打开时不再渲染整页（避免扫日历拖慢弹窗）
    _run_pending_staff_write()
    if st.session_state.get(_CONFIRM_KEY):
        _staff_confirm_dialog()
        st.stop()

    tab_npt, tab_roster = st.tabs(["非项目时间", "员工入离职管理"])
    with tab_npt:
        render_npt_only()
    with tab_roster:
        _roster_page()


def _fmt_d(v) -> str:
    d = v if isinstance(v, date) and not isinstance(v, pd.Timestamp) else _as_date(v)
    return d.isoformat() if d else "—"


@st.dialog("请确认")
def _staff_confirm_dialog() -> None:
    meta = st.session_state.get(_CONFIRM_KEY) or {}
    st.markdown(meta.get("body") or "确认执行此操作？", unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    if c1.button("取消", use_container_width=True, key="tsns_sm_dlg_cancel"):
        st.session_state.pop(_CONFIRM_KEY, None)
        st.session_state.pop(_PAYLOAD_KEY, None)
        st.rerun()
    if c2.button("确认执行", type="primary", use_container_width=True, key="tsns_sm_dlg_ok"):
        kind = str(meta.get("kind") or "").strip()
        st.session_state.pop(_CONFIRM_KEY, None)
        if kind:
            request_write(kind)
        else:
            st.session_state.pop(_PAYLOAD_KEY, None)
        st.rerun()


def _ask_confirm(kind: str, body: str, payload: dict) -> None:
    """同帧打开确认弹窗并停止后续渲染，避免整页重跑才出窗。"""
    st.session_state[_PAYLOAD_KEY] = payload
    st.session_state[_CONFIRM_KEY] = {"kind": kind, "body": body}
    _staff_confirm_dialog()
    st.stop()


def _as_date(v) -> date | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, date) and not isinstance(v, pd.Timestamp):
        return v
    try:
        ts = pd.Timestamp(v)
        if pd.isna(ts):
            return None
        return ts.date()
    except Exception:
        return None


def _roster_page():
    flash = st.session_state.pop("tsns_sm_flash", None)
    if flash:
        kind, msg = flash if isinstance(flash, tuple) else ("success", flash)
        if kind == "error":
            st.error(msg)
        else:
            st.success(msg)

    _add_form()
    _leave_form()
    _plan_dates_form()
    _edit_form()


def _right_primary_button(label: str, *, key: str, disabled: bool = False) -> bool:
    _, right = st.columns([5, 1])
    return right.button(
        label,
        type="primary",
        key=key,
        disabled=disabled or is_write_busy(),
        use_container_width=True,
    )


def _clear_prefixed_keys(prefix: str) -> None:
    for key in list(st.session_state.keys()):
        if str(key).startswith(prefix):
            st.session_state.pop(key, None)


def _clear_edit_form_keys(staff_no: str) -> None:
    """清掉该员工改档控件的 session 缓存，下一帧从花名册重新灌入。"""
    _clear_prefixed_keys(f"tsns_sm_edit_{normalize_staff_no(staff_no)}_")


def _clear_plan_form_keys(staff_no: str) -> None:
    _clear_prefixed_keys(f"tsns_sm_plan_{normalize_staff_no(staff_no)}_")


def _resync_picker(prefix: str, staff_no: str) -> None:
    """保存后刷新「选择员工」标签（姓名变更后旧 label 不在 options 里会跳选）。"""
    sn = normalize_staff_no(staff_no)
    pl = load_staff_list()
    if pl.empty:
        return
    hit = pl[pl["StaffNo"].map(normalize_staff_no) == sn]
    if hit.empty:
        return
    st.session_state[f"{prefix}_sel"] = staff_display_name(hit.iloc[0])


def _run_pending_staff_write() -> None:
    """下一帧：spinner 执行入职 / 离职 / 改档 / 入离职日，防重复点击。"""
    kind = pending_write_kind()
    if kind not in ("staff_add", "staff_leave", "staff_edit", "staff_plan"):
        return
    payload = st.session_state.get(_PAYLOAD_KEY) or {}
    show_busy_banner(kind)
    succeeded = False
    ok, msg = False, "写入未完成"
    with st.spinner(busy_message(kind)):
        try:
            if kind == "staff_add":
                ok, msg = add_staff(**payload)
            elif kind == "staff_leave":
                ok, msg = set_leave_date(payload["staff_no"], payload["leave_date"])
            elif kind == "staff_plan":
                ok, msg = update_staff(
                    payload["staff_no"],
                    plan_join_date=payload.get("plan_join_date"),
                    plan_leave_date=payload.get("plan_leave_date", ...),
                )
            else:
                # 资料改档：不传 plan_*（保持 ...），避免误改入离职日
                ok, msg = update_staff(
                    payload["staff_no"],
                    staff=payload.get("staff"),
                    chinese=payload.get("chinese"),
                    grade=payload.get("grade"),
                    location=payload.get("location"),
                    region=payload.get("region"),
                )
            succeeded = True
        finally:
            if not succeeded:
                finish_write()
                st.session_state.pop(_PAYLOAD_KEY, None)
    if succeeded:
        finish_write()
        st.session_state.pop(_PAYLOAD_KEY, None)
        sn = str(payload.get("staff_no") or "")
        if kind == "staff_edit" and ok:
            _clear_edit_form_keys(sn)
            st.session_state.pop("tsns_sm_edit_q", None)
            _resync_picker("tsns_sm_edit", sn)
        if kind == "staff_plan" and ok:
            _clear_plan_form_keys(sn)
            st.session_state.pop("tsns_sm_plan_q", None)
            _resync_picker("tsns_sm_plan", sn)
        if kind == "staff_edit":
            st.session_state["tsns_sm_edit_flash"] = ("success" if ok else "error", msg)
            st.session_state.pop("tsns_sm_edit_err", None)
        elif kind == "staff_plan":
            st.session_state["tsns_sm_plan_flash"] = ("success" if ok else "error", msg)
            st.session_state.pop("tsns_sm_plan_err", None)
        else:
            st.session_state["tsns_sm_flash"] = ("success" if ok else "error", msg)
        st.rerun()


def _add_form():
    from src.staff_roster import compose_english_staff_name

    with st.container(border=True):
        ui_common.section_title(
            "新增员工",
            "英文姓/名分填，入库 Staff = 姓 + 空格 + 名；写 Staff List 并立即补/更新日历",
        )
        c1, c2 = st.columns(2)
        surname = c1.text_input(
            "姓（英文）*",
            key="tsns_sm_add_sur",
            help="English surname / family name",
        )
        given = c2.text_input(
            "名（英文）*",
            key="tsns_sm_add_given",
            help="English given name",
        )
        c3, c4 = st.columns(2)
        chinese = c3.text_input("Chinese *", key="tsns_sm_add_cn")
        staff_no = c4.text_input("StaffNo *", key="tsns_sm_add_no")
        c5, c6 = st.columns(2)
        grade = c5.selectbox("Grade *", [""] + list(enums.GRADES), key="tsns_sm_add_grade")
        location = c6.selectbox("Location / Office *", [""] + list(enums.LOCATIONS), key="tsns_sm_add_loc")
        c7, _c8 = st.columns(2)
        region = c7.selectbox("Region *", [""] + list(enums.REGIONS), key="tsns_sm_add_region")
        join_d = st.date_input(
            "Plan_join_date *",
            value=date.today(),
            key="tsns_sm_add_join",
            help="可早于今天；入职日前标为不可订灰格，并写入日历至期末。",
        )
        if _right_primary_button("确定入职", key="tsns_sm_add_ok"):
            missing: list[str] = []
            sur = str(surname or "").strip()
            giv = str(given or "").strip()
            if not sur:
                missing.append("姓（英文）")
            if not giv:
                missing.append("名（英文）")
            if not str(chinese or "").strip():
                missing.append("Chinese")
            sn = normalize_staff_no(staff_no)
            if not sn:
                missing.append("StaffNo")
            if not str(grade or "").strip():
                missing.append("Grade")
            if not str(location or "").strip():
                missing.append("Location / Office")
            if not str(region or "").strip():
                missing.append("Region")
            if join_d is None:
                missing.append("Plan_join_date")
            if missing:
                st.session_state["tsns_sm_add_err"] = "请填写全部必填项：" + "、".join(missing)
                st.rerun()
            staff = compose_english_staff_name(sur, giv)
            pl = load_staff_list()
            hit = pl[pl["StaffNo"].map(normalize_staff_no) == sn] if not pl.empty else pl
            if not hit.empty:
                r0 = hit.iloc[0]
                exist_name = str(r0.get("Staff") or "").strip() or "—"
                exist_st = str(r0.get("Status") or "").strip() or "—"
                st.session_state["tsns_sm_add_err"] = (
                    f"StaffNo `{sn}` 已在花名册中（{exist_name}，Status={exist_st}），不允许重复添加。"
                )
                st.rerun()
            st.session_state.pop("tsns_sm_add_err", None)
            nm = staff
            _ask_confirm(
                "staff_add",
                (
                    f"**确认登记入职？**\n\n"
                    f"- 姓名：{nm} / {str(chinese).strip()}\n"
                    f"- StaffNo：`{sn}`\n"
                    f"- 入职日：{_fmt_d(join_d)}\n"
                    f"- Grade / Office / Region：{grade} / {location} / {region}\n\n"
                    f"将写入花名册并立即更新日历。"
                ),
                {
                    "staff": staff,
                    "chinese": chinese,
                    "staff_no": staff_no,
                    "grade": grade,
                    "location": location,
                    "region": region,
                    "plan_join_date": join_d,
                },
            )
        add_err = st.session_state.get("tsns_sm_add_err")
        if add_err:
            st.error(add_err)


def _pick_staff(key_prefix: str, *, include_inactive: bool = False) -> pd.Series | None:
    """搜索 + 选择同一行，减少纵向堆叠。"""
    q_col, sel_col = st.columns([1, 1])
    q = q_col.text_input("搜索（姓名 / 中文 / 工号）", key=f"{key_prefix}_q", placeholder="输入关键字")
    pool = load_staff_list()
    if not include_inactive and "Status" in pool.columns:
        pool = pool[pool["Status"].astype(str).str.strip().str.lower() != "inactive"]
    hits = search_staff(q, pool)
    if hits.empty:
        sel_col.selectbox("选择员工", ["（无匹配）"], disabled=True, key=f"{key_prefix}_sel_empty")
        return None
    labels = {staff_display_name(r): r["StaffNo"] for _, r in hits.head(40).iterrows()}
    choice = sel_col.selectbox("选择员工", list(labels.keys()), key=f"{key_prefix}_sel")
    sn = labels[choice]
    row = hits[hits["StaffNo"].map(normalize_staff_no) == normalize_staff_no(sn)].iloc[0]
    return row


def _plan_dates_form():
    """独立模块：只改 Plan_join / Plan_leave，避免改资料时误伤日期。"""
    with st.container(border=True):
        ui_common.section_title(
            "入离职时间修改",
            "仅改 Plan_join / Plan_leave；库中为空则保持空（可空保存）；变更后立即重画日历",
        )
        row = _pick_staff("tsns_sm_plan", include_inactive=True)
        if row is None:
            return

        sn = normalize_staff_no(row["StaffNo"])
        st.caption(f"已选 · StaffNo `{sn}`")
        k = f"tsns_sm_plan_{sn}"
        join0 = _as_date(row.get("Plan_join_date"))
        leave0 = _as_date(row.get("Plan_leave_date"))
        # 库中无日期 → None，勿默认今天
        for wk, wv in (
            (f"{k}_plan_join", join0),
            (f"{k}_plan_leave", leave0),
            (f"{k}_clear_leave", False),
        ):
            if wk not in st.session_state:
                st.session_state[wk] = wv

        st.markdown(
            '<p style="color:#c62828;font-size:0.9rem;margin:0.35rem 0 0.15rem;">'
            "入职日之前或离职日及之后若仍有 confirmed/tentative，须先改项目，保存会被拦下。"
            "</p>",
            unsafe_allow_html=True,
        )
        d1, d2 = st.columns(2)
        join_d = d1.date_input(
            "Plan_join_date",
            key=f"{k}_plan_join",
            help="可空；变更后更新日历。",
        )
        leave_d = d2.date_input(
            "Plan_leave_date",
            key=f"{k}_plan_leave",
            help="可空；变更后更新日历。清除离职请勾选下方。",
            disabled=bool(st.session_state.get(f"{k}_clear_leave")),
        )
        clear_leave = st.checkbox(
            "清除离职日期信息，更新日历",
            key=f"{k}_clear_leave",
            help="勾选后保存将清空离职日并更新日历；有离职日时可用来撤销。",
        )
        leave_arg = None if clear_leave else leave_d

        if _right_primary_button("保存入离职时间", key="tsns_sm_plan_ok"):
            bad = validate_join_before_leave(join_d, leave_arg)
            if bad:
                st.session_state["tsns_sm_plan_err"] = bad
                st.rerun()
            if join_d is not None:
                hits_join = occupancy_before(sn, join_d)
                if hits_join:
                    st.session_state["tsns_sm_plan_err"] = (
                        "该入职日之前仍有项目占用（confirmed / tentative），"
                        "请先到「修改项目」调整或释放：\n- "
                        + "\n- ".join(occupancy_summary_lines(hits_join))
                    )
                    st.rerun()
            if leave_arg is not None:
                hits = occupancy_on_or_after(sn, leave_arg)
                if hits:
                    st.session_state["tsns_sm_plan_err"] = (
                        "该离职日及之后仍有项目占用，请先到「修改项目」释放：\n- "
                        + "\n- ".join(occupancy_summary_lines(hits))
                    )
                    st.rerun()
            st.session_state.pop("tsns_sm_plan_err", None)
            nm = str(row.get("Staff") or sn).strip()
            leave_txt = "清除离职日期" if clear_leave else _fmt_d(leave_arg)
            _ask_confirm(
                "staff_plan",
                (
                    "<p><strong>确认更新入离职时间？</strong></p>"
                    "<ul style='margin:0.4rem 0 0.6rem;padding-left:1.2rem;'>"
                    f"<li>员工：{nm}（{sn}）</li>"
                    f"<li style='color:#c62828;'>Plan_join：{_fmt_d(join_d)}</li>"
                    f"<li style='color:#c62828;'>Plan_leave：{leave_txt}</li>"
                    "</ul>"
                    "<p><strong>注意：将立即重画日历。</strong></p>"
                ),
                {
                    "staff_no": sn,
                    "plan_join_date": join_d,
                    "plan_leave_date": leave_arg,
                },
            )

        plan_err = st.session_state.get("tsns_sm_plan_err")
        if plan_err:
            st.error(plan_err)
        plan_flash = st.session_state.pop("tsns_sm_plan_flash", None)
        if plan_flash:
            kind, msg = plan_flash if isinstance(plan_flash, tuple) else ("success", plan_flash)
            if kind == "error":
                st.error(msg)
            else:
                st.success(msg)


def _edit_form():
    with st.container(border=True):
        ui_common.section_title(
            "修改员工资料",
            "StaffNo / Status 只读；带 * 为必填；入离职日请到上方「入离职时间修改」",
        )
        row = _pick_staff("tsns_sm_edit", include_inactive=True)
        if row is None:
            return

        sn = normalize_staff_no(row["StaffNo"])
        status = str(row.get("Status") or "").strip() or "—"
        st.caption(f"已选 · StaffNo `{sn}`（不可改）")
        # 控件 key 带 StaffNo；仅在 key 不存在时从库灌默认值（避免 value=/index= 与 session 打架）
        k = f"tsns_sm_edit_{sn}"

        grades = list(enums.GRADES)
        g0 = str(row.get("Grade") or "").strip()
        if g0 and g0 not in grades:
            grades = [g0] + grades
        locs = list(enums.LOCATIONS)
        l0 = str(row.get("Location") or "").strip()
        if l0 and l0 not in locs:
            locs = [l0] + locs
        regions = [""] + list(enums.REGIONS)
        r0 = str(row.get("Region") or "").strip()
        if r0 and r0 not in regions:
            regions = [r0] + regions

        defaults = {
            f"{k}_staff": str(row.get("Staff") or ""),
            f"{k}_cn": str(row.get("Chinese") or ""),
            f"{k}_grade": g0 if g0 in grades else (grades[0] if grades else ""),
            f"{k}_loc": l0 if l0 in locs else (locs[0] if locs else ""),
            f"{k}_region": r0 if r0 in regions else "",
        }
        for wk, wv in defaults.items():
            if wk not in st.session_state:
                st.session_state[wk] = wv

        c1, c2 = st.columns(2)
        staff = c1.text_input("Staff *", key=f"{k}_staff")
        chinese = c2.text_input("Chinese *", key=f"{k}_cn")

        c3, c4 = st.columns(2)
        grade = c3.selectbox("Grade *", grades, key=f"{k}_grade")
        location = c4.selectbox("Location / Office *", locs, key=f"{k}_loc")

        c5, c6 = st.columns(2)
        region = c5.selectbox("Region *", regions, key=f"{k}_region")
        c6.text_input(
            "Status（只读）",
            value=status,
            disabled=True,
            help="不可在此修改。清理已离职→inactive；离职日清空或推到今天及以后保存时会自动恢复 active。",
        )

        join_show = _fmt_d(_as_date(row.get("Plan_join_date")))
        leave_show = _fmt_d(_as_date(row.get("Plan_leave_date")))
        st.caption(f"当前入离职（只读）：Plan_join {join_show} · Plan_leave {leave_show}")

        if _right_primary_button("保存修改", key="tsns_sm_edit_ok"):
            missing: list[str] = []
            if not str(staff or "").strip():
                missing.append("Staff")
            if not str(chinese or "").strip():
                missing.append("Chinese")
            if not str(grade or "").strip():
                missing.append("Grade")
            if not str(location or "").strip():
                missing.append("Location / Office")
            if not str(region or "").strip():
                missing.append("Region")
            if missing:
                st.session_state["tsns_sm_edit_err"] = "请填写全部必填项：" + "、".join(missing)
                st.rerun()
            st.session_state.pop("tsns_sm_edit_err", None)
            nm = (staff or "").strip() or sn
            _ask_confirm(
                "staff_edit",
                (
                    "<p><strong>确认保存修改？</strong></p>"
                    "<ul style='margin:0.4rem 0 0.6rem;padding-left:1.2rem;'>"
                    f"<li>员工：{nm}（{sn}）</li>"
                    f"<li>Grade / Office / Region：{grade or '—'} / {location or '—'} / {region or '—'}</li>"
                    "</ul>"
                    "<p>入离职时间不在此修改。</p>"
                ),
                {
                    "staff_no": sn,
                    "staff": staff,
                    "chinese": chinese,
                    "grade": grade,
                    "location": location,
                    "region": region,
                },
            )

        edit_err = st.session_state.get("tsns_sm_edit_err")
        if edit_err:
            st.error(edit_err)
        edit_flash = st.session_state.pop("tsns_sm_edit_flash", None)
        if edit_flash:
            kind, msg = edit_flash if isinstance(edit_flash, tuple) else ("success", edit_flash)
            if kind == "error":
                st.error(msg)
            else:
                st.success(msg)


def _leave_form():
    with st.container(border=True):
        ui_common.section_title(
            "登记离职",
            "写 Plan_leave_date（仍 active），并立即将离职日起标为不可订灰格；有跨期占用则禁止确定",
        )
        row = _pick_staff("tsns_sm_leave", include_inactive=False)
        if row is None:
            return
        sn = normalize_staff_no(row["StaffNo"])
        existing = _as_date(row.get("Plan_leave_date"))
        if existing:
            st.caption(f"当前已登记 Plan_leave_date = {existing.isoformat()}")
        leave_d = st.date_input(
            "Plan_leave_date *",
            value=existing or date.today(),
            key="tsns_sm_leave_d",
            help="该日及之后不可订；须先清空跨期项目（confirmed / tentative）。",
        )
        if _right_primary_button("确定登记离职", key="tsns_sm_leave_ok"):
            bad = validate_join_before_leave(_as_date(row.get("Plan_join_date")), leave_d)
            if bad:
                st.session_state["tsns_sm_leave_err"] = bad
                st.rerun()
            # 占用校验放到点击时，避免选人/改日期时反复扫日历
            hits = occupancy_on_or_after(sn, leave_d)
            if hits:
                st.session_state["tsns_sm_leave_err"] = (
                    "计划离职日及之后仍有项目占用，请先到「修改项目」释放：\n- "
                    + "\n- ".join(occupancy_summary_lines(hits))
                )
                st.rerun()
            st.session_state.pop("tsns_sm_leave_err", None)
            nm = str(row.get("Staff") or sn).strip()
            _ask_confirm(
                "staff_leave",
                (
                    f"**确认登记离职？**\n\n"
                    f"- 员工：{nm}（`{sn}`）\n"
                    f"- 离职日：{_fmt_d(leave_d)}"
                ),
                {"staff_no": sn, "leave_date": leave_d},
            )
        leave_err = st.session_state.get("tsns_sm_leave_err")
        if leave_err:
            st.error(leave_err)
