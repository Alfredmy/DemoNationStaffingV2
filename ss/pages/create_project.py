"""模块一：新建项目（四步向导；预算未通过禁止下一步）。"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import streamlit as st

from src import enums
from src.budget import budget_ok, holidays_from_calendar, slot_cost
from src.data_loader import active_staff, staff_display_name
from src.data_writer import now_stamp, save_project_experience, save_project_list, save_staff_calendar
from src.recommend import recommend_for_slot


def _init_state():
    ss = st.session_state
    if "create_step" not in ss:
        ss.create_step = 1
    if "create_slots" not in ss:
        ss.create_slots = [
            {
                "grade": "C",
                "office": "SH",
                "start": date.today(),
                "end": date.today() + timedelta(weeks=2),
            }
        ]
    if "create_picks" not in ss:
        ss.create_picks = {}  # slot_idx -> {staffNo, start, end, row}


def render(data: dict):
    _init_state()
    st.title("新建项目")
    st.caption("对齐 UI：`02 UI/01_新建项目` · 预算未通过禁止进入下一步")

    staff = active_staff(data["staff_list"])
    cal = data["staff_calendar"]
    exp = data["project_experience"]
    rates = data["charge_rate"]
    projects = data["project_list"]
    holidays = holidays_from_calendar(cal)

    steps = ["1. 项目信息", "2. 预算初校验", "3. 智能推荐", "4. 确认创建"]
    step = st.session_state.create_step
    cols = st.columns(4)
    for i, label in enumerate(steps, start=1):
        with cols[i - 1]:
            if st.button(label, use_container_width=True, type="primary" if i == step else "secondary", key=f"nav_{i}"):
                # 只允许回到已通过步骤或当前；前进靠底部按钮校验
                if i <= step:
                    st.session_state.create_step = i
                    st.rerun()

    st.divider()

    if step == 1:
        _step1(staff)
    elif step == 2:
        _step2(staff, rates, holidays)
    elif step == 3:
        _step3(staff, cal, exp, rates, holidays)
    else:
        _step4(staff, cal, exp, rates, projects, holidays)

    st.divider()
    c1, c2, c3 = st.columns([1, 1, 2])
    with c1:
        if st.button("上一步", disabled=step <= 1):
            st.session_state.create_step = step - 1
            st.rerun()
    with c2:
        if step < 4:
            if st.button("下一步", type="primary"):
                if _can_advance(step, staff, rates, holidays, cal, exp):
                    st.session_state.create_step = step + 1
                    st.rerun()
        else:
            st.write("")  # 创建在 step4 内


def _can_advance(step, staff, rates, holidays, cal, exp) -> bool:
    ss = st.session_state
    if step == 1:
        # 基本校验
        if not ss.get("c_name") or not ss.get("c_opp"):
            st.error("请填写项目名称与 Opp. code")
            return False
        if ss.c_end < ss.c_begin:
            st.error("结束日期须 ≥ 开始日期")
            return False
        if not ss.create_slots:
            st.error("请至少添加一个员工坑位")
            return False
        return True
    if step == 2:
        total = ss.get("create_est_total")
        budget = float(ss.get("c_budget", 0))
        if total is None:
            st.error("无法估算成本，请检查费率表")
            return False
        if not budget_ok(total, budget):
            st.error("预算不足，禁止进入下一步。请返回调整 staffing 数量或日期。")
            return False
        return True
    if step == 3:
        picks = ss.create_picks
        if len(picks) < len(ss.create_slots):
            # 允许部分坑位空？需求是每坑位选人；空推荐可跳过该坑
            empty_slots = [i for i in range(len(ss.create_slots)) if i not in picks]
            if empty_slots:
                st.warning(f"坑位 {[i+1 for i in empty_slots]} 尚未选人。请选择或返回放宽条件。")
                return False
        # 二次预算
        total = _exact_total(staff, rates, holidays)
        ss.create_exact_total = total
        budget = float(ss.get("c_budget", 0))
        if total is None or not budget_ok(total, budget):
            st.error("精确成本超预算，禁止进入下一步。请调整 Booking 时间。")
            return False
        return True
    return True


def _step1(staff: pd.DataFrame):
    ss = st.session_state
    st.subheader("项目基本信息")
    c1, c2, c3 = st.columns(3)
    with c1:
        ss.c_name = st.text_input("Engagement Name *", value=ss.get("c_name", ""))
        ss.c_opp = st.text_input("Opp. code *", value=ss.get("c_opp", ""))
        names = [staff_display_name(r) for _, r in staff.iterrows()]
        nos = staff["StaffNo"].astype(str).tolist()
        name_to_no = dict(zip(names, nos))
        ep_default = ss.get("c_ep_label", names[0] if names else "")
        ss.c_ep_label = st.selectbox("EP *", names, index=names.index(ep_default) if ep_default in names else 0)
        ss.c_ep_no = name_to_no[ss.c_ep_label]
    with c2:
        em_default = ss.get("c_em_label", names[0] if names else "")
        ss.c_em_label = st.selectbox("EM *", names, index=names.index(em_default) if em_default in names else 0)
        ss.c_em_no = name_to_no[ss.c_em_label]
        ss.c_budget = st.number_input("项目预算（CNY）*", min_value=0.0, value=float(ss.get("c_budget", 200000)))
        ss.c_frr = st.number_input("FRR *", min_value=0.0, max_value=1.0, value=float(ss.get("c_frr", 0.2)), step=0.01)
    with c3:
        ss.c_begin = st.date_input("项目开始 *", value=ss.get("c_begin", date.today()))
        ss.c_end = st.date_input("项目结束 *", value=ss.get("c_end", date.today() + timedelta(weeks=2)))
        ss.c_sector = st.selectbox(
            "Sector *",
            enums.SECTORS,
            index=enums.SECTORS.index(ss.get("c_sector")) if ss.get("c_sector") in enums.SECTORS else enums.SECTORS.index("IM - Auto"),
        )
        ss.c_client = st.selectbox(
            "Client Type *",
            enums.CLIENT_TYPES,
            index=enums.CLIENT_TYPES.index(ss.get("c_client")) if ss.get("c_client") in enums.CLIENT_TYPES else 3,
        )
        ss.c_dir = st.selectbox(
            "Project Direction *",
            enums.PROJECT_DIRECTIONS,
            index=enums.PROJECT_DIRECTIONS.index(ss.get("c_dir")) if ss.get("c_dir") in enums.PROJECT_DIRECTIONS else 1,
        )
        ss.c_occ = st.selectbox("occupancy_type *", enums.OCCUPANCY_TYPES_PROJECT, index=0)

    st.subheader("共享要求（多选，空则跳过该筛）")
    a, b, c = st.columns(3)
    with a:
        ss.share_dirs = st.multiselect("Project Direction", enums.PROJECT_DIRECTIONS, default=ss.get("share_dirs", ["Outbound"]))
    with b:
        ss.share_sectors = st.multiselect("Sector", enums.SECTORS, default=ss.get("share_sectors", ["IM - Auto"]))
    with c:
        ss.share_clients = st.multiselect("Client Type", enums.CLIENT_TYPES, default=ss.get("share_clients", ["Other"]))

    st.subheader("个人要求 · 坑位表")
    for i, slot in enumerate(ss.create_slots):
        with st.expander(f"坑位 #{i+1}", expanded=True):
            x1, x2, x3, x4, x5 = st.columns([1, 1, 1, 1, 0.5])
            slot["grade"] = x1.selectbox("Grade *", enums.GRADES, index=enums.GRADES.index(slot["grade"]) if slot["grade"] in enums.GRADES else 3, key=f"g_{i}")
            offices = [""] + enums.LOCATIONS
            cur_off = slot.get("office") or ""
            slot["office"] = x2.selectbox("Office", offices, index=offices.index(cur_off) if cur_off in offices else 0, key=f"o_{i}") or None
            slot["start"] = x3.date_input("Booking 开始", value=slot["start"], key=f"bs_{i}")
            slot["end"] = x4.date_input("Booking 结束", value=slot["end"], key=f"be_{i}")
            if x5.button("删除", key=f"del_{i}") and len(ss.create_slots) > 1:
                ss.create_slots.pop(i)
                st.rerun()

    if st.button("+ 添加员工坑位"):
        ss.create_slots.append(
            {
                "grade": "B1",
                "office": None,
                "start": ss.get("c_begin", date.today()),
                "end": ss.get("c_end", date.today() + timedelta(weeks=2)),
            }
        )
        st.rerun()


def _estimate(staff, rates, holidays):
    ss = st.session_state
    frr = float(ss.c_frr)
    # 坑位估算：无具体员工时用 Grade + 默认 CN（按 Office 映射粗略：HK→HK else CN）
    rows = []
    total = 0.0
    errors = []
    for i, slot in enumerate(ss.create_slots):
        office = slot.get("office") or "SH"
        cn_hk = "HK" if office == "HK" else "CN"
        r = slot_cost(slot["grade"], cn_hk, slot["start"], slot["end"], frr, rates, holidays)
        if r["error"]:
            errors.append(f"坑位#{i+1}: {r['error']}")
            continue
        total += r["cost"]
        rows.append({"坑位": i + 1, "Grade": slot["grade"], "CN_HK": cn_hk, "工作日": r["workdays"], "费率CNY/h": round(r["rate_cny"], 2), "成本": round(r["cost"], 2)})
    return total, rows, errors


def _step2(staff, rates, holidays):
    total, rows, errors = _estimate(staff, rates, holidays)
    ss = st.session_state
    ss.create_est_total = total if not errors else None
    budget = float(ss.c_budget)

    if errors:
        for e in errors:
            st.error(e)
    m1, m2, m3 = st.columns(3)
    m1.metric("项目预算", f"¥ {budget:,.0f}")
    m2.metric("估算总成本", f"¥ {total:,.0f}" if total is not None else "—")
    remain = budget - total if total is not None else None
    m3.metric("剩余预算", f"¥ {remain:,.0f}" if remain is not None else "—")

    if total is not None and budget_ok(total, budget):
        st.success("预算校验通过")
    elif total is not None:
        st.error("预算不足，请调整 staffing 的数量 — 禁止进入下一步")

    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


def _exact_total(staff, rates, holidays):
    ss = st.session_state
    frr = float(ss.c_frr)
    total = 0.0
    for i, pick in ss.create_picks.items():
        sno = pick["StaffNo"]
        row = staff[staff["StaffNo"].astype(str) == str(sno)]
        if row.empty:
            return None
        r0 = row.iloc[0]
        r = slot_cost(r0["Grade"], r0["CN_HK"], pick["start"], pick["end"], frr, rates, holidays)
        if r["error"] or r["cost"] is None:
            return None
        total += r["cost"]
    return total


def _step3(staff, cal, exp, rates, holidays):
    ss = st.session_state
    st.subheader("按坑位智能推荐")
    for i, slot in enumerate(ss.create_slots):
        st.markdown(f"#### 坑位 #{i+1} · Grade {slot['grade']} · Office {slot.get('office') or '不限'}")
        rec = recommend_for_slot(
            staff,
            cal,
            exp,
            grade=slot["grade"],
            office=slot.get("office"),
            start=slot["start"],
            end=slot["end"],
            directions=ss.get("share_dirs") or [],
            sectors=ss.get("share_sectors") or [],
            client_types=ss.get("share_clients") or [],
        )
        if rec.empty:
            st.warning("该坑位无合适员工，请尝试放宽 Office 限制或调整 Grade")
            continue
        show = rec.copy()
        show["选项"] = show.apply(lambda r: f"{r['Staff']} / {r['Chinese']} ({r['StaffNo']}) · 分{r['score_total']}", axis=1)
        options = show["选项"].tolist()
        default_ix = 0
        if i in ss.create_picks:
            prev = ss.create_picks[i]["StaffNo"]
            for j, sno in enumerate(show["StaffNo"]):
                if str(sno) == str(prev):
                    default_ix = j
                    break
        choice = st.radio("选择员工", options, index=default_ix, key=f"pick_{i}")
        row = show[show["选项"] == choice].iloc[0]
        b1, b2 = st.columns(2)
        start = b1.date_input("Booking 开始", value=ss.create_picks.get(i, {}).get("start", slot["start"]), key=f"p_s_{i}")
        end = b2.date_input("Booking 结束", value=ss.create_picks.get(i, {}).get("end", slot["end"]), key=f"p_e_{i}")
        ss.create_picks[i] = {
            "StaffNo": str(row["StaffNo"]),
            "Staff": row["Staff"],
            "Chinese": row["Chinese"],
            "Grade": row["Grade"],
            "Location": row["Location"],
            "CN_HK": row["CN_HK"],
            "start": start,
            "end": end,
            "score_total": int(row["score_total"]),
            "score_dir": int(row["score_dir"]),
            "score_sector": int(row["score_sector"]),
            "score_client": int(row["score_client"]),
        }
        st.caption(
            f"分项：Dir {row['score_dir']} · Sector {row['score_sector']} · Client {row['score_client']}"
        )


def _step4(staff, cal, exp, rates, projects, holidays):
    ss = st.session_state
    total = _exact_total(staff, rates, holidays)
    ss.create_exact_total = total
    budget = float(ss.c_budget)

    m1, m2, m3 = st.columns(3)
    m1.metric("预算", f"¥ {budget:,.0f}")
    m2.metric("精确总成本", f"¥ {total:,.0f}" if total is not None else "—")
    if total is not None and budget_ok(total, budget):
        st.success("预算校验通过")
    else:
        st.error("预算不足 — 禁止创建。请返回上一步调整。")
        return

    st.subheader("项目信息汇总")
    st.write(
        {
            "Engagement": ss.c_name,
            "Opp. code": ss.c_opp,
            "EP": ss.c_ep_label,
            "EM": ss.c_em_label,
            "Sector": ss.c_sector,
            "Client": ss.c_client,
            "Direction": ss.c_dir,
            "occupancy_type": ss.c_occ,
            "日期": f"{ss.c_begin} ~ {ss.c_end}",
            "FRR": ss.c_frr,
        }
    )
    picks_df = pd.DataFrame(
        [
            {
                "StaffNo": p["StaffNo"],
                "姓名": f"{p['Staff']} / {p['Chinese']}",
                "Grade": p["Grade"],
                "Booking": f"{p['start']} ~ {p['end']}",
            }
            for p in ss.create_picks.values()
        ]
    )
    st.dataframe(picks_df, use_container_width=True, hide_index=True)

    # 查重 Opp_code + occupancy_type
    dup = projects[
        (projects["Opp_code"].astype(str) == str(ss.c_opp))
        & (projects["occupancy_type"].astype(str) == str(ss.c_occ))
    ]
    if not dup.empty:
        st.error("Opp_code + occupancy_type 已存在，禁止创建。")
        return

    if st.button("创建项目", type="primary"):
        try:
            _persist_create(staff, cal, exp, projects)
            clear = __import__("src.data_loader", fromlist=["clear_data_cache"]).clear_data_cache
            clear()
            st.success("已写入 Project List / Staff Calendar / Project Experience")
            # reset wizard
            for k in list(st.session_state.keys()):
                if k.startswith("c_") or k.startswith("create_") or k.startswith("share_") or k.startswith("pick_") or k.startswith("p_") or k.startswith("g_") or k.startswith("o_") or k.startswith("bs_") or k.startswith("be_"):
                    del st.session_state[k]
            st.session_state.create_step = 1
            st.balloons()
        except Exception as e:
            st.exception(e)


def _persist_create(staff, cal, exp, projects):
    from src.data_writer import save_project_experience, save_project_list, save_staff_calendar
    from src.budget import to_date
    from datetime import timedelta

    ss = st.session_state
    # Project List append
    em_name = staff.loc[staff["StaffNo"].astype(str) == str(ss.c_em_no), "Staff"]
    ep_name = staff.loc[staff["StaffNo"].astype(str) == str(ss.c_ep_no), "Staff"]
    em_name = em_name.iloc[0] if len(em_name) else ss.c_em_label
    ep_name = ep_name.iloc[0] if len(ep_name) else ss.c_ep_label

    new_proj = {
        "Opp_code": str(ss.c_opp),
        "FRR": float(ss.c_frr),
        "Engagement_Name": ss.c_name,
        "EP": ep_name,
        "EM": em_name,
        "Project_direction": ss.c_dir,
        "Client_type": ss.c_client,
        "Sector": ss.c_sector,
        "project_begin": ss.c_begin,
        "project_end": ss.c_end,
        "budget": float(ss.c_budget),
        "occupancy_type": ss.c_occ,
    }
    projects2 = pd.concat([projects, pd.DataFrame([new_proj])], ignore_index=True)
    save_project_list(projects2)

    # Calendar update
    cal2 = cal.copy()
    cal2["work_date"] = pd.to_datetime(cal2["work_date"])
    stamp = now_stamp()
    for p in ss.create_picks.values():
        sno = str(p["StaffNo"])
        s, e = to_date(p["start"]), to_date(p["end"])
        cur = s
        while cur <= e:
            if cur.weekday() < 5:
                mask = (cal2["StaffNo"].astype(str) == sno) & (cal2["work_date"].dt.date == cur)
                if mask.any():
                    cal2.loc[mask, "occupancy_type"] = ss.c_occ
                    cal2.loc[mask, "occupancy_ref"] = ss.c_name
                    cal2.loc[mask, "Opp_code"] = str(ss.c_opp)
                    cal2.loc[mask, "is_bookable"] = False
                    cal2.loc[mask, "last_updated"] = stamp
                else:
                    name = staff.loc[staff["StaffNo"].astype(str) == sno, "Staff"]
                    name = name.iloc[0] if len(name) else sno
                    cal2 = pd.concat(
                        [
                            cal2,
                            pd.DataFrame(
                                [
                                    {
                                        "staff_name": name,
                                        "StaffNo": sno,
                                        "work_date": pd.Timestamp(cur),
                                        "day_type": "workday",
                                        "occupancy_type": ss.c_occ,
                                        "occupancy_ref": ss.c_name,
                                        "Opp_code": str(ss.c_opp),
                                        "is_bookable": False,
                                        "last_updated": stamp,
                                    }
                                ]
                            ),
                        ],
                        ignore_index=True,
                    )
            cur += timedelta(days=1)
    save_staff_calendar(cal2)

    # Project Experience
    exp2 = exp.copy()
    em_no = str(ss.c_em_no)
    for p in ss.create_picks.values():
        sno = str(p["StaffNo"])
        role = "EM" if sno == em_no else "Member"
        exp2 = pd.concat(
            [
                exp2,
                pd.DataFrame(
                    [
                        {
                            "Staff": p["Staff"],
                            "StaffNo": sno,
                            "Project_Role": role,
                            "Engagement_name": ss.c_name,
                            "Opp_code": str(ss.c_opp),
                            "EP": ep_name,
                            "EM": em_name,
                            "Project_direction": ss.c_dir,
                            "Client_type": ss.c_client,
                            "Sector": ss.c_sector,
                        }
                    ]
                ),
            ],
            ignore_index=True,
        )
    # align columns to file if needed
    save_project_experience(exp2)
