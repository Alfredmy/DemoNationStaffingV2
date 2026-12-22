"""新建项目 · Step 2/3/4 与写入逻辑。"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import streamlit as st

from src import config, ui_common
from src.auth import current_account, current_role, require_admin
from src.budget import budget_ok, holidays_from_calendar, lookup_hourly_rate_cny, slot_cost, workdays_between
from src.capacity import check_capacity
from src.data_loader import load_all, load_project_list
from src.data_writer import now_stamp
from src.lottery import (
    draw_allowed,
    draw_for_slot,
    is_slot_locked,
    log_draw,
    log_reject,
    opp_is_reject_locked,
    save_upload_files,
)
from src.write_gateway import write_project_experience, write_project_list, write_staff_calendar


def _slot_pct(s) -> int:
    try:
        p = int(float(s.get("allocation_pct") or 100))
    except (TypeError, ValueError):
        p = 100
    return p if p in (50, 100) else 100


def step2():
    ui_common.step_heading("Step 2 · 预算初步校验")
    f, slots = st.session_state.tsns_cp_form, st.session_state.tsns_cp_slots
    holidays = holidays_from_calendar()
    rows, total = [], 0.0
    # EM 单独一行（不进坑位表）
    em_grade = str(f.get("em_grade") or "")
    if not em_grade and f.get("em_staff_no"):
        hit = load_all()["staff"]
        hit = hit[hit["StaffNo"].astype(str) == str(f["em_staff_no"])]
        if not hit.empty:
            em_grade = str(hit.iloc[0].get("Grade") or "")
            f["em_grade"] = em_grade
    if f.get("em_staff_no") and em_grade:
        eb = f.get("em_begin") or f.get("begin")
        ee = f.get("em_end") or f.get("end")
        try:
            em_pct = int(float(f.get("em_pct") or 100))
        except (TypeError, ValueError):
            em_pct = 100
        if em_pct not in (50, 100):
            em_pct = 100
        wd = workdays_between(eb, ee, holidays)
        rate = lookup_hourly_rate_cny(em_grade, "CN")
        cost = slot_cost(em_grade, "CN", eb, ee, f["frr"], holidays, allocation_pct=em_pct)
        total += cost
        rows.append({
            "坑位": "EM", "Grade": em_grade, "占用%": em_pct, "CN_HK 假设": "CN",
            "工作日": wd, "工时": wd * 8, "费率(CNY/h)": round(rate), "坑位成本": round(cost),
        })
    for idx, s in enumerate(slots):
        pct = _slot_pct(s)
        wd = workdays_between(s["begin"], s["end"], holidays)
        rate = lookup_hourly_rate_cny(s["grade"], "CN")
        cost = slot_cost(s["grade"], "CN", s["begin"], s["end"], f["frr"], holidays, allocation_pct=pct)
        total += cost
        rows.append({"坑位": f"#{idx + 1}", "Grade": s["grade"], "占用%": pct, "CN_HK 假设": "CN",
                     "工作日": wd, "工时": wd * 8, "费率(CNY/h)": round(rate), "坑位成本": round(cost)})
    remain = float(f["budget"]) - total
    ok = budget_ok(total, float(f["budget"]))
    if ok:
        ui_common.alert("success", "预算校验通过", "估算总成本未超过项目预算，可进入智能推荐。")
    else:
        ui_common.alert("danger", "预算不足，请调整 staffing 的数量", "估算总成本超出预算，请返回 Step 1 减少坑位或缩短 Booking 日期。")
    n_bits = len(slots) + (1 if f.get("em_staff_no") and em_grade else 0)
    ui_common.metrics(
        [{"label": "项目预算", "value": f"¥ {f['budget']:,.0f}", "sub": f"CNY · FRR = {f['frr']}"},
         {"label": "估算总成本", "value": f"¥ {total:,.0f}", "sub": f"EM + {len(slots)} 个坑位 · 共 {n_bits} 行"},
         {"label": "剩余预算", "value": f"¥ {remain:,.0f}", "sub": "预算 − 估算成本"}],
        over_idx=set() if ok else {1, 2})
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption("成本 = 费率 × (工作日 × 8) × FRR × (占用%/100)；含 EM 指定行；HK 按 1 HKD = 0.92 CNY。")
    st.session_state.tsns_cp_budget_ok = ok


def _taken_staff(picks: dict, draws: dict, *, except_idx: int | None = None) -> set[str]:
    """已接受 + 其他坑位待确认抽签结果 + 已指定 EM，均需排除（防同人占多坑）。"""
    taken: set[str] = set()
    em_no = str((st.session_state.get("tsns_cp_form") or {}).get("em_staff_no") or "").strip()
    if em_no:
        taken.add(em_no)
    for i, no in picks.items():
        if except_idx is not None and i == except_idx:
            continue
        if no:
            taken.add(str(no))
    for i, d in draws.items():
        if except_idx is not None and i == except_idx:
            continue
        if d and d.get("StaffNo"):
            taken.add(str(d["StaffNo"]))
    return taken


def _staff_label(staff_no: str) -> str:
    staff_df = load_all()["staff"]
    hit = staff_df[staff_df["StaffNo"].astype(str) == str(staff_no)]
    if hit.empty:
        return str(staff_no)
    r = hit.iloc[0]
    zh = r.get("Chinese", "") or ""
    return f"{r['Staff']} / {zh}".rstrip(" /") + f" · {staff_no}"


def _draw_hit_dict(hit: pd.Series) -> dict:
    return {
        "StaffNo": str(hit["StaffNo"]),
        "Staff": str(hit.get("Staff") or ""),
        "Chinese": str(hit.get("Chinese") or ""),
        "Grade": str(hit.get("Grade") or ""),
        "Location": str(hit.get("Location") or ""),
        "score": hit.get("score"),
    }


def step3():
    f = st.session_state.tsns_cp_form
    occ = (f.get("occupancy_type") or "confirmed").strip().lower()
    is_tent = occ == "tentative"
    mask_id = is_tent and (not require_admin())

    if is_tent:
        ui_common.step_heading("Step 3 · 意向项目 · 自动抽签定人")
        ui_common.alert(
            "info",
            "意向规则",
            (
                "系统自动匹配人选；管理员可见姓名/工号，合伙人仅见「员工匹配成功」。"
                if require_admin()
                else "系统自动匹配人选，页面不显示具体姓名/工号（仅提示「员工匹配成功」）；"
            )
            + "也不需接受/拒绝。无人可选时请放宽条件后重试。",
        )
    else:
        ui_common.step_heading("Step 3 · 加权抽签选人")
        ui_common.alert(
            "info",
            "抽签规则",
            f"候选按得分加权：w=√max(score,2) 轮盘抽 1 人；每坑位仅一次抽签，只能接受或拒绝。"
            f"抽签即时落盘：刷新换会话后不可重抽。拒绝 {config.MAX_REJECT} 次即锁死。"
            "解锁仅管理员在「修改项目 → 按 Opp 解锁」（含未创建 Opp）。",
        )

    picks, dates = st.session_state.tsns_cp_picks, st.session_state.tsns_cp_dates
    draws = st.session_state.setdefault("tsns_cp_draws", {})
    slots = st.session_state.tsns_cp_slots
    opp = str(f.get("opp_code") or "").strip()
    if opp.isdigit():
        opp = str(int(opp))

    for idx, s in enumerate(slots):
        with st.container(border=True):
            offs = s.get("office") or []
            if isinstance(offs, str):
                off_label = offs or "不限办公室"
            else:
                off_label = "、".join(offs) if offs else "不限办公室"
            pct = _slot_pct(s)
            st.markdown(
                f"#### 坑位 #{idx + 1} · Grade {s['grade']} · {off_label} · {pct}% · "
                f"{s['begin'].strftime('%d/%m')} – {s['end'].strftime('%d/%m')}"
            )

            db, de = dates.get(idx, (s["begin"], s["end"]))
            c1, c2 = st.columns(2)
            db = c1.date_input(f"Booking 开始 #{idx + 1}", value=db, key=f"tsns_cp_db{idx}")
            de = c2.date_input(f"Booking 结束 #{idx + 1}", value=de, key=f"tsns_cp_de{idx}")
            dates[idx] = (db, de)

            if not opp:
                st.warning("请先在 Step 1 填写 Opp. code（拒绝/锁死按 Opp+坑位计数）。")
                continue

            # confirmed 才有拒绝锁死；tentative 无拒绝
            if (not is_tent) and is_slot_locked(opp, idx):
                st.error(f"本坑位已拒绝满 {config.MAX_REJECT} 次，已锁死。")
                picks.pop(idx, None)
                draws.pop(idx, None)
                st.caption("请管理员在「修改项目 → 按 Opp 解锁」处理（无需项目已创建）。")
                continue

            # —— tentative：静默自动定人（同样写 draw 占用，防刷新重抽）——
            if is_tent:
                if picks.get(idx):
                    if mask_id:
                        st.success("员工匹配成功")
                    else:
                        st.success(f"已匹配：{_staff_label(str(picks[idx]))}")
                    continue
                ok_draw, why = draw_allowed(opp, idx)
                if not ok_draw:
                    st.error(why)
                    continue
                taken = _taken_staff(picks, draws, except_idx=idx)
                hit, pool = draw_for_slot(
                    s["grade"], s.get("office"), db, de,
                    f.get("sectors") or [], f.get("directions") or [], f.get("client_types") or [],
                    occupancy_type=occ, required_pct=pct,
                    exclude_staff=taken,
                )
                if hit is None or pool.empty:
                    st.warning("无人可选。请放宽 Office / Grade / 日期，或调整其他坑位后再点重试。")
                    if st.button("重试抽签", key=f"tsns_cp_tent_retry_{idx}"):
                        st.rerun()
                else:
                    log_draw(
                        opp_code=opp,
                        slot_idx=idx,
                        staff_no=str(hit["StaffNo"]),
                        staff_name=str(hit.get("Staff") or ""),
                        operator=current_account(),
                        role=current_role(),
                    )
                    picks[idx] = str(hit["StaffNo"])
                    draws.pop(idx, None)
                    if mask_id:
                        st.success("员工匹配成功")
                    else:
                        st.success(f"已匹配：{hit.get('Staff') or ''}（{hit['StaffNo']}）")
                    st.rerun()
                continue

            # —— confirmed：接受 / 拒绝 ——
            accepted = picks.get(idx)
            draw = draws.get(idx)

            if accepted:
                st.success(f"已接受：{_staff_label(str(accepted))}（本坑位抽签已完成，不可重抽）")
                continue

            if draw:
                st.info(
                    f"抽中：**{draw.get('Staff', '')}** "
                    f"（{draw.get('Chinese') or ''}）· {draw.get('StaffNo')} · "
                    f"Grade {draw.get('Grade')} · {draw.get('Location')} · 得分 {draw.get('score')}"
                )
                b1, b2, _ = st.columns(3)
                if b1.button("接受", type="primary", key=f"tsns_cp_accept_{idx}"):
                    picks[idx] = str(draw["StaffNo"])
                    draws.pop(idx, None)
                    st.rerun()
                if b2.button("拒绝", key=f"tsns_cp_reject_{idx}"):
                    log_reject(
                        opp_code=opp,
                        slot_idx=idx,
                        staff_no=str(draw["StaffNo"]),
                        staff_name=str(draw.get("Staff") or ""),
                        operator=current_account(),
                        role=current_role(),
                    )
                    picks.pop(idx, None)
                    draws.pop(idx, None)
                    if is_slot_locked(opp, idx):
                        st.warning(
                            "已记录拒绝并锁死本坑位。仍可完成其余坑位并创建；"
                            "创建后项目为 inactive，须管理员解锁后才能在「修改项目」中改人。"
                        )
                    else:
                        st.warning("已记录拒绝。")
                    st.rerun()
                continue

            if st.button("抽签", type="primary", key=f"tsns_cp_draw_{idx}"):
                ok_draw, why = draw_allowed(opp, idx)
                if not ok_draw:
                    st.error(why)
                else:
                    taken = _taken_staff(picks, draws, except_idx=idx)
                    hit, pool = draw_for_slot(
                        s["grade"], s.get("office"), db, de,
                        f.get("sectors") or [], f.get("directions") or [], f.get("client_types") or [],
                        occupancy_type=occ, required_pct=pct,
                        exclude_staff=taken,
                    )
                    if hit is None or pool.empty:
                        st.warning("无合适员工，请放宽 Office / Grade / 日期，或调整其他坑位人选。")
                    else:
                        log_draw(
                            opp_code=opp,
                            slot_idx=idx,
                            staff_no=str(hit["StaffNo"]),
                            staff_name=str(hit.get("Staff") or ""),
                            operator=current_account(),
                            role=current_role(),
                        )
                        draws[idx] = _draw_hit_dict(hit)
                        st.rerun()


def step4():
    ui_common.step_heading("Step 3b / 4 · 预算二次校验与确认创建")
    f = st.session_state.tsns_cp_form
    is_tent = (f.get("occupancy_type") or "").strip().lower() == "tentative"
    mask_id = is_tent and (not require_admin())
    staff_df = load_all()["staff"]
    holidays = holidays_from_calendar()
    members, total = [], 0.0
    raw_nos: list[str] = []
    em_no = str(f.get("em_staff_no") or "").strip()
    if em_no:
        em_rec = staff_df[staff_df["StaffNo"].astype(str) == em_no]
        if not em_rec.empty:
            em_rec = em_rec.iloc[0]
            eb = f.get("em_begin") or f.get("begin")
            ee = f.get("em_end") or f.get("end")
            try:
                em_pct = int(float(f.get("em_pct") or 100))
            except (TypeError, ValueError):
                em_pct = 100
            if em_pct not in (50, 100):
                em_pct = 100
            cost = slot_cost(
                em_rec["Grade"], em_rec.get("CN_HK", "CN"), eb, ee, f["frr"], holidays,
                allocation_pct=em_pct,
            )
            total += cost
            members.append({
                "角色": "EM",
                "员工": em_rec["Staff"],  # EM 不脱敏
                "StaffNo": em_no,
                "Grade": em_rec["Grade"],
                "占用%": em_pct,
                "Booking": f"{eb.strftime('%d/%m')} – {ee.strftime('%d/%m')}" if eb and ee else "",
                "预估成本": round(cost),
            })
    for idx, s in enumerate(st.session_state.tsns_cp_slots):
        no = st.session_state.tsns_cp_picks.get(idx)
        if not no:
            continue
        no = str(no)
        rec = staff_df[staff_df["StaffNo"].astype(str) == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        db, de = st.session_state.tsns_cp_dates.get(idx, (s["begin"], s["end"]))
        pct = _slot_pct(s)
        cost = slot_cost(
            rec["Grade"], rec.get("CN_HK", "CN"), db, de, f["frr"], holidays, allocation_pct=pct,
        )
        total += cost
        raw_nos.append(no)
        # tentative：合伙人前端脱敏；管理员可见真实姓名；真实工号仍在 picks 中用于写库
        members.append({
            "角色": "Member",
            "员工": "***" if mask_id else rec["Staff"],
            "StaffNo": "***" if mask_id else no,
            "Grade": rec["Grade"],
            "占用%": pct,
            "Booking": f"{db.strftime('%d/%m')} – {de.strftime('%d/%m')}",
            "预估成本": round(cost),
        })

    # StaffNo 重复校验：同一人不可占多个坑位；亦不可与 EM 重复
    dups = sorted({n for n in raw_nos if raw_nos.count(n) > 1})
    if em_no and em_no in raw_nos and em_no not in dups:
        dups.append(em_no)
    dup_ok = not dups
    if not dup_ok:
        if mask_id:
            detail = f"有 {len(dups)} 个工号被重复匹配（含与 EM 冲突）。请返回调整后重试。"
        else:
            names = []
            for n in dups:
                hit = staff_df[staff_df["StaffNo"].astype(str) == n]
                label = str(hit.iloc[0]["Staff"]) if not hit.empty else n
                tag = "（与 EM 冲突）" if n == em_no else ""
                names.append(f"{label}（{n}）{tag}")
            detail = f"以下 StaffNo 冲突：{', '.join(names)}。"
        ui_common.alert("danger", "成员清单存在重复员工", detail)

    remain = float(f["budget"]) - total
    ok = budget_ok(total, float(f["budget"]))
    if ok:
        ui_common.alert("success", "预算校验通过", "精确总成本未超过预算，可确认创建项目。")
    else:
        ui_common.alert("warning", "预算不足，请调整 staffing 的预定时间", "精确成本超出预算。请返回 Step 3 调整 Booking。")
    ui_common.metrics(
        [{"label": "项目预算", "value": f"¥ {f['budget']:,.0f}", "sub": ""},
         {"label": "精确总成本", "value": f"¥ {total:,.0f}", "sub": f"已选 {len(members)} 人 · 实际 Booking"},
         {"label": "剩余预算", "value": f"¥ {remain:,.0f}", "sub": ""}],
        over_idx=set() if ok else {1, 2})
    c1, c2 = st.columns(2)
    with c1.container(border=True):
        st.markdown("#### 项目信息汇总")
        occ_disp = str(f.get("occupancy_type") or "")
        if is_tent:
            occ_line = f"<span style='color:#006064;font-weight:700'>tentative · 意向</span>"
        else:
            occ_line = f"<span style='color:#b45309;font-weight:700'>confirmed · 已确认（实占产能）</span>"
        st.markdown(f"- **Engagement**：{f['name']}\n- **Opp. code**：{f['opp_code']}\n"
                    f"- **EP / EM**：{f['ep']} / {f['em']}\n- **Sector**：{f['sector']}\n"
                    f"- **Client / Dir**：{f['client_type']} · {f['direction']}\n"
                    f"- **日期**：{f['begin'].strftime('%d/%m/%Y')} – {f['end'].strftime('%d/%m/%Y')}\n"
                    f"- **占用类型**：{occ_disp}\n- **预算 / FRR**：¥ {f['budget']:,.0f} · {f['frr']}")
        st.markdown(f"**请再次确认占用类型**：{occ_line}", unsafe_allow_html=True)
    with c2.container(border=True):
        st.markdown("#### Booking 成员清单")
        if mask_id:
            st.caption("意向项目：合伙人视图下姓名与 StaffNo 已脱敏为 ***。")
        if members:
            st.dataframe(pd.DataFrame(members), use_container_width=True, hide_index=True)
            st.markdown(f"**合计**：¥ {total:,.0f}")
        else:
            st.info("尚未选择任何成员。")
    if is_tent:
        ui_common.note_banner(
            "确认创建后将写入：<strong>Project List</strong>（新增项目）· "
            "<strong>Staff Calendar</strong>（意向占用 · allocation_pct）。"
            "<strong>Project Experience</strong> 不在此时写入——待转化为 confirmed 后再落盘。"
        )
    else:
        ui_common.alert(
            "warning",
            "即将按 confirmed 创建",
            "将立即实占产能并写入 Project Experience；创建后不可改回 tentative。"
            "若本意是意向项目，请返回 Step 1 改为 tentative。",
        )
        ui_common.note_banner(
            "确认创建后将写入：<strong>Project List</strong>（新增项目）· "
            "<strong>Staff Calendar</strong>（多占用工作日 · allocation_pct）· "
            "<strong>Project Experience</strong>（成员经历；EM 写 EM，其余写 Member；EP 不写入）"
        )
        st.checkbox(
            "我确认本项目为 confirmed（已敲定，非意向）",
            key="tsns_cp_confirm_occ_confirmed",
        )
    # 预算通过且无重复 StaffNo；confirmed 须勾选二次确认
    occ_ok = True if is_tent else bool(st.session_state.get("tsns_cp_confirm_occ_confirmed"))
    st.session_state.tsns_cp_exact_ok = bool(ok and dup_ok and members and occ_ok)


def do_create():
    f = st.session_state.tsns_cp_form
    picks = [st.session_state.tsns_cp_picks.get(i) for i in range(len(st.session_state.tsns_cp_slots))]
    picks = [p for p in picks if p]
    dups = sorted({n for n in picks if picks.count(n) > 1})
    if dups:
        occ0 = (f.get("occupancy_type") or "").strip().lower()
        if occ0 == "tentative":
            st.error("成员清单存在重复匹配，已阻止创建。请返回调整坑位条件后重试。")
        else:
            st.error(f"成员清单存在重复 StaffNo：{', '.join(dups)}，阻止创建。请返回 Step 3 调整。")
        st.stop()

    opp = f["opp_code"]
    opp_num = str(opp).strip()
    if opp_num.isdigit():
        opp_num = str(int(opp_num))
    pl = load_project_list()
    from src.lifecycle import resolve_opp_for_create
    from src.write_gateway import append_operation_log

    occ = (f.get("occupancy_type") or "").strip().lower()
    if occ not in ("tentative", "confirmed"):
        st.error("请先选择 Occupancy Type（tentative / confirmed）。")
        st.stop()
    if occ == "confirmed" and not st.session_state.get("tsns_cp_confirm_occ_confirmed"):
        st.error("创建 confirmed 项目前请勾选「我确认本项目为 confirmed」。")
        st.stop()
    mode, mode_msg = resolve_opp_for_create(opp_num)
    if mode == "block":
        st.error(mode_msg)
        st.stop()
    if mode == "reuse_confirmed":
        if occ != "confirmed":
            st.error(mode_msg)
            st.stop()
        append_operation_log(
            operator=current_account() or "",
            role=current_role() or "",
            source="ui",
            action_type="opp_reuse",
            opp_code=opp_num,
            summary=f"Opp 复用 · {f['name']} · 终局后新建 confirmed",
            flags="opp_reuse",
            level="P1",
        )

    # 写库前拉最新日历，统一验产能（与修改 Step3「确认修改并保存」同闸）
    from src.data_loader import clear_data_cache
    clear_data_cache()
    staff_df = load_all()["staff"]
    holidays = holidays_from_calendar()
    cal = load_all()["calendar"].copy()
    em_no = str(f.get("em_staff_no") or "").strip()
    if not em_no:
        st.error("未指定 EM，阻止创建。")
        st.stop()
    if em_no in {str(n) for n in picks}:
        st.error(f"EM（{em_no}）不可同时占用 Member 坑位，请返回 Step 3 调整。")
        st.stop()
    eb = f.get("em_begin") or f.get("begin")
    ee = f.get("em_end") or f.get("end")
    try:
        em_pct = int(float(f.get("em_pct") or 100))
    except (TypeError, ValueError):
        em_pct = 100
    if em_pct not in (50, 100):
        em_pct = 100
    em_cap = check_capacity(em_no, eb, ee, occ, em_pct, cal=cal, holidays=holidays)
    if not em_cap.ok:
        st.error(
            f"EM 产能不足，阻止创建：{em_no} · {em_pct}% · {occ} · "
            f"{em_cap.reasons[0] if em_cap.reasons else '区间内不可订'}"
        )
        st.stop()
    # 沿用上方已规范化的 occ（strip + lower），勿再次用原始表单值覆盖
    # 写库前产能校验（同人多坑已由重复 StaffNo 拦住）
    for idx, s in enumerate(st.session_state.tsns_cp_slots):
        no = st.session_state.tsns_cp_picks.get(idx)
        if not no:
            continue
        db, de = st.session_state.tsns_cp_dates.get(idx, (s["begin"], s["end"]))
        pct = _slot_pct(s)
        cap = check_capacity(no, db, de, occ, pct, cal=cal, holidays=holidays)
        if not cap.ok:
            st.error(
                f"产能不足，阻止创建：{no} · {pct}% · {occ} · "
                f"{cap.reasons[0] if cap.reasons else '区间内不可订'}"
            )
            st.stop()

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

    # 任一坑位仍处拒绝锁死 → 项目 inactive（partner 可见但不可改，待管理员 unlock）
    proj_status = "inactive" if opp_is_reject_locked(opp_num) else "in_progress"
    new_row = {"Opp_code": opp_num, "FRR": f["frr"], "Engagement_Name": f["name"],
               "EP": f["ep"], "EM": f["em"],
               "EP_StaffNo": f.get("ep_staff_no") or "",
               "EM_StaffNo": f.get("em_staff_no") or "",
               "Project_direction": f["direction"], "Client_type": f["client_type"], "Sector": f["sector"],
               "project_begin": f["begin"].strftime("%d/%m/%Y"), "project_end": f["end"].strftime("%d/%m/%Y"),
               "budget": f["budget"], "occupancy_type": occ,
               "status": proj_status, "material_path": material, "actual_end_date": "",
               "created_by": who, "updated_by": who}
    for col in (
        "status", "material_path", "actual_end_date", "created_by", "updated_by",
        "EP_StaffNo", "EM_StaffNo",
    ):
        if col not in pl.columns:
            pl[col] = ""
        else:
            # Excel 空列常为 float64，避免 concat 路径字符串失败
            pl[col] = pl[col].astype(object)
    from src.data_loader import normalize_opp_code as _norm_opp
    if mode == "reuse_confirmed":
        # 终局行原地覆盖为新项目（历史靠 operation_log）
        m = pl["Opp_code"].map(_norm_opp).astype(str) == str(opp_num)
        for k, v in new_row.items():
            if k not in pl.columns:
                pl[k] = ""
                pl[k] = pl[k].astype(object)
            pl.loc[m, k] = v
    else:
        pl = pd.concat([pl, pd.DataFrame([new_row])], ignore_index=True)
    # PL 写盘（日志在下方汇总行统一写）
    write_project_list(
        pl,
        action_type="create",
        source="ui",
        opp_code=opp_num,
        summary="",
        level="P1",
        skip_log=True,
    )

    exp = load_all()["experience"].copy()
    new_cal, new_exp = [], []
    stamp = now_stamp()

    def _append_cal_span(rec, no, db, de, pct):
        cur = db
        while cur and de and cur <= de:
            if cur.weekday() < 5 and cur not in holidays:
                new_cal.append({
                    "staff_name": rec["Staff"], "StaffNo": no, "work_date": pd.Timestamp(cur),
                    "day_type": "workday", "occupancy_type": occ,
                    "occupancy_ref": f["name"], "Opp_code": opp_num,
                    "allocation_pct": pct, "is_bookable": False, "last_updated": stamp,
                })
            cur += timedelta(days=1)

    # EM 日历占用（独立于坑位）
    em_rec = staff_df[staff_df["StaffNo"].astype(str) == str(em_no)]
    if em_rec.empty:
        st.error(f"未找到 EM 工号 {em_no}，阻止创建。")
        st.stop()
    em_rec = em_rec.iloc[0]
    f["em"] = str(em_rec.get("Staff") or f.get("em") or "")
    _append_cal_span(em_rec, em_no, eb, ee, em_pct)

    for idx, s in enumerate(st.session_state.tsns_cp_slots):
        no = st.session_state.tsns_cp_picks.get(idx)
        if not no:
            continue
        rec = staff_df[staff_df["StaffNo"] == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        db, de = st.session_state.tsns_cp_dates.get(idx, (s["begin"], s["end"]))
        pct = _slot_pct(s)
        _append_cal_span(rec, no, db, de, pct)
        # confirmed 才写经历；EM 角色以工号为准
        if occ == "confirmed":
            role = "EM" if str(no) == str(em_no) else "Member"
            new_exp.append({
                "Staff": rec["Staff"], "StaffNo": no, "Project_Role": role,
                "Engagement name": f["name"], "Opp_code": opp_num, "EP": f["ep"], "EM": f["em"],
                "Project_direction": f["direction"], "Client_type": f["client_type"], "Sector": f["sector"],
            })
    # confirmed：EM 若不在坑位 picks 中，单独写入经历
    if occ == "confirmed" and em_no not in {str(r["StaffNo"]) for r in new_exp}:
        new_exp.insert(0, {
            "Staff": em_rec["Staff"], "StaffNo": em_no, "Project_Role": "EM",
            "Engagement name": f["name"], "Opp_code": opp_num, "EP": f["ep"], "EM": f["em"],
            "Project_direction": f["direction"], "Client_type": f["client_type"], "Sector": f["sector"],
        })

    # 汇总人名：显式标 EM，再接 Member（审计可区分「选 EM」）
    em_nm = str(em_rec["Staff"])
    member_names: list[str] = []
    member_nos: list[str] = []
    if occ == "confirmed":
        for r in new_exp:
            if str(r["StaffNo"]) == str(em_no):
                continue
            member_names.append(str(r["Staff"]))
            member_nos.append(str(r["StaffNo"]))
    else:
        for idx, s in enumerate(st.session_state.tsns_cp_slots):
            no = st.session_state.tsns_cp_picks.get(idx)
            if not no:
                continue
            hit = staff_df[staff_df["StaffNo"] == no]
            if hit.empty:
                continue
            member_names.append(str(hit.iloc[0]["Staff"]))
            member_nos.append(str(no))
    em_bit = f"EM {em_nm}({em_no})"
    member_txt = "、".join(f"{nm}({no})" for nm, no in zip(member_names, member_nos))
    people_txt = em_bit + (f" · {member_txt}" if member_txt else "")
    nos_txt = ",".join([str(em_no)] + member_nos)
    # 唯一汇总日志行（PL 数据已在上方写盘，此处只追加日志）
    append_operation_log(
        operator=who,
        role=current_role() or "",
        source="ui",
        action_type="create",
        opp_code=opp_num,
        staff_no=nos_txt,
        target_table="project_list",
        target_key=opp_num,
        summary=(
            f"{'复用' if mode == 'reuse_confirmed' else '新建'} · {f['name']} · {occ}"
            + f" · {people_txt}"
            + (" · 含拒绝锁死坑位" if proj_status == "inactive" else "")
        ),
        level="P1",
    )
    if new_cal:
        cal = pd.concat([cal, pd.DataFrame(new_cal)], ignore_index=True)
        write_staff_calendar(
            cal,
            action_type="create",
            source="ui",
            opp_code=opp_num,
            staff_no=nos_txt,
            summary="",  # 合并到 PL 汇总，跳过日志
            level="P1",
            skip_log=True,
        )
    # confirmed 优先：新建 confirmed 占用后，其它 tentative 让出并补位
    # EM 同样按 confirmed 写入日历，需一并让出其在别处的 tentative 重叠占用
    if str(occ).strip().lower() == "confirmed":
        rel_nos = list(dict.fromkeys([str(em_no)] + member_nos if em_no else member_nos))
        if rel_nos:
            from src.convert import release_tentatives_for_confirmed_staff
            bf = release_tentatives_for_confirmed_staff(rel_nos, exclude_opp=opp_num)
            if bf:
                st.caption(f"其它意向补位：{bf}")
    # 经历仅 confirmed 落盘；tentative 等到转化为 confirmed 再写
    if new_exp and str(occ).strip().lower() == "confirmed":
        exp = pd.concat([exp, pd.DataFrame(new_exp)], ignore_index=True)
        write_project_experience(
            exp,
            action_type="create",
            source="ui",
            opp_code=opp_num,
            staff_no=nos_txt,
            summary="",
            level="P1",
            skip_log=True,
        )
    from src.data_loader import clear_data_cache
    clear_data_cache()
