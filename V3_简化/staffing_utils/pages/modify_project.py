"""模块二 · 修改项目（3 步）。

Admin：全功能（信息 / Booking / 预算 / 保存）。
Partner：仅本人项目筛选 + tentative→confirmed（见 modify_scope.partner_confirm_only）。
"""
from __future__ import annotations

from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from src import config, enums, ui_common
from src.auth import current_account, current_role, current_staff_no, require_admin
from src.booking_horizon import partner_begin_max
from src.convert import convert_project_to_confirmed
from src.data_loader import (
    clear_data_cache,
    load_project_list_fresh,
    load_staff_list,
    normalize_opp_code,
    normalize_staff_no,
)
from src.lifecycle import (
    cancel_project,
    early_finish_project,
    is_overdue_active,
    restore_project,
)
from src.lottery import (
    list_locked_slot_keys,
    list_project_material_files,
    log_unlock,
    merge_material_paths,
    save_upload_files,
)
from src.modify_scope import partner_confirm_only
from src.modify_steps import (
    _AT_LEAST_ONE_MSG,
    do_save,
    has_at_least_one_member,
    reset_modify_from_db,
    step2,
    step3,
    staffing,
    would_leave_zero_people,
)
from src.swap_guard import is_swap_locked, swap_locked_opp_set
from src.visibility import filter_by_visibility
from src.write_gateway import write_project_list


STEPS = [("筛选与修改", "项目信息 + 人员 Booking"), ("预算校验", "草稿核算"), ("确认修改", "通过后写入")]
STEPS_PARTNER = [("筛选与转化", "本人项目 · 仅 tentative→confirmed")]

# 生命周期筛选（默认「进行中」）
_LIFE_FILTERS = ("进行中", "已到期", "finished", "cancelled", "expired", "inactive", "全部")


def _init():
    s = st.session_state
    s.setdefault("tsns_mp_step", 1)
    s.setdefault("tsns_mp_filter", {
        "name": "", "opp": "", "ep": "", "sector": "",
        "direction": "", "client": "", "occ": "",
        "life": "进行中",
    })
    # 旧 session 缺 life 键时补上
    s["tsns_mp_filter"].setdefault("life", "进行中")
    s.setdefault("tsns_mp_selected_opp", None)
    s.setdefault("tsns_mp_form", {})
    s.setdefault("tsns_mp_drafts", {})
    # 按 Opp 分桶；兼容旧版 list
    if "tsns_mp_removed" not in s or isinstance(s.get("tsns_mp_removed"), list):
        s["tsns_mp_removed"] = {}
    s.setdefault("tsns_mp_budget_ok", False)


def render():
    _init()
    if st.session_state.pop("_tsns_mp_rehydrate_dates", False):
        from src.modify_steps import rehydrate_modify_booking_widgets
        rehydrate_modify_booking_widgets()
    confirm_only = partner_confirm_only()
    st.session_state.tsns_page_title = (
        "查询及转化 confirmed" if confirm_only else "模块二 · 查询及修改项目"
    )
    # Partner 仅 Step1；锁定 / 终局也不可进 Step 2/3
    if confirm_only or (
        (_selected_is_locked() or _selected_is_terminal())
        and int(st.session_state.tsns_mp_step) > 1
    ):
        st.session_state.tsns_mp_step = 1
    steps = STEPS_PARTNER if confirm_only else STEPS
    ui_common.stepper(steps, st.session_state.tsns_mp_step)
    if confirm_only:
        _step1()
        return
    {1: _step1, 2: step2, 3: step3}[st.session_state.tsns_mp_step]()
    _footer()


def _selected_row_status() -> str:
    opp = st.session_state.get("tsns_mp_selected_opp")
    if opp is None:
        return ""
    pl = load_project_list_fresh()
    if "status" not in pl.columns:
        return ""
    hit = pl[pl["Opp_code"].astype(str) == str(opp)]
    if hit.empty:
        return ""
    return str(hit.iloc[0].get("status") or "").strip().lower()


def _selected_is_inactive() -> bool:
    return _selected_row_status() == "inactive"


def _selected_is_terminal() -> bool:
    """finished / cancelled / expired：须「恢复项目」后才能下一步/保存。"""
    return _selected_row_status() in ("finished", "cancelled", "expired")


def _selected_is_locked() -> bool:
    """拒绝锁死 / 疑似换人：partner 整项目锁定；admin 修改页拥有绝对编辑权（不挡）。"""
    if require_admin():
        return False
    if _selected_is_inactive():
        return True
    opp = st.session_state.get("tsns_mp_selected_opp")
    return bool(opp is not None and is_swap_locked(opp))


def _footer():
    from src.create_guard import (
        busy_message,
        finish_write,
        is_write_busy,
        pending_write_kind,
        request_write,
        show_busy_banner,
    )

    step = st.session_state.tsns_mp_step
    locked = _selected_is_locked()
    terminal = _selected_is_terminal()
    busy = is_write_busy()
    hints = {1: "Step 1 / 3 · 改期/新增写入草稿，不落库",
             2: "Step 2 / 3 · 按草稿核算预算；须通过才能保存",
             3: "Step 3 / 3 · 预算通过后确认写入 Calendar"}
    st.divider()
    save_err = st.session_state.pop("tsns_mp_save_err", None)
    if save_err:
        st.error(save_err)
    elif st.session_state.pop("tsns_mp_save_ok", None):
        st.success("已写入 Project List / Staff Calendar / Project Experience。")

    c1, c2 = st.columns([3, 2])
    if busy:
        c1.caption(busy_message())
    elif terminal:
        c1.caption("终局项目 · 请先「恢复项目」为进行中，才能下一步 / 保存")
    elif locked:
        c1.caption("当前项目已锁定 · 须管理员解锁后才能继续修改/保存")
    elif require_admin() and (_selected_is_inactive() or is_swap_locked(st.session_state.get("tsns_mp_selected_opp"))):
        c1.caption("管理员特权：可直接编辑锁定项目 · 建议操作后仍点解锁以恢复 partner")
    else:
        c1.caption(hints[step])
    cols = c2.columns(2)
    if cols[0].button(
        "上一步", disabled=(step == 1) or busy, use_container_width=True, key="tsns_mp_prev",
    ):
        st.session_state.tsns_mp_step = step - 1
        st.rerun()
    if step < 3:
        if cols[1].button(
            "下一步", type="primary", use_container_width=True, key="tsns_mp_next",
            disabled=locked or terminal or busy,
        ):
            # Step1：终局须先恢复；零人不许进入预算/保存
            advance = True
            if step == 1:
                if _selected_is_terminal():
                    st.session_state["tsns_mp_save_err"] = (
                        "项目仍为终局状态，请先点击「恢复项目」改为进行中后再下一步。"
                    )
                    advance = False
                else:
                    opp = st.session_state.get("tsns_mp_selected_opp")
                    form = (st.session_state.get("tsns_mp_form") or {}).get(str(opp), {}) if opp else {}
                    if opp and not has_at_least_one_member(opp, form):
                        st.session_state["tsns_mp_save_err"] = _AT_LEAST_ONE_MSG
                        advance = False
            if advance:
                st.session_state.tsns_mp_step = step + 1
            st.rerun()
    else:
        if cols[1].button(
            "确认修改并保存", type="primary", use_container_width=True, key="tsns_mp_save",
            disabled=locked or terminal or busy or (not st.session_state.get("tsns_mp_budget_ok")),
        ):
            request_write("modify")
            st.rerun()
        if pending_write_kind() == "modify":
            show_busy_banner("modify")
            succeeded = False
            err = None
            with st.spinner(busy_message("modify")):
                try:
                    opp = st.session_state.tsns_mp_selected_opp
                    form = st.session_state.tsns_mp_form.get(str(opp), {})
                    err = do_save(opp, form)
                    succeeded = True
                finally:
                    if not succeeded:
                        finish_write()
            if succeeded:
                finish_write()
                if err:
                    st.session_state["tsns_mp_save_err"] = err
                else:
                    st.session_state["tsns_mp_save_ok"] = True
                    st.session_state.tsns_mp_step = 1
                st.rerun()


def _admin_unlock_panel():
    """唯一解锁入口：按 Opp 写 unlock（清 draw 占用 + reject 窗口；含未创建）。"""
    if not require_admin():
        return
    with st.expander("管理员 · 按 Opp 解锁（含未创建项目）", expanded=False):
        st.caption(
            "解锁会追加 unlock 日志（不删旧记录），同时关闭：抽签 session 占用、拒绝锁死计数；"
            "若 Project List 已有该 Opp 且为 inactive，一并改为 active。"
        )
        locked = list_locked_slot_keys()
        if locked:
            st.dataframe(pd.DataFrame(locked), use_container_width=True, hide_index=True)
        else:
            st.caption("当前无抽签占用 / 拒绝锁死员工。")
        opp_in = st.text_input("Opp. code", key="tsns_mp_unlock_opp_in", placeholder="输入要解锁的 Opp")
        if st.button("解锁该 Opp", type="primary", key="tsns_mp_unlock_opp_btn"):
            opp_s = (opp_in or "").strip()
            if opp_s.isdigit():
                opp_s = str(int(opp_s))
            if not opp_s:
                st.error("请填写 Opp. code")
            else:
                pl = load_project_list_fresh()
                m = pl["Opp_code"].astype(str) == opp_s
                if "status" in pl.columns and m.any():
                    pl.loc[m, "status"] = "active"
                    write_project_list(
                        pl.loc[m].copy(), action_type="unlock", source="ui", opp_code=opp_s,
                        summary=f"解锁项目 status→active · Opp {opp_s}", level="P1",
                        touched_opps=[opp_s], expected_versions={},
                    )
                log_unlock(
                    opp_code=opp_s,
                    operator=current_account(),
                    role=current_role(),
                    note="admin unlock by Opp (may be pre-create)",
                )
                st.success(f"已解锁 Opp {opp_s}（抽签占用与拒绝锁死窗口已清）。")
                st.rerun()


def _step1():
    confirm_only = partner_confirm_only()
    if confirm_only:
        ui_common.step_heading("筛选本人项目 · 转化为 confirmed")
        st.caption(
            "仅本人项目（EP / EM / created_by）可见；当前只开放「变为 confirmed」，"
            "项目信息与人员 Booking 编辑稍后开放。"
        )
    else:
        ui_common.step_heading("Step 1 · 筛选并修改项目")
        st.caption("筛选项目 → 编辑基本信息 → 在甘特图中新增 / 删除 / 调整 Booking。")
    _admin_unlock_panel()
    _filters()
    st.divider()
    proj = _filtered_projects()
    if proj.empty:
        st.info("无匹配项目。" if not confirm_only else "无匹配的本人项目。")
        return
    c1, c2 = st.columns([1, 3.2])
    with c1:
        ui_common.section_title("筛选结果")
        opts = proj["Opp_code"].tolist()
        cur = st.session_state.tsns_mp_selected_opp or opts[0]
        cur = cur if cur in opts else opts[0]
        swap_locked = swap_locked_opp_set(opts)
        st.session_state.tsns_mp_selected_opp = st.radio(
            "选择项目", opts,
            format_func=lambda o: _proj_label(proj, o, swap_locked=swap_locked),
            index=opts.index(cur), key="tsns_mp_proj_radio",
        )
        st.caption(f"共 {len(proj)} 个项目")
    with c2:
        _info_editor(proj)


def _filters():
    ui_common.section_title(
        "筛选条件",
        "partner 仅本人项目 · 默认「进行中」",
    )
    f = st.session_state.tsns_mp_filter
    cols = st.columns(3)
    f["name"] = cols[0].text_input("项目名称", value=f["name"], placeholder="关键词，如 Galaxy", key="tsns_mp_f_name")
    f["opp"] = cols[1].text_input("Opp. code", value=f["opp"], placeholder="如 652", key="tsns_mp_f_opp")
    f["ep"] = cols[2].text_input("EP", value=f["ep"], placeholder="如 Michael Johnson", key="tsns_mp_f_ep")
    cols = st.columns(5)
    f["life"] = cols[0].selectbox(
        "项目状态",
        list(_LIFE_FILTERS),
        index=_idx(list(_LIFE_FILTERS), f.get("life") or "进行中"),
        key="tsns_mp_f_life",
        help="进行中 = active / in_progress 且未过期；已到期 = 仍在跑但已过 project_end",
    )
    f["sector"] = cols[1].selectbox(
        "Sector", [""] + enums.SECTORS,
        index=_idx([""] + enums.SECTORS, f.get("sector", "")), key="tsns_mp_f_sector",
    )
    f["direction"] = cols[2].selectbox(
        "Project Direction", [""] + enums.PROJECT_DIRECTIONS,
        index=_idx([""] + enums.PROJECT_DIRECTIONS, f.get("direction", "")), key="tsns_mp_f_direction",
    )
    f["client"] = cols[3].selectbox(
        "Client Type", [""] + enums.CLIENT_TYPES,
        index=_idx([""] + enums.CLIENT_TYPES, f.get("client", "")), key="tsns_mp_f_client",
    )
    f["occ"] = cols[4].selectbox(
        "Engagement Status", [""] + enums.OCCUPANCY_TYPES_PROJECT,
        index=_idx([""] + enums.OCCUPANCY_TYPES_PROJECT, f.get("occ", "")), key="tsns_mp_f_occ",
    )


def _idx(opts, val, default=0):
    try:
        return opts.index(val)
    except (ValueError, AttributeError, TypeError):
        return default


def _life_mask(df: pd.DataFrame, life: str) -> pd.Series:
    """按生命周期类别筛项目。"""
    life_s = (life or "进行中").strip()
    if life_s == "全部" or df.empty:
        return pd.Series([True] * len(df), index=df.index)
    st_col = (
        df["status"].astype(str).str.strip().str.lower()
        if "status" in df.columns
        else pd.Series([""] * len(df), index=df.index)
    )
    terminal = {"cancelled", "expired", "finished", "inactive"}
    if "project_end" in df.columns:
        ends = pd.to_datetime(df["project_end"], errors="coerce")
        overdue = ends.notna() & (ends < pd.Timestamp(date.today())) & (~st_col.isin(terminal))
    else:
        overdue = pd.Series(False, index=df.index)
    live = st_col.isin(["", "active", "in_progress", "nan", "none"])
    if life_s == "进行中":
        return live & (~overdue)
    if life_s == "已到期":
        return overdue
    if life_s in ("finished", "cancelled", "expired", "inactive"):
        return st_col == life_s
    return pd.Series([True] * len(df), index=df.index)


def _filtered_projects() -> pd.DataFrame:
    pl = filter_by_visibility(
        load_project_list_fresh(),
        current_role(),
        table="project_list",
        viewer_staff_no=current_staff_no(),
        viewer_account=current_account(),
    )
    f = st.session_state.tsns_mp_filter
    df = pl.copy()
    if f.get("name"):
        df = df[df["Engagement_Name"].astype(str).str.contains(
            f["name"], case=False, na=False, regex=False,
        )]
    if f.get("opp"):
        df = df[df["Opp_code"].astype(str).str.contains(
            f["opp"], na=False, regex=False,
        )]
    if f.get("ep"):
        df = df[df["EP"].astype(str).str.contains(
            f["ep"], case=False, na=False, regex=False,
        )]
    if f.get("sector"):
        df = df[df["Sector"].astype(str).str.contains(
            f["sector"], case=False, na=False, regex=False,
        )]
    if f.get("direction"):
        df = df[df["Project_direction"] == f["direction"]]
    if f.get("client"):
        df = df[df["Client_type"] == f["client"]]
    if f.get("occ"):
        df = df[df["occupancy_type"] == f["occ"]]
    df = df.loc[_life_mask(df, f.get("life") or "进行中")]
    return df.reset_index(drop=True)


def _row_status(r) -> str:
    if "status" not in getattr(r, "index", []):
        return ""
    return str(r.get("status") or "").strip().lower()


def _proj_label(proj, opp, *, swap_locked: set | None = None):
    r = proj[proj["Opp_code"] == opp].iloc[0]
    base = f"{r['Engagement_Name']} · Opp {opp} · {r['EP']}"
    st_s = _row_status(r)
    tags = []
    if st_s == "inactive":
        tags.append("锁定·inactive")
    locked = (
        str(opp) in swap_locked
        if swap_locked is not None
        else is_swap_locked(opp)
    )
    if locked:
        tags.append("疑似换人")
    # 已到期不再打标签，列表仅显示项目名（及锁定/终局等必要标记）
    if st_s in ("cancelled", "finished", "expired"):
        tags.append(st_s)
    if tags:
        return f"[{' · '.join(tags)}] {base}"
    return base


def _render_unlock_controls(opp) -> None:
    """管理员解锁：status→active + unlock 日志（清除拒绝计数与疑似换人窗口）。"""
    if not require_admin():
        return
    st.divider()
    ui_common.section_title("解锁本项目", "status→active · 清除拒绝锁死 / 疑似换人整项目锁")
    st.caption("仅管理员可见。解锁后 Partner 可恢复编辑。")
    if st.button("解锁本项目（unlock）", key=f"tsns_mp_unlock_{opp}"):
        pl = load_project_list_fresh()
        m = pl["Opp_code"].astype(str) == str(opp)
        if "status" in pl.columns and m.any():
            pl.loc[m, "status"] = "active"
            write_project_list(
                pl.loc[m].copy(), action_type="unlock", source="ui", opp_code=str(opp),
                summary=f"解锁项目 status→active · Opp {opp}", level="P1",
                touched_opps=[str(opp)], expected_versions={},
            )
        log_unlock(
            opp_code=str(opp),
            operator=current_account(),
            role=current_role(),
            note="admin unlock",
        )
        st.success("已写入 unlock 日志，项目已可编辑。")
        st.rerun()


def _render_restore_controls(opp, status: str) -> None:
    """终局 → in_progress。仅 Admin；写库只改 status，不自动补人。"""
    st.divider()
    ui_common.section_title("恢复项目", f"{status} → in_progress")
    if not require_admin():
        st.caption("请联系管理员在本页恢复为进行中后再编辑。")
        return
    pending_key = f"tsns_mp_restore_pending_{opp}"
    pending = bool(st.session_state.get(pending_key))
    st.caption(
        "恢复后 status 变为进行中，可像正常项目一样编辑；"
        "须至少保留 1 人才能「下一步」/保存。取消项目后可能暂无占用，请尽快指定 EM 或 Member。"
    )
    if not pending:
        if st.button(
            "恢复项目",
            type="primary",
            key=f"tsns_mp_restore_{opp}",
            use_container_width=True,
        ):
            st.session_state[pending_key] = True
            st.rerun()
        return
    ui_common.alert(
        "warning",
        "确认恢复项目？",
        f"Opp {opp}：status 将从 <strong>{status}</strong> 改为 <strong>in_progress</strong>，"
        "并清空 actual_end_date。日历占用不会自动恢复，请在恢复后自行加人/改期。",
    )
    b1, b2 = st.columns(2)
    if b1.button(
        "确认恢复", type="primary",
        key=f"tsns_mp_restore_yes_{opp}", use_container_width=True,
    ):
        st.session_state.pop(pending_key, None)
        ok, msg = restore_project(str(opp))
        if ok:
            # 清本 Opp 修改草稿，避免终局残留 session 干扰
            try:
                reset_modify_from_db(str(opp))
            except Exception:
                pass
            st.success(msg)
            st.rerun()
        st.error(msg)
    if b2.button("返回", key=f"tsns_mp_restore_no_{opp}", use_container_width=True):
        st.session_state.pop(pending_key, None)
        st.rerun()


def _render_lifecycle_controls(opp, form) -> None:
    """结束项目：confirmed 可提前结束或取消；tentative 仅取消（全量释放占用）。"""
    st.divider()
    occ = str((form or {}).get("occ") or "").strip().lower()
    is_tent = occ == "tentative"
    pending_key = f"tsns_mp_life_pending_{opp}"
    pending = st.session_state.get(pending_key)  # None | "cancel" | "early_finish"

    # tentative 不适用「提前结束」：清掉误留的 pending
    if is_tent and pending == "early_finish":
        st.session_state.pop(pending_key, None)
        st.session_state.pop(f"tsns_mp_life_ae_{opp}", None)
        pending = None

    if is_tent:
        ui_common.section_title("结束项目", "意向项目仅支持取消 · 释放全部占用")
        st.caption("意向项目无「正常/提前结束」：结案请用取消，将立刻清空本 Opp 全部预定。")
        # 与 confirmed 取消按钮同宽（右半列）
        _, c_cancel = st.columns(2)
        if c_cancel.button(
            "取消项目（cancelled）",
            key=f"tsns_mp_cancel_{opp}",
            disabled=pending is not None,
            use_container_width=True,
        ):
            st.session_state[pending_key] = "cancel"
            st.rerun()
    else:
        ui_common.section_title("结束项目", "正常/提前结束 · 取消项目")
        # 结束日期仅占左半；两主按钮横跨整画幅
        d_left, _ = st.columns(2)
        with d_left:
            ae = st.date_input(
                "结束日期",
                value=date.today(),
                key=f"tsns_mp_early_end_{opp}",
                help=(
                    "默认今天。实际结案日 = min(本栏, 上方「项目结束日期」)；"
                    "该日之后的占用将被释放。取消项目不使用此日期。"
                ),
                disabled=pending is not None,
            )
        c1, c2 = st.columns(2)
        if c1.button(
            "正常/提前结束（finished）",
            key=f"tsns_mp_early_go_{opp}",
            disabled=pending is not None,
            use_container_width=True,
        ):
            # 实际结束日取「结束日期」与表单「项目结束日期」的较小值
            proj_end = form.get("end") or st.session_state.get(f"tsns_mp_end_{opp}")
            ae_eff = ae
            if isinstance(proj_end, date) and isinstance(ae, date):
                ae_eff = min(ae, proj_end)
            st.session_state[pending_key] = "early_finish"
            st.session_state[f"tsns_mp_life_ae_{opp}"] = ae_eff
            st.session_state[f"tsns_mp_life_ae_src_{opp}"] = {
                "picked": ae, "proj_end": proj_end, "effective": ae_eff,
            }
            st.rerun()
        if c2.button(
            "取消项目（cancelled）",
            key=f"tsns_mp_cancel_{opp}",
            disabled=pending is not None,
            use_container_width=True,
        ):
            st.session_state[pending_key] = "cancel"
            st.rerun()

    if pending == "early_finish" and not is_tent:
        ae_pending = st.session_state.get(f"tsns_mp_life_ae_{opp}") or date.today()
        src = st.session_state.get(f"tsns_mp_life_ae_src_{opp}") or {}
        ae_s = ae_pending.strftime("%d/%m/%Y") if hasattr(ae_pending, "strftime") else str(ae_pending)
        picked = src.get("picked")
        proj_end = src.get("proj_end")
        picked_s = picked.strftime("%d/%m/%Y") if hasattr(picked, "strftime") else (str(picked) if picked else "—")
        pend_s = proj_end.strftime("%d/%m/%Y") if hasattr(proj_end, "strftime") else (str(proj_end) if proj_end else "—")
        ui_common.alert(
            "warning",
            "确认正常/提前结束？",
            f"Opp {opp} · 实际结束日 <strong>{ae_s}</strong>"
            f"（= min(结束日期 {picked_s}, 项目结束日期 {pend_s})）。"
            f"确认后该日之后的人员占用将立刻释放，且不可自动恢复；"
            f"{ae_s} 及以前仍保留。若要立刻清空全部占用请改用「取消项目」。",
        )
        b1, b2 = st.columns(2)
        if b1.button(
            "确认结束并释放占用", type="primary",
            key=f"tsns_mp_early_yes_{opp}", use_container_width=True,
        ):
            st.session_state.pop(pending_key, None)
            st.session_state.pop(f"tsns_mp_life_ae_{opp}", None)
            st.session_state.pop(f"tsns_mp_life_ae_src_{opp}", None)
            ok, msg = early_finish_project(str(opp), ae_pending)
            if ok:
                st.success(msg)
                st.rerun()
            st.error(msg)
        if b2.button("返回", key=f"tsns_mp_early_no_{opp}", use_container_width=True):
            st.session_state.pop(pending_key, None)
            st.session_state.pop(f"tsns_mp_life_ae_{opp}", None)
            st.session_state.pop(f"tsns_mp_life_ae_src_{opp}", None)
            st.rerun()

    elif pending == "cancel":
        cancel_hint = (
            f"Opp {opp}：确认后本意向项目全部人员占用将立刻释放，且不可自动恢复。"
            if is_tent
            else (
                f"Opp {opp}：确认后本项目全部人员占用将立刻释放，且不可自动恢复。"
                "仅在确定不再使用该项目时继续。"
            )
        )
        ui_common.alert("warning", "确认取消项目？", cancel_hint)
        b1, b2 = st.columns(2)
        if b1.button(
            "确认取消并释放占用", type="primary",
            key=f"tsns_mp_cancel_yes_{opp}", use_container_width=True,
        ):
            st.session_state.pop(pending_key, None)
            ok, msg = cancel_project(str(opp))
            if ok:
                st.success(msg)
                st.rerun()
            st.error(msg)
        if b2.button("返回", key=f"tsns_mp_cancel_no_{opp}", use_container_width=True):
            st.session_state.pop(pending_key, None)
            st.rerun()


def _material_path_of(row) -> str:
    if "material_path" not in row.index:
        return ""
    v = row.get("material_path")
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("", "nan", "none") else s


def _fmt_file_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def _render_materials_download(opp, files: list[dict]) -> None:
    """下载 Tab：列出磁盘上仍存在的文件。"""
    st.caption("仅列出 uploads 中仍存在的文件。")
    if not files:
        st.caption("暂无资料，或记录中的路径在磁盘上已不存在。")
        return
    for i, meta in enumerate(files):
        path = meta["path"]
        if not path.is_file():
            st.warning(f"文件已不存在：{meta['name']}")
            continue
        try:
            data = path.read_bytes()
        except OSError:
            st.caption(f"读取失败：{meta['name']}")
            continue
        c1, c2 = st.columns([5, 1], vertical_alignment="center")
        with c1:
            st.markdown(
                f'<div class="mat-file-row">'
                f'<div class="mat-file-main">'
                f'<div class="mat-file-name" title="{escape(meta["name"])}">{escape(meta["name"])}</div>'
                f'<div class="mat-file-meta" title="{escape(meta["rel"])}">{escape(meta["rel"])}</div>'
                f"</div>"
                f'<div class="mat-file-size">{_fmt_file_size(meta["size"])}</div>'
                f"</div>",
                unsafe_allow_html=True,
            )
        c2.download_button(
            "下载",
            data=data,
            file_name=meta["name"],
            key=f"tsns_mp_dl_{opp}_{i}_{meta['name']}",
            use_container_width=True,
        )


def _render_materials_upload(opp, row, files: list[dict]) -> None:
    """上传 Tab：confirmed 追加上传，复用已有 Opp 文件夹。"""
    st.caption("复用本 Opp 已有文件夹；同名文件将覆盖。")
    up = st.file_uploader(
        "选择要追加的文件",
        accept_multiple_files=True,
        key=f"tsns_mp_mat_up_{opp}",
    )
    if st.button("上传并保存", type="primary", key=f"tsns_mp_mat_save_{opp}"):
        if not up:
            st.warning("请先选择至少一个文件。")
            return
        existing_names = {m["name"] for m in files}
        overwritten = [f.name for f in up if f.name in existing_names]
        eng = ""
        if "Engagement_Name" in row.index and pd.notna(row.get("Engagement_Name")):
            eng = str(row.get("Engagement_Name") or "")
        rels = save_upload_files(
            str(opp),
            eng,
            [(f.name, f.getvalue()) for f in up],
        )
        pl = load_project_list_fresh()
        if "material_path" not in pl.columns:
            pl["material_path"] = ""
        pl["material_path"] = pl["material_path"].astype(object)
        m = pl["Opp_code"].astype(str) == str(opp)
        if not m.any():
            st.error("未找到该 Opp，无法写入 material_path。")
            return
        old = _material_path_of(pl.loc[m].iloc[0])
        proj_name = str(pl.loc[m, "Engagement_Name"].iloc[0] or "") if "Engagement_Name" in pl.columns else ""
        pl.loc[m, "material_path"] = merge_material_paths(old, rels)
        write_project_list(
            pl.loc[m].copy(),
            action_type="modify",
            source="ui",
            opp_code=str(opp),
            summary=f"追加上传 · {proj_name or opp} · {len(rels)} 个文件",
            level="P1",
            touched_opps=[str(opp)],
            expected_versions={},
        )
        msg = f"已上传 {len(rels)} 个文件并写入 material_path。"
        if overwritten:
            msg += f" 同名覆盖：{', '.join(overwritten)}。"
        st.success(msg)
        st.rerun()


def _render_project_materials(opp, row, *, allow_append: bool = False) -> None:
    """方案 A：下载 / 上传分 Tab（confirmed 才显示上传）。"""
    ui_common.section_title("项目资料", "uploads 文件夹")
    files = list_project_material_files(str(opp), _material_path_of(row))
    if allow_append:
        tab_dl, tab_up = st.tabs(["下载", "上传"])
        with tab_dl:
            _render_materials_download(opp, files)
        with tab_up:
            _render_materials_upload(opp, row, files)
    else:
        _render_materials_download(opp, files)


def _render_reset_controls(opp) -> None:
    """放弃未保存修改：整表单 + 人员草稿按库还原（二次确认）。放在 EM 指定上方。"""
    st.divider()
    st.caption("改错可还原：丢弃本项目未保存修改，表单与人员恢复为数据库状态。")
    pending_reset = bool(st.session_state.get(f"tsns_mp_reset_pending_{opp}"))
    if not pending_reset:
        if st.button(
            "还原/刷新",
            type="primary",
            key=f"tsns_mp_reset_{opp}",
            help="清空本 Opp 草稿与未保存表单，按 Project List / Staff Calendar 重载。",
        ):
            st.session_state[f"tsns_mp_reset_pending_{opp}"] = True
            st.rerun()
    else:
        st.warning("将丢弃未保存修改。")
        b_yes, b_no = st.columns(2)
        if b_yes.button("确认还原", type="primary", key=f"tsns_mp_reset_yes_{opp}", use_container_width=True):
            err = reset_modify_from_db(opp)
            st.session_state.pop(f"tsns_mp_reset_pending_{opp}", None)
            if err:
                st.session_state["tsns_mp_save_err"] = err
            else:
                st.session_state["tsns_mp_reset_ok"] = True
                st.session_state.tsns_mp_step = 1
            st.rerun()
        if b_no.button("取消", key=f"tsns_mp_reset_no_{opp}", use_container_width=True):
            st.session_state.pop(f"tsns_mp_reset_pending_{opp}", None)
            st.rerun()

    reset_ok = st.session_state.pop("tsns_mp_reset_ok", None)
    if reset_ok:
        st.success("已按库内状态还原本项目（表单与人员草稿已清空重载）。")


def _render_em_assign_block(opp, form, *, name_by_no: dict, db_em_no: str, db_occ: str) -> None:
    """EM 指定 + 多段档期：放在人员甘特图上方（与 Member Booking 同属人员区）。"""
    from src.booking_segments import (
        em_booking_dict,
        em_segs,
        ensure_em_segs,
        norm_segments,
        set_em_segs,
    )
    from src.create_guard import (
        busy_message,
        finish_write,
        is_write_busy,
        pending_write_kind,
        request_write,
    )
    from src.em_rules import EM_GRADES, list_em_candidates
    from src.modify_steps import (
        _draft_key,
        _ensure_drafts,
        commit_em_to_draft,
        sync_em_segments_to_draft,
    )
    from src.segments_ui import render_schedule_adjust_summary, render_segments_expander

    _render_reset_controls(opp)
    st.divider()
    st.markdown("**EM 指定**")
    st.caption(
        "可更换或清空；清空后须至少保留 1 名 Member。"
        "下拉仅预选；点「确认修改」后才写入草稿并刷新甘特。"
        "多段档期在 expander 内「应用」后同步到当前已确认的 EM；确认保存后写库。"
        f" 职级限 {'/'.join(EM_GRADES)}。"
    )
    if "em_segments" not in form:
        drafts0 = _ensure_drafts(opp, form)
        em_for_init = normalize_staff_no(form.get("em_staff_no") or db_em_no or "")
        dk0 = _draft_key(drafts0, em_for_init) if em_for_init else None
        if dk0 is not None:
            set_em_segs(form, norm_segments(drafts0.get(dk0) or {}))
        else:
            ensure_em_segs(form)
    else:
        ensure_em_segs(form)

    eg_key, eo_key = f"tsns_mp_em_grades_{opp}", f"tsns_mp_em_offices_{opp}"
    allowed_em_g = set(EM_GRADES)
    if eg_key not in st.session_state:
        st.session_state[eg_key] = [
            g for g in (form.get("em_grades") or []) if g in allowed_em_g
        ]
    else:
        # 旧会话若含 P/E，从选项中剔除以免 multiselect 异常
        st.session_state[eg_key] = [
            g for g in (st.session_state.get(eg_key) or []) if g in allowed_em_g
        ]
    if eo_key not in st.session_state:
        st.session_state[eo_key] = list(form.get("em_offices") or [])
    c1, c2 = st.columns(2)
    form["em_grades"] = c1.multiselect(
        "EM 级别（多选，空=不限）", list(EM_GRADES), key=eg_key,
    )
    form["em_offices"] = c2.multiselect(
        "EM 办公室（多选，空=不限）", list(enums.LOCATIONS), key=eo_key,
    )

    sec = [form["sector"]] if form.get("sector") else []
    cli = [form["client"]] if form.get("client") else []
    direc = [form["direction"]] if form.get("direction") else []
    include_em = normalize_staff_no(db_em_no) or ""
    segs_em_tok = tuple((str(b), str(e), int(p)) for b, e, p in em_segs(form))
    em_sig = (
        segs_em_tok,
        tuple(sorted(str(x) for x in (form.get("em_grades") or []))),
        tuple(sorted(str(x) for x in (form.get("em_offices") or []))),
        tuple(sec), tuple(direc), tuple(cli),
        str(opp), str(include_em or ""), str(db_occ or ""),
    )

    em_cache_key = f"tsns_mp_em_pool_{opp}"
    em_cache = st.session_state.get(em_cache_key)
    em_stale = bool(em_cache) and em_cache.get("sig") != em_sig
    busy = is_write_busy()
    em_refreshing = pending_write_kind() == "em_refresh"

    segs_em = em_segs(form)
    if em_refreshing:
        succeeded = False
        b0 = segs_em[0][0] if segs_em else form.get("begin")
        e0 = max((e for _, e, _ in segs_em), default=form.get("end")) if segs_em else form.get("end")
        p0 = segs_em[0][2] if segs_em else 100
        with st.spinner(busy_message("em_refresh")):
            try:
                cand = list_em_candidates(
                    b0, e0, db_occ or "confirmed", p0,
                    grades=form.get("em_grades") or [],
                    offices=form.get("em_offices") or [],
                    sectors=sec, directions=direc, client_types=cli,
                    exclude_opp=str(opp), include_staff_no=include_em,
                    segments=segs_em,
                )
                st.session_state[em_cache_key] = {"sig": em_sig, "df": cand}
                succeeded = True
            finally:
                if not succeeded:
                    finish_write()
        if succeeded:
            finish_write()
    elif em_cache is not None:
        cand = em_cache["df"]
    else:
        cand = pd.DataFrame()

    em_nos = (
        [normalize_staff_no(x) for x in cand["StaffNo"].tolist()]
        if not cand.empty else []
    )
    em_nos = [x for x in em_nos if x]
    committed_em = normalize_staff_no(form.get("em_staff_no")) or ""
    for no in (committed_em, normalize_staff_no(db_em_no)):
        if no and no not in em_nos:
            em_nos = [no] + em_nos
    if "" not in em_nos:
        em_nos = [""] + em_nos
    em_sel_key = f"tsns_mp_em_no_{opp}"
    if em_sel_key not in st.session_state:
        st.session_state[em_sel_key] = committed_em if committed_em in em_nos else ""
    else:
        cur_sel = normalize_staff_no(st.session_state.get(em_sel_key)) or ""
        if cur_sel and cur_sel not in em_nos:
            em_nos = [cur_sel] + [x for x in em_nos if x]
            if "" not in em_nos:
                em_nos = [""] + em_nos
        if cur_sel not in em_nos:
            st.session_state[em_sel_key] = committed_em if committed_em in em_nos else ""

    def _fmt_em_scored(no, _c=cand, _m=name_by_no):
        if not no:
            return "（空）"
        sn = normalize_staff_no(no)
        if _c is not None and not _c.empty:
            hit = _c[_c["StaffNo"].map(normalize_staff_no) == sn]
            if not hit.empty:
                r0 = hit.iloc[0]
                return (
                    f"{r0.get('Staff') or sn} · {sn} · Grade {r0.get('Grade') or ''} · "
                    f"{r0.get('Location') or ''} · 得分 {int(r0.get('score') or 0)}"
                )
        return f"{_m.get(sn, sn)} · {sn}"

    st.selectbox(
        "EM指定",
        em_nos,
        format_func=_fmt_em_scored,
        key=em_sel_key,
        help=(
            f"职级限 {'/'.join(EM_GRADES)}；按项目 Sector/Dir/Client 得分降序；"
            "可空（须有 Member）；先「刷新可用 EM」再选，再点「确认修改」写入草稿并刷新甘特。"
        ),
        disabled=busy and not em_refreshing,
    )
    pending_em = normalize_staff_no(st.session_state.get(em_sel_key)) or ""
    form["em_staff_no"] = committed_em
    form["em"] = name_by_no.get(committed_em, "") if committed_em else ""

    er1, er_ok, er2 = st.columns([1.1, 1.1, 3])
    if er1.button(
        "刷新可用 EM", type="primary", key=f"tsns_mp_em_refresh_{opp}",
        disabled=busy,
    ):
        request_write("em_refresh")
        st.rerun()
    pending_diff = pending_em != committed_em
    if er_ok.button(
        "确认修改",
        type="primary",
        key=f"tsns_mp_em_commit_{opp}",
        disabled=busy or em_refreshing,
        help="将下方预选的 EM（可空）写入草稿并刷新甘特；未点则不影响人员甘特。",
    ):
        if (not pending_em) and committed_em and would_leave_zero_people(opp, form, committed_em):
            st.session_state[f"tsns_mp_em_commit_err_{opp}"] = _AT_LEAST_ONE_MSG
        else:
            form["em_staff_no"] = pending_em
            form["em"] = name_by_no.get(pending_em, "") if pending_em else ""
            commit_em_to_draft(opp, form)
            st.session_state[f"tsns_mp_em_commit_flash_{opp}"] = (
                f"已确认 EM：{form['em']}({pending_em})" if pending_em else "已清空 EM（草稿已更新）。"
            )
        st.rerun()
    if em_stale and not em_refreshing and em_cache is not None:
        er2.warning("EM 档期/筛选已变，名单可能过期，请重新刷新。")
    elif pending_diff:
        er2.info(
            "预选与草稿不一致，请点「确认修改」写入甘特。"
            if pending_em
            else "预选为（空），点「确认修改」将清空草稿中的 EM。"
        )

    em_err = st.session_state.pop(f"tsns_mp_em_commit_err_{opp}", None)
    if em_err:
        st.error(em_err)
    flash = st.session_state.pop(f"tsns_mp_em_commit_flash_{opp}", None)
    if flash:
        st.success(flash)

    if cand.empty and em_cache is None:
        st.caption("请先点击「刷新可用 EM」加载名单。")
    elif em_stale and em_cache is not None:
        st.caption(
            f"名单可能过期（仍显示 {len([x for x in em_nos if x])} 人）；"
            "筛选/档期已变，建议重新刷新后再选。"
        )
    elif not cand.empty:
        st.caption(f"可选 {len([x for x in em_nos if x])} 人（按得分降序）；含「（空）」。")

    render_schedule_adjust_summary(em_booking_dict(form))

    booking_em = em_booking_dict(form)
    n_em_seg = len(em_segs(form)) or 1

    def _persist_em_booking(b: dict) -> None:
        set_em_segs(form, norm_segments(b))
        sync_em_segments_to_draft(opp, form)

    render_segments_expander(
        booking_em,
        key_prefix=f"tsns_mp_em_seg_{opp}",
        project_begin=form.get("begin"),
        project_end=form.get("end"),
        title=f"EM · 多段档期（共 {n_em_seg} 段 · 每段可设占用%）",
        on_apply=_persist_em_booking,
        expanded=False,
        show_summary=False,
    )
    set_em_segs(form, norm_segments(booking_em))


def _hydrate_mp_form(opp, r) -> tuple[dict, str, str, str]:
    """从库行灌入修改草稿；返回 (form, ep_no0, em_no0, db_occ)。"""
    form = st.session_state.tsns_mp_form.setdefault(str(opp), {})
    form.setdefault("name", r["Engagement_Name"])
    form.setdefault("ep", r["EP"])
    form.setdefault("em", r["EM"])
    ep_no0 = normalize_staff_no(r.get("EP_StaffNo")) if "EP_StaffNo" in r.index else ""
    em_no0 = normalize_staff_no(r.get("EM_StaffNo")) if "EM_StaffNo" in r.index else ""
    form.setdefault("ep_staff_no", ep_no0)
    form.setdefault("em_staff_no", em_no0)
    # Excel float 残留（90000103.0）与 Staff List 对不齐 → 每次规范化
    form["ep_staff_no"] = normalize_staff_no(form.get("ep_staff_no"))
    form["em_staff_no"] = normalize_staff_no(form.get("em_staff_no"))
    form.setdefault("budget", float(r["budget"]) if pd.notna(r["budget"]) else 200000)
    form.setdefault("frr", float(r["FRR"]) if pd.notna(r["FRR"]) else 0.2)
    form.setdefault(
        "begin",
        r["project_begin"].date() if pd.notna(r["project_begin"]) else date(2026, 7, 2),
    )
    form.setdefault(
        "end",
        r["project_end"].date() if pd.notna(r["project_end"]) else date(2026, 7, 31),
    )
    form.setdefault("sector", r["Sector"] if pd.notna(r["Sector"]) else enums.SECTORS[0])
    form.setdefault("client", r["Client_type"] if pd.notna(r["Client_type"]) else "Other")
    form.setdefault(
        "direction",
        r["Project_direction"] if pd.notna(r["Project_direction"]) else "Outbound",
    )
    db_occ = str(r["occupancy_type"]).strip() if pd.notna(r["occupancy_type"]) else "confirmed"
    form.setdefault("occ", db_occ)
    form["occ"] = db_occ
    return form, ep_no0, em_no0, db_occ


def _staff_name_by_no() -> dict[str, str]:
    staff_df = load_staff_list().copy()
    staff_df["StaffNo"] = staff_df["StaffNo"].astype(str).str.strip()
    staff_df["Staff"] = staff_df["Staff"].astype(str).str.strip()
    return dict(zip(staff_df["StaffNo"], staff_df["Staff"]))


def _partner_project_summary(opp, r, form: dict, *, db_occ: str, em_staff_no: str = "") -> None:
    """Partner 只读：与新建同款「信息确认」（人选 + 项目）。

    confirmed → Member 全显；tentative → 仅 EM 全量，Member 打码。
    （勿与新建提交前「一律打码」混淆。）
    """
    from src.create_success import (
        collect_people_rows_from_opp,
        render_info_confirm_panel,
    )

    ui_common.section_title("项目概览")
    st.markdown("<div style='height:0.55rem'></div>", unsafe_allow_html=True)
    em_no = normalize_staff_no(em_staff_no or form.get("em_staff_no") or "")
    if not em_no and "EM_StaffNo" in getattr(r, "index", []):
        em_no = normalize_staff_no(r.get("EM_StaffNo"))
    people_rows = collect_people_rows_from_opp(str(opp), em_staff_no=em_no)
    em_book = ""
    for pr in people_rows:
        if str(pr.get("角色") or "").strip().upper() == "EM":
            em_book = str(pr.get("Booking") or "").strip()
            break
    confirm_form = {
        **(form or {}),
        "name": (form or {}).get("name") or r.get("Engagement_Name") or "",
        "opp_code": str(opp),
        "occupancy_type": db_occ,
        "occ": db_occ,
        "client_type": (form or {}).get("client_type") or (form or {}).get("client")
        or r.get("Client_type") or "",
        "client": (form or {}).get("client") or r.get("Client_type") or "",
        "sector": (form or {}).get("sector") or r.get("Sector") or "",
        "direction": (form or {}).get("direction") or r.get("Project_direction") or "",
        "ep": (form or {}).get("ep") or r.get("EP") or "",
        "em": (form or {}).get("em") or r.get("EM") or "",
        "em_booking_display": em_book,
    }
    render_info_confirm_panel(
        people_rows=people_rows,
        form=confirm_form,
        occ=db_occ,
        include_rank=False,
    )


def _render_convert_confirm_panel(
    opp,
    form: dict,
    *,
    name_by_no: dict[str, str],
    db_em_no: str,
    conv_key: str,
) -> None:
    """tentative → confirmed 确认区（EM 已在上方指定 / Partner 沿用库内 EM）。"""
    confirm_only = partner_confirm_only()
    ui_common.section_title(
        "转化为 confirmed",
        "按当前 EM 写库" if confirm_only else "先确认 EM 再写库",
    )
    conv_em = normalize_staff_no(form.get("em_staff_no") or db_em_no or "")
    if not conv_em:
        st.error(
            "转化为 confirmed 必须有 EM。"
            + ("请联系管理员指定后再试。" if confirm_only else "请在上方 EM 指定后重试。")
        )
    elif not confirm_only:
        em_label = f"{name_by_no.get(conv_em, conv_em)} · {conv_em}"
        st.info(f"将使用上方已指定的 EM：**{em_label}**（可仅 EM、无 Member）。")
    # Partner 暂隐项目资料上传与流程说明；Admin 转化仍可附带资料
    up = None
    if not confirm_only:
        up = st.file_uploader(
            "项目资料（可选）",
            accept_multiple_files=True,
            key=f"tsns_mp_conv_files_{opp}",
        )
        st.caption(
            "转化将：本项目改为 confirmed → 从其它意向移除同人 → "
            "Layer1 先同级再邻档（同 Office）→ Layer2 放开 Office → 失败写 slot_pending。"
            "写库成功后再以真实姓名查看/编辑。"
        )
    from src.create_guard import (
        busy_message,
        finish_write,
        is_write_busy,
        pending_write_kind,
        request_write,
        show_busy_banner,
    )

    busy = is_write_busy()
    if st.button(
        "确认转化并写库", type="primary", key=f"tsns_mp_conv_go_{opp}",
        disabled=(not conv_em) or busy,
    ):
        request_write("convert")
        st.rerun()
    if pending_write_kind() == "convert":
        show_busy_banner("convert")
        succeeded = False
        ok, msg = False, ""
        with st.spinner(busy_message("convert")):
            try:
                material = ""
                if up:
                    rels = save_upload_files(
                        str(opp),
                        form.get("name") or "",
                        [(fobj.name, fobj.getvalue()) for fobj in up],
                    )
                    material = ";".join(rels)
                ok, msg = convert_project_to_confirmed(
                    str(opp), material_path=material, em_staff_no=str(conv_em or ""),
                )
                succeeded = True
            finally:
                if not succeeded:
                    finish_write()
        if succeeded:
            finish_write()
            if ok:
                st.session_state[conv_key] = False
                form["occ"] = "confirmed"
                form["em_staff_no"] = str(conv_em or "")
                form["em"] = name_by_no.get(form["em_staff_no"], form.get("em") or "")
                opp_k = str(normalize_opp_code(opp) or opp)
                drafts_store = dict(st.session_state.get("tsns_mp_drafts") or {})
                for k in (str(opp), opp_k):
                    drafts_store.pop(k, None)
                st.session_state["tsns_mp_drafts"] = drafts_store
                clear_data_cache()
                from src.create_success import record_convert_success
                record_convert_success(
                    opp_code=str(opp),
                    result_msg=msg,
                    form=form,
                    em_staff_no=str(conv_em or ""),
                )
                st.rerun()
            st.error(msg)
    if st.button(
        "取消转化", key=f"tsns_mp_conv_cancel_{opp}", disabled=busy,
    ):
        st.session_state[conv_key] = False
        st.session_state.pop(f"tsns_mp_conv_em_choice_{opp}", None)
        st.session_state.pop(f"tsns_mp_conv_em_{opp}", None)
        st.session_state.pop(f"tsns_mp_conv_em_pool_{opp}", None)
        st.session_state.pop(f"tsns_mp_conv_em_g_{opp}", None)
        st.session_state.pop(f"tsns_mp_conv_em_o_{opp}", None)
        st.rerun()


def _render_backfill_retry(opp, form: dict, *, role_label: str = "") -> None:
    """已 confirmed：补位曾失败时可从页面重跑（不改主单）。"""
    from src.create_guard import (
        busy_message,
        finish_write,
        is_write_busy,
        pending_write_kind,
        request_write,
        show_busy_banner,
    )

    ui_common.alert(
        "info",
        "补位重试",
        "主单已是 confirmed。若转化后补位曾失败，可点「重试补位」再跑 Layer1/2"
        "（不回滚本单；无待补意向时提示无事可做）。"
        + (f" · {role_label}" if role_label else ""),
    )
    busy = is_write_busy()
    _, c_retry = st.columns(2)
    if c_retry.button(
        "重试补位",
        type="primary",
        key=f"tsns_mp_backfill_retry_{opp}",
        use_container_width=True,
        disabled=busy,
    ):
        request_write("backfill_retry")
        st.rerun()
    if pending_write_kind() == "backfill_retry":
        show_busy_banner("backfill_retry")
        succeeded = False
        ok, msg = False, ""
        with st.spinner(busy_message("backfill_retry") or "正在重试补位…"):
            try:
                ok, msg = convert_project_to_confirmed(
                    str(opp),
                    material_path="",
                    em_staff_no=str(form.get("em_staff_no") or ""),
                )
                succeeded = True
            finally:
                if not succeeded:
                    finish_write()
        if succeeded:
            finish_write()
            if ok:
                clear_data_cache()
                # 补位重试不是「转正式」：只页面提示，不写 convert_success 通知
                st.session_state["tsns_mp_conv_flash"] = msg or "补位已重试。"
                st.rerun()
            st.error(msg)


def _partner_confirm_only_editor(
    opp, r, form: dict, *, em_no0: str, db_occ: str,
) -> None:
    """Partner 修改页：信息确认 +（tentative）变为 confirmed。

    暂隐：项目资料、还原/刷新、EM 指定整块（转化沿用库内已有 EM）。
    """
    _partner_project_summary(
        opp, r, form, db_occ=db_occ,
        em_staff_no=em_no0 or normalize_staff_no(form.get("em_staff_no") or ""),
    )

    if db_occ == "confirmed":
        if em_no0 and not normalize_staff_no(form.get("em_staff_no")):
            form["em_staff_no"] = em_no0
        _render_backfill_retry(opp, form, role_label="Partner")
        return

    if db_occ != "tentative":
        st.markdown(
            "<div style='font-size:0.75rem;line-height:1.35;color:#5a6577;"
            "margin:0.15rem 0 0.25rem'>当前项目已是 confirmed（或非意向）。"
            "Partner 暂仅支持将意向转为 confirmed。</div>",
            unsafe_allow_html=True,
        )
        return

    name_by_no = _staff_name_by_no()
    db_em_no = em_no0 or ""
    form["_db_em_staff_no"] = db_em_no
    # 沿用库内 EM，不开放更换 UI
    if db_em_no and not normalize_staff_no(form.get("em_staff_no")):
        form["em_staff_no"] = db_em_no
        form["em"] = name_by_no.get(db_em_no, form.get("em") or "")
    conv_key = f"tsns_mp_converting_{opp}"
    st.session_state.setdefault(conv_key, False)

    ui_common.alert(
        "info",
        "意向项目",
        "可点「变为 confirmed」按当前 EM 转化写库。"
        "项目资料、EM 更换、人员 Booking 等稍后开放。",
    )
    if not st.session_state[conv_key]:
        _, c_conv = st.columns(2)
        if c_conv.button(
            "变为 confirmed", type="primary", key=f"tsns_mp_to_conf_{opp}",
            use_container_width=True,
            disabled=not bool(db_em_no),
        ):
            st.session_state[conv_key] = True
            st.rerun()
        if not db_em_no:
            st.caption("本项目尚无 EM，暂无法转化；请联系管理员指定后再试。")
        return

    _render_convert_confirm_panel(
        opp, form, name_by_no=name_by_no, db_em_no=db_em_no, conv_key=conv_key,
    )


def _info_editor(proj):
    opp = st.session_state.tsns_mp_selected_opp
    if opp is None:
        return
    r = proj[proj["Opp_code"] == opp].iloc[0]

    from src.create_success import render_convert_success_flash
    render_convert_success_flash()
    # 旧版仅文案提示（无 TXT）；有新回执时已由上方面板展示
    legacy = st.session_state.pop("tsns_mp_conv_flash", None)
    if legacy and not st.session_state.get("tsns_mp_convert_flash"):
        st.success(legacy)

    st_s = _row_status(r)
    swap_locked = is_swap_locked(opp)
    # partner：inactive / 疑似换人只读；admin：可继续编辑（绝对选人/调整权）
    if (st_s == "inactive" or swap_locked) and not require_admin():
        if swap_locked:
            lock_why = "疑似换人"
            lock_detail = (
                f"{r['Engagement_Name']} · Opp {opp}：{config.SWAP_WINDOW_DAYS} 日内"
                "同时存在人员新增与取消，项目已整单锁定。"
                "不可改期、增删或改项目信息；管理员解锁后恢复。"
            )
        else:
            lock_why = "拒绝锁死"
            lock_detail = (
                f"{r['Engagement_Name']} · Opp {opp}：因抽签拒绝达上限已锁定。"
                "可查看，但不能修改；管理员解锁后恢复。"
            )
        ui_common.section_title("项目已锁定", f"status = {st_s or '—'} · {lock_why}")
        ui_common.alert("warning", f"{lock_why} · 待管理员解锁", lock_detail)
        st.markdown(
            f"- **Engagement**：{r['Engagement_Name']}\n"
            f"- **Opp. code**：{opp}\n"
            f"- **EP / EM**：{r.get('EP', '')} / {r.get('EM', '')}\n"
            f"- **Occupancy**：{r.get('occupancy_type', '')}\n"
            f"- **status**：{st_s or '—'}"
        )
        st.caption("请联系管理员在本页解锁。")
        _render_project_materials(opp, r)
        return
    if (st_s == "inactive" or swap_locked) and require_admin():
        why = "疑似换人" if swap_locked else "拒绝锁死 / inactive"
        ui_common.alert(
            "warning",
            f"锁定中 · {why}（管理员可直接编辑）",
            "Partner 仍被拦截。可在本页下方「解锁本项目」恢复对方编辑；您的增删不触发疑似换人锁。",
        )

    if st_s in ("cancelled", "finished", "expired"):
        ui_common.section_title("项目已终局", f"status = {st_s}")
        st.markdown(
            f"- **Engagement**：{r['Engagement_Name']}\n"
            f"- **Opp. code**：{opp}\n"
            f"- **Occupancy**：{r.get('occupancy_type', '')}\n"
            f"- **status**：{st_s}\n"
            f"- **actual_end_date**：{r.get('actual_end_date', '') or '—'}"
        )
        st.info(
            "终局项目须先「恢复项目」为进行中，才能编辑并下一步/保存。"
            "同 Opp 不可再新建，请在本页恢复后继续。"
        )
        _render_project_materials(opp, r)
        _render_restore_controls(opp, st_s)
        return

    if is_overdue_active(r) and not partner_confirm_only():
        ui_common.alert(
            "warning",
            "已到期",
            "当前日期已超过 project_end，status 仍为进行中（派生标记，未自动 finish）。"
            "可改结束日延期，或使用下方「提前结束 / 撤销」。",
        )

    form, ep_no0, em_no0, db_occ = _hydrate_mp_form(opp, r)

    # Partner：只读摘要 +（tentative 时）变为 confirmed；隐藏信息编辑 / 甘特 / 生命周期
    if partner_confirm_only():
        _partner_confirm_only_editor(opp, r, form, em_no0=em_no0, db_occ=db_occ)
        return

    ui_common.section_title("项目信息修改", "字段同新建 · 可编辑")
    c1, c2 = st.columns(2)
    form["name"] = c1.text_input("项目名称 Engagement Name *", value=form["name"], key=f"tsns_mp_name_{opp}")
    c2.text_input("Opp. code *", value=str(opp), disabled=True, help="主键一般不可改（UI 示意锁定）", key=f"tsns_mp_opp_{opp}")
    staff_df = load_staff_list().copy()
    staff_df["StaffNo"] = staff_df["StaffNo"].astype(str).str.strip()
    staff_df["Staff"] = staff_df["Staff"].astype(str).str.strip()
    name_by_no = dict(zip(staff_df["StaffNo"], staff_df["Staff"]))
    # 无工号时用姓名反查（历史行）；重名取第一个并提示
    if not form.get("ep_staff_no") and form.get("ep"):
        hit = staff_df[staff_df["Staff"] == str(form["ep"]).strip()]
        if len(hit) == 1:
            form["ep_staff_no"] = str(hit.iloc[0]["StaffNo"])
    if not form.get("em_staff_no") and form.get("em"):
        hit = staff_df[staff_df["Staff"] == str(form["em"]).strip()]
        if len(hit) == 1:
            form["em_staff_no"] = str(hit.iloc[0]["StaffNo"])

    from src.em_rules import list_ep_staff_nos

    ep_nos = list_ep_staff_nos(staff_df)
    cur_ep_no = (form.get("ep_staff_no") or "").strip()
    cur_em_no = (form.get("em_staff_no") or "").strip()
    # 库内原始 EM（勿用 cur_em 回填，否则新选 EM 会被当成「已在库」而跳过 seed）
    db_em_no = em_no0 or ""
    form["_db_em_staff_no"] = db_em_no
    if cur_ep_no and cur_ep_no not in ep_nos:
        ep_nos = [cur_ep_no] + ep_nos
    if not ep_nos:
        ep_nos = [cur_ep_no] if cur_ep_no else [""]

    def _fmt_ep(no, _m=name_by_no):
        return (_m.get(no, no) if no else "（空）")

    form["ep_staff_no"] = st.selectbox(
        "EP *", ep_nos, index=_idx(ep_nos, cur_ep_no),
        format_func=_fmt_ep, key=f"tsns_mp_ep_no_{opp}",
        help="仅 Partner / Director（P、E）；列表按名排序，展示姓名。",
    )
    form["ep"] = name_by_no.get(form["ep_staff_no"], form.get("ep") or "")

    from src.budget import budget_input_label, to_ex_tax_budget

    # 同一行：手填 | 含税 | 入库不含税（只读自动算）
    tax_key = f"tsns_mp_budget_tax_{opp}"
    if tax_key not in st.session_state:
        st.session_state[tax_key] = False
    tax_inclusive = bool(st.session_state.get(tax_key, False))
    c_in, c_tax, c_ex = st.columns([1.4, 0.55, 1.4])
    raw_budget = ui_common.money_input(
        budget_input_label(tax_inclusive=tax_inclusive),
        key=f"tsns_mp_budget_{opp}",
        value=float(form["budget"]),
        container=c_in,
    )
    c_tax.markdown(
        "<div style='height:1.9rem;min-height:1.9rem;margin:0;padding:0'></div>",
        unsafe_allow_html=True,
    )
    tax_inclusive = c_tax.checkbox(
        "含税",
        key=tax_key,
        help="勾选后按 录入额÷1.06 得到入库不含税预算（库内只存不含税）。",
    )
    ex_tax = to_ex_tax_budget(raw_budget, tax_inclusive=tax_inclusive)
    form["budget"] = ex_tax
    form["budget_tax_inclusive"] = bool(tax_inclusive)
    try:
        _raw = float(raw_budget or 0)
    except (TypeError, ValueError):
        _raw = 0.0
    form["budget_gross"] = (_raw if tax_inclusive and _raw > 0 else None)
    ex_key = f"tsns_mp_budget_ex_{opp}"
    st.session_state[ex_key] = ui_common.fmt_money(ex_tax) if ex_tax > 0 else ""
    c_ex.text_input(
        "入库不含税预算（CNY）",
        key=ex_key,
        disabled=True,
        help="自动计算：含税则÷1.06，否则等于左侧录入；写库用此值。",
    )

    c2, c3 = st.columns(2)
    form["frr"] = c2.number_input(
        "FRR *", min_value=0.0, max_value=1.0, value=float(form["frr"]), step=0.01, key=f"tsns_mp_frr_{opp}",
    )
    # 与新建 Opp 提示同款：字段下即时红字，不拦截提交
    if float(form.get("frr") or 0) < 0.2:
        c2.caption(":red[FRR过低，已记录，需通过Elaine审批]")
    occ_ro_key = f"tsns_mp_occ_ro_{opp}"
    # 只读 text_input 有 key 时 value 只初始化一次；库中 occupancy 变了必须同步
    if st.session_state.get(occ_ro_key) != db_occ:
        st.session_state[occ_ro_key] = db_occ
    c3.text_input(
        "Engagement Status",
        value=db_occ,
        disabled=True,
        help="仅允许 tentative→confirmed（下方按钮）；confirmed 不可改回 tentative",
        key=occ_ro_key,
    )
    c1, c2 = st.columns(2)
    begin_kw: dict = {}
    if not require_admin():
        _begin_max = partner_begin_max()
        # 已有开始日若晚于窗口：允许保留当前值，但不可再往后延
        _cur_b = form.get("begin")
        if isinstance(_cur_b, date) and _cur_b > _begin_max:
            begin_kw["max_value"] = _cur_b
        else:
            begin_kw["max_value"] = _begin_max
    form["begin"] = c1.date_input(
        "项目开始日期 *",
        value=form["begin"],
        key=f"tsns_mp_begin_{opp}",
        **begin_kw,
    )
    form["end"] = c2.date_input("项目结束日期 *", value=form["end"], key=f"tsns_mp_end_{opp}")
    c1, c2, c3 = st.columns(3)
    form["sector"] = c1.selectbox(
        "Sector *", enums.SECTORS, index=_idx(enums.SECTORS, form["sector"]), key=f"tsns_mp_sector_{opp}",
    )
    form["client"] = c2.selectbox(
        "Client Type *", enums.CLIENT_TYPES, index=_idx(enums.CLIENT_TYPES, form["client"]), key=f"tsns_mp_client_{opp}",
    )
    form["direction"] = c3.selectbox(
        "Project Direction *", enums.PROJECT_DIRECTIONS,
        index=_idx(enums.PROJECT_DIRECTIONS, form["direction"]), key=f"tsns_mp_direction_{opp}",
    )

    _render_project_materials(opp, r, allow_append=(db_occ == "confirmed"))

    # —— 转化 / 解锁 / 终局 / 人员（EM + 甘特）——
    conv_key = f"tsns_mp_converting_{opp}"
    st.session_state.setdefault(conv_key, False)
    _render_unlock_controls(opp)
    _render_lifecycle_controls(opp, form)

    if db_occ == "tentative":
        ui_common.alert(
            "info",
            "意向项目",
            "可编辑人员 Booking。"
            + (
                "管理员可见真实姓名/工号；合伙人仅见 ***。"
                if require_admin()
                else "合伙人视图下姓名与 StaffNo 脱敏为 ***。"
            )
            + "补位失败留下的空坑可在此新增抽签；点「变为 confirmed」进入转化确认时不展示甘特。",
        )
        if not st.session_state[conv_key]:
            # 与「取消项目」同宽、同右半列位置
            _, c_conv = st.columns(2)
            if c_conv.button(
                "变为 confirmed", type="primary", key=f"tsns_mp_to_conf_{opp}",
                use_container_width=True,
            ):
                st.session_state[conv_key] = True
                st.rerun()
            _render_em_assign_block(
                opp, form, name_by_no=name_by_no, db_em_no=db_em_no, db_occ=db_occ,
            )
            staffing(opp, form)
            return

        # 转化确认区：先指定/确认 EM，再转化；不展示甘特
        _render_em_assign_block(
            opp, form, name_by_no=name_by_no, db_em_no=db_em_no, db_occ=db_occ,
        )
        _render_convert_confirm_panel(
            opp, form, name_by_no=name_by_no, db_em_no=db_em_no, conv_key=conv_key,
        )
        return

    if db_occ == "confirmed":
        _render_backfill_retry(opp, form, role_label="Admin")

    _render_em_assign_block(
        opp, form, name_by_no=name_by_no, db_em_no=db_em_no, db_occ=db_occ,
    )
    staffing(opp, form)
