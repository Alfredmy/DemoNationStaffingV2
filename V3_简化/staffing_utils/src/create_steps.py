"""新建项目 · Step 2/3/4 与写入逻辑。"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import streamlit as st

from src import config, ui_common
from src.auth import current_account, current_role, require_admin
from src.budget import (
    budget_ok,
    fte_hours,
    fte_workdays,
    holidays_from_calendar,
    lookup_hourly_rate_cny,
    slot_cost,
    workdays_between,
    workdays_for_staff,
)
from src.capacity import check_capacity
from src.data_loader import derive_cn_hk, load_all, normalize_staff_no
from src.data_writer import now_stamp
from src.lottery import (
    draw_allowed,
    draw_for_slot,
    is_slot_locked,
    log_draw,
    log_reject,
    opp_is_reject_locked,
    pool_rank_label,
    save_upload_files,
)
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


def step2():
    ui_common.step_heading("Step 2 · 预算初步校验")
    f, slots = st.session_state.tsns_cp_form, st.session_state.tsns_cp_slots
    data_all = load_all()
    holidays = holidays_from_calendar()
    cal_for_bud = data_all.get("calendar")
    picks = st.session_state.get("tsns_cp_picks") or {}
    rows, total = [], 0.0
    # EM 单独一行（不进员工表）
    em_grade = str(f.get("em_grade") or "")
    em_hit = None
    em_sn = ""
    if f.get("em_staff_no"):
        em_sn = normalize_staff_no(f["em_staff_no"])
        _em = data_all["staff"]
        _em = _em[_em["StaffNo"].map(normalize_staff_no) == em_sn]
        if not _em.empty:
            em_hit = _em.iloc[0]
            if not em_grade:
                em_grade = str(em_hit.get("Grade") or "")
                f["em_grade"] = em_grade
    if f.get("em_staff_no") and em_grade:
        from src.booking_segments import em_segs, ensure_em_segs
        ensure_em_segs(f)
        segs_em = em_segs(f)
        # 已选 EM：按 Location 含 HK 判定；未选人员工暂按 CN
        em_cn = derive_cn_hk(em_hit.get("Location")) if em_hit is not None else "CN"
        rate = lookup_hourly_rate_cny(em_grade, em_cn)
        cost = 0.0
        wd = 0.0
        hrs = 0.0
        pcts = []
        for eb, ee, em_pct in segs_em:
            wd_i = (
                workdays_for_staff(em_sn, eb, ee, cal=cal_for_bud)
                if em_sn
                else workdays_between(eb, ee, holidays)
            )
            wd += fte_workdays(wd_i, em_pct)
            hrs += fte_hours(wd_i, em_pct)
            cost += slot_cost(
                em_grade, em_cn, eb, ee, f["frr"], holidays,
                allocation_pct=em_pct, workdays=wd_i,
            )
            pcts.append(str(em_pct))
        total += cost
        rows.append({
            "员工": "EM", "Grade": em_grade,
            "占用%": "/".join(pcts) if pcts else 100, "CN_HK 假设": em_cn,
            "工作日": round(wd, 2), "工时": round(hrs, 1),
            "费率(CNY/h)": round(rate), "员工成本": round(cost),
        })
    for idx, s in enumerate(slots):
        segs = _slot_segs(s)
        cost = 0.0
        wd = 0.0
        hrs = 0.0
        pcts = []
        pick_no = normalize_staff_no(picks.get(idx)) if picks else ""
        mem_cn = "CN"
        if pick_no:
            hit = data_all["staff"]
            hit = hit[hit["StaffNo"].map(normalize_staff_no) == pick_no]
            if not hit.empty:
                mem_cn = derive_cn_hk(hit.iloc[0].get("Location"))
        # 未选定员工前无法按 Location 判定，默认 CN
        rate = lookup_hourly_rate_cny(s["grade"], mem_cn)
        for b0, e0, pct in segs:
            wd_i = (
                workdays_for_staff(pick_no, b0, e0, cal=cal_for_bud)
                if pick_no
                else workdays_between(b0, e0, holidays)
            )
            wd += fte_workdays(wd_i, pct)
            hrs += fte_hours(wd_i, pct)
            cost += slot_cost(
                s["grade"], mem_cn, b0, e0, f["frr"], holidays,
                allocation_pct=pct, workdays=wd_i,
            )
            pcts.append(str(pct))
        total += cost
        rows.append({
            "员工": f"#{idx + 1}", "Grade": s["grade"],
            "占用%": "/".join(pcts) if pcts else _slot_pct(s),
            "CN_HK 假设": mem_cn,
            "工作日": round(wd, 2), "工时": round(hrs, 1),
            "费率(CNY/h)": round(rate), "员工成本": round(cost),
        })
    remain = float(f["budget"]) - total
    ok = budget_ok(total, float(f["budget"]))
    if ok:
        next_hint = (
            "可进入下一步（确认创建）。"
            if require_admin()
            else "可进入下一步（抽签提交）。"
        )
        ui_common.alert(
            "success",
            "预算校验通过",
            f"估算总成本未超过项目预算，{next_hint}",
        )
    else:
        ui_common.alert(
            "danger",
            "预算不足，请调整 staffing 的数量",
            "估算总成本超出预算，请返回上一步减少员工或缩短 Booking 日期。",
        )
    n_bits = len(slots) + (1 if f.get("em_staff_no") and em_grade else 0)
    ui_common.metrics(
        [{"label": "不含税预算", "value": f"¥ {float(f['budget'] or 0):,.0f}", "sub": f"CNY · FRR = {f['frr']}"},
         {"label": "估算总成本", "value": f"¥ {total:,.0f}", "sub": f"EM + {len(slots)} 个员工 · 共 {n_bits} 行"},
         {"label": "剩余预算", "value": f"¥ {remain:,.0f}", "sub": "预算 − 估算成本"}],
        over_idx=set() if ok else {1, 2})
    if rows:
        ui_common.dataframe_money(
            pd.DataFrame(rows),
            ["费率(CNY/h)", "员工成本"],
            use_container_width=True,
            hide_index=True,
        )
    st.caption(
        "工作日/工时按占用%折合；成本 = 费率 × 折合工时 × FRR；"
        "含 EM 指定行；HK 按 1 HKD = 0.92 CNY。"
    )
    st.session_state.tsns_cp_budget_ok = ok


def _taken_staff(picks: dict, draws: dict, *, except_idx: int | None = None) -> set[str]:
    """已接受 + 其他员工待确认抽签结果 + 已指定 EM，均需排除（防同人占多坑）。"""
    taken: set[str] = set()
    em_no = normalize_staff_no((st.session_state.get("tsns_cp_form") or {}).get("em_staff_no"))
    if em_no:
        taken.add(em_no)
    for i, no in picks.items():
        if except_idx is not None and i == except_idx:
            continue
        sn = normalize_staff_no(no)
        if sn:
            taken.add(sn)
    for i, d in draws.items():
        if except_idx is not None and i == except_idx:
            continue
        if d and d.get("StaffNo"):
            sn = normalize_staff_no(d["StaffNo"])
            if sn:
                taken.add(sn)
    return taken


def render_member_assign(*, embedded: bool = True):
    """Admin 按员工指定人（不抽签）。写入 tsns_cp_picks。

    embedded=True：嵌在 Step1「团队指定」内（当前默认）；无独立步骤标题。
    """
    from src.booking_segments import fmt_segments_span
    from src.create_assign import (
        assign_complete,
        build_slot_candidate_pool,
        slot_pool_fingerprint,
        taken_staff_nos,
    )

    if not embedded:
        ui_common.step_heading("按员工指定人员")
    f = st.session_state.tsns_cp_form
    slots = st.session_state.tsns_cp_slots or []
    picks = st.session_state.setdefault("tsns_cp_picks", {})
    ranks = st.session_state.setdefault("tsns_cp_pick_ranks", {})
    cache = st.session_state.setdefault("tsns_cp_assign_cache", {})  # idx -> {fp, df}

    if not slots:
        ui_common.alert(
            "info",
            "无团队成员",
            "本项目仅指定 EM。选好人后点下一步进入预算初估。",
        )
        ok, _msg = assign_complete(slots, picks, f)
        st.session_state["tsns_cp_assign_ok"] = ok
        return

    occ = str(f.get("occupancy_type") or "confirmed").strip().lower()
    sectors = f.get("sectors") or []
    directions = f.get("directions") or []
    clients = f.get("client_types") or []

    st.caption(
        "每个员工点「查询可用人员」后点选一人；档期沿用上方多段 Booking。"
        "不可与 EM / 其他员工重复。"
    )

    for idx, slot in enumerate(slots):
        segs = _slot_segs(slot)
        offices = slot.get("office") if isinstance(slot.get("office"), list) else []
        grade = str(slot.get("grade") or "")
        ban = taken_staff_nos(f, picks, except_idx=idx)
        cur = normalize_staff_no(picks.get(idx))
        fp = slot_pool_fingerprint(
            grade=grade,
            offices=offices,
            segments=segs,
            occupancy_type=occ,
            sectors=sectors,
            directions=directions,
            clients=clients,
            ban_staff_nos=ban,
        )

        with st.container(border=True):
            c_head = st.columns([2.2, 1.2, 2.2, 0.8])
            off_txt = "、".join(offices) if offices else "不限"
            c_head[0].markdown(f"**员工 #{idx + 1}** · Grade **{grade or '—'}** · Office **{off_txt}**")
            c_head[1].caption(fmt_segments_span(slot) or "—")
            qkey = f"tsns_cp_asg_q_{idx}"
            if c_head[2].button("查询可用人员", type="primary", key=qkey, use_container_width=True):
                df = build_slot_candidate_pool(
                    grade=grade,
                    offices=offices,
                    segments=segs,
                    occupancy_type=occ,
                    sectors=sectors,
                    directions=directions,
                    clients=clients,
                    ban_staff_nos=ban,
                    include_staff_no=cur,
                )
                cache[idx] = {"fp": fp, "df": df}
                st.session_state["tsns_cp_assign_cache"] = cache
                st.rerun()
            if c_head[3].button("清空", key=f"tsns_cp_asg_clr_{idx}", use_container_width=True):
                picks.pop(idx, None)
                ranks.pop(idx, None)
                st.session_state.tsns_cp_picks = picks
                st.session_state.tsns_cp_pick_ranks = ranks
                # 必须清 selectbox key，否则下一帧旧 chosen 会立刻写回 picks
                st.session_state.pop(f"tsns_cp_asg_sel_{idx}", None)
                st.rerun()

            hit = cache.get(idx)
            if not hit or hit.get("fp") != fp:
                if cur:
                    st.caption(f"当前已选：{_staff_label(cur)} · 条件已变，请重新查询后再确认。")
                else:
                    st.caption("请先点「查询可用人员」。")
                continue

            df = hit.get("df")
            if df is None or df.empty:
                st.warning("无可用人员（产能或筛条件）。请调整本行档期 / Grade / Office。")
                continue

            nos = [""] + [normalize_staff_no(x) for x in df["StaffNo"].tolist()]
            labels = {"": "请选择…"}
            for _, r in df.iterrows():
                sno = normalize_staff_no(r["StaffNo"])
                zh = str(r.get("Chinese") or "").strip()
                name = str(r.get("Staff") or "")
                sc = int(r.get("score") or 0)
                labels[sno] = f"{name}" + (f" / {zh}" if zh else "") + f" · {sno} · score {sc}"

            sel_key = f"tsns_cp_asg_sel_{idx}"
            if sel_key not in st.session_state:
                st.session_state[sel_key] = cur if cur in nos else ""
            elif st.session_state.get(sel_key) not in nos:
                st.session_state[sel_key] = cur if cur in nos else ""

            chosen = st.selectbox(
                f"指定 · 员工 #{idx + 1}",
                nos,
                key=sel_key,
                format_func=lambda x, _m=labels: _m.get(x, x),
            )
            if chosen:
                picks[idx] = chosen
                # 排名：池中次序
                try:
                    rank_i = list(df["StaffNo"].map(normalize_staff_no)).index(chosen) + 1
                    ranks[idx] = f"{rank_i}/{len(df)}"
                except ValueError:
                    ranks[idx] = ""
            elif idx in picks:
                picks.pop(idx, None)
                ranks.pop(idx, None)
            st.session_state.tsns_cp_picks = picks
            st.session_state.tsns_cp_pick_ranks = ranks
            st.dataframe(
                df[["Staff", "StaffNo", "Grade", "Location", "score"]],
                use_container_width=True,
                hide_index=True,
            )

    ok, msg = assign_complete(slots, picks, f)
    st.session_state["tsns_cp_assign_ok"] = ok
    if ok:
        ui_common.alert(
            "success",
            "人员已指定齐全",
            "可进入下一步做预算初估；确认创建时将按真实 Grade / CN_HK 核算精确成本。",
        )
    elif msg:
        st.info(msg)


# 兼容旧名（独立 Step 已取消）
step_assign = render_member_assign


def step_budget_exact():
    """Admin Step3 · 选人后精确预算（真实 Grade / CN_HK）。"""
    ui_common.step_heading("Step 3 · 预算校验（精确）")
    f = st.session_state.tsns_cp_form
    slots = st.session_state.tsns_cp_slots or []
    picks = st.session_state.get("tsns_cp_picks") or {}
    data_all = load_all()
    staff_df = data_all["staff"]
    cal_for_bud = data_all["calendar"]
    holidays = holidays_from_calendar()
    rows, total = [], 0.0
    from src.booking_segments import em_segs, ensure_em_segs, fmt_em_span, fmt_segments_span

    em_no = normalize_staff_no(f.get("em_staff_no"))
    if em_no:
        em_rec = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == em_no]
        if not em_rec.empty:
            em_rec = em_rec.iloc[0]
            ensure_em_segs(f)
            segs_em = em_segs(f)
            em_cn = derive_cn_hk(em_rec.get("Location"))
            cost = 0.0
            wd = 0.0
            hrs = 0.0
            pcts = []
            for eb, ee, em_pct in segs_em:
                wd_i = workdays_for_staff(em_no, eb, ee, cal=cal_for_bud)
                wd += fte_workdays(wd_i, em_pct)
                hrs += fte_hours(wd_i, em_pct)
                cost += slot_cost(
                    em_rec["Grade"], em_cn, eb, ee, f["frr"], holidays,
                    allocation_pct=em_pct, workdays=wd_i,
                )
                pcts.append(str(em_pct))
            total += cost
            rate = lookup_hourly_rate_cny(str(em_rec["Grade"]), em_cn)
            rows.append({
                "角色": "EM",
                "员工": em_rec["Staff"],
                "Grade": em_rec["Grade"],
                "CN_HK": em_cn,
                "占用%": "/".join(pcts) if pcts else "100",
                "Booking": fmt_em_span(f),
                "工作日": round(wd, 2),
                "工时": round(hrs, 1),
                "费率(CNY/h)": round(rate),
                "成本": round(cost),
            })

    for idx, s in enumerate(slots):
        no = normalize_staff_no(picks.get(idx))
        if not no:
            continue
        rec = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        segs = _slot_segs(s)
        mem_cn = derive_cn_hk(rec.get("Location"))
        cost = 0.0
        wd = 0.0
        hrs = 0.0
        pcts = []
        for b0, e0, pct in segs:
            wd_i = workdays_for_staff(no, b0, e0, cal=cal_for_bud)
            wd += fte_workdays(wd_i, pct)
            hrs += fte_hours(wd_i, pct)
            cost += slot_cost(
                rec["Grade"], mem_cn, b0, e0, f["frr"], holidays,
                allocation_pct=pct, workdays=wd_i,
            )
            pcts.append(str(pct))
        total += cost
        rate = lookup_hourly_rate_cny(str(rec["Grade"]), mem_cn)
        rows.append({
            "角色": f"Member #{idx + 1}",
            "员工": rec["Staff"],
            "Grade": rec["Grade"],
            "CN_HK": mem_cn,
            "占用%": "/".join(pcts) if pcts else _slot_pct(s),
            "Booking": fmt_segments_span(s),
            "工作日": round(wd, 2),
            "工时": round(hrs, 1),
            "费率(CNY/h)": round(rate),
            "成本": round(cost),
        })

    remain = float(f["budget"] or 0) - total
    ok = budget_ok(total, float(f["budget"] or 0))
    if ok:
        ui_common.alert("success", "预算校验通过", "精确总成本未超过项目预算，可进入确认创建。")
    else:
        ui_common.alert(
            "danger",
            "预算不足",
            "精确成本超出预算。请返回上一步调整人选/返回 Step 1 缩短档期或提高预算。",
        )
    ui_common.metrics(
        [
            {"label": "不含税预算", "value": f"¥ {float(f['budget'] or 0):,.0f}", "sub": f"FRR = {f.get('frr')}"},
            {"label": "精确总成本", "value": f"¥ {total:,.0f}", "sub": f"{len(rows)} 人 · 真实 Grade/CN_HK"},
            {"label": "剩余预算", "value": f"¥ {remain:,.0f}", "sub": "预算 − 精确成本"},
        ],
        over_idx=set() if ok else {1, 2},
    )
    if rows:
        ui_common.dataframe_money(
            pd.DataFrame(rows),
            ["费率(CNY/h)", "成本"],
            use_container_width=True,
            hide_index=True,
        )
    st.caption("成本 = 费率 × 折合工时 × FRR；CN_HK 由 Location 推导；HKD×0.92→CNY。")
    st.session_state.tsns_cp_budget_ok = ok


def _staff_label(staff_no: str) -> str:
    staff_df = load_all()["staff"]
    sn = normalize_staff_no(staff_no)
    hit = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == sn]
    if hit.empty:
        return sn or str(staff_no)
    r = hit.iloc[0]
    zh = r.get("Chinese", "") or ""
    return f"{r['Staff']} / {zh}".rstrip(" /") + f" · {sn}"


def _draw_hit_dict(hit: pd.Series, *, rank: str = "") -> dict:
    return {
        "StaffNo": normalize_staff_no(hit["StaffNo"]),
        "Staff": str(hit.get("Staff") or ""),
        "Chinese": str(hit.get("Chinese") or ""),
        "Grade": str(hit.get("Grade") or ""),
        "Location": str(hit.get("Location") or ""),
        "score": hit.get("score"),
        "rank": str(rank or ""),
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
            f"候选按得分加权：w=√max(score,2) 轮盘抽 1 人；每员工仅一次抽签，只能接受或拒绝。"
            f"抽签即时落盘：刷新换会话后不可重抽。拒绝 {config.MAX_REJECT} 次即锁死。"
            "解锁仅管理员在「修改项目 → 按 Opp 解锁」（含未创建 Opp）。",
        )

    picks, dates = st.session_state.tsns_cp_picks, st.session_state.tsns_cp_dates
    ranks = st.session_state.setdefault("tsns_cp_pick_ranks", {})
    draws = st.session_state.setdefault("tsns_cp_draws", {})
    slots = st.session_state.tsns_cp_slots or []
    opp = str(f.get("opp_code") or "").strip()
    if opp.isdigit():
        opp = str(int(opp))
    if not slots:
        em_only = normalize_staff_no(f.get("em_staff_no"))
        if em_only:
            st.info("本项目无团队成员（仅 EM），可直接进入下一步确认创建。")
        else:
            st.warning("无团队成员且未指定 EM，请返回 Step 1 补人。")

    for idx, s in enumerate(slots):
        with st.container(border=True):
            from src.booking_segments import fmt_segments_span
            offs = s.get("office") or []
            if isinstance(offs, str):
                off_label = offs or "不限办公室"
            else:
                off_label = "、".join(offs) if offs else "不限办公室"
            segs0 = _slot_segs(s)
            pct = max((p for _, _, p in segs0), default=_slot_pct(s))
            st.markdown(
                f"#### 员工 #{idx + 1} · Grade {s['grade']} · {off_label} · "
                f"{fmt_segments_span(s)}"
            )

            # 抽签阶段锁定档期：继承 Step 1 员工日期，不可在此改（改日期请回上一步）
            db = min((b for b, _, _ in segs0), default=s.get("begin"))
            de = max((e for _, e, _ in segs0), default=s.get("end"))
            dates[idx] = (db, de)
            st.caption(
                f"Booking 档期（来自项目信息，本步不可改）：{fmt_segments_span(s)}"
            )

            if not opp:
                st.warning("请先在 Step 1 填写 Opp. code（拒绝/锁死按 Opp+员工计数）。")
                continue

            # confirmed 才有拒绝锁死；tentative 无拒绝
            if (not is_tent) and is_slot_locked(opp, idx):
                st.error(f"本员工已拒绝满 {config.MAX_REJECT} 次，已锁死。")
                picks.pop(idx, None)
                ranks.pop(idx, None)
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
                    segments=segs0,
                )
                if hit is None or pool.empty:
                    st.warning("无人可选。请返回上一步放宽 Office / Grade / 档期，或调整其他员工后再重试。")
                else:
                    hit_no = normalize_staff_no(hit["StaffNo"])
                    log_draw(
                        opp_code=opp,
                        slot_idx=idx,
                        staff_no=hit_no,
                        staff_name=str(hit.get("Staff") or ""),
                        operator=current_account(),
                        role=current_role(),
                        grade=str(s.get("grade") or ""),
                    )
                    picks[idx] = hit_no
                    ranks[idx] = pool_rank_label(hit_no, pool)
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
                st.success(f"已接受：{_staff_label(str(accepted))}（本员工抽签已完成，不可重抽）")
                continue

            if draw:
                st.info(
                    f"抽中：**{draw.get('Staff', '')}** "
                    f"（{draw.get('Chinese') or ''}）· {draw.get('StaffNo')} · "
                    f"Grade {draw.get('Grade')} · {draw.get('Location')} · 得分 {draw.get('score')}"
                )
                b1, b2, _ = st.columns(3)
                if b1.button("接受", type="primary", key=f"tsns_cp_accept_{idx}"):
                    picks[idx] = normalize_staff_no(draw.get("StaffNo"))
                    if draw.get("rank"):
                        ranks[idx] = str(draw["rank"])
                    draws.pop(idx, None)
                    st.rerun()
                if b2.button("拒绝", key=f"tsns_cp_reject_{idx}"):
                    log_reject(
                        opp_code=opp,
                        slot_idx=idx,
                        staff_no=normalize_staff_no(draw.get("StaffNo")),
                        staff_name=str(draw.get("Staff") or ""),
                        operator=current_account(),
                        role=current_role(),
                    )
                    picks.pop(idx, None)
                    ranks.pop(idx, None)
                    draws.pop(idx, None)
                    if is_slot_locked(opp, idx):
                        st.warning(
                            "已记录拒绝并锁死本员工。仍可完成其余员工并创建；"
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
                        segments=segs0,
                    )
                    if hit is None or pool.empty:
                        st.warning("无合适员工，请返回上一步放宽 Office / Grade / 档期，或调整其他员工人选。")
                    else:
                        hit_no = normalize_staff_no(hit["StaffNo"])
                        log_draw(
                            opp_code=opp,
                            slot_idx=idx,
                            staff_no=hit_no,
                            staff_name=str(hit.get("Staff") or ""),
                            operator=current_account(),
                            role=current_role(),
                            grade=str(s.get("grade") or ""),
                        )
                        rk = pool_rank_label(hit_no, pool)
                        draws[idx] = _draw_hit_dict(hit, rank=rk)
                        st.rerun()


def step4():
    """Admin 确认创建（末步；精确成本在本页核算作门禁）。"""
    ui_common.step_heading("Step 3 · 确认创建")
    f = st.session_state.tsns_cp_form
    is_tent = (f.get("occupancy_type") or "").strip().lower() == "tentative"
    mask_id = is_tent and (not require_admin())
    data_all = load_all()
    staff_df = data_all["staff"]
    cal_for_bud = data_all.get("calendar")
    holidays = holidays_from_calendar()
    members, total = [], 0.0
    raw_nos: list[str] = []
    em_no = normalize_staff_no(f.get("em_staff_no"))
    from src.booking_segments import em_segs, ensure_em_segs, fmt_em_span, fmt_segments_span
    if em_no:
        em_rec = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == em_no]
        if not em_rec.empty:
            em_rec = em_rec.iloc[0]
            ensure_em_segs(f)
            segs_em = em_segs(f)
            cost = 0.0
            pcts = []
            em_cn = derive_cn_hk(em_rec.get("Location"))
            for eb, ee, em_pct in segs_em:
                wd_i = workdays_for_staff(em_no, eb, ee, cal=cal_for_bud)
                cost += slot_cost(
                    em_rec["Grade"], em_cn, eb, ee, f["frr"], holidays,
                    allocation_pct=em_pct, workdays=wd_i,
                )
                pcts.append(str(em_pct))
            total += cost
            members.append({
                "角色": "EM",
                "员工": em_rec["Staff"],  # EM 不脱敏
                "StaffNo": em_no,
                "Grade": em_rec["Grade"],
                "占用%": "/".join(pcts) if pcts else "100",
                "Booking": fmt_em_span(f),
                "预估成本": round(cost),
            })
    for idx, s in enumerate(st.session_state.tsns_cp_slots):
        no = normalize_staff_no(st.session_state.tsns_cp_picks.get(idx))
        if not no:
            continue
        rec = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        segs = _slot_segs(s)
        cost = 0.0
        pcts = []
        mem_cn = derive_cn_hk(rec.get("Location"))
        for b0, e0, pct in segs:
            wd_i = workdays_for_staff(no, b0, e0, cal=cal_for_bud)
            cost += slot_cost(
                rec["Grade"], mem_cn, b0, e0, f["frr"], holidays,
                allocation_pct=pct, workdays=wd_i,
            )
            pcts.append(str(pct))
        total += cost
        raw_nos.append(no)
        # tentative：合伙人前端脱敏；管理员可见真实姓名；真实工号仍在 picks 中用于写库
        members.append({
            "角色": "Member",
            "员工": "***" if mask_id else rec["Staff"],
            "StaffNo": "***" if mask_id else no,
            "Grade": rec["Grade"],
            "占用%": "/".join(pcts) if pcts else _slot_pct(s),
            "Booking": fmt_segments_span(s),
            "预估成本": round(cost),
        })

    # StaffNo 重复校验：同一人不可占多个员工；亦不可与 EM 重复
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
                hit = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == n]
                label = str(hit.iloc[0]["Staff"]) if not hit.empty else n
                tag = "（与 EM 冲突）" if n == em_no else ""
                names.append(f"{label}（{n}）{tag}")
            detail = f"以下 StaffNo 冲突：{', '.join(names)}。"
        ui_common.alert("danger", "成员清单存在重复员工", detail)

    remain = float(f["budget"]) - total
    ok = budget_ok(total, float(f["budget"]))
    if not ok:
        ui_common.alert(
            "warning",
            "预算不足",
            "精确成本超出预算。请返回 Step 1 调整人选/档期/预算。",
        )
    ui_common.metrics(
        [{"label": "不含税预算", "value": f"¥ {float(f['budget'] or 0):,.0f}", "sub": ""},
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
            ui_common.dataframe_money(
                pd.DataFrame(members),
                ["预估成本"],
                use_container_width=True,
                hide_index=True,
            )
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
    # 预算通过且无重复 StaffNo；至少一人（EM 或 Member）；confirmed 须勾选二次确认
    st.session_state.tsns_cp_budget_ok = ok
    occ_ok = True if is_tent else bool(st.session_state.get("tsns_cp_confirm_occ_confirmed"))
    at_least_one = bool(members)  # members 含 EM 行与 Member 行
    st.session_state.tsns_cp_exact_ok = bool(ok and dup_ok and at_least_one and occ_ok)


def do_create():
    f = st.session_state.tsns_cp_form
    if not st.session_state.get("tsns_cp_budget_ok"):
        st.error("预算未通过，已阻止创建。请返回调整 staffing 或预算。")
        st.stop()
    if not st.session_state.get("tsns_cp_exact_ok"):
        st.error("确认页校验未通过，已阻止创建。")
        st.stop()
    picks = [st.session_state.tsns_cp_picks.get(i) for i in range(len(st.session_state.tsns_cp_slots))]
    picks = [p for p in picks if p]
    dups = sorted({n for n in picks if picks.count(n) > 1})
    if dups:
        occ0 = (f.get("occupancy_type") or "").strip().lower()
        if occ0 == "tentative":
            st.error("成员清单存在重复匹配，已阻止创建。请返回调整员工条件后重试。")
        else:
            st.error(f"成员清单存在重复 StaffNo：{', '.join(dups)}，阻止创建。请返回 Step 1 调整。")
        st.stop()

    opp = f["opp_code"]
    opp_num = str(opp).strip()
    if opp_num.isdigit():
        opp_num = str(int(opp_num))
    from src.lifecycle import opp_format_error, resolve_opp_for_create

    occ = (f.get("occupancy_type") or "").strip().lower()
    if occ not in ("tentative", "confirmed"):
        st.error("请先选择 Engagement Status（tentative / confirmed）。")
        st.stop()
    if occ == "confirmed" and not st.session_state.get("tsns_cp_confirm_occ_confirmed"):
        st.error("创建 confirmed 项目前请勾选「我确认本项目为 confirmed」。")
        st.stop()
    fmt_err = opp_format_error(str(opp).strip())
    if fmt_err:
        st.error(fmt_err)
        st.stop()
    mode, mode_msg = resolve_opp_for_create(opp_num, partner=False)
    if mode == "block":
        from src import ui_common
        ui_common.flag_opp_duplicate_dialog(opp_num, partner=False)
        st.error(mode_msg)
        st.stop()

    # 写库前拉最新日历，统一验产能（与修改 Step3「确认修改并保存」同闸）
    from src.capacity import is_hard_blocked
    from src.data_loader import clear_data_cache
    clear_data_cache()
    staff_df = load_all()["staff"]
    cal = load_all()["calendar"].copy()
    em_no = normalize_staff_no(f.get("em_staff_no"))
    # 至少一人：无 Member ⇒ EM 必填；有 EM ⇒ 允许 0 员工
    if not em_no and not picks:
        st.error("请指定 EM，或至少完成 1 名员工抽签后再创建。")
        st.stop()
    from src.booking_segments import em_segs, ensure_em_segs
    ensure_em_segs(f)
    segs_em = em_segs(f)
    # EM 人员解析须在写 PL 之前（避免孤儿项目行）
    em_rec = None
    if em_no:
        if em_no in {normalize_staff_no(n) for n in picks}:
            st.error(f"EM（{em_no}）不可同时占用 Member 员工，请返回 Step 1 调整。")
            st.stop()
        hit_em = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == em_no]
        if hit_em.empty:
            st.error(f"未找到 EM 工号 {em_no}，阻止创建。")
            st.stop()
        em_rec = hit_em.iloc[0]
        f["em"] = str(em_rec.get("Staff") or f.get("em") or "")
        f["em_staff_no"] = em_no
        if not segs_em:
            st.error("EM 缺少有效 Booking 档期，阻止创建。")
            st.stop()
        for eb, ee, em_pct in segs_em:
            em_cap = check_capacity(
                em_no, eb, ee, occ, em_pct, cal=cal, holidays=None, for_em=True,
            )
            if not em_cap.ok:
                st.error(
                    f"EM 产能不足，阻止创建：{em_no} · {em_pct}% · {occ} · "
                    f"{em_cap.reasons[0] if em_cap.reasons else '区间内不可订'}"
                )
                st.stop()
    else:
        f["em"] = ""
        f["em_staff_no"] = ""
    # 沿用上方已规范化的 occ（strip + lower），勿再次用原始表单值覆盖
    # 写库前产能校验（同人多坑已由重复 StaffNo 拦住）；假日按每人 is_hard_blocked
    for idx, s in enumerate(st.session_state.tsns_cp_slots):
        no = normalize_staff_no(st.session_state.tsns_cp_picks.get(idx))
        if not no:
            continue
        st.session_state.tsns_cp_picks[idx] = no
        for db, de, pct in _slot_segs(s):
            cap = check_capacity(no, db, de, occ, pct, cal=cal, holidays=None)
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

    new_cal, new_exp = [], []
    stamp = now_stamp()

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

    # EM 日历占用（独立于员工，按段写）；tentative 无 EM 时整块跳过
    if em_rec is not None:
        for eb, ee, em_pct in segs_em:
            _append_cal_span(em_rec, em_no, eb, ee, em_pct)

    for idx, s in enumerate(st.session_state.tsns_cp_slots):
        no = normalize_staff_no(st.session_state.tsns_cp_picks.get(idx))
        if not no:
            continue
        rec = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == no]
        if rec.empty:
            st.error(f"未找到成员工号 {no}，阻止创建。")
            st.stop()
        rec = rec.iloc[0]
        for db, de, pct in _slot_segs(s):
            _append_cal_span(rec, no, db, de, pct)
        # confirmed 才写经历；EM 角色以工号为准
        if occ == "confirmed":
            role = "EM" if no == em_no else "Member"
            new_exp.append({
                "Staff": rec["Staff"], "StaffNo": no, "Project_Role": role,
                "Engagement name": f["name"], "Opp_code": opp_num, "EP": f["ep"], "EM": f["em"],
                "Project_direction": f["direction"], "Client_type": f["client_type"], "Sector": f["sector"],
            })
    # confirmed：EM 若不在员工 picks 中，单独写入经历
    if occ == "confirmed" and em_no and em_no not in {normalize_staff_no(r["StaffNo"]) for r in new_exp}:
        new_exp.insert(0, {
            "Staff": em_rec["Staff"], "StaffNo": em_no, "Project_Role": "EM",
            "Engagement name": f["name"], "Opp_code": opp_num, "EP": f["ep"], "EM": f["em"],
            "Project_direction": f["direction"], "Client_type": f["client_type"], "Sector": f["sector"],
        })

    # 汇总人名：显式标 EM，再接 Member（审计可区分「选 EM」）
    member_names: list[str] = []
    member_nos: list[str] = []
    if occ == "confirmed":
        for r in new_exp:
            if normalize_staff_no(r["StaffNo"]) == em_no:
                continue
            member_names.append(str(r["Staff"]))
            member_nos.append(normalize_staff_no(r["StaffNo"]))
    else:
        for idx, s in enumerate(st.session_state.tsns_cp_slots):
            no = normalize_staff_no(st.session_state.tsns_cp_picks.get(idx))
            if not no:
                continue
            hit = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == no]
            if hit.empty:
                continue
            member_names.append(str(hit.iloc[0]["Staff"]))
            member_nos.append(str(no))
    if (em_no or member_nos) and not new_cal:
        st.error("区间内无可用工作日可写（均为周末/该人假日），请调整日期后重试。")
        st.stop()

    # 任一员工仍处拒绝锁死 → 项目 inactive（partner 可见但不可改，待管理员 unlock）
    proj_status = "inactive" if opp_is_reject_locked(opp_num) else "in_progress"
    new_row = {"Opp_code": opp_num, "FRR": f["frr"], "Engagement_Name": f["name"],
               "EP": f["ep"], "EM": f["em"],
               "EP_StaffNo": f.get("ep_staff_no") or "",
               "EM_StaffNo": f.get("em_staff_no") or "",
               "Project_direction": f["direction"], "Client_type": f["client_type"], "Sector": f["sector"],
               "project_begin": f["begin"].strftime("%d/%m/%Y"), "project_end": f["end"].strftime("%d/%m/%Y"),
               "budget": f["budget"], "occupancy_type": occ,
               "status": proj_status, "material_path": material, "actual_end_date": "",
               "created_by": who, "updated_by": who, "row_version": 1}
    if em_rec is not None:
        em_bit = f"EM {em_rec['Staff']}({em_no})"
    else:
        em_bit = ""
    member_txt = "、".join(f"{nm}({no})" for nm, no in zip(member_names, member_nos))
    if em_bit and member_txt:
        people_txt = f"{em_bit} · {member_txt}"
    elif em_bit or member_txt:
        people_txt = em_bit or member_txt
    else:
        people_txt = "（无成员）"
    nos_txt = ",".join(([str(em_no)] if em_no else []) + member_nos)

    cal_delta = pd.DataFrame(new_cal) if new_cal else None
    exp_delta = (
        pd.DataFrame(new_exp)
        if (new_exp and str(occ).strip().lower() == "confirmed")
        else None
    )
    try:
        write_staffing_bundle(
            project_list=pd.DataFrame([new_row]),
            staff_calendar=cal_delta,
            project_experience=exp_delta,
            touched_opps=[str(opp_num)],
            expected_versions=None,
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
                "summary": (
                    f"新建 · {f['name']} · {occ}"
                    + f" · {people_txt}"
                    + (" · 含拒绝锁死员工" if proj_status == "inactive" else "")
                ),
                "level": "P1",
            },
        )
    except WriteConflictError as e:
        st.error(e.ui_message())
        st.stop()

    # 真实占用优先：confirmed 全员；tentative 仅 EM
    occ_l = str(occ).strip().lower()
    if occ_l == "confirmed":
        rel_nos = list(dict.fromkeys([str(em_no)] + member_nos if em_no else member_nos))
        trig = "confirmed"
    elif occ_l == "tentative" and em_no:
        rel_nos = [str(em_no)]
        trig = "tentative_em"
    else:
        rel_nos, trig = [], "confirmed"
    if rel_nos:
        from src.convert import release_tentatives_for_confirmed_staff
        bf = release_tentatives_for_confirmed_staff(
            rel_nos, exclude_opp=opp_num, trigger=trig,
        )
        if bf:
            tip = "其它意向补位（tentative EM）" if trig == "tentative_em" else "其它意向补位"
            st.caption(f"{tip}：{bf}")
    from src.data_loader import clear_data_cache
    clear_data_cache()
    # 全部写库成功后再记成功页 / confirmation，避免日历失败仍发回执
    from src.create_success import collect_people_rows, record_apply_success
    people_rows = collect_people_rows(
        em_no=str(em_no or ""),
        em_name=str(em_rec.get("Staff") or "") if em_rec is not None else "",
        em_grade=str(em_rec.get("Grade") or "") if em_rec is not None else "",
        slots=st.session_state.tsns_cp_slots,
        picks_map=st.session_state.tsns_cp_picks,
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
        slots=st.session_state.tsns_cp_slots,
    )
