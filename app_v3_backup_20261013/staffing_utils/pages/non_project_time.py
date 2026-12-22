"""模块四 · 非项目时间管理。新增 / 删除 leave / training，仅写 Staff Calendar。"""
from __future__ import annotations

import calendar as _cal
from datetime import date, timedelta

import pandas as pd
import streamlit as st

from src import enums, ui_common
from src.data_loader import load_all, search_staff
from src.data_writer import now_stamp, save_staff_calendar


def _init():
    s = st.session_state
    today = date.today()
    # 版本号变更时刷新默认值（避免旧 session 仍锁在示意日期）
    if s.get("tsns_npt_defaults_ver") != 2:
        s["tsns_npt_defaults_ver"] = 2
        s["tsns_npt_add"] = {
            "name": "李娜", "staffno": "", "occ": "leave", "ref": "AL",
            "begin": today, "end": today, "month": today.month, "year": today.year,
        }
        s["tsns_npt_del"] = {
            "name": "李娜", "staffno": "", "occ": "",
            "month": today.month, "year": today.year,
        }
        for k in ("tsns_npt_add_begin", "tsns_npt_add_end"):
            s.pop(k, None)
    s.setdefault("tsns_npt_tab", "add")
    s.setdefault("tsns_npt_add", {
        "name": "李娜", "staffno": "", "occ": "leave", "ref": "AL",
        "begin": today, "end": today, "month": today.month, "year": today.year,
    })
    s.setdefault("tsns_npt_del", {
        "name": "李娜", "staffno": "", "occ": "",
        "month": today.month, "year": today.year,
    })


def render():
    _init()
    st.session_state.tsns_page_title = "模块四 · 非项目时间管理"
    tab_add, tab_del = st.tabs(["新增 leave / training", "删除非项目时间"])
    with tab_add:
        _add()
    with tab_del:
        _delete()


def _add():
    st.subheader("新增非项目时间")
    st.caption("仅写入 Staff Calendar（leave / training）。不涉及预算、Project List、Project Experience、推荐算法。")
    ui_common.alert("info", "工作流", "选人与类型 → 冲突校验（有冲突可确认后仍写入）→ 确认新增写入 Calendar。")
    f = st.session_state.tsns_npt_add
    c1, c2 = st.columns([2, 1])
    f["name"] = c1.text_input(
        "员工姓名 *", value=f["name"], placeholder="输入英文或中文姓名检索…",
        help="与排班日历相同：对 Staff / Chinese 两列 OR 模糊匹配（Excel + Pandas）",
        key="tsns_npt_add_name",
    )
    pool = search_staff(f["name"])
    if pool.empty:
        st.warning("无匹配员工。")
        return
    opts = pool["StaffNo"].tolist()
    f["staffno"] = c2.selectbox(
        "匹配员工", opts, format_func=lambda no: _staff_label(pool, no),
        index=opts.index(f["staffno"]) if f["staffno"] in opts else 0,
        key="tsns_npt_add_staffno",
    )
    rec = pool[pool["StaffNo"] == f["staffno"]].iloc[0]
    st.caption(f"已选：**{rec['Staff']} / {rec.get('Chinese','')}** · {rec['StaffNo']} · {rec['Location']} · {rec['Grade']}")

    c1, c2 = st.columns(2)
    f["occ"] = c1.selectbox(
        "占用类型", ["leave", "training"],
        index=["leave", "training"].index(f["occ"]), key="tsns_npt_add_occ",
    )
    refs = enums.LEAVE_REFS if f["occ"] == "leave" else enums.TRAINING_REFS
    f["ref"] = c2.selectbox(
        "占用子类型 occupancy_ref", refs,
        index=refs.index(f["ref"]) if f["ref"] in refs else 0, key="tsns_npt_add_ref",
    )
    c1, c2 = st.columns(2)
    f["begin"] = c1.date_input("开始日期 *", value=f["begin"], key="tsns_npt_add_begin")
    f["end"] = c2.date_input("结束日期 *", value=f["end"], help="须 ≥ 开始日期", key="tsns_npt_add_end")

    c1, c2 = st.columns([1.3, 1])
    with c1:
        _month_preview(rec["StaffNo"], f)
    with c2:
        _conflict(rec["StaffNo"], f)
    ui_common.note_banner("写入：工作日 occupancy_type / occupancy_ref，is_bookable=False；周末/假日保持原样")
    if st.button("确认新增", type="primary", key="tsns_npt_add_confirm"):
        _do_add(rec, f)
        st.success("已写入 Staff Calendar。")
        st.rerun()


def _staff_label(pool, no):
    r = pool[pool["StaffNo"] == no].iloc[0]
    return f"{r['Staff']} / {r.get('Chinese','')}（{no}）"


def _cell_occ(val) -> str:
    """归一化 occupancy / day_type / ref；NaN → 空串（避免显示成紫色 other）。"""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    try:
        if pd.isna(val):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(val).strip()
    if not s or s.lower() in ("nan", "none", "nat"):
        return ""
    return s


def _month_preview(staffno, f):
    st.markdown("##### 当月占用预览")
    # 三个月份按钮紧挨左对齐，放在标题下方
    b1, b2, b3, _ = st.columns([1, 1, 1, 3])
    if b1.button("上一月", key="tsns_npt_prev_month"):
        f["month"] = f["month"] - 1 or 12
        if f["month"] == 12:
            f["year"] -= 1
        st.rerun()
    if b2.button("本月", key="tsns_npt_this_month"):
        today = date.today()
        f["year"], f["month"] = today.year, today.month
        st.rerun()
    if b3.button("下一月", key="tsns_npt_next_month"):
        f["month"] = f["month"] + 1
        if f["month"] > 12:
            f["month"] = 1
            f["year"] += 1
        st.rerun()
    st.caption(f"{f['year']} 年 {f['month']} 月 · 选中员工后自动加载；默认展示本月占用。")
    cal = load_all()["calendar"]
    days = [date(f["year"], f["month"], d) for d in range(1, _cal.monthrange(f["year"], f["month"])[1] + 1)]
    sub = cal[(cal["StaffNo"] == staffno) & (cal["work_date"] >= pd.Timestamp(days[0])) & (cal["work_date"] <= pd.Timestamp(days[-1]))]
    # 周一起始
    first_wd = days[0].weekday()
    cells = ["<div class='mc empty'></div>"] * first_wd
    for d in days:
        rec = sub[sub["work_date"] == pd.Timestamp(d)]
        if rec.empty:
            cls = "free"
            txt = str(d.day)
        else:
            rec = rec.iloc[0]
            ot = _cell_occ(rec.get("occupancy_type"))
            dt = _cell_occ(rec.get("day_type"))
            ref = _cell_occ(rec.get("occupancy_ref"))
            if dt in ("weekend", "holiday"):
                cls, txt = "weekend", str(d.day)
            elif ot == "leave":
                cls, txt = "leave", f"{d.day}<br/><b>{ref or 'L'}</b>"
            elif ot == "training":
                cls, txt = "training", f"{d.day}<br/><b>{ref or 'T'}</b>"
            elif ot == "engagement":
                cls, txt = "engagement", f"{d.day}<br/><b>{(ref[:4] if ref else 'G')}</b>"
            elif ot in ("opportunity", "opportunity_tentative"):
                mark = "OT" if ot == "opportunity_tentative" else "O"
                cls, txt = "opportunity", f"{d.day}<br/><b>{(ref[:4] if ref else mark)}</b>"
            else:
                # 无占用 / 未知类型 → 白色空闲（勿把 NaN 当成 other）
                cls, txt = "free", str(d.day)
        cells.append(f"<div class='mc {cls}'>{txt}</div>")
    dow = "".join(f"<div class='dow'>{x}</div>" for x in ["一", "二", "三", "四", "五", "六", "日"])
    st.markdown(f"""
    <style>.mini{{display:grid;grid-template-columns:repeat(7,1fr);gap:3px;max-width:420px}}
    .mini .dow{{text-align:center;font-size:0.66rem;color:#6b7280;font-weight:700;padding:2px}}
    .mc{{min-height:42px;border:1px solid #e2e5ee;border-radius:4px;padding:2px;font-size:0.6rem;text-align:center}}
    .mc.empty{{border:none}}
    .mc.free{{background:#fff;color:#11233b}}
    .mc.weekend{{background:#969696;color:#fff}}
    .mc.leave{{background:#ffc107;color:#11233b}}
    .mc.training{{background:#ff9800;color:#fff}}
    .mc.engagement{{background:#00c853;color:#fff}}
    .mc.opportunity{{background:#00bcd4;color:#fff}}
    </style>
    <div class="mini">{dow}{"".join(cells)}</div>""", unsafe_allow_html=True)
    st.caption("白=空闲 · 黄=leave · 橙=training · 绿=engagement · 青=opportunity · 灰=周末/假日")


def _run_validate(staffno, f):
    sig = (staffno, f["begin"], f["end"], f["occ"], f["ref"])
    cal = load_all()["calendar"]
    sub = cal[
        (cal["StaffNo"] == staffno)
        & (cal["work_date"] >= pd.Timestamp(f["begin"]))
        & (cal["work_date"] <= pd.Timestamp(f["end"]))
    ]
    conflicts = sub[
        (sub["day_type"] == "workday")
        & (sub["occupancy_type"].notna())
        & (sub["occupancy_type"] != "")
    ]
    items = [
        f"{r['work_date'].strftime('%d/%m/%Y')} · {r.get('occupancy_type') or ''} · {r.get('occupancy_ref') or ''}"
        for _, r in conflicts.iterrows()
    ]
    st.session_state["tsns_npt_conflict_result"] = {"sig": sig, "ok": conflicts.empty, "items": items}


def _conflict(staffno, f):
    st.markdown("##### 冲突校验")
    if st.button("验证", type="primary", key="tsns_npt_add_validate"):
        _run_validate(staffno, f)
    sig = (staffno, f["begin"], f["end"], f["occ"], f["ref"])
    result = st.session_state.get("tsns_npt_conflict_result")
    if not result or result.get("sig") != sig:
        st.info("尚未验证，请先点击「验证」。")
        return False

    if result["ok"]:
        ui_common.alert("success", "无冲突", "所选工作日均可写入 leave/training。")
        return True

    items = "".join(f"<li>{x}</li>" for x in result["items"])
    ui_common.alert(
        "warning",
        "存在占用冲突",
        f"以下日期已有占用。确认后仍可覆盖写入（原型规则：提示后确认再写）。<ul>{items}</ul>",
    )
    return False


def _do_add(rec, f):
    cal = load_all()["calendar"].copy()
    # 与日历列对齐为 Timestamp，避免 date/Timestamp 混用导致 isin 匹配失败、覆盖写丢行
    cal["work_date"] = pd.to_datetime(cal["work_date"])
    cur = f["begin"]
    new = []
    while cur <= f["end"]:
        if cur.weekday() < 5:
            new.append({
                "staff_name": rec["Staff"],
                "StaffNo": rec["StaffNo"],
                "work_date": pd.Timestamp(cur),
                "day_type": "workday",
                "occupancy_type": f["occ"],
                "occupancy_ref": f["ref"],
                "Opp_code": None,
                "is_bookable": False,
                "last_updated": now_stamp(),
            })
        cur += timedelta(days=1)
    days = [n["work_date"] for n in new]
    mask = (cal["StaffNo"] == rec["StaffNo"]) & (cal["work_date"].isin(days))
    cal = pd.concat([cal[~mask], pd.DataFrame(new)], ignore_index=True)
    save_staff_calendar(cal)
    from src.data_loader import clear_data_cache
    clear_data_cache()


def _delete():
    st.subheader("删除非项目时间")
    st.caption("选择员工 → 勾选 leave/training 记录 → 确认后释放为空闲（不改周末/公共假日）。")
    f = st.session_state.tsns_npt_del
    c1, c2 = st.columns([2, 1])
    f["name"] = c1.text_input(
        "员工姓名 *", value=f["name"], placeholder="输入英文或中文姓名检索…", key="tsns_npt_del_name",
    )
    pool = search_staff(f["name"])
    if pool.empty:
        st.warning("无匹配员工。")
        return
    opts = pool["StaffNo"].tolist()
    f["staffno"] = c2.selectbox(
        "匹配员工", opts, format_func=lambda no: _staff_label(pool, no),
        index=opts.index(f["staffno"]) if f["staffno"] in opts else 0,
        key="tsns_npt_del_staffno",
    )
    c1, c2 = st.columns(2)
    f["occ"] = c1.selectbox(
        "筛选占用类型", [""] + ["leave", "training"],
        index=([""] + ["leave", "training"]).index(f["occ"]) if f["occ"] else 0,
        key="tsns_npt_del_occ",
    )
    f["year"] = c2.selectbox(
        "年份", [2025, 2026, 2027],
        index=[2025, 2026, 2027].index(f["year"]), key="tsns_npt_del_year",
    )

    cal = load_all()["calendar"]
    sub = cal[(cal["StaffNo"] == f["staffno"]) & (cal["occupancy_type"].isin(["leave", "training"]))]
    sub = sub[(sub["work_date"] >= pd.Timestamp(date(f["year"], 1, 1))) & (sub["work_date"] <= pd.Timestamp(date(f["year"], 12, 31)))]
    if f["occ"]:
        sub = sub[sub["occupancy_type"] == f["occ"]]
    if sub.empty:
        st.info("该员工无可删除的 leave/training 记录。")
        return
    show = sub.copy()
    show["work_date"] = show["work_date"].dt.strftime("%d/%m/%Y")
    show["选择"] = False
    edited = st.data_editor(show[["选择", "work_date", "occupancy_type", "occupancy_ref", "day_type"]],
                            use_container_width=True, hide_index=True, key="tsns_npt_del_editor")
    if st.button("删除所选", type="primary", key="tsns_npt_del_confirm"):
        sel_dates = pd.to_datetime(edited[edited["选择"]]["work_date"], format="%d/%m/%Y")
        cal = cal[~((cal["StaffNo"] == f["staffno"]) & (cal["work_date"].isin(sel_dates)) & (cal["occupancy_type"].isin(["leave", "training"])))]
        save_staff_calendar(cal)
        from src.data_loader import clear_data_cache
        clear_data_cache()
        st.success(f"已释放 {len(sel_dates)} 天为空闲。")
        st.rerun()
