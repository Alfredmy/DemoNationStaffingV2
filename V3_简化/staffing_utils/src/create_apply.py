"""Partner 简化 · 人员预定申请：抽签（脱敏）+ 提交写库。Admin 不走此模块。"""
from __future__ import annotations

from datetime import timedelta

import pandas as pd
import streamlit as st

from src import ui_common
from src.auth import current_account, current_role
from src.capacity import check_capacity, is_hard_blocked
from src.data_loader import clear_data_cache, load_all, normalize_staff_no
from src.data_writer import now_stamp
from src.lifecycle import allocate_opp_for_create, resolve_opp_for_create
from src.lottery import draw_for_slot, log_draw, pool_rank_label, save_upload_files
from src.write_errors import WriteConflictError
from src.write_gateway import write_staffing_bundle


def _slot_pct(s) -> int:
    from src.booking_segments import norm_segments
    segs = norm_segments(s)
    if segs:
        return int(segs[0][2])
    try:
        p = int(float(s.get("allocation_pct") or 100))
    except (TypeError, ValueError):
        p = 100
    return p if p in (50, 100) else 100


def _slot_segs(s):
    from src.booking_segments import norm_segments
    segs = norm_segments(s)
    if segs:
        return segs
    b, e = s.get("begin"), s.get("end")
    if b and e:
        return [(b, e, _slot_pct(s))]
    return []


def _taken_staff(picks: dict, except_idx: int | None = None) -> set[str]:
    out: set[str] = set()
    for i, no in (picks or {}).items():
        if except_idx is not None and int(i) == int(except_idx):
            continue
        sn = normalize_staff_no(no)
        if sn:
            out.add(sn)
    return out


def step_apply() -> None:
    """Partner Step 3：自动抽签（脱敏）→ 提交申请。confirmed 时另展示已指定 EM。"""
    f = st.session_state.tsns_cp_form
    occ = (f.get("occupancy_type") or "").strip().lower()
    em_no = str(f.get("em_staff_no") or "").strip()
    ui_common.step_heading("Step 3 · 抽签匹配与提交申请")
    ui_common.alert(
        "info",
        "申请规则",
        "系统按员工条件自动抽签；本页仅展示脱敏结果（不显示姓名/工号）。"
        "预算初校验已通过后才进入本页。确认后点击「提交申请」写入数据库；"
        "产能不足或按实抽人选复算超预算将拦截；若写库时人选已被占用，请重抽。",
    )
    # 至少一人：无员工时须有 EM
    if not (st.session_state.get("tsns_cp_slots") or []) and not em_no:
        st.warning("无团队成员时必须指定 EM，请返回上一步选择。")

    raw_opp = str(f.get("opp_code") or "").strip()
    mode, _msg = resolve_opp_for_create(raw_opp, partner=True)
    opp_blocked = mode == "block"
    if opp_blocked:
        ui_common.flag_opp_duplicate_dialog(raw_opp, partner=True)
    st.session_state["tsns_cp_alloc_opp"] = raw_opp

    picks = st.session_state.setdefault("tsns_cp_picks", {})
    ranks = st.session_state.setdefault("tsns_cp_pick_ranks", {})
    dates = st.session_state.setdefault("tsns_cp_dates", {})
    slots = st.session_state.tsns_cp_slots or []
    all_ok = True
    draw_fail: set[int] = set(st.session_state.get("tsns_cp_draw_fail") or [])

    if not slots:
        ui_common.alert(
            "info",
            "仅 EM 项目",
            "本申请无团队成员，将只写入项目与 EM 占用；无需抽签。",
        )

    from src.booking_segments import fmt_segments_span

    # 一次跑完所有未匹配坑位，禁止每坑 st.rerun（多坑不再连闪）
    pending = [idx for idx, _s in enumerate(slots) if not picks.get(idx) and idx not in draw_fail]
    if pending:
        with st.spinner(f"正在匹配员工（{len(pending)} 个需求）…"):
            opp_for_log = str(st.session_state.get("tsns_cp_alloc_opp") or raw_opp)
            for idx in pending:
                s = slots[idx]
                segs0 = _slot_segs(s)
                pct = max((p for _, _, p in segs0), default=_slot_pct(s))
                db = min((b for b, _, _ in segs0), default=s.get("begin"))
                de = max((e for _, e, _ in segs0), default=s.get("end"))
                dates[idx] = (db, de)
                taken = _taken_staff(picks, except_idx=idx)
                if em_no:
                    taken.add(em_no)
                hit, pool = draw_for_slot(
                    s["grade"], s.get("office"), db, de,
                    f.get("sectors") or [], f.get("directions") or [], f.get("client_types") or [],
                    occupancy_type=occ, required_pct=pct,
                    exclude_staff=taken,
                    segments=segs0,
                )
                if hit is None or pool.empty:
                    draw_fail.add(idx)
                    all_ok = False
                    continue
                hit_no = normalize_staff_no(hit["StaffNo"])
                log_draw(
                    opp_code=opp_for_log,
                    slot_idx=idx,
                    staff_no=hit_no,
                    staff_name=str(hit.get("Staff") or ""),
                    operator=current_account(),
                    role=current_role(),
                    grade=str(s.get("grade") or ""),
                )
                picks[idx] = hit_no
                ranks[idx] = pool_rank_label(hit_no, pool)
                draw_fail.discard(idx)
        st.session_state["tsns_cp_draw_fail"] = sorted(draw_fail)

    for idx, s in enumerate(slots):
        with st.container(border=True):
            offs = s.get("office") or []
            off_label = offs if isinstance(offs, str) else ("、".join(offs) if offs else "不限办公室")
            segs0 = _slot_segs(s)
            db = min((b for b, _, _ in segs0), default=s.get("begin"))
            de = max((e for _, e, _ in segs0), default=s.get("end"))
            dates[idx] = (db, de)
            st.markdown(
                f"<div style='font-size:0.95rem;font-weight:700;color:#11233b;"
                f"line-height:1.35;margin:0.15rem 0 0.35rem'>"
                f"员工 #{idx + 1} · Grade {s['grade']} · {off_label} · "
                f"{fmt_segments_span(s)}</div>",
                unsafe_allow_html=True,
            )
            st.caption(
                f"Booking 档期（来自项目信息，本步不可改）：{fmt_segments_span(s)}"
            )
            if picks.get(idx):
                st.markdown(
                    "<div style='font-size:0.8rem;color:#1b5e20;background:#e8f5e9;"
                    "border:1px solid #c8e6c9;border-radius:8px;padding:0.45rem 0.75rem;"
                    "margin:0.2rem 0 0.35rem'>员工匹配成功</div>",
                    unsafe_allow_html=True,
                )
            else:
                all_ok = False
                st.warning("当前条件下无人可选。请返回上一步调整 Grade / Location / 档期 / 占用%。")

    n_slots = len(slots)
    n_picks = sum(1 for i in range(n_slots) if picks.get(i))
    # 至少一人：有 EM 或全部员工已匹配；禁止双空
    at_least_one = bool(em_no) or (n_slots > 0 and n_picks == n_slots)
    slots_ok = (n_picks == n_slots) and all_ok

    # 预算：Partner / Admin 同一套公式与拦截（工作日按个人日历，与写盘一致）
    from src.budget import budget_ok, holidays_from_calendar, slot_cost, workdays_for_staff
    from src.booking_segments import em_segs, ensure_em_segs

    holidays = holidays_from_calendar()
    frr = float(f.get("frr") or 0)
    budget = float(f.get("budget") or 0)
    total_cost = 0.0
    ensure_em_segs(f)
    segs_em = em_segs(f)
    data_all = load_all()
    staff_df = data_all["staff"]
    cal_for_bud = data_all["calendar"]
    if em_no and segs_em:
        hit_em = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == normalize_staff_no(em_no)]
        if not hit_em.empty:
            er = hit_em.iloc[0]
            g = str(er.get("Grade") or "")
            from src.data_loader import derive_cn_hk
            cn = derive_cn_hk(er.get("Location"))
            em_sn = normalize_staff_no(em_no)
            for eb, ee, em_pct in segs_em:
                wd_i = workdays_for_staff(em_sn, eb, ee, cal=cal_for_bud)
                total_cost += slot_cost(
                    g, cn, eb, ee, frr, holidays, allocation_pct=em_pct, workdays=wd_i,
                )
    for idx, s in enumerate(slots):
        no = picks.get(idx)
        if not no:
            continue
        hit = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == normalize_staff_no(no)]
        if hit.empty:
            continue
        rec = hit.iloc[0]
        g = str(rec.get("Grade") or s.get("grade") or "")
        from src.data_loader import derive_cn_hk
        cn = derive_cn_hk(rec.get("Location"))
        sn = normalize_staff_no(no)
        for b0, e0, pct in _slot_segs(s):
            wd_i = workdays_for_staff(sn, b0, e0, cal=cal_for_bud)
            total_cost += slot_cost(
                g, cn, b0, e0, frr, holidays, allocation_pct=pct, workdays=wd_i,
            )
    remain = budget - total_cost
    bud_ok = budget_ok(total_cost, budget)
    st.session_state["tsns_cp_budget_ok"] = bud_ok
    st.session_state["tsns_cp_budget_total"] = total_cost
    st.session_state["tsns_cp_apply_ready"] = bool(
        at_least_one and slots_ok and bud_ok and not opp_blocked
    )

    # 全部匹配成功后、提交前：人选确认 + 项目确认
    # confirmed / tentative 一律：仅 EM 全量；Member 姓名/工号打码（防抽签后换人）
    if at_least_one and slots_ok:
        from src.create_success import collect_people_rows, render_info_confirm_panel

        em_name, em_grade = "", str(f.get("em_grade") or "")
        if em_no:
            hit_em = staff_df[
                staff_df["StaffNo"].map(normalize_staff_no) == normalize_staff_no(em_no)
            ]
            if not hit_em.empty:
                em_name = str(hit_em.iloc[0].get("Staff") or "")
                if not em_grade:
                    em_grade = str(hit_em.iloc[0].get("Grade") or "")
        people_rows = collect_people_rows(
            em_no=em_no,
            em_name=em_name,
            em_grade=em_grade,
            slots=slots,
            picks_map=picks,
            ranks_map=ranks,
            staff_df=staff_df,
            form=f,
        )
        render_info_confirm_panel(
            people_rows=people_rows,
            form=f,
            occ=occ,
            include_rank=False,
            mask_members=True,
            show_mask_hint=True,
        )
        # 预算提示放在确认框下方
        if bud_ok:
            ui_common.alert(
                "success", "预算校验通过",
                f"精确总成本 ¥ {total_cost:,.0f} ≤ 预算 ¥ {budget:,.0f}（剩余 ¥ {remain:,.0f}）。",
            )
        else:
            ui_common.alert(
                "warning", "预算不足",
                f"精确总成本 ¥ {total_cost:,.0f} 超出预算 ¥ {-remain:,.0f}。"
                "请返回调整员工/档期/预算后再提交。",
            )

    if st.session_state.get("tsns_cp_apply_err"):
        st.error(st.session_state.pop("tsns_cp_apply_err"))

    from src.create_guard import (
        BUSY_MSG,
        finish_write,
        is_write_busy,
        pending_write_kind,
        request_write,
        show_busy_banner,
    )

    st.divider()
    busy = is_write_busy()
    ready = bool(st.session_state.get("tsns_cp_apply_ready"))
    if st.button(
        "提交申请",
        type="primary",
        disabled=(not ready) or busy,
        use_container_width=True,
        key="tsns_cp_submit_apply",
    ):
        request_write("apply")
        st.rerun()

    if pending_write_kind() == "apply":
        show_busy_banner()
        succeeded = False
        ok, msg = False, ""
        with st.spinner(BUSY_MSG):
            try:
                ok, msg = do_create_apply()
                succeeded = True
            finally:
                if not succeeded:
                    finish_write()
        if succeeded:
            finish_write()
            if ok:
                from pages.create_project import reset_create_session
                reset_create_session()  # 保留 tsns_cp_success_flash；清表单避免下一单串数据
                st.session_state.tsns_cp_step = 4  # Partner 第 4 步「申请回执」
                st.rerun()
            st.session_state["tsns_cp_apply_err"] = msg
            st.rerun()


def do_create_apply() -> tuple[bool, str]:
    """Partner 写库。竞态产能失败 → 清 picks 要求重抽。"""
    f = st.session_state.tsns_cp_form
    slots = st.session_state.tsns_cp_slots
    picks_map = st.session_state.get("tsns_cp_picks") or {}
    dates = st.session_state.get("tsns_cp_dates") or {}

    if not st.session_state.get("tsns_cp_budget_ok"):
        return False, "预算未通过，已阻止提交。请返回调整人员档期或预算。"

    occ = (f.get("occupancy_type") or "").strip().lower()
    if occ not in ("tentative", "confirmed"):
        return False, "请先选择 Occupancy Type（tentative / confirmed）。"

    raw_opp = str(f.get("opp_code") or "").strip()
    opp_num, err = allocate_opp_for_create(raw_opp, partner=True)
    if not opp_num:
        if err:
            from src.lifecycle import OPP_FORMAT_MSG
            if err != OPP_FORMAT_MSG:
                ui_common.flag_opp_duplicate_dialog(raw_opp, partner=True)
            return False, err
        return False, "Opp. code 无效。"

    slots = slots or []
    pick_list = [picks_map.get(i) for i in range(len(slots))]
    if any(not p for p in pick_list):
        return False, "尚有员工未匹配成功，请完成抽签后再提交。"
    dups = sorted({n for n in pick_list if pick_list.count(n) > 1})
    if dups:
        return False, "成员清单存在重复匹配，请返回调整员工条件后重抽。"

    # 至少一人：无 Member ⇒ EM 必填；有 EM ⇒ 允许 0 员工；有 Member ⇒ EM 可空
    from src.data_loader import normalize_staff_no
    em_no = normalize_staff_no(f.get("em_staff_no"))
    if not em_no and not slots:
        return False, "无团队成员时必须指定 EM（或至少添加 1 名员工）。"
    if em_no and em_no in {normalize_staff_no(p) for p in pick_list if p}:
        return False, f"EM（{em_no}）不可同时占用 Member 员工，请调整。"
    from src.booking_segments import em_segs, ensure_em_segs
    ensure_em_segs(f)
    segs_em = em_segs(f)

    clear_data_cache()
    staff_df = load_all()["staff"]
    cal = load_all()["calendar"].copy()
    # holidays=None：假日按每人日历 weekend/holiday（is_hard_blocked）

    for idx, s in enumerate(slots):
        no = picks_map.get(idx)
        for db, de, pct in _slot_segs(s):
            cap = check_capacity(str(no), db, de, occ, pct, cal=cal, holidays=None)
            if not cap.ok:
                st.session_state["tsns_cp_picks"] = {}
                st.session_state["tsns_cp_pick_ranks"] = {}
                st.session_state["tsns_cp_apply_ready"] = False
                reason = cap.reasons[0] if cap.reasons else "区间内不可订"
                return False, (
                    f"抽签失败（写库前产能校验未通过）：员工 #{idx + 1} · {pct}% · {reason}。"
                    "请重新抽签。"
                )

    # EM：先解析人员，再按段验产能；禁止写 PL 后再失败留下孤儿行
    em_rec = None
    if em_no:
        hit_em = staff_df[staff_df["StaffNo"].astype(str) == em_no]
        if hit_em.empty:
            return False, f"未找到 EM 工号 {em_no}。"
        em_rec = hit_em.iloc[0]
        f["em"] = str(em_rec.get("Staff") or f.get("em") or "")
        if not segs_em:
            return False, "EM 缺少有效 Booking 档期。"
        for eb, ee, em_pct in segs_em:
            em_cap = check_capacity(
                em_no, eb, ee, occ, em_pct, cal=cal, holidays=None, for_em=True,
            )
            if not em_cap.ok:
                reason = em_cap.reasons[0] if em_cap.reasons else "区间内不可订"
                return False, f"提交失败：EM {em_no} 产能不足（{reason}）。请返回更换 EM 或调整日期。"
    else:
        f["em"] = ""

    who = current_account() or ""
    material = ""
    uploads = st.session_state.get("tsns_cp_uploads") or []
    if uploads:
        rels = save_upload_files(
            opp_num,
            f.get("name") or "",
            [(item.get("name") or "file", item.get("bytes") or b"") for item in uploads],
        )
        material = ";".join(rels)

    new_cal, new_exp = [], []
    stamp = now_stamp()
    member_bits: list[str] = []
    member_nos: list[str] = []

    def _append_cal_span(rec, no, db, de, pct):
        office = str(rec.get("Location") or rec.get("office") or "")
        cur = db
        while cur and de and cur <= de:
            if not is_hard_blocked(cal, no, cur):
                new_cal.append({
                    "staff_name": rec["Staff"], "StaffNo": no, "work_date": pd.Timestamp(cur),
                    "day_type": "workday", "occupancy_type": occ,
                    "occupancy_ref": f["name"], "Opp_code": opp_num,
                    "allocation_pct": pct, "is_bookable": False, "last_updated": stamp,
                    "office": office,
                })
            cur += timedelta(days=1)

    # EM 日历占用（独立于员工，按段写）；tentative 无 EM 整块跳过
    if em_rec is not None:
        for eb, ee, em_pct in segs_em:
            _append_cal_span(em_rec, em_no, eb, ee, em_pct)

    for idx, s in enumerate(slots):
        no = normalize_staff_no(picks_map.get(idx))
        rec = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == no]
        if rec.empty or not no:
            return False, f"未找到成员工号 {no}，请重新抽签。"
        rec = rec.iloc[0]
        for db, de, pct in _slot_segs(s):
            _append_cal_span(rec, no, db, de, pct)
        member_bits.append(f"{rec['Staff']}({no})")
        member_nos.append(no)
        if occ == "confirmed":
            role = "EM" if no == em_no else "Member"
            new_exp.append({
                "Staff": rec["Staff"], "StaffNo": no, "Project_Role": role,
                "Engagement name": f["name"], "Opp_code": opp_num,
                "EP": f.get("ep") or "", "EM": f.get("em") or "",
                "Project_direction": f["direction"], "Client_type": f["client_type"],
                "Sector": f["sector"],
            })

    # confirmed：EM 若不在员工 picks 中，单独写入经历
    if occ == "confirmed" and em_no and em_no not in {normalize_staff_no(r["StaffNo"]) for r in new_exp}:
        new_exp.insert(0, {
            "Staff": em_rec["Staff"], "StaffNo": em_no, "Project_Role": "EM",
            "Engagement name": f["name"], "Opp_code": opp_num,
            "EP": f.get("ep") or "", "EM": f.get("em") or "",
            "Project_direction": f["direction"], "Client_type": f["client_type"],
            "Sector": f["sector"],
        })

    if (em_no or member_nos) and not new_cal:
        return False, "区间内无可用工作日可写（均为周末/该人假日），请调整日期后重试。"

    new_row = {
        "Opp_code": opp_num,
        "FRR": float(f["frr"]) if f.get("frr") is not None else 0.2,
        "Engagement_Name": f["name"],
        "EP": f.get("ep") or "",
        "EM": f.get("em") or "",
        "EP_StaffNo": f.get("ep_staff_no") or "",
        "EM_StaffNo": em_no,
        "Project_direction": f["direction"],
        "Client_type": f["client_type"],
        "Sector": f["sector"],
        "project_begin": f["begin"].strftime("%d/%m/%Y"),
        "project_end": f["end"].strftime("%d/%m/%Y"),
        "budget": float(f["budget"]) if f.get("budget") is not None else 200000.0,
        "occupancy_type": occ,
        "status": "in_progress",
        "material_path": material,
        "actual_end_date": "",
        "created_by": who,
        "updated_by": who,
        "row_version": 1,
    }

    em_bit = f"EM {em_rec['Staff']}({em_no})" if em_rec is not None else ""
    member_txt = "、".join(member_bits)
    if em_bit and member_txt:
        people_txt = f"{em_bit} · {member_txt}"
    elif em_bit or member_txt:
        people_txt = em_bit or member_txt
    else:
        people_txt = "（无成员）"
    nos_txt = ",".join(([em_no] if em_no else []) + member_nos)

    cal_delta = pd.DataFrame(new_cal) if new_cal else None
    exp_delta = (
        pd.DataFrame(new_exp) if (new_exp and occ == "confirmed") else None
    )

    try:
        write_staffing_bundle(
            project_list=pd.DataFrame([new_row]),
            staff_calendar=cal_delta,
            project_experience=exp_delta,
            touched_opps=[str(opp_num)],
            expected_versions=None,  # 新建：库内已有同 Opp → stale
            capacity_check=True,
            log={
                "operator": who,
                "role": current_role() or "",
                "source": "ui",
                "action_type": "create",
                "opp_code": opp_num,
                "staff_no": nos_txt,
                "target_table": "project_list",
                "target_key": opp_num,
                "summary": f"人员预定申请 · {f['name']} · {occ} · {people_txt}",
                "level": "P1",
            },
        )
    except WriteConflictError as e:
        if e.kind == WriteConflictError.CAPACITY:
            st.session_state["tsns_cp_picks"] = {}
            st.session_state["tsns_cp_pick_ranks"] = {}
            st.session_state["tsns_cp_apply_ready"] = False
        return False, e.ui_message()

    # 真实占用优先：confirmed 全员；tentative 仅 EM（补位另事务，后续可并入 bundle）
    if occ == "confirmed" and (em_no or member_nos):
        rel_nos = list(dict.fromkeys(([em_no] if em_no else []) + member_nos))
        from src.convert import release_tentatives_for_confirmed_staff
        release_tentatives_for_confirmed_staff(
            rel_nos, exclude_opp=opp_num, trigger="confirmed",
        )
    elif occ == "tentative" and em_no:
        from src.convert import release_tentatives_for_confirmed_staff
        release_tentatives_for_confirmed_staff(
            [em_no], exclude_opp=opp_num, trigger="tentative_em",
        )

    clear_data_cache()
    # 全部写库成功后再记成功页 / confirmation，避免日历失败仍发回执
    from src.create_success import collect_people_rows, record_apply_success
    em_grade = ""
    if em_rec is not None:
        em_grade = str(em_rec.get("Grade") or "")
    people_rows = collect_people_rows(
        em_no=em_no,
        em_name=str(em_rec.get("Staff") or "") if em_rec is not None else "",
        em_grade=em_grade,
        slots=slots,
        picks_map=picks_map,
        ranks_map=st.session_state.get("tsns_cp_pick_ranks") or {},
        staff_df=staff_df,
        form=f,
    )
    record_apply_success(
        opp_code=opp_num,
        occupancy_type=occ,
        project_name=str(f.get("name") or ""),
        people_rows=people_rows,
        staff_nos=nos_txt,
        form=f,
        slots=slots,
    )
    return True, f"申请提交成功（Opp {opp_num}）。"
