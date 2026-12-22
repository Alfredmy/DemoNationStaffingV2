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
    s.setdefault("npt_tab", "add")
    s.setdefault("npt_add", {"name": "李娜", "staffno": "", "occ": "leave", "ref": "AL",
                             "begin": date(2026, 7, 13), "end": date(2026, 7, 15), "month": 7, "year": 2026})
    s.setdefault("npt_del", {"name": "李娜", "staffno": "", "occ": "", "month": 7, "year": 2026})


def render():
    _init()
    st.session_state.page_title = "模块四 · 非项目时间管理"
    tab_add, tab_del = st.tabs(["新增 leave / training", "删除非项目时间"])
    with tab_add:
        _add()
    with tab_del:
        _delete()


def _add():
    st.subheader("新增非项目时间")
    st.caption("仅写入 Staff Calendar（leave / training）。不涉及预算、Project List、Project Experience、推荐算法。")
    ui_common.alert("info", "工作流", "选人与类型 → 冲突校验（有冲突可确认后仍写入）→ 确认新增写入 Calendar。")
    f = st.session_state.npt_add
    pool = search_staff(f["name"])
    c1, c2 = st.columns([2, 1])
    c1.text_input("员工姓名 *", value=f["name"], placeholder="输入英文或中文姓名检索…",
                 help="与排班日历相同：对 Staff / Chinese 两列 OR 模糊匹配（Excel + Pandas）", key="npt_add_name")
    if c1.button("检索"):
        st.rerun()
    if pool.empty:
        st.warning("无匹配员工。")
        return
    opts = pool["StaffNo"].tolist()
    f["staffno"] = c2.selectbox("匹配员工", opts,
                               format_func=lambda no: _staff_label(pool, no),
                               index=opts.index(f["staffno"]) if f["staffno"] in opts else 0)
    rec = pool[pool["StaffNo"] == f["staffno"]].iloc[0]
    st.caption(f"已选：**{rec['Staff']} / {rec.get('Chinese','')}** · {rec['StaffNo']} · {rec['Location']} · {rec['Grade']}")

    c1, c2 = st.columns(2)
    f["occ"] = c1.selectbox("占用类型", ["leave", "training"], index=["leave", "training"].index(f["occ"]))
    refs = enums.LEAVE_REFS if f["occ"] == "leave" else enums.TRAINING_REFS
    f["ref"] = c2.selectbox("占用子类型 occupancy_ref", refs, index=refs.index(f["ref"]) if f["ref"] in refs else 0)
    c1, c2 = st.columns(2)
    f["begin"] = c1.date_input("开始日期 *", value=f["begin"])
    f["end"] = c2.date_input("结束日期 *", value=f["end"], help="须 ≥ 开始日期")

    c1, c2 = st.columns([1.3, 1])
    with c1:
        _month_preview(rec["StaffNo"], f)
    with c2:
        _conflict(rec["StaffNo"], f)
    ui_common.note_banner("写入：工作日 occupancy_type / occupancy_ref，is_bookable=False；周末/假日保持原样")
    if st.button("确认新增", type="primary"):
        _do_add(rec, f)
        st.success("已写入 Staff Calendar。")
        st.rerun()


def _staff_label(pool, no):
    r = pool[pool["StaffNo"] == no].iloc[0]
    return f"{r['Staff']} / {r.get('Chinese','')}（{no}）"


def _month_preview(staffno, f):
    st.markdown("##### 当月占用预览")
    c1, c2, c3 = st.columns(3)
    if c1.button("上一月"):
        f["month"] = f["month"] - 1 or 12
        if f["month"] == 12:
            f["year"] -= 1
        st.rerun()
    if c2.button("本月"):
        f["year"], f["month"] = 2026, 7
        st.rerun()
    if c3.button("下一月"):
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
            ot = rec.get("occupancy_type") or ""
            dt = rec.get("day_type") or ""
            if dt == "weekend":
                cls, txt = "weekend", str(d.day)
            elif ot == "leave":
                cls, txt = "leave", f"{d.day}<br/><b>{rec.get('occupancy_ref','')}</b>"
            elif ot == "training":
                cls, txt = "training", f"{d.day}<br/><b>{rec.get('occupancy_ref','')}</b>"
            elif ot == "engagement":
                cls, txt = "engagement", f"{d.day}<br/><b>G</b>"
            else:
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
    </style>
    <div class="mini">{dow}{"".join(cells)}</div>""", unsafe_allow_html=True)
    st.caption("黄 = leave · 浅橙 = training · 绿 = 项目占用（不可在此删除）")


def _conflict(staffno, f):
    st.markdown("##### 冲突校验")
    cal = load_all()["calendar"]
    sub = cal[(cal["StaffNo"] == staffno) & (cal["work_date"] >= pd.Timestamp(f["begin"])) & (cal["work_date"] <= pd.Timestamp(f["end"]))]
    conflicts = sub[(sub["day_type"] == "workday") & (sub["occupancy_type"].notna()) & (sub["occupancy_type"] != "")]
    if conflicts.empty:
        ui_common.alert("success", "无冲突", "所选工作日均可写入 leave/training。")
    else:
        items = "".join(f"<li>{r['work_date'].strftime('%d/%m/%Y')} · {r.get('occupancy_type','')} · {r.get('occupancy_ref','')}</li>" for _, r in conflicts.iterrows())
        ui_common.alert("warning", "存在占用冲突",
                        f"以下日期已有占用。确认后仍可覆盖写入（原型规则：提示后确认再写）。<ul>{items}</ul>")
    return conflicts.empty


def _do_add(rec, f):
    cal = load_all()["calendar"].copy()
    cur = f["begin"]
    new = []
    while cur <= f["end"]:
        if cur.weekday() < 5:
            new.append({"staff_name": rec["Staff"], "StaffNo": rec["StaffNo"], "work_date": cur,
                        "day_type": "workday", "occupancy_type": f["occ"], "occupancy_ref": f["ref"],
                        "Opp_code": None, "is_bookable": False, "last_updated": now_stamp()})
        cur += timedelta(days=1)
    # 覆盖写
    keep = cal[~((cal["StaffNo"] == rec["StaffNo"]) & (cal["work_date"].isin([n["work_date"] for n in new])))]
    cal = pd.concat([keep, pd.DataFrame(new)], ignore_index=True)
    save_staff_calendar(cal)
    from src.data_loader import clear_data_cache
    clear_data_cache()


def _delete():
    st.subheader("删除非项目时间")
    st.caption("选择员工 → 勾选 leave/training 记录 → 确认后释放为空闲（不改周末/公共假日）。")
    f = st.session_state.npt_del
    pool = search_staff(f["name"])
    c1, c2 = st.columns([2, 1])
    c1.text_input("员工姓名 *", value=f["name"], placeholder="输入英文或中文姓名检索…", key="npt_del_name")
    if c1.button("检索", key="npt_del_search"):
        st.rerun()
    if pool.empty:
        st.warning("无匹配员工。")
        return
    opts = pool["StaffNo"].tolist()
    f["staffno"] = c2.selectbox("匹配员工", opts, format_func=lambda no: _staff_label(pool, no),
                               index=opts.index(f["staffno"]) if f["staffno"] in opts else 0)
    c1, c2 = st.columns(2)
    f["occ"] = c1.selectbox("筛选占用类型", [""] + ["leave", "training"],
                           index=([""] + ["leave", "training"]).index(f["occ"]) if f["occ"] else 0)
    f["year"] = c2.selectbox("年份", [2025, 2026, 2027], index=[2025, 2026, 2027].index(f["year"]))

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
                            use_container_width=True, hide_index=True, key="npt_del_editor")
    if st.button("删除所选", type="primary"):
        sel_dates = pd.to_datetime(edited[edited["选择"]]["work_date"], format="%d/%m/%Y")
        cal = cal[~((cal["StaffNo"] == f["staffno"]) & (cal["work_date"].isin(sel_dates)) & (cal["occupancy_type"].isin(["leave", "training"])))]
        save_staff_calendar(cal)
        from src.data_loader import clear_data_cache
        clear_data_cache()
        st.success(f"已释放 {len(sel_dates)} 天为空闲。")
        st.rerun()
