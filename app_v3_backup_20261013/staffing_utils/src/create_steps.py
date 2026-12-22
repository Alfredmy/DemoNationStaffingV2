"""新建项目 · Step 2/3/4 与写入逻辑。"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import streamlit as st

from src import ui_common
from src.budget import budget_ok, holidays_from_calendar, lookup_hourly_rate_cny, slot_cost, workdays_between
from src.data_loader import load_all, load_project_list
from src.data_writer import now_stamp, save_project_experience, save_project_list, save_staff_calendar
from src.recommend import recommend_for_slot


def step2():
    ui_common.step_heading("Step 2 · 预算初步校验")
    f, slots = st.session_state.tsns_cp_form, st.session_state.tsns_cp_slots
    holidays = holidays_from_calendar()
    rows, total = [], 0.0
    for idx, s in enumerate(slots):
        wd = workdays_between(s["begin"], s["end"], holidays)
        rate = lookup_hourly_rate_cny(s["grade"], "CN")
        cost = slot_cost(s["grade"], "CN", s["begin"], s["end"], f["frr"], holidays)
        total += cost
        rows.append({"坑位": f"#{idx + 1}", "Grade": s["grade"], "CN_HK 假设": "CN",
                     "工作日": wd, "工时": wd * 8, "费率(CNY/h)": round(rate), "坑位成本": round(cost)})
    remain = float(f["budget"]) - total
    ok = budget_ok(total, float(f["budget"]))
    if ok:
        ui_common.alert("success", "预算校验通过", "估算总成本未超过项目预算，可进入智能推荐。")
    else:
        ui_common.alert("danger", "预算不足，请调整 staffing 的数量", "估算总成本超出预算，请返回 Step 1 减少坑位或缩短 Booking 日期。")
    ui_common.metrics(
        [{"label": "项目预算", "value": f"¥ {f['budget']:,.0f}", "sub": f"CNY · FRR = {f['frr']}"},
         {"label": "估算总成本", "value": f"¥ {total:,.0f}", "sub": f"{len(slots)} 个坑位合计"},
         {"label": "剩余预算", "value": f"¥ {remain:,.0f}", "sub": "预算 − 估算成本"}],
        over_idx=set() if ok else {1, 2})
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption("坑位成本_i = 费率_i × (工作日天数 × 8) × FRR；HK 员工费率按 1 HKD = 0.92 CNY 折算。")
    st.session_state.tsns_cp_budget_ok = ok


def step3():
    ui_common.step_heading("Step 3 · 智能推荐可用员工")
    ui_common.alert("info", "筛选顺序（示意）", "可用性(b1) → Direction(b2) → Sector(b3) → Client(b4) → Office(b5) → Grade(b6)")
    f = st.session_state.tsns_cp_form
    picks, dates = st.session_state.tsns_cp_picks, st.session_state.tsns_cp_dates
    slots = st.session_state.tsns_cp_slots
    # 按坑位参数缓存全量候选；点选/改 Booking 时只做 taken 剔除，避免全量重算
    rec_cache = st.session_state.setdefault("tsns_cp_rec_cache", {})
    live_keys = set()
    show_top = 50

    for idx, s in enumerate(slots):
        with st.container(border=True):
            offs = s.get("office") or []
            if isinstance(offs, str):
                off_label = offs or "不限办公室"
                offs_key = (offs,) if offs else ()
            else:
                off_label = "、".join(offs) if offs else "不限办公室"
                offs_key = tuple(offs)
            st.markdown(f"#### 坑位 #{idx + 1} · Grade {s['grade']} · {off_label} · "
                        f"{s['begin'].strftime('%d/%m')} – {s['end'].strftime('%d/%m')}")

            cache_key = (
                idx,
                s["grade"],
                offs_key,
                s["begin"],
                s["end"],
                tuple(f.get("sectors") or []),
                tuple(f.get("directions") or []),
                tuple(f.get("client_types") or []),
            )
            live_keys.add(cache_key)
            if cache_key not in rec_cache:
                rec_cache[cache_key] = recommend_for_slot(
                    s["grade"], s.get("office"), s["begin"], s["end"],
                    f["sectors"], f["directions"], f["client_types"],
                )
            cand_all = rec_cache[cache_key]

            # 排除其他坑位已选员工，避免同一人占多个坑位
            taken = {picks.get(i) for i in picks if i != idx and picks.get(i)}
            if cand_all is None or cand_all.empty or "StaffNo" not in cand_all.columns:
                st.warning("该坑位无合适员工，请尝试放宽 Office 限制或调整 Grade / 日期。")
                picks.pop(idx, None)
                continue
            cand = cand_all[~cand_all["StaffNo"].isin(taken)].reset_index(drop=True)
            if cand.empty:
                st.warning("该坑位无合适员工（或可用人选已被其他坑位占用），请尝试放宽限制或调整其他坑位人选。")
                picks.pop(idx, None)
                continue
            pick = picks.get(idx)
            if pick not in cand["StaffNo"].tolist():
                pick = cand.iloc[0]["StaffNo"]

            total_n = len(cand)
            view = cand.head(show_top)
            if pick not in view["StaffNo"].tolist():
                # 当前已选不在 Top N：拼回一行，避免 radio 丢选中
                view = pd.concat([cand[cand["StaffNo"] == pick], view], ignore_index=True).drop_duplicates("StaffNo")

            show = view.rename(columns={
                "Staff": "员工",
                "Chinese": "中文",
                "Location": "Office",
                "score": "得分",
                "direction_match": "Direction",
                "sector_match": "Sector",
                "client_match": "Client",
            })
            st.dataframe(
                show[["员工", "中文", "Grade", "Office", "得分", "Direction", "Sector", "Client"]],
                use_container_width=True,
                hide_index=True,
            )
            if total_n > show_top:
                st.caption(f"共 {total_n} 人可用，列表展示得分最高的 {show_top} 人（已选员工始终保留）。")
            chosen = st.radio(
                f"选择员工 #{idx + 1}",
                view["StaffNo"].tolist(),
                format_func=lambda no, _c=view: _cand_radio_label(_c, no),
                index=_idx(view["StaffNo"].tolist(), pick),
                key=f"tsns_cp_pick{idx}",
            )
            picks[idx] = chosen
            db, de = dates.get(idx, (s["begin"], s["end"]))
            c1, c2 = st.columns(2)
            db = c1.date_input(f"Booking 开始 #{idx + 1}", value=db, key=f"tsns_cp_db{idx}")
            de = c2.date_input(f"Booking 结束 #{idx + 1}", value=de, key=f"tsns_cp_de{idx}")
            dates[idx] = (db, de)

    # 清掉已失效的坑位缓存（返回 Step1 改条件后）
    for k in list(rec_cache.keys()):
        if k not in live_keys:
            rec_cache.pop(k, None)


def _idx(opts, val, default=0):
    try:
        return opts.index(val)
    except (ValueError, AttributeError):
        return default


def _cand_radio_label(cand, staff_no):
    r = cand[cand["StaffNo"] == staff_no]
    if r.empty:
        return staff_no
    r = r.iloc[0]
    zh = r.get("Chinese", "") or ""
    name = f"{r['Staff']} / {zh}".rstrip(" /")
    return f"{name} · {r['score']}分"


def step4():
    ui_common.step_heading("Step 3b / 4 · 预算二次校验与确认创建")
    f = st.session_state.tsns_cp_form
    staff_df = load_all()["staff"]
    holidays = holidays_from_calendar()
    members, total = [], 0.0
    for idx, s in enumerate(st.session_state.tsns_cp_slots):
        no = st.session_state.tsns_cp_picks.get(idx)
        if not no:
            continue
        rec = staff_df[staff_df["StaffNo"] == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        db, de = st.session_state.tsns_cp_dates.get(idx, (s["begin"], s["end"]))
        cost = slot_cost(rec["Grade"], rec.get("CN_HK", "CN"), db, de, f["frr"], holidays)
        total += cost
        members.append({"角色": "Member", "员工": rec["Staff"], "StaffNo": no, "Grade": rec["Grade"],
                        "Booking": f"{db.strftime('%d/%m')} – {de.strftime('%d/%m')}", "预估成本": round(cost)})

    # StaffNo 重复校验：同一人不可占多个坑位
    picked = [m["StaffNo"] for m in members]
    dups = sorted({n for n in picked if picked.count(n) > 1})
    dup_ok = not dups
    if not dup_ok:
        names = []
        for n in dups:
            hit = next((m for m in members if m["StaffNo"] == n), None)
            names.append(f"{hit['员工']}（{n}）" if hit else n)
        ui_common.alert(
            "danger",
            "成员清单存在重复员工",
            f"以下 StaffNo 被选中多次：{', '.join(names)}。请返回 Step 3 为各坑位选择不同人员。",
        )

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
        st.markdown(f"- **Engagement**：{f['name']}\n- **Opp. code**：{f['opp_code']}\n"
                    f"- **EP / EM**：{f['ep']} / {f['em']}\n- **Sector**：{f['sector']}\n"
                    f"- **Client / Dir**：{f['client_type']} · {f['direction']}\n"
                    f"- **日期**：{f['begin'].strftime('%d/%m/%Y')} – {f['end'].strftime('%d/%m/%Y')}\n"
                    f"- **占用类型**：{f['occupancy_type']}\n- **预算 / FRR**：¥ {f['budget']:,.0f} · {f['frr']}")
    with c2.container(border=True):
        st.markdown("#### Booking 成员清单")
        if members:
            st.dataframe(pd.DataFrame(members), use_container_width=True, hide_index=True)
            st.markdown(f"**合计**：¥ {total:,.0f}")
        else:
            st.info("尚未选择任何成员。")
    ui_common.note_banner("确认创建后将写入：<strong>Project List</strong>（新增项目）· "
                         "<strong>Staff Calendar</strong>（占用工作日，is_bookable=False）· "
                         "<strong>Project Experience</strong>（成员经历；EM 写 EM，其余写 Member；EP 不写入）")
    # 预算通过且无重复 StaffNo 才允许创建
    st.session_state.tsns_cp_exact_ok = bool(ok and dup_ok and members)


def do_create():
    f = st.session_state.tsns_cp_form
    picks = [st.session_state.tsns_cp_picks.get(i) for i in range(len(st.session_state.tsns_cp_slots))]
    picks = [p for p in picks if p]
    dups = sorted({n for n in picks if picks.count(n) > 1})
    if dups:
        st.error(f"成员清单存在重复 StaffNo：{', '.join(dups)}，阻止创建。请返回 Step 3 调整。")
        st.stop()

    opp = f["opp_code"]
    opp_num = str(opp).strip()
    if opp_num.isdigit():
        opp_num = str(int(opp_num))
    pl = load_project_list()
    existing = set(pl["Opp_code"].dropna().astype(str).str.strip().tolist())
    if opp_num in existing:
        st.error(f"Opp_code {opp_num} 已存在于 Project List，阻止创建。")
        st.stop()
    new_row = {"Opp_code": opp_num, "FRR": f["frr"], "Engagement_Name": f["name"],
               "EP": f["ep"], "EM": f["em"],
               "Project_direction": f["direction"], "Client_type": f["client_type"], "Sector": f["sector"],
               "project_begin": f["begin"].strftime("%d/%m/%Y"), "project_end": f["end"].strftime("%d/%m/%Y"),
               "budget": f["budget"], "occupancy_type": f["occupancy_type"]}
    pl = pd.concat([pl, pd.DataFrame([new_row])], ignore_index=True)
    save_project_list(pl)

    staff_df = load_all()["staff"]
    holidays = holidays_from_calendar()
    cal = load_all()["calendar"].copy()
    exp = load_all()["experience"].copy()
    new_cal, new_exp = [], []
    for idx, s in enumerate(st.session_state.tsns_cp_slots):
        no = st.session_state.tsns_cp_picks.get(idx)
        if not no:
            continue
        rec = staff_df[staff_df["StaffNo"] == no]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        db, de = st.session_state.tsns_cp_dates.get(idx, (s["begin"], s["end"]))
        cur = db
        while cur <= de:
            is_wd = cur.weekday() < 5 and cur not in holidays
            if is_wd:
                new_cal.append({"staff_name": rec["Staff"], "StaffNo": no, "work_date": cur,
                                "day_type": "workday", "occupancy_type": f["occupancy_type"],
                                "occupancy_ref": f["name"], "Opp_code": opp_num,
                                "is_bookable": False, "last_updated": now_stamp()})
            cur += timedelta(days=1)
        role = "EM" if rec["Staff"] == f["em"] else "Member"
        new_exp.append({"Staff": rec["Staff"], "StaffNo": no, "Project_Role": role,
                        "Engagement name": f["name"], "Opp_code": opp_num, "EP": f["ep"], "EM": f["em"],
                        "Project_direction": f["direction"], "Client_type": f["client_type"], "Sector": f["sector"]})
    if new_cal:
        cal = pd.concat([cal, pd.DataFrame(new_cal)], ignore_index=True)
        save_staff_calendar(cal)
    if new_exp:
        exp = pd.concat([exp, pd.DataFrame(new_exp)], ignore_index=True)
        save_project_experience(exp)
    from src.data_loader import clear_data_cache
    clear_data_cache()
