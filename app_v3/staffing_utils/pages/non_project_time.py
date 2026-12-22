"""模块四 · 非项目时间管理。新增 / 删除 leave / training，仅写 Staff Calendar。"""
from __future__ import annotations

import calendar as _cal
from datetime import date, timedelta

import pandas as pd
import streamlit as st

from src import enums, ui_common
from src.auth import current_role
from src.budget import holidays_from_calendar
from src.capacity import check_capacity, recheck_tentative_after_shrink
from src.data_loader import load_all, search_staff
from src.data_writer import now_stamp
from src.visibility import filter_by_visibility
from src.write_gateway import write_staff_calendar


def _init():
    s = st.session_state
    today = date.today()
    # 版本号变更时刷新默认值（避免旧 session 仍锁在示意日期）
    if s.get("tsns_npt_defaults_ver") != 3:
        s["tsns_npt_defaults_ver"] = 3
        s["tsns_npt_add"] = {
            "name": "李娜", "staffno": "", "occ": "leave", "ref": "AL", "allocation_pct": 100,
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
        "name": "李娜", "staffno": "", "occ": "leave", "ref": "AL", "allocation_pct": 100,
        "begin": today, "end": today, "month": today.month, "year": today.year,
    })
    s.setdefault("tsns_npt_del", {
        "name": "李娜", "staffno": "", "occ": "",
        "month": today.month, "year": today.year,
    })
    if "allocation_pct" not in s["tsns_npt_add"]:
        s["tsns_npt_add"]["allocation_pct"] = 100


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

    c1, c2, c3 = st.columns(3)
    f["occ"] = c1.selectbox(
        "占用类型", ["leave", "training"],
        index=["leave", "training"].index(f["occ"]), key="tsns_npt_add_occ",
    )
    refs = enums.LEAVE_REFS if f["occ"] == "leave" else enums.TRAINING_REFS
    f["ref"] = c2.selectbox(
        "占用子类型 occupancy_ref", refs,
        index=refs.index(f["ref"]) if f["ref"] in refs else 0, key="tsns_npt_add_ref",
    )
    pct_opts = [50, 100]
    cur_pct = int(f.get("allocation_pct") or 100)
    if cur_pct not in pct_opts:
        cur_pct = 100
    f["allocation_pct"] = c3.selectbox(
        "占用比例 *", pct_opts, index=pct_opts.index(cur_pct),
        key="tsns_npt_add_pct", format_func=lambda x: f"{x}%",
    )
    c1, c2 = st.columns(2)
    f["begin"] = c1.date_input("开始日期 *", value=f["begin"], key="tsns_npt_add_begin")
    f["end"] = c2.date_input("结束日期 *", value=f["end"], help="须 ≥ 开始日期", key="tsns_npt_add_end")

    c1, c2 = st.columns([1.3, 1])
    with c1:
        _month_preview(rec["StaffNo"], f)
    with c2:
        _conflict(rec["StaffNo"], f)
    ui_common.note_banner(
        "写入：工作日 leave/training + allocation_pct；与项目占用可同日并存（真实产能 ≤100）；"
        "同日已有占用时「验证」会提示共存，只要产能够仍可确认写入；"
        "写入后复检 tentative 门槛（仅告警不自动移除）。"
    )
    flash = st.session_state.pop("tsns_npt_flash", None)
    if flash:
        kind, msg = flash.get("kind", "success"), flash.get("msg", "")
        if kind == "error":
            st.error(msg)
        elif kind == "warning":
            st.warning(msg)
        else:
            st.success(msg)
    if st.button("确认新增", type="primary", key="tsns_npt_add_confirm"):
        err, warn = _do_add(rec, f)
        if err:
            st.session_state["tsns_npt_flash"] = {"kind": "error", "msg": err}
        else:
            msg = "已写入 Staff Calendar。"
            if warn:
                msg += f" {warn}"
            st.session_state["tsns_npt_flash"] = {
                "kind": "warning" if warn else "success",
                "msg": msg,
            }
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
    cal = filter_by_visibility(load_all()["calendar"], current_role(), table="staff_calendar")
    days = [date(f["year"], f["month"], d) for d in range(1, _cal.monthrange(f["year"], f["month"])[1] + 1)]
    sub = cal[(cal["StaffNo"] == staffno) & (cal["work_date"] >= pd.Timestamp(days[0])) & (cal["work_date"] <= pd.Timestamp(days[-1]))]
    # 周一起始
    first_wd = days[0].weekday()
    cells = ["<div class='mc empty'></div>"] * first_wd
    for d in days:
        day_rows = sub[sub["work_date"] == pd.Timestamp(d)]
        if day_rows.empty:
            cells.append(f"<div class='mc free'>{d.day}</div>")
            continue
        # 同日多占用：拼标签；底色取首条真实占用
        bits = []
        cls = "free"
        for _, row in day_rows.iterrows():
            ot = _cell_occ(row.get("occupancy_type"))
            dt = _cell_occ(row.get("day_type"))
            ref = _cell_occ(row.get("occupancy_ref"))
            try:
                pct = int(float(row.get("allocation_pct"))) if pd.notna(row.get("allocation_pct")) else None
            except (TypeError, ValueError):
                pct = None
            pct_s = f"{pct}" if pct in (50, 100) else ""
            if dt in ("weekend", "holiday") or ot in ("weekend", "holiday"):
                cls, bits = "weekend", [str(d.day)]
                break
            if ot == "leave":
                if cls == "free":
                    cls = "leave"
                bits.append(f"L{pct_s or ref or ''}")
            elif ot == "training":
                if cls == "free":
                    cls = "training"
                bits.append(f"T{pct_s or ref or ''}")
            elif ot == "confirmed":
                if cls == "free":
                    cls = "confirmed"
                bits.append(f"C{pct_s}")
            elif ot == "tentative":
                bits.append("Tn")
        if not bits:
            cells.append(f"<div class='mc free'>{d.day}</div>")
        else:
            label = f"{d.day}<br/><b>{'/'.join(bits[:3])}</b>"
            cells.append(f"<div class='mc {cls}'>{label}</div>")
    dow = "".join(f"<div class='dow'>{x}</div>" for x in ["一", "二", "三", "四", "五", "六", "日"])
    st.markdown(f"""
    <style>.mini{{display:grid;grid-template-columns:repeat(7,1fr);gap:3px;max-width:420px}}
    .mini .dow{{text-align:center;font-size:0.66rem;color:#6b7280;font-weight:700;padding:2px}}
    .mc{{min-height:42px;border:1px solid #e2e5ee;border-radius:4px;padding:2px;font-size:0.55rem;text-align:center}}
    .mc.empty{{border:none}}
    .mc.free{{background:#fff;color:#11233b}}
    .mc.weekend{{background:#969696;color:#fff}}
    .mc.leave{{background:#ffc107;color:#11233b}}
    .mc.training{{background:#ff9800;color:#fff}}
    .mc.confirmed{{background:#00c853;color:#fff}}
    .mc.tentative{{background:#00bcd4;color:#fff}}
    </style>
    <div class="mini">{dow}{"".join(cells)}</div>""", unsafe_allow_html=True)
    st.caption("同日多占用会拼显示，如 L50/T50；白=空闲 · 黄=leave · 橙=training · 绿=confirmed")


def _fmt_npt_dates(begin, end) -> str:
    if begin == end:
        return begin.strftime("%Y/%m/%d")
    return f"{begin.strftime('%Y/%m/%d')}–{end.strftime('%Y/%m/%d')}"


def _run_validate(staffno, f):
    """验证：列出已有占用 + 产能是否可写（共存 ≠ 禁止）。"""
    pct = int(f.get("allocation_pct") or 100)
    if pct not in (50, 100):
        pct = 100
    sig = (staffno, f["begin"], f["end"], f["occ"], f["ref"], pct)
    cal = load_all()["calendar"]
    sub = cal[
        (cal["StaffNo"].astype(str) == str(staffno))
        & (cal["work_date"] >= pd.Timestamp(f["begin"]))
        & (cal["work_date"] <= pd.Timestamp(f["end"]))
    ]
    existing = sub[
        (sub["day_type"] == "workday")
        & (sub["occupancy_type"].notna())
        & (sub["occupancy_type"].astype(str).str.strip() != "")
        & (sub["occupancy_type"].astype(str).str.lower() != "nan")
    ]
    items = [
        f"{r['work_date'].strftime('%d/%m/%Y')} · {r.get('occupancy_type') or ''} "
        f"· {r.get('occupancy_ref') or ''} · {r.get('allocation_pct') or ''}%"
        for _, r in existing.iterrows()
    ]
    # 同类型将被覆盖，产能检查时排除
    prelim = cal[~(
        (cal["StaffNo"].astype(str) == str(staffno))
        & (cal["occupancy_type"] == f["occ"])
        & (cal["work_date"] >= pd.Timestamp(f["begin"]))
        & (cal["work_date"] <= pd.Timestamp(f["end"]))
    )].copy()
    holidays = holidays_from_calendar()
    cap = check_capacity(
        staffno, f["begin"], f["end"], f["occ"], pct, cal=prelim, holidays=holidays,
    )
    st.session_state["tsns_npt_conflict_result"] = {
        "sig": sig,
        "has_existing": not existing.empty,
        "items": items,
        "cap_ok": cap.ok,
        "cap_reason": cap.reasons[0] if cap.reasons else "",
        "pct": pct,
    }


def _conflict(staffno, f):
    st.markdown("##### 冲突 / 产能校验")
    if st.button("验证", type="primary", key="tsns_npt_add_validate"):
        _run_validate(staffno, f)
    pct = int(f.get("allocation_pct") or 100)
    if pct not in (50, 100):
        pct = 100
    sig = (staffno, f["begin"], f["end"], f["occ"], f["ref"], pct)
    result = st.session_state.get("tsns_npt_conflict_result")
    if not result or result.get("sig") != sig:
        st.info("尚未验证，请先点击「验证」（可选；确认新增时仍会再验产能）。")
        return False

    if not result.get("cap_ok"):
        ui_common.alert(
            "danger",
            "产能不足，无法写入",
            result.get("cap_reason") or "真实产能或 tentative 门槛不满足。",
        )
        return False

    if not result.get("has_existing"):
        ui_common.alert("success", "可写入", f"所选工作日空闲（或仅将被覆盖的同类型），占用 {pct}% 产能通过。")
        return True

    items = "".join(f"<li>{x}</li>" for x in result["items"])
    ui_common.alert(
        "warning",
        "同日已有其他占用（可共存）",
        f"产能校验通过（本笔 {pct}%）。同日 leave+training / 项目可并存，真实产能合计须 ≤100%。"
        f"确认新增将<strong>保留</strong>其他类型占用，仅覆盖同类型。<ul>{items}</ul>",
    )
    return True


def _do_add(rec, f) -> tuple[str | None, str | None]:
    """返回 (error, warning)。成功时 error=None。"""
    cal = load_all()["calendar"].copy()
    cal["work_date"] = pd.to_datetime(cal["work_date"])
    staff_no = str(rec["StaffNo"])
    pct = int(f.get("allocation_pct") or 100)
    if pct not in (50, 100):
        pct = 100
    holidays = holidays_from_calendar()
    # 排除将要被同类型覆盖的旧 NPT 后再验产能
    prelim = cal[~(
        (cal["StaffNo"].astype(str) == staff_no)
        & (cal["occupancy_type"] == f["occ"])
        & (cal["work_date"] >= pd.Timestamp(f["begin"]))
        & (cal["work_date"] <= pd.Timestamp(f["end"]))
    )].copy()
    cap = check_capacity(
        staff_no, f["begin"], f["end"], f["occ"], pct,
        cal=prelim, holidays=holidays,
    )
    if not cap.ok:
        return (f"产能不足：{cap.reasons[0] if cap.reasons else '区间内不可订'}", None)

    cur = f["begin"]
    new = []
    while cur <= f["end"]:
        if cur.weekday() < 5 and cur not in holidays:
            new.append({
                "staff_name": rec["Staff"],
                "StaffNo": staff_no,
                "work_date": pd.Timestamp(cur),
                "day_type": "workday",
                "occupancy_type": f["occ"],
                "occupancy_ref": f["ref"],
                "Opp_code": None,
                "allocation_pct": pct,
                "is_bookable": False,
                "last_updated": now_stamp(),
            })
        cur += timedelta(days=1)
    if not new:
        return ("所选区间无工作日可写（周末/假日已跳过）。", None)
    days = [n["work_date"] for n in new]
    # 仅覆盖同类型 NPT + 空闲模板，保留项目占用与另一类 NPT
    drop = (
        (cal["StaffNo"].astype(str) == staff_no)
        & (cal["work_date"].isin(days))
        & (
            (cal["occupancy_type"] == f["occ"])
            | cal["occupancy_type"].isna()
            | (cal["occupancy_type"].astype(str).str.strip() == "")
            | (cal["occupancy_type"].astype(str).str.lower() == "nan")
        )
    )
    cal = pd.concat([cal[~drop], pd.DataFrame(new)], ignore_index=True)
    name = str(rec["Staff"])
    date_txt = _fmt_npt_dates(f["begin"], f["end"])
    write_staff_calendar(
        cal,
        action_type="npt_add",
        source="ui",
        staff_no=staff_no,
    summary=(
        f"新增非项目时间 · {f['occ']}/{f['ref']} · {name}({staff_no}) "
        f"· {pct}% · {date_txt}"
    ),
        level="P2",
    )
    from src.data_loader import clear_data_cache
    clear_data_cache()
    cal2 = load_all()["calendar"]
    warns = recheck_tentative_after_shrink(
        staff_no, f["begin"], f["end"], cal=cal2, holidays=holidays,
    )
    warn_msg = None
    if warns:
        warn_msg = f"触发 {len(warns)} 条 tentative 产能告警（P0，见通知中心/操作日志）。"
    return (None, warn_msg)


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
    flash = st.session_state.pop("tsns_npt_del_flash", None)
    if flash:
        st.success(flash)
    if st.button("删除所选", type="primary", key="tsns_npt_del_confirm"):
        sel = edited[edited["选择"] == True]  # noqa: E712
        if sel.empty:
            st.warning("请先勾选要删除的记录。")
            return
        sel_dates = pd.to_datetime(sel["work_date"], format="%d/%m/%Y")
        date_list = sorted({d.strftime("%Y/%m/%d") for d in sel_dates})
        if len(date_list) == 1:
            date_txt = date_list[0]
        else:
            date_txt = f"{date_list[0]}–{date_list[-1]}"
        pool_hit = search_staff(f["name"])
        nm = f["staffno"]
        if not pool_hit.empty and f["staffno"] in pool_hit["StaffNo"].astype(str).tolist():
            nm = f"{pool_hit[pool_hit['StaffNo'].astype(str)==str(f['staffno'])].iloc[0]['Staff']}({f['staffno']})"
        cal = cal[~((cal["StaffNo"] == f["staffno"]) & (cal["work_date"].isin(sel_dates)) & (cal["occupancy_type"].isin(["leave", "training"])))]
        write_staff_calendar(
            cal,
            action_type="npt_del",
            source="ui",
            staff_no=str(f["staffno"]),
            summary=f"删除非项目时间 · {nm} · {date_txt}",
            level="P2",
        )
        from src.data_loader import clear_data_cache
        clear_data_cache()
        st.session_state["tsns_npt_del_flash"] = f"已释放 {len(sel_dates)} 天为空闲：{date_txt}"
        st.rerun()
