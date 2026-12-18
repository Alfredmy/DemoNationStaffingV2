"""模块四 · 非项目时间管理。新增 / 删除 leave / training，仅写 Staff Calendar。"""
from __future__ import annotations

import calendar as _cal
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from src import enums, ui_common
from src.auth import current_role
from src.capacity import (
    apply_project_adjust_for_npt,
    check_capacity,
    iter_staff_workdays,
    plan_project_adjust_for_npt,
)
from src.data_loader import (
    load_project_list,
    load_staff_calendar_for_staff,
    normalize_opp_code,
    search_staff,
)
from src.npt_write import add_non_project_time, delete_non_project_time
from src.visibility import filter_by_visibility


def _init():
    s = st.session_state
    today = date.today()
    # 版本号变更时刷新默认值（避免旧 session 仍锁在示意姓名/日期）
    if s.get("tsns_npt_defaults_ver") != 5:
        s["tsns_npt_defaults_ver"] = 5
        s["tsns_npt_add"] = {
            "name": "jack", "staffno": "", "occ": "leave", "ref": "AL", "allocation_pct": 100,
            "begin": today, "end": today, "month": today.month, "year": today.year,
        }
        s["tsns_npt_del"] = {
            "name": "jack", "staffno": "", "occ": "",
            "month": today.month, "year": today.year,
        }
        for k in (
            "tsns_npt_add_begin", "tsns_npt_add_end",
            "tsns_npt_add_name", "tsns_npt_del_name",
            "tsns_npt_add_staffno", "tsns_npt_del_staffno",
        ):
            s.pop(k, None)
    s.setdefault("tsns_npt_tab", "add")
    s.setdefault("tsns_npt_add", {
        "name": "jack", "staffno": "", "occ": "leave", "ref": "AL", "allocation_pct": 100,
        "begin": today, "end": today, "month": today.month, "year": today.year,
    })
    s.setdefault("tsns_npt_del", {
        "name": "jack", "staffno": "", "occ": "",
        "month": today.month, "year": today.year,
    })
    if "allocation_pct" not in s["tsns_npt_add"]:
        s["tsns_npt_add"]["allocation_pct"] = 100


def render_npt_only():
    """供「员工管理」嵌入；仅 NPT 两个子 tab。"""
    _init()
    tab_add, tab_del = st.tabs(["新增 leave / training", "删除非项目时间"])
    with tab_add:
        _add()
    with tab_del:
        _delete()


def render():
    _init()
    st.session_state.tsns_page_title = "模块四 · 非项目时间管理"
    render_npt_only()


def _show_flash(key: str) -> None:
    """展示上一轮写库结果；置顶，避免被长预览挤出视野。"""
    flash = st.session_state.pop(key, None)
    if not flash:
        return
    if isinstance(flash, str):
        kind, msg = "success", flash
    else:
        kind, msg = flash.get("kind", "success"), flash.get("msg", "")
    if not msg:
        return
    if kind == "error":
        st.error(msg)
    elif kind == "warning":
        st.warning(msg)
    else:
        st.success(msg)
    try:
        st.toast(msg, icon="✅" if kind == "success" else ("⚠️" if kind == "warning" else "❌"))
    except Exception:
        pass


def _add():
    st.subheader("新增非项目时间")
    _show_flash("tsns_npt_flash")
    st.caption(
        "仅写入 Staff Calendar（leave / training）。"
        "按 remain=100%−NPT% 调整同日项目（tentative/confirmed）：可并存则保留，"
        "超出则缩%或清空；同日多项目仅留 confirmed优先+先写入；变更写 P0 yield_day，不补人。"
    )
    ui_common.alert(
        "info", "工作流",
        "选人与类型 → 验证（预览项目天调整）→ 确认新增写入 Calendar。",
    )
    f = st.session_state.tsns_npt_add
    c1, c2 = st.columns([2, 1])
    f["name"] = c1.text_input(
        "员工姓名 *", value=f["name"], placeholder="输入英文或中文姓名检索…",
        help="与排班日历相同：对 Staff / Chinese 两列 OR 模糊匹配（Excel + Pandas）",
        key="tsns_npt_add_name",
    )
    if not str(f.get("name") or "").strip():
        st.info("请输入员工姓名检索。")
        return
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
        "写入：工作日 leave/training + allocation_pct；"
        "同日项目按 remain 公式保留/缩%/清空（tentative 与 confirmed 相同），"
        "变更记 yield_day；不自动补人；"
        "同日另一类 NPT（leave↔training）可共存，真实产能合计须 ≤100%。"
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
        "确认新增", type="primary", key="tsns_npt_add_confirm", disabled=busy,
    ):
        request_write("npt_add")
        st.rerun()
    if pending_write_kind() == "npt_add":
        show_busy_banner("npt_add")
        succeeded = False
        err, warn = None, None
        with st.spinner(busy_message("npt_add")):
            try:
                err, warn = _do_add(rec, f)
                succeeded = True
            finally:
                if not succeeded:
                    finish_write()
        if succeeded:
            finish_write()
            if err:
                st.session_state["tsns_npt_flash"] = {"kind": "error", "msg": err}
            else:
                nm = f"{rec.get('Staff') or ''}({rec['StaffNo']})"
                b_s = f["begin"].strftime("%Y/%m/%d") if f.get("begin") else ""
                e_s = f["end"].strftime("%Y/%m/%d") if f.get("end") else b_s
                span = b_s if b_s == e_s else f"{b_s}–{e_s}"
                pct = int(f.get("allocation_pct") or 100)
                msg = (
                    f"新增成功：{nm} · {f.get('occ')} / {f.get('ref')} · "
                    f"{pct}% · {span} 已写入 Staff Calendar。"
                )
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
    cal = filter_by_visibility(
        load_staff_calendar_for_staff(staffno),
        current_role(),
        table="staff_calendar",
    )
    # Opp → (项目名, 合伙人)，供 confirmed / tentative tooltip
    pl = load_project_list()
    proj_meta: dict[str, tuple[str, str]] = {}
    if pl is not None and not pl.empty and "Opp_code" in pl.columns:
        for _, pr in pl.iterrows():
            ok = normalize_opp_code(pr.get("Opp_code"))
            # normalize 空值可能为 pd.NA；勿用 `if not ok`（bool(NA) 抛 TypeError）
            if ok is None or pd.isna(ok):
                continue
            opp_key = str(ok).strip()
            if not opp_key or opp_key.lower() in ("nan", "none", "<na>"):
                continue
            nm = _cell_occ(pr.get("Engagement_Name")) if "Engagement_Name" in pl.columns else ""
            ep = _cell_occ(pr.get("EP")) if "EP" in pl.columns else ""
            proj_meta[opp_key] = (nm, ep)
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
        # 同日多占用：拼标签；底色与排班日历一致（confirmed 绿 / tentative 青）
        # 若当日有 50% leave/training → 统一用 leave 黄底（含与 confirmed 并存）
        bits = []
        tips = []
        cls = "free"
        npt_50 = False
        tent_max = 0
        for _, row in day_rows.iterrows():
            ot = _cell_occ(row.get("occupancy_type"))
            dt = _cell_occ(row.get("day_type"))
            ref = _cell_occ(row.get("occupancy_ref"))
            row_opp = normalize_opp_code(row.get("Opp_code"))
            if row_opp is None or pd.isna(row_opp):
                opp_s = ""
            else:
                opp_s = str(row_opp).strip()
                if opp_s.lower() in ("nan", "none", "<na>"):
                    opp_s = ""
            try:
                pct = int(float(row.get("allocation_pct"))) if pd.notna(row.get("allocation_pct")) else None
            except (TypeError, ValueError):
                pct = None
            pct_s = f"{pct}" if pct in (50, 100) else ""
            pct_i = pct if pct in (50, 100) else None
            if dt in ("weekend", "holiday") or ot in ("weekend", "holiday"):
                cls, bits, tips = "weekend", [str(d.day)], ["周末 / 假日"]
                npt_50 = False
                tent_max = 0
                break
            if ot == "leave":
                if cls == "free":
                    cls = "leave"
                if pct == 50:
                    npt_50 = True
                bits.append(f"L{pct_s or ref or ''}")
                tips.append(f"leave · {ref or '—'} · {pct_i if pct_i is not None else '?'}%")
            elif ot == "training":
                if cls == "free":
                    cls = "training"
                if pct == 50:
                    npt_50 = True
                bits.append(f"T{pct_s or ref or ''}")
                tips.append(f"training · {ref or '—'} · {pct_i if pct_i is not None else '?'}%")
            elif ot == "confirmed":
                if cls == "free":
                    cls = "confirmed100" if pct == 100 else "confirmed50"
                bits.append(f"C{pct_s}")
                nm0, ep0 = proj_meta.get(opp_s, ("", ""))
                pname = ref or nm0 or opp_s or "—"
                tips.append(
                    f"confirmed | {pname}{pct_i if pct_i is not None else '?'}% · {opp_s or '—'} · {ep0 or '—'}"
                )
            elif ot == "tentative":
                if pct is not None and pct > tent_max:
                    tent_max = pct
                bits.append(f"Tn{pct_s}" if pct_s else "Tn")
                nm0, ep0 = proj_meta.get(opp_s, ("", ""))
                pname = ref or nm0 or opp_s or "—"
                tips.append(
                    f"tentative | {pname}{pct_i if pct_i is not None else '?'}% · {opp_s or '—'} · {ep0 or '—'}"
                )
        if npt_50 and cls != "weekend":
            cls = "leave"
        elif cls == "free" and tent_max:
            # 仅 tentative：与排班日历同色（100 深青 / 50 浅青）
            cls = "tentative100" if tent_max >= 100 else "tentative50"
        if not bits:
            cells.append(f"<div class='mc free'>{d.day}</div>")
        else:
            label = f"{d.day}<br/><b>{'/'.join(bits[:3])}</b>"
            tip_attr = f' title="{escape(" | ".join(tips))}"' if tips else ""
            cells.append(f"<div class='mc {cls}'{tip_attr}>{label}</div>")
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
    .mc.confirmed,.mc.confirmed100{{background:#00c853;color:#fff}}
    .mc.confirmed50{{background:#69f0ae;color:#11233b}}
    .mc.tentative,.mc.tentative100{{background:#00bcd4;color:#fff}}
    .mc.tentative50{{background:#80deea;color:#11233b}}
    </style>
    <div class="mini">{dow}{"".join(cells)}</div>""", unsafe_allow_html=True)
    st.caption(
        "同日多占用会拼显示；白=空闲 · 黄=leave（含当日有 50% leave/training）"
        " · 橙=training100 · 绿=confirmed · 青=tentative（与排班日历同色）"
    )


def _fmt_npt_dates(begin, end) -> str:
    if begin == end:
        return begin.strftime("%Y/%m/%d")
    return f"{begin.strftime('%Y/%m/%d')}–{end.strftime('%Y/%m/%d')}"


def _npt_writable_days(cal: pd.DataFrame, staff_no: str, begin, end) -> list:
    """可写日 = 该员工日历上的工作日（含调休），排除真周末/假日。

    内地/香港假日与调休已按人写在 Staff Calendar；只看本人行，
    不用全局假日集合（避免把另一地区或别人的标记套到此人）。
    """
    return iter_staff_workdays(cal, staff_no, begin, end)


def _fmt_yield_item(y: dict) -> str:
    d = y["work_date"]
    d_s = d.strftime("%d/%m/%Y") if hasattr(d, "strftime") else str(d)
    ot = y.get("occupancy_type") or "project"
    before = float(y.get("allocation_pct") or 0)
    after = float(y.get("after_pct") or 0)
    action = str(y.get("action") or "clear")
    if action == "shrink":
        return (
            f"{d_s} · Opp {y.get('opp_code') or '—'} · {ot} "
            f"{before:.0f}%→{after:.0f}%"
        )
    tag = "同日多项目" if y.get("reason") == "drop_extra" else "清空"
    return (
        f"{d_s} · Opp {y.get('opp_code') or '—'} · {ot} "
        f"{before:.0f}% → {tag}"
    )


def _run_validate(staffno, f):
    """验证：列出已有占用 + 项目天调整预览 + 产能（按调整后日历验）。"""
    pct = int(f.get("allocation_pct") or 100)
    if pct not in (50, 100):
        pct = 100
    sig = (staffno, f["begin"], f["end"], f["occ"], f["ref"], pct)
    sn = str(staffno)
    staff_cal = load_staff_calendar_for_staff(sn)
    writable = _npt_writable_days(staff_cal, sn, f["begin"], f["end"])
    yields = plan_project_adjust_for_npt(
        staff_cal, sn, writable, npt_pct=pct, npt_occ=str(f["occ"]),
    )
    sub = staff_cal[
        (staff_cal["work_date"] >= pd.Timestamp(f["begin"]))
        & (staff_cal["work_date"] <= pd.Timestamp(f["end"]))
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
    yield_items = [_fmt_yield_item(y) for y in yields]
    if not writable:
        cap_ok, cap_reason = False, "所选区间无工作日可写（该员工日历上均为周末/假日）"
    else:
        # 同类型将被覆盖；项目天按 remain 调整后再验产能（仅此人）
        prelim = staff_cal[~(
            (staff_cal["occupancy_type"] == f["occ"])
            & (staff_cal["work_date"] >= pd.Timestamp(f["begin"]))
            & (staff_cal["work_date"] <= pd.Timestamp(f["end"]))
        )].copy()
        prelim, _ = apply_project_adjust_for_npt(
            prelim, sn, writable, npt_pct=pct, npt_occ=str(f["occ"]),
        )
        cap = check_capacity(
            sn, f["begin"], f["end"], f["occ"], pct, cal=prelim, holidays=None,
        )
        cap_ok, cap_reason = cap.ok, (cap.reasons[0] if cap.reasons else "")
    st.session_state["tsns_npt_conflict_result"] = {
        "sig": sig,
        "has_existing": not existing.empty,
        "items": items,
        "yield_items": yield_items,
        "yield_n": len(yields),
        "cap_ok": cap_ok,
        "cap_reason": cap_reason,
        "pct": pct,
        "writable_n": len(writable),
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
            result.get("cap_reason")
            or "按 remain 调整项目天后，真实产能仍不满足。",
        )
        return False

    yield_items = result.get("yield_items") or []
    if yield_items:
        yl = "".join(f"<li>{x}</li>" for x in yield_items)
        ui_common.alert(
            "warning",
            f"将调整 {len(yield_items)} 条项目天",
            f"leave/training 优先；确认后按 remain 保留/缩%/清空（不补人），"
            f"并写 P0 通知（yield_day）。"
            f"<ul>{yl}</ul>",
        )

    if not result.get("has_existing") and not yield_items:
        ui_common.alert(
            "success", "可写入",
            f"所选工作日空闲（或仅将被覆盖的同类型），占用 {pct}% 产能通过。",
        )
        return True

    items = "".join(f"<li>{x}</li>" for x in result.get("items") or [])
    if items:
        ui_common.alert(
            "info",
            "同日其他占用",
            f"产能校验通过（本笔 {pct}%）。确认后覆盖同类型 NPT；"
            f"项目天按上表调整；另一类 NPT 保留。"
            f"<ul>{items}</ul>",
        )
    elif not yield_items:
        ui_common.alert("success", "可写入", f"占用 {pct}% 产能通过。")
    return True


def _do_add(rec, f) -> tuple[str | None, str | None]:
    """返回 (error, warning)。成功时 error=None。按人+日期增量写库。"""
    return add_non_project_time(
        staff_no=str(rec["StaffNo"]),
        staff_name=str(rec.get("Staff") or ""),
        begin=f["begin"],
        end=f["end"],
        occ=str(f.get("occ") or "leave"),
        ref=str(f.get("ref") or ""),
        allocation_pct=int(f.get("allocation_pct") or 100),
    )


def _delete():
    st.subheader("删除非项目时间")
    _show_flash("tsns_npt_del_flash")
    st.caption("选择员工 → 勾选 leave/training 记录 → 确认后释放为空闲（不改周末/公共假日）。")
    f = st.session_state.tsns_npt_del
    c1, c2 = st.columns([2, 1])
    f["name"] = c1.text_input(
        "员工姓名 *", value=f["name"], placeholder="输入英文或中文姓名检索…", key="tsns_npt_del_name",
    )
    if not str(f.get("name") or "").strip():
        st.info("请输入员工姓名检索。")
        return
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

    cal = load_staff_calendar_for_staff(f["staffno"])
    sub = cal[cal["occupancy_type"].isin(["leave", "training"])]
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
        sel = edited[edited["选择"] == True]  # noqa: E712
        if sel.empty:
            st.warning("请先勾选要删除的记录。")
            return
        sel_dates = pd.to_datetime(sel["work_date"], format="%d/%m/%Y")
        pool_hit = search_staff(f["name"])
        nm = str(f["staffno"])
        if not pool_hit.empty and f["staffno"] in pool_hit["StaffNo"].astype(str).tolist():
            nm = f"{pool_hit[pool_hit['StaffNo'].astype(str)==str(f['staffno'])].iloc[0]['Staff']}({f['staffno']})"
        err, ok_msg = delete_non_project_time(
            staff_no=str(f["staffno"]),
            staff_label=nm,
            work_dates=list(sel_dates),
        )
        if err:
            st.session_state["tsns_npt_del_flash"] = {"kind": "error", "msg": err}
        else:
            st.session_state["tsns_npt_del_flash"] = {
                "kind": "success",
                "msg": ok_msg or f"删除成功：已释放 {nm}。",
            }
        st.rerun()
