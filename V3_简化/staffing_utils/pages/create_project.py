"""模块一 · 新建项目（4 步向导）。预算未通过禁止下一步 / 禁止保存。"""
from __future__ import annotations

import uuid
from datetime import date, timedelta

import streamlit as st

from src import enums, ui_common
from src.auth import require_admin
from src.booking_horizon import partner_begin_max, partner_begin_ok
from src.create_apply import step_apply
from src.create_steps import do_create, render_member_assign, step2, step4
from src.data_loader import load_all
from src.em_rules import EM_GRADES, list_em_candidates
from src.lifecycle import OPP_FORMAT_HINT, opp_format_error, resolve_opp_for_create

# Admin：3 步（定人并入 Step1「团队指定」）；Partner 仍用 STEPS_PARTNER
STEPS = [
    ("项目信息", "基本信息 + 团队指定（查询选人）"),
    ("预算初估", "员工 Grade · Member 按 CN 估算"),
    ("确认创建", "精确成本 + 二次确认"),
]
STEPS_PARTNER = [
    ("项目信息", "基本信息 + 员工要求"),
    ("预算初校验", "按员工估算成本"),
    ("抽签提交", "脱敏匹配 + 提交申请"),
    ("申请回执", "人选一览 + Confirmation Letter"),
]
# 升版本会清掉员工 widget key，避免旧状态卡死 Location/删除/添加
_DEFAULTS_VER = 26  # Admin：Step1 定人→预算→确认；员工 Office 默认 SH
# 项目资料上传：暂隐 UI，代码保留；改 True 即可恢复
_SHOW_PROJECT_UPLOADS = False


def _stable_enums() -> dict:
    """enums.* 每次返回新 list，会导致 multiselect/selectbox 选项被当成变更而回滚。"""
    ss = st.session_state
    if ss.get("_tsns_enum_ver") != _DEFAULTS_VER:
        ss["_tsns_enum_ver"] = _DEFAULTS_VER
        ss["_tsns_enum_grades"] = list(enums.GRADES)
        ss["_tsns_enum_locations"] = list(enums.LOCATIONS)
        ss["_tsns_enum_sectors"] = list(enums.SECTORS)
        ss["_tsns_enum_clients"] = list(enums.CLIENT_TYPES)
        ss["_tsns_enum_dirs"] = list(enums.PROJECT_DIRECTIONS)
        ss["_tsns_enum_occ"] = list(enums.OCCUPANCY_TYPES_PROJECT)
    return {
        "grades": ss["_tsns_enum_grades"],
        "locations": ss["_tsns_enum_locations"],
        "sectors": ss["_tsns_enum_sectors"],
        "clients": ss["_tsns_enum_clients"],
        "dirs": ss["_tsns_enum_dirs"],
        "occ": ss["_tsns_enum_occ"],
    }


def _idx(opts, val, default=0):
    try:
        return opts.index(val)
    except (ValueError, AttributeError):
        return default


def _default_dates():
    """开始=今天+7（下周），结束=今天+14。"""
    today = date.today()
    begin = today + timedelta(days=7)
    end = today + timedelta(days=14)
    return begin, end


def _normalize_slot_offices(office) -> list:
    """员工 Location：list；空=不限。兼容旧版 str。"""
    if office is None or office == "":
        return []
    if isinstance(office, str):
        return [office] if office.strip() else []
    if isinstance(office, (list, tuple)):
        return [str(o).strip() for o in office if o is not None and str(o).strip()]
    return []


def _booking_span_md(text: str) -> None:
    """档期摘要：红字，便于扫视。"""
    t = (text or "").strip() or "—"
    st.markdown(
        f"<p style='color:#c62828;font-weight:400;margin:0.35rem 0 0.15rem 0'>{t}</p>",
        unsafe_allow_html=True,
    )


def _col_label(col, text: str, *, required: bool = False) -> None:
    """EM / 团队表头与行号：比默认正文小一号。"""
    star = " <span style='color:#e53935'>*</span>" if required else ""
    col.markdown(
        f"<div style='font-size:0.8rem;font-weight:700;line-height:1.3;"
        f"margin:0.2rem 0'>{text}{star}</div>",
        unsafe_allow_html=True,
    )


def _slot_preview_table(rows: list[dict]) -> None:
    """可订池汇总：小一号字；可订人数列左对齐。"""
    if not rows:
        return
    cols = ["Grade", "Office", "可订人数", "匹配最高分", "匹配最低分"]
    th = "".join(
        f"<th style='text-align:left;padding:4px 10px;border-bottom:1px solid #e2e5ee;"
        f"font-weight:600;white-space:nowrap'>{c}</th>"
        for c in cols
    )
    body = []
    for r in rows:
        tds = []
        for c in cols:
            v = r.get(c, "—")
            tds.append(
                f"<td style='text-align:left;padding:4px 10px;border-bottom:1px solid #f0f1f5;"
                f"white-space:nowrap'>{v}</td>"
            )
        body.append("<tr>" + "".join(tds) + "</tr>")
    st.markdown(
        "<div style='overflow-x:auto;margin:0.15rem 0 0.35rem'>"
        "<table style='font-size:0.75rem;border-collapse:collapse;width:100%;"
        "color:#11233b;line-height:1.35'>"
        f"<thead><tr>{th}</tr></thead>"
        f"<tbody>{''.join(body)}</tbody>"
        "</table></div>",
        unsafe_allow_html=True,
    )


def _sync_slot_booking_with_project(old_begin, old_end, new_begin, new_end) -> bool:
    """项目起止变更时：同步员工 / EM 档期。

    规则（团队与 EM 同一套，不是两套逻辑）：
    - **单段**：视为跟项目窗；项目日一变 → 整段对齐到新项目起止
      （避免一度脱节后 begin 对不上 old_begin、开始日再也跟不动）
    - **多段**：仅端点仍等于旧项目起/止的段跟随；其余手改段保留

    返回是否写回。True 时调用方须 st.rerun()，否则 date_input 旧值会盖回 form。
    """
    from src.booking_segments import apply_segments, em_segs, norm_pct, norm_segments, set_em_segs, to_date

    old_begin, old_end = to_date(old_begin), to_date(old_end)
    new_begin, new_end = to_date(new_begin), to_date(new_end)
    if not (old_begin and old_end and new_begin and new_end):
        return False
    if new_begin == old_begin and new_end == old_end:
        return False

    followed_any = False

    def _rehydrate_slot_widgets(sid: str, slot: dict) -> None:
        for k in list(st.session_state.keys()):
            if not isinstance(k, str):
                continue
            if k in (
                f"tsns_cp_slot_b_{sid}", f"tsns_cp_slot_e_{sid}",
                f"tsns_cp_seg_add_tok_{sid}", f"tsns_cp_seg_add_b_{sid}",
                f"tsns_cp_seg_add_e_{sid}", f"tsns_cp_seg_add_p_{sid}",
            ) or k.startswith(f"tsns_cp_seg_tok_{sid}_") \
                    or k.startswith(f"tsns_cp_seg_b_{sid}_") \
                    or k.startswith(f"tsns_cp_seg_e_{sid}_") \
                    or k.startswith(f"tsns_cp_seg_p_{sid}_"):
                del st.session_state[k]
        st.session_state[f"tsns_cp_slot_b_{sid}"] = slot.get("begin")
        st.session_state[f"tsns_cp_slot_e_{sid}"] = slot.get("end")

    def _rehydrate_em_widgets(form: dict) -> None:
        for k in list(st.session_state.keys()):
            if not isinstance(k, str):
                continue
            if k.startswith("tsns_cp_em_seg_b_") or k.startswith("tsns_cp_em_seg_e_") \
                    or k.startswith("tsns_cp_em_seg_p_") or k.startswith("tsns_cp_em_seg_tok_") \
                    or k.startswith("tsns_cp_em_seg_del_") \
                    or k in (
                        "tsns_cp_em_seg_add_b", "tsns_cp_em_seg_add_e",
                        "tsns_cp_em_seg_add_p", "tsns_cp_em_seg_add_tok",
                        "tsns_cp_em_seg_store",
                    ):
                del st.session_state[k]
        for i, (sb, se, sp) in enumerate(em_segs(form)):
            sp_i = int(sp) if int(sp) in (50, 100) else 100
            st.session_state[f"tsns_cp_em_seg_b_{i}"] = sb
            st.session_state[f"tsns_cp_em_seg_e_{i}"] = se
            st.session_state[f"tsns_cp_em_seg_p_{i}"] = sp_i
            st.session_state[f"tsns_cp_em_seg_tok_{i}"] = (str(sb), str(se), sp_i)
        st.session_state["tsns_cp_em_seg_store"] = {
            "segments": list(form.get("em_segments") or []),
            "begin": form.get("em_begin"),
            "end": form.get("em_end"),
            "allocation_pct": form.get("em_pct") or 100,
        }

    def _follow_multi(segs, *, followed_b: bool, followed_e: bool):
        fixed = []
        for sb, se, sp in segs:
            nb = new_begin if followed_b and sb == old_begin else sb
            ne = new_end if followed_e and se == old_end else se
            if ne >= nb:
                fixed.append((nb, ne, sp))
        return fixed

    # —— 团队成员（与 EM 同一规则）——
    for slot in st.session_state.get("tsns_cp_slots") or []:
        sid = slot.get("id")
        segs = norm_segments(slot)
        if not segs:
            continue
        if len(segs) == 1:
            sb, se, sp = segs[0]
            if (sb, se) == (new_begin, new_end):
                continue
            # 单段：整窗对齐项目（含曾脱节的修复）
            slot.update(apply_segments(slot, [(new_begin, new_end, norm_pct(sp))]))
            followed_any = True
        else:
            slot_b = min(s[0] for s in segs)
            slot_e = max(s[1] for s in segs)
            followed_b = slot_b == old_begin and new_begin != old_begin
            followed_e = slot_e == old_end and new_end != old_end
            # 多段：按各段端点是否仍贴旧项目日
            edge_b = any(s[0] == old_begin for s in segs) and new_begin != old_begin
            edge_e = any(s[1] == old_end for s in segs) and new_end != old_end
            if not (edge_b or edge_e):
                continue
            fixed = _follow_multi(segs, followed_b=edge_b, followed_e=edge_e)
            if not fixed or fixed == segs:
                continue
            slot.update(apply_segments(slot, fixed))
            followed_any = True
        if sid:
            _rehydrate_slot_widgets(sid, slot)

    # —— EM（同一套单段整窗 / 多段端点规则）——
    f = st.session_state.get("tsns_cp_form") or {}
    segs0 = em_segs(f)
    if segs0:
        if len(segs0) == 1:
            sb, se, sp = segs0[0]
            if (sb, se) != (new_begin, new_end):
                set_em_segs(f, [(new_begin, new_end, norm_pct(sp))])
                followed_any = True
                _rehydrate_em_widgets(f)
        else:
            edge_b = any(s[0] == old_begin for s in segs0) and new_begin != old_begin
            edge_e = any(s[1] == old_end for s in segs0) and new_end != old_end
            if edge_b or edge_e:
                fixed = _follow_multi(segs0, followed_b=edge_b, followed_e=edge_e)
                if fixed and fixed != segs0:
                    set_em_segs(f, fixed)
                    followed_any = True
                    _rehydrate_em_widgets(f)

    if followed_any:
        st.session_state["tsns_cp_em_seg_skip_commit"] = True
        st.session_state["tsns_cp_slot_seg_skip_commit"] = True
    return followed_any


def _clear_admin_member_picks() -> None:
    """清空 Admin 团队成员人选与查询缓存（档期/坑位变化后须重查重选）。"""
    st.session_state.tsns_cp_picks = {}
    st.session_state.tsns_cp_pick_ranks = {}
    st.session_state.pop("tsns_cp_assign_cache", None)
    st.session_state.pop("tsns_cp_assign_ok", None)
    for _k in list(st.session_state.keys()):
        if isinstance(_k, str) and _k.startswith("tsns_cp_asg_"):
            del st.session_state[_k]


def _invalidate_em_after_project_date_change(form: dict) -> None:
    """项目日起止变更后：清空已选 EM + 候选缓存，强制按新档期点「查询」重选。

    产能按日期窗口算；旧查询结果 / 旧人选在新窗上可能已不可订。
    本函数在项目 date_input 之后、EM selectbox 之前调用，可直接改 widget key。
    """
    form["em_staff_no"] = ""
    form["em"] = ""
    form["em_grade"] = ""
    st.session_state.pop("tsns_cp_em_cand_cache", None)
    st.session_state["tsns_cp_em_no"] = ""
    st.session_state["tsns_cp_em_need_requery"] = True
    _clear_admin_member_picks()


def _rehydrate_create_booking_widgets() -> None:
    """从 form/slots 重灌日期控件。

    场景：切走模块、或 Step1→抽签再返回。Streamlit 会卸掉未渲染的 date_input，
    再回来常变成「今天」，若不回灌会把错误日期写回 slots。
    """
    from src.booking_segments import norm_segments, suggest_next_segment_span

    f = st.session_state.get("tsns_cp_form") or {}
    pb, pe = f.get("begin"), f.get("end")
    if pb is not None:
        st.session_state["tsns_cp_proj_begin"] = pb
    if pe is not None:
        st.session_state["tsns_cp_proj_end"] = pe
    from src.booking_segments import ensure_em_segs, em_segs
    ensure_em_segs(f)
    for k in list(st.session_state.keys()):
        if isinstance(k, str) and (
            k.startswith("tsns_cp_em_seg_b_")
            or k.startswith("tsns_cp_em_seg_e_")
            or k.startswith("tsns_cp_em_seg_p_")
            or k.startswith("tsns_cp_em_seg_tok_")
        ):
            del st.session_state[k]
    for k in (
        "tsns_cp_em_seg_add_b",
        "tsns_cp_em_seg_add_e",
        "tsns_cp_em_seg_add_tok",
    ):
        st.session_state.pop(k, None)
    for i, (sb, se, sp) in enumerate(em_segs(f)):
        st.session_state[f"tsns_cp_em_seg_b_{i}"] = sb
        st.session_state[f"tsns_cp_em_seg_e_{i}"] = se
        st.session_state[f"tsns_cp_em_seg_p_{i}"] = int(sp) if int(sp) in (50, 100) else 100
        st.session_state[f"tsns_cp_em_seg_tok_{i}"] = (str(sb), str(se), int(sp))
    for slot in st.session_state.get("tsns_cp_slots") or []:
        sid = slot.get("id")
        if not sid:
            continue
        # 清掉旧段控件键，避免 tok 仍匹配但 date_input 已被重置成今天
        prefix = (
            f"tsns_cp_seg_b_{sid}_",
            f"tsns_cp_seg_e_{sid}_",
            f"tsns_cp_seg_p_{sid}_",
            f"tsns_cp_seg_tok_{sid}_",
        )
        for k in list(st.session_state.keys()):
            if isinstance(k, str) and k.startswith(prefix):
                del st.session_state[k]
        for k in (
            f"tsns_cp_seg_add_b_{sid}",
            f"tsns_cp_seg_add_e_{sid}",
            f"tsns_cp_seg_add_tok_{sid}",
        ):
            st.session_state.pop(k, None)
        segs = norm_segments(slot)
        for i, (sb, se, sp) in enumerate(segs):
            st.session_state[f"tsns_cp_seg_b_{sid}_{i}"] = sb
            st.session_state[f"tsns_cp_seg_e_{sid}_{i}"] = se
            st.session_state[f"tsns_cp_seg_p_{sid}_{i}"] = int(sp) if int(sp) in (50, 100) else 100
            st.session_state[f"tsns_cp_seg_tok_{sid}_{i}"] = (str(sb), str(se), int(sp))
        db, de, _room = suggest_next_segment_span(
            segs, project_begin=pb or slot.get("begin"), project_end=pe or slot.get("end"),
        )
        last_end = max((se for _, se, _ in segs), default=None)
        st.session_state[f"tsns_cp_seg_add_b_{sid}"] = db
        st.session_state[f"tsns_cp_seg_add_e_{sid}"] = de
        st.session_state[f"tsns_cp_seg_add_tok_{sid}"] = (
            str(pb or ""), str(pe or ""), str(last_end or ""), str(len(segs)),
        )


def _maybe_rehydrate_on_return_to_step1() -> None:
    """检测回到 Step 1（含抽签页点「上一步」），触发档期控件重灌。"""
    cur = int(st.session_state.get("tsns_cp_step") or 1)
    prev = st.session_state.get("_tsns_cp_prev_step")
    if prev is not None and int(prev) != cur and cur == 1:
        st.session_state["_tsns_cp_rehydrate_dates"] = True
    st.session_state["_tsns_cp_prev_step"] = cur


def _blank_form(begin, end):
    return {
        "name": "", "opp_code": "", "ep": "", "em": "",
        "ep_staff_no": "", "em_staff_no": "",
        "em_grade": "", "em_filter_grades": [], "em_offices": [],
        "em_pct": 100, "em_begin": begin, "em_end": end,
        "em_segments": [{"begin": begin, "end": end, "allocation_pct": 100}],
        # budget / 项目 Sector·Client·Direction / 共享三多选：默认空，须手填
        "budget": None, "frr": 0.22,
        "begin": begin, "end": end, "sector": "",
        "client_type": "", "direction": "", "occupancy_type": "",
        "sectors": [], "client_types": [], "directions": [],
    }


def _new_slot_id() -> str:
    return uuid.uuid4().hex[:10]


def _blank_slots(begin, end):
    def _one(grade, office):
        return {
            "id": _new_slot_id(), "grade": grade, "office": office,
            "begin": begin, "end": end, "allocation_pct": 100,
            "segments": [{"begin": begin, "end": end, "allocation_pct": 100}],
        }
    # 默认仍 3 行员工；Office 默认 SH（可改空=不限）
    return [
        _one("C", ["SH"]),
        _one("B1", ["SH"]),
        _one("A1", ["SH"]),
    ]


def _ensure_slot_ids(slots: list) -> None:
    for slot in slots or []:
        if not slot.get("id"):
            slot["id"] = _new_slot_id()


def _clear_slot_widget_keys(slot_id: str | None = None) -> None:
    """清员工相关 widget key。slot_id=None 时清全部员工 key。"""
    s = st.session_state
    prefixes = (
        "tsns_cp_slot_o_", "tsns_cp_g_", "tsns_cp_pct_",
        "tsns_cp_slot_b_", "tsns_cp_slot_e_", "tsns_cp_del_",
        "tsns_cp_slot_q_",
    )
    for k in list(s.keys()):
        if not isinstance(k, str):
            continue
        if slot_id is not None:
            if any(k == f"{p}{slot_id}" for p in prefixes):
                del s[k]
            continue
        if k.startswith(prefixes):
            del s[k]


def _clear_create_widget_keys():
    """只清 widget key；勿用过短前缀（曾用 tsns_cp_de 误删 tsns_cp_defaults_ver，导致每轮重置员工）。"""
    s = st.session_state
    _clear_slot_widget_keys(None)
    prefix_ok = (
        "tsns_cp_ms_",
        "tsns_cp_asg_",        # Admin 指定人查询/点选
        "tsns_cp_draw_",       # 抽签按钮，勿匹配 tsns_cp_draws 数据字典
        "tsns_cp_accept_",
        "tsns_cp_reject_",
        "tsns_cp_redraw_",
        "tsns_cp_tent_",
        "tsns_cp_unlock_",
    )
    prefix_ok = prefix_ok + ("tsns_cp_em_seg_",)
    exact = {
        "tsns_cp_proj_begin", "tsns_cp_proj_end", "tsns_cp_file_uploader",
        "tsns_cp_ep_no", "tsns_cp_em_no",
        "tsns_cp_em_begin", "tsns_cp_em_end", "tsns_cp_em_pct",
        "tsns_cp_em_g", "tsns_cp_em_offices", "tsns_cp_em_query",
        "tsns_cp_em_seg_add_b", "tsns_cp_em_seg_add_e", "tsns_cp_em_seg_add_p",
        "tsns_cp_em_seg_add_tok", "tsns_cp_em_seg_add_go",
        "tsns_cp_em_seg_flash", "tsns_cp_em_seg_err", "tsns_cp_em_seg_store",
        "tsns_cp_name", "tsns_cp_opp", "tsns_cp_budget", "tsns_cp_budget_tax",
        "tsns_cp_budget_ex", "tsns_cp_frr",
        "tsns_cp_occ", "tsns_cp_sector", "tsns_cp_client", "tsns_cp_direction",
        "tsns_cp_add_slot", "tsns_cp_clear_uploads",
        "tsns_cp_confirm_occ_confirmed",
        "tsns_cp_alloc_opp", "tsns_cp_apply_err", "tsns_cp_apply_ready",
        "tsns_cp_opp_warn", "tsns_cp_partner_flow",
    }
    # Partner 申请流 Booking 日期键 tsns_cp_db{n}/tsns_cp_de{n}：
    # 必须整键数字匹配（startwith("tsns_cp_de") 会误删 tsns_cp_defaults_ver）
    import re
    _date_key = re.compile(r"^tsns_cp_d[be]\d+$")
    for k in list(s.keys()):
        if not isinstance(k, str):
            continue
        if k.startswith(prefix_ok) or k in exact or _date_key.match(k):
            del s[k]


def _add_slot_row() -> None:
    """直接改 session（勿用 on_click：st.Page 嵌套下经常不触发）。"""
    f = st.session_state.get("tsns_cp_form") or {}
    begin, end = f.get("begin"), f.get("end")
    if begin is None or end is None:
        begin, end = _default_dates()
    slots = list(st.session_state.get("tsns_cp_slots") or [])
    slots.append({
        "id": _new_slot_id(),
        "grade": "C",
        "office": ["SH"],
        "begin": begin,
        "end": end,
        "allocation_pct": 100,
        "segments": [{"begin": begin, "end": end, "allocation_pct": 100}],
    })
    st.session_state.tsns_cp_slots = slots


def _del_slot_row(slot_id: str) -> None:
    slots = list(st.session_state.get("tsns_cp_slots") or [])
    st.session_state.tsns_cp_slots = [s for s in slots if s.get("id") != slot_id]
    _clear_slot_widget_keys(slot_id)


def reset_create_session():
    """创建成功后清空向导，避免下一单残留上一项目。"""
    begin, end = _default_dates()
    s = st.session_state
    s["tsns_cp_defaults_ver"] = _DEFAULTS_VER
    s["tsns_cp_step"] = 1
    s["tsns_cp_form"] = _blank_form(begin, end)
    s["tsns_cp_slots"] = _blank_slots(begin, end)
    s["tsns_cp_picks"] = {}
    s["tsns_cp_pick_ranks"] = {}
    s["tsns_cp_dates"] = {}
    s["tsns_cp_draws"] = {}
    s["tsns_cp_uploads"] = []
    s["tsns_cp_proj_dates_ref"] = {"begin": begin, "end": end}
    s.pop("tsns_cp_rec_cache", None)
    s.pop("tsns_cp_em_cand_cache", None)
    s.pop("tsns_cp_assign_cache", None)
    s.pop("tsns_cp_assign_ok", None)
    s.pop("tsns_cp_budget_ok", None)
    s.pop("tsns_cp_exact_ok", None)
    from src.create_guard import finish_write
    finish_write()
    _clear_create_widget_keys()


def _init():
    s = st.session_state
    begin, end = _default_dates()
    if s.get("tsns_cp_defaults_ver") != _DEFAULTS_VER:
        s["tsns_cp_defaults_ver"] = _DEFAULTS_VER
        s["tsns_cp_form"] = _blank_form(begin, end)
        s["tsns_cp_slots"] = _blank_slots(begin, end)
        s["tsns_cp_picks"] = {}
        s["tsns_cp_pick_ranks"] = {}
        s["tsns_cp_dates"] = {}
        s["tsns_cp_draws"] = {}
        s["tsns_cp_uploads"] = []
        s["tsns_cp_proj_dates_ref"] = {"begin": begin, "end": end}
        s.pop("tsns_cp_rec_cache", None)
        s.pop("tsns_cp_em_cand_cache", None)
        s.pop("tsns_cp_assign_cache", None)
        s.pop("tsns_cp_assign_ok", None)
        _clear_create_widget_keys()
    s.setdefault("tsns_cp_step", 1)
    s.setdefault("tsns_cp_form", _blank_form(begin, end))
    s.setdefault("tsns_cp_slots", _blank_slots(begin, end))
    s.setdefault("tsns_cp_picks", {})
    s.setdefault("tsns_cp_pick_ranks", {})
    s.setdefault("tsns_cp_dates", {})
    s.setdefault("tsns_cp_draws", {})
    s.setdefault("tsns_cp_uploads", [])
    s.setdefault("tsns_cp_proj_dates_ref", {"begin": s["tsns_cp_form"]["begin"], "end": s["tsns_cp_form"]["end"]})
    f = s["tsns_cp_form"]
    f.setdefault("ep_staff_no", "")
    f.setdefault("em_staff_no", "")
    _ensure_slot_ids(s.get("tsns_cp_slots") or [])
    for slot in s.get("tsns_cp_slots") or []:
        # 仅规范化类型；勿覆盖 widget 尚未写回的值
        if "allocation_pct" not in slot:
            slot["allocation_pct"] = 100
        if not isinstance(slot.get("office"), list):
            slot["office"] = _normalize_slot_offices(slot.get("office"))


def render():
    _init()
    from src.create_success import render_success_flash
    ui_common.maybe_show_opp_duplicate_dialog()
    # Partner → 4 步（…→抽签提交→申请回执）；Admin → 3 步（信息含定人→预算→确认）
    if not require_admin():
        st.session_state["tsns_cp_partner_flow"] = True
        _render_partner()
        return
    # Admin：成功条仍盖在页顶（与 Partner 回执步分开）
    render_success_flash()
    # 同一浏览器会话从 Partner 流切回 Admin：两套向导状态不互通，整体重置
    if st.session_state.pop("tsns_cp_partner_flow", None):
        st.session_state.tsns_cp_step = 1
        st.session_state.tsns_cp_draws = {}
        st.session_state.pop("tsns_cp_budget_ok", None)
        st.session_state.pop("tsns_cp_exact_ok", None)
        st.session_state.pop("tsns_cp_apply_ready", None)
        _clear_admin_member_picks()
    # 旧会话可能停在已取消的第 4 步
    if int(st.session_state.get("tsns_cp_step") or 1) > 3:
        st.session_state.tsns_cp_step = 1
    _maybe_rehydrate_on_return_to_step1()
    if st.session_state.pop("_tsns_cp_rehydrate_dates", False):
        _rehydrate_create_booking_widgets()
    st.session_state.tsns_page_title = "模块一 · 新建项目"
    st.caption("Admin · 第一步定人（查询选人）→ 预算初估 → 确认创建")
    ui_common.stepper(STEPS, st.session_state.tsns_cp_step)
    st.divider()
    {1: _step1, 2: step2, 3: step4}[st.session_state.tsns_cp_step]()
    _footer_admin()


def _render_partner():
    from src.create_success import FLASH_KEY, render_success_flash

    flash = st.session_state.get(FLASH_KEY)
    step = int(st.session_state.get("tsns_cp_step") or 1)
    # 有回执则停在第 4 步；无回执却停在 4 → 退回 1
    if flash:
        step = 4
    elif step >= 4:
        step = 1
    elif step > 3:
        step = 1
    st.session_state.tsns_cp_step = step

    if step != 4:
        _maybe_rehydrate_on_return_to_step1()
        if st.session_state.pop("_tsns_cp_rehydrate_dates", False):
            _rehydrate_create_booking_widgets()
    st.session_state.tsns_page_title = "人员预定申请"
    st.caption("Partner · 预算通过后再抽签 · 提交成功后进入申请回执")
    ui_common.stepper(STEPS_PARTNER, step)
    st.divider()
    if step == 4:
        render_success_flash(partner_receipt=True)
        _footer_partner()
        return
    {1: _step1_partner, 2: step2, 3: step_apply}[step]()
    _footer_partner()


def _validate_em(f, missing: list[str], *, require: bool) -> None:
    """有 EM 时校验职级/日期/产能；require=True（无 Member）时缺 EM 则报错。"""
    em_no = str(f.get("em_staff_no") or "").strip()
    if not em_no:
        if require:
            missing.append("EM（无团队成员时必填；或至少添加 1 名员工）")
        return
    from src.capacity import check_capacity
    from src.em_rules import is_em_grade
    from src.data_loader import normalize_staff_no
    em_no = normalize_staff_no(em_no)
    f["em_staff_no"] = em_no
    occ = str(f.get("occupancy_type") or "tentative").strip().lower()
    if occ not in ("tentative", "confirmed"):
        occ = "tentative"
    eg = str(f.get("em_grade") or "")
    if not eg:
        staff_df = load_all()["staff"]
        hit = staff_df[staff_df["StaffNo"].astype(str).map(normalize_staff_no) == em_no]
        if not hit.empty:
            eg = str(hit.iloc[0].get("Grade") or "")
            f["em_grade"] = eg
    if not is_em_grade(eg):
        missing.append(f"EM 职级须为 {'/'.join(EM_GRADES)}（当前 {eg or '空'}）")
        return
    from src.booking_segments import em_segs, ensure_em_segs
    segs = ensure_em_segs(f)
    if not segs:
        missing.append("EM Booking 档期")
        return
    for eb, ee, pct in segs:
        if ee < eb:
            missing.append("EM Booking 结束（须 ≥ 开始）")
            return
        cap = check_capacity(em_no, eb, ee, occ, pct, for_em=True)
        if not cap.ok:
            missing.append(
                f"EM 产能不足（{cap.reasons[0] if cap.reasons else '区间不可订'}）"
            )
            return


def _validate_step1(*, partner: bool = False) -> list[str]:
    """校验必填。至少一人：有 EM 或 ≥1 Member；双空禁止。"""
    f = st.session_state.tsns_cp_form
    missing = []
    if not str(f.get("name") or "").strip():
        missing.append("项目名称 Engagement Name")
    opp = str(f.get("opp_code") or "").strip()
    if not opp:
        missing.append("Opp. code")
    else:
        fmt_err = opp_format_error(opp)
        if fmt_err:
            missing.append(fmt_err)
        mode, mode_msg = resolve_opp_for_create(opp, partner=partner)
        if mode == "block":
            ui_common.flag_opp_duplicate_dialog(opp, partner=partner)
            missing.append(mode_msg or "Opp. code")
    if not str(f.get("ep_staff_no") or "").strip():
        missing.append("EP（Engagement Partner）")
    if f.get("budget") is None or (isinstance(f.get("budget"), (int, float)) and float(f["budget"]) <= 0):
            missing.append("项目预算 / 入库不含税预算")
    if f.get("frr") is None:
        missing.append("FRR")
    elif partner:
        try:
            frr_v = float(f.get("frr"))
        except (TypeError, ValueError):
            frr_v = None
        if frr_v is not None and frr_v < 0.2:
            missing.append("FRR低于0.2，请拿到余总审批后，联系管理员添加项目")
    if not f.get("begin"):
        missing.append("项目开始日期")
    elif partner and not partner_begin_ok(f.get("begin")):
        missing.append(
            f"项目开始日期（Partner 不得超过 {partner_begin_max().isoformat()}，本周+4整周）"
        )
    if not f.get("end"):
        missing.append("项目结束日期")
    elif f.get("begin") and f["end"] < f["begin"]:
        missing.append("项目结束日期（须 ≥ 开始日期）")
    if not f.get("sector"):
        missing.append("所属行业 Sector")
    if not f.get("client_type"):
        missing.append("Client Type")
    if not f.get("direction"):
        missing.append("Project Direction")
    if not f.get("occupancy_type"):
        missing.append("Engagement Status")
    slots = st.session_state.get("tsns_cp_slots") or []
    n_mem = len(slots)
    occ_v = str(f.get("occupancy_type") or "").strip().lower()
    # 至少一人：无 Member ⇒ EM 必填；confirmed ⇒ EM 必填；tentative+有 Member ⇒ EM 可空
    _validate_em(f, missing, require=(n_mem == 0) or (occ_v == "confirmed"))
    for i, s in enumerate(slots, 1):
        if not s.get("grade"):
            missing.append(f"员工 #{i} 级别 Grade")
        if s.get("begin") and s.get("end") and s["end"] < s["begin"]:
            missing.append(f"员工 #{i} Booking 结束（须 ≥ 开始）")
    return missing


def _footer_admin():
    step = st.session_state.tsns_cp_step
    hints = {
        1: "Step 1 / 3 · 填项目信息并为每名员工查询选人后进入预算初估",
        2: "Step 2 / 3 · 预算通过后方可进入确认创建",
        3: "Step 3 / 3 · 确认汇总后创建项目",
    }
    st.divider()
    errs = st.session_state.pop("tsns_cp_step1_errors", None)
    if errs:
        st.error("请先补全以下必填项后再进入下一步：\n\n- " + "\n- ".join(errs))
    assign_errs = st.session_state.pop("tsns_cp_assign_errors", None)
    if assign_errs:
        st.error(assign_errs)

    from src.create_assign import assign_complete
    from src.create_guard import (
        BUSY_MSG,
        finish_write,
        is_write_busy,
        pending_write_kind,
        request_write,
        show_busy_banner,
    )
    busy = is_write_busy()
    c1, c2 = st.columns([3, 2])
    c1.caption(hints.get(step, ""))
    cols = c2.columns(2)
    if cols[0].button("上一步", disabled=(step == 1) or busy, use_container_width=True):
        st.session_state.tsns_cp_step = step - 1
        st.rerun()
    if step < 3:
        # Step1→2：必填 + 人选齐全；Step2→3：预算初估通过（保留 Step1 已选人）
        blocked = busy
        if step == 1:
            blocked = blocked or (not st.session_state.get("tsns_cp_assign_ok", False))
        if step == 2:
            blocked = blocked or (not st.session_state.get("tsns_cp_budget_ok", False))
        if cols[1].button("下一步", type="primary", disabled=blocked, use_container_width=True):
            if step == 1:
                missing = _validate_step1(partner=False)
                if missing:
                    st.session_state.tsns_cp_step1_errors = missing
                    st.rerun()
                ok_asg, msg_asg = assign_complete(
                    st.session_state.get("tsns_cp_slots") or [],
                    st.session_state.get("tsns_cp_picks") or {},
                    st.session_state.get("tsns_cp_form") or {},
                )
                if not ok_asg:
                    st.session_state.tsns_cp_assign_errors = msg_asg or "请先完成人员指定。"
                    st.rerun()
                st.session_state.pop("tsns_cp_budget_ok", None)
                st.session_state.pop("tsns_cp_exact_ok", None)
            if step == 2:
                if not st.session_state.get("tsns_cp_budget_ok", False):
                    st.rerun()
            st.session_state.tsns_cp_step = step + 1
            st.rerun()
    else:
        ok = st.session_state.get("tsns_cp_exact_ok", False)
        if cols[1].button(
            "创建项目",
            type="primary",
            disabled=(not ok) or busy,
            use_container_width=True,
            key="tsns_cp_do_create",
        ):
            request_write("create")
            st.rerun()
        if pending_write_kind() == "create":
            show_busy_banner()
            succeeded = False
            with st.spinner(BUSY_MSG):
                try:
                    do_create()
                    succeeded = True
                finally:
                    if not succeeded:
                        finish_write()
            if succeeded:
                reset_create_session()  # 保留 tsns_cp_success_flash；内含 finish_write
                st.rerun()


def _footer_partner():
    step = st.session_state.tsns_cp_step
    hints = {
        1: "Step 1 / 4 · 填写项目信息与员工后进入预算初校验",
        2: "Step 2 / 4 · 预算通过后方可进入抽签（避免无效抽签）",
        3: "Step 3 / 4 · 确认匹配后提交申请",
        4: "Step 4 / 4 · 申请回执（人选一览 + Confirmation Letter）",
    }
    st.divider()
    if step == 4:
        st.caption(hints[4])
        return
    errs = st.session_state.pop("tsns_cp_step1_errors", None)
    if errs:
        frr_only = [e for e in errs if str(e).startswith("FRR低于")]
        pool_empty = [e for e in errs if "可订人数为 0" in str(e)]
        other = [
            e for e in errs
            if not str(e).startswith("FRR低于") and "可订人数为 0" not in str(e)
        ]
        parts: list[str] = []
        if frr_only:
            parts.append(frr_only[0])
        if other:
            parts.append("请先补全以下必填项后再进入下一步：\n\n- " + "\n- ".join(other))
        if pool_empty:
            parts.append(
                "当前条件无人可订，请调整 Grade / Location / 档期 / 占用% 后再试：\n\n- "
                + "\n- ".join(pool_empty)
            )
        st.error("\n\n".join(parts) if parts else "请先补全必填项。")
    from src.create_guard import is_write_busy
    busy = is_write_busy()
    c1, c2 = st.columns([3, 2])
    c1.caption(hints.get(step, ""))
    cols = c2.columns(2)
    if cols[0].button(
        "上一步", disabled=(step == 1) or busy, use_container_width=True, key="tsns_cp_p_prev",
    ):
        st.session_state.tsns_cp_step = step - 1
        st.rerun()
    if step < 3:
        # Step2→3：须预算通过，才进入抽签
        blocked = busy or (
            step == 2 and not st.session_state.get("tsns_cp_budget_ok", False)
        )
        if cols[1].button(
            "下一步", type="primary", disabled=blocked, use_container_width=True, key="tsns_cp_p_next",
        ):
            if step == 1:
                missing = _validate_step1(partner=True)
                if missing:
                    st.session_state.tsns_cp_step1_errors = missing
                    st.rerun()
            if step == 2 and not st.session_state.get("tsns_cp_budget_ok", False):
                st.rerun()
            # 进入抽签前清空旧匹配，避免沿用过期抽签结果
            if step == 2:
                st.session_state.tsns_cp_picks = {}
                st.session_state.tsns_cp_pick_ranks = {}
                st.session_state.tsns_cp_apply_ready = False
                st.session_state.pop("tsns_cp_draw_fail", None)
            # Step1→2：门禁前移预检（无人可选则留在 Step1）
            if step == 1:
                from src.booking_segments import norm_segments
                from src.create_preview import preview_member_slot_pool, slot_preview_fingerprint

                f0 = st.session_state.tsns_cp_form or {}
                occ0 = str(f0.get("occupancy_type") or "").strip().lower()
                em0 = str(f0.get("em_staff_no") or "").strip()
                empty_slots: list[str] = []
                preview_cache = st.session_state.setdefault("tsns_cp_slot_preview", {})
                for i, slot in enumerate(st.session_state.get("tsns_cp_slots") or [], 1):
                    segs = norm_segments(slot)
                    if not segs or not slot.get("grade"):
                        continue
                    summary = preview_member_slot_pool(
                        grade=str(slot.get("grade") or ""),
                        offices=slot.get("office"),
                        segments=segs,
                        occupancy_type=occ0 or "tentative",
                        sectors=f0.get("sectors") or [],
                        directions=f0.get("directions") or [],
                        clients=f0.get("client_types") or [],
                        exclude_staff=[em0] if em0 else None,
                    )
                    sid = slot.get("id")
                    if sid:
                        preview_cache[sid] = {
                            "fp": slot_preview_fingerprint(
                                grade=str(slot.get("grade") or ""),
                                offices=slot.get("office"),
                                segments=segs,
                                occupancy_type=occ0 or "tentative",
                                sectors=f0.get("sectors") or [],
                                directions=f0.get("directions") or [],
                                clients=f0.get("client_types") or [],
                                exclude_staff=[em0] if em0 else None,
                            ),
                            "available": summary.available,
                            "grade": str(slot.get("grade") or ""),
                            "rows": summary.as_table_rows(),
                        }
                    if summary.available <= 0:
                        empty_slots.append(
                            f"员工 #{i}（Grade {slot.get('grade')}）当前条件可订人数为 0"
                        )
                if empty_slots:
                    st.session_state.tsns_cp_step1_errors = empty_slots
                    st.rerun()
            st.session_state.tsns_cp_step = step + 1
            st.rerun()
    else:
        cols[1].caption("请使用上方「提交申请」" if not busy else "正在创建中…")


def _em_cand_fingerprint(f: dict, occ: str) -> tuple:
    """EM 候选缓存键：不含员工、不含已选人（员工改动 / 换选不触发产能重扫）。"""
    from src.booking_segments import em_segs

    def _d(v):
        if v is None:
            return ""
        return v.isoformat() if hasattr(v, "isoformat") else str(v)

    seg_tok = tuple((_d(b), _d(e), int(p)) for b, e, p in em_segs(f))
    return (
        seg_tok,
        str(occ or "").strip().lower(),
        tuple(sorted(str(x) for x in (f.get("em_filter_grades") or []) if x)),
        tuple(sorted(str(x) for x in (f.get("em_offices") or []) if x)),
        tuple(sorted(str(x) for x in (f.get("sectors") or []) if x)),
        tuple(sorted(str(x) for x in (f.get("directions") or []) if x)),
        tuple(sorted(str(x) for x in (f.get("client_types") or []) if x)),
    )


def _refresh_em_candidates(f: dict, occ: str):
    """按当前筛选强制重算并写入 session 缓存（仅「查询」按钮触发）。"""
    from src.booking_segments import em_segs, ensure_em_segs

    ensure_em_segs(f)
    fp = _em_cand_fingerprint(f, occ)
    grades = [str(x).strip() for x in (f.get("em_filter_grades") or []) if str(x).strip()]
    segs = em_segs(f)
    b0 = segs[0][0] if segs else f.get("em_begin")
    e0 = max((e for _, e, _ in segs), default=f.get("em_end")) if segs else f.get("em_end")
    p0 = segs[0][2] if segs else (f.get("em_pct") or 100)
    cand = list_em_candidates(
        b0, e0, occ, p0,
        grades=grades,
        offices=list(f.get("em_offices") or []),
        sectors=list(f.get("sectors") or []),
        directions=list(f.get("directions") or []),
        client_types=list(f.get("client_types") or []),
        include_staff_no="",
        segments=segs,
    )
    st.session_state["tsns_cp_em_cand_cache"] = {
        "fp": fp,
        "df": cand.copy(deep=False) if cand is not None and not cand.empty else cand,
    }
    return st.session_state["tsns_cp_em_cand_cache"]["df"]


def _em_picker_section(f: dict, staff_df, name_by_no: dict, *, em_required: bool = False) -> None:
    """独立于员工表：指定 EM。筛选行 layout 与「个人要求」员工行一致；档期支持多段。"""
    import pandas as pd
    from src.booking_segments import (
        em_booking_dict,
        em_segs,
        ensure_em_segs,
        fmt_em_span,
        norm_segments,
        set_em_segs,
    )
    from src.em_rules import is_em_grade
    from src.segments_ui import render_segments_expander

    hide_score = bool(st.session_state.get("_tsns_cp_partner_ui"))
    ui_common.section_title(
        "1. EM 指定 职级限 " + " / ".join(EM_GRADES)
        + (" *" if em_required else ""),
    )
    st.write("")
    occ = str(f.get("occupancy_type") or "confirmed").strip().lower()
    en = _stable_enums()
    em_grades = list(EM_GRADES)
    locations = en["locations"]

    ensure_em_segs(f)
    # 兼容旧单选 em_filter_grade → 多选 em_filter_grades（空=不限）
    if "em_filter_grades" not in f:
        legacy = f.get("em_filter_grade")
        if isinstance(legacy, str) and legacy.strip():
            f["em_filter_grades"] = [legacy.strip()]
        else:
            f["em_filter_grades"] = []
    f.setdefault("em_offices", [])

    # 筛选行：Grade / Location / 档期摘要 / 查询（Grade 多选，空=不限）
    head = st.columns([0.35, 0.9, 1.2, 2.2, 0.7])
    for i, t in enumerate(["#", "级别 Grade", "办公室 Location", "档期摘要", ""]):
        if t:
            _col_label(head[i], t)
        else:
            head[i].markdown("")

    gkey, okey = "tsns_cp_em_g", "tsns_cp_em_offices"
    if gkey not in st.session_state:
        raw = f.get("em_filter_grades")
        if isinstance(raw, str) and raw.strip():
            raw = [raw.strip()]
        st.session_state[gkey] = [
            g for g in (raw or []) if g in em_grades
        ]
    elif isinstance(st.session_state.get(gkey), str):
        # 控件从 selectbox 改为 multiselect 后，旧 session 值可能是 str
        old = st.session_state.get(gkey)
        st.session_state[gkey] = [old] if old in em_grades else []
    else:
        # 旧会话若含 P/E，从选项中剔除
        st.session_state[gkey] = [
            g for g in (st.session_state.get(gkey) or []) if g in em_grades
        ]
    if okey not in st.session_state:
        st.session_state[okey] = [
            o for o in (f.get("em_offices") or []) if o in locations
        ]

    c0, c1, c2, c3, c4 = st.columns([0.35, 0.9, 1.2, 2.2, 0.7])
    _col_label(c0, "EM")
    f["em_filter_grades"] = c1.multiselect(
        "em_g", em_grades, key=gkey, label_visibility="collapsed",
        placeholder="不限",
    )
    f["em_offices"] = c2.multiselect(
        "em_o", locations, key=okey, label_visibility="collapsed",
        placeholder="不限",
    )
    from src.create_guard import (
        busy_message,
        finish_write,
        is_write_busy,
        pending_write_kind,
        request_write,
    )

    with c3:
        _booking_span_md(fmt_em_span(f))
    busy = is_write_busy()
    if c4.button(
        "查询",
        type="primary",
        key="tsns_cp_em_query",
        disabled=busy,
        help="按当前 Grade / Location / 多段档期 / 占用% 与共享要求刷新可订 EM（改员工无需重查）",
    ):
        request_write("em_query")
        st.rerun()

    # 查询结果：紧挨「查询」按钮，放在多段档期 expander 上方
    fp_now = _em_cand_fingerprint(f, occ)
    cache = st.session_state.get("tsns_cp_em_cand_cache")
    if pending_write_kind() == "em_query":
        succeeded = False
        with st.spinner(busy_message("em_query")):
            try:
                cand = _refresh_em_candidates(f, occ)
                succeeded = True
            finally:
                if not succeeded:
                    finish_write()
        if succeeded:
            finish_write()
        list_fresh = True
        has_list = True
    elif isinstance(cache, dict) and "df" in cache:
        cand = cache["df"]
        list_fresh = cache.get("fp") == fp_now
        has_list = True
    else:
        cand = pd.DataFrame()
        list_fresh = False
        has_list = False

    if cand is None or not hasattr(cand, "empty"):
        cand = pd.DataFrame()
    em_nos = cand["StaffNo"].astype(str).tolist() if not cand.empty else []
    cur = str(f.get("em_staff_no") or "").strip()
    if cur and cur not in em_nos:
        em_nos = [cur] + em_nos
    choices = [""] + em_nos

    def _fmt_em(no):
        if not no:
            return "请选择…"
        hit = cand[cand["StaffNo"].astype(str) == str(no)] if not cand.empty else None
        if hit is not None and not hit.empty:
            r = hit.iloc[0]
            base = (
                f"{r.get('Staff') or no} · {no} · Grade {r.get('Grade') or ''} · "
                f"{r.get('Location') or ''}"
            )
            if hide_score:
                return base
            sc = int(r.get("score") or 0)
            return f"{base} · 得分 {sc}"
        return f"{name_by_no.get(no, no)} · {no}"

    if "tsns_cp_em_no" not in st.session_state:
        st.session_state.tsns_cp_em_no = cur if cur in choices else ""
    if st.session_state.get("tsns_cp_em_no") not in choices:
        st.session_state.tsns_cp_em_no = ""

    em_label = "EM（Engagement Manager）*" if em_required else "EM（Engagement Manager）"
    em_sel = st.selectbox(
        em_label,
        choices,
        format_func=_fmt_em,
        key="tsns_cp_em_no",
        help=(
            ("无团队成员时必填。" if em_required else "可空；有成员时可后补。")
            + "先点右侧「查询」再选人；改团队员工不必重查。"
        ),
    )
    f["em_staff_no"] = em_sel or ""
    f["em"] = name_by_no.get(f["em_staff_no"], f.get("em") or "")
    if f["em_staff_no"]:
        hit = staff_df[staff_df["StaffNo"].astype(str) == str(f["em_staff_no"])]
        if not hit.empty:
            f["em_grade"] = str(hit.iloc[0].get("Grade") or "")
            if not is_em_grade(f["em_grade"]):
                st.warning(f"当前 EM 职级 {f['em_grade']} 不在允许范围 {'/'.join(EM_GRADES)}。")
    else:
        f["em_grade"] = ""

    if st.session_state.pop("tsns_cp_em_need_requery", None):
        st.caption("项目日期已变更：已清空 EM，请按新档期重新「查询」后再选。")
    elif not has_list:
        st.caption("请先点击右侧「查询」加载可选 EM。")
    elif not list_fresh:
        st.caption("筛选条件已变更，列表可能过期，请重新「查询」。")
    elif cand.empty:
        st.caption("无可用 EM：请调整 Grade / Location / 多段档期 / 占用% 或 Occupancy Type 后再查。")
    elif hide_score:
        st.caption(f"可选 {len(em_nos)} 人。")
    else:
        top = int(cand.iloc[0].get("score") or 0)
        st.caption(
            f"可选 {len(em_nos)} 人（按得分降序，最高 {top}）。"
            "得分来自共享要求 Sector / Direction / Client。"
        )

    booking = em_booking_dict(f)
    n_seg = len(em_segs(f)) or 1
    # 项目日刚同步：本帧勿用 expander 里可能仍旧的控件值回写 form
    em_skip = bool(st.session_state.get("tsns_cp_em_seg_skip_commit"))

    def _persist_em_booking(b: dict) -> None:
        set_em_segs(f, norm_segments(b))

    render_segments_expander(
        booking,
        key_prefix="tsns_cp_em_seg",
        project_begin=f.get("begin"),
        project_end=f.get("end"),
        title=f"EM · 多段档期（共 {n_seg} 段 · 每段可设占用%）",
        on_apply=_persist_em_booking,
    )
    if em_skip:
        # 保持 sync 后的 form；刷新 store 与摘要一致
        st.session_state["tsns_cp_em_seg_store"] = {
            "segments": list(f.get("em_segments") or []),
            "begin": f.get("em_begin"),
            "end": f.get("em_end"),
            "allocation_pct": f.get("em_pct") or 100,
        }
    else:
        set_em_segs(f, norm_segments(booking))


def _step1_partner():
    """Partner Step1：含预算/FRR；tentative/confirmed 均可选 EM（至少一人规则）。"""
    st.session_state["_tsns_cp_partner_ui"] = True
    try:
        _step1()
    finally:
        st.session_state.pop("_tsns_cp_partner_ui", None)


def _step1():
    partner = bool(st.session_state.get("_tsns_cp_partner_ui"))
    ui_common.step_heading("Step 1 · 项目基本信息与人员要求")
    f = st.session_state.tsns_cp_form
    en = _stable_enums()
    ui_common.section_title(
        "项目基本信息",
        "人员预定申请" if partner else "对应需求 4.1.1 · 12 项必填",
    )
    c1, c2 = st.columns(2)
    if "tsns_cp_name" not in st.session_state:
        st.session_state.tsns_cp_name = f.get("name") or ""
    if "tsns_cp_opp" not in st.session_state:
        st.session_state.tsns_cp_opp = f.get("opp_code") or ""
    f["name"] = c1.text_input("项目名称 Engagement Name *", key="tsns_cp_name")
    f["opp_code"] = c2.text_input(
        "Opp. code *",
        key="tsns_cp_opp",
        help=OPP_FORMAT_HINT,
    )
    # 字段下即时提示（不拦截）；「下一步」仍走 _validate_step1 弹窗拦截
    _opp_now = str(f.get("opp_code") or "").strip()
    if _opp_now:
        _fmt = opp_format_error(_opp_now)
        if _fmt:
            c2.caption(f":red[{_fmt}]")
        _mode, _hint = resolve_opp_for_create(_opp_now, partner=partner)
        if _mode == "block" and _hint:
            c2.caption(f":red[{_hint}]")
    from src.em_rules import list_ep_staff_nos

    staff_df = load_all()["staff"].copy()
    staff_df["StaffNo"] = staff_df["StaffNo"].astype(str).str.strip()
    staff_df["Staff"] = staff_df["Staff"].astype(str).str.strip()
    ep_nos = list_ep_staff_nos(staff_df)
    name_by_no = dict(zip(staff_df["StaffNo"], staff_df["Staff"]))

    def _fmt_ep(no, _m=name_by_no):
        if no == "":
            return "请选择…"
        return _m.get(no, no)

    cur_ep_no = (f.get("ep_staff_no") or "").strip()
    if cur_ep_no and cur_ep_no not in ep_nos:
        ep_nos = [cur_ep_no] + ep_nos
    ep_choices = [""] + ep_nos
    if "tsns_cp_ep_no" not in st.session_state:
        st.session_state.tsns_cp_ep_no = cur_ep_no if cur_ep_no in ep_choices else ""
    ep_sel = st.selectbox(
        "EP（Engagement Partner）*",
        ep_choices,
        format_func=_fmt_ep,
        key="tsns_cp_ep_no",
        help="仅 Partner / Director（P、E）；列表按名排序，展示姓名。",
    )
    f["ep_staff_no"] = ep_sel or ""
    f["ep"] = name_by_no.get(f["ep_staff_no"], f.get("ep") or "")

    _occ_ordered = [x for x in ("tentative", "confirmed") if x in en["occ"]]
    for x in en["occ"]:
        if x not in _occ_ordered:
            _occ_ordered.append(x)
    occ_opts = [""] + _occ_ordered
    if "tsns_cp_occ" not in st.session_state:
        occ0 = str(f.get("occupancy_type") or "").strip()
        st.session_state.tsns_cp_occ = occ0 if occ0 in en["occ"] else ""
    elif st.session_state.get("tsns_cp_occ") not in occ_opts:
        st.session_state.tsns_cp_occ = ""
    if "tsns_cp_frr" not in st.session_state:
        st.session_state.tsns_cp_frr = float(f.get("frr") if f.get("frr") is not None else 0.22)
    from src.budget import budget_input_label, to_ex_tax_budget

    # 同一行：手填 | 含税 | 入库不含税（只读自动算）
    if "tsns_cp_budget_tax" not in st.session_state:
        st.session_state.tsns_cp_budget_tax = True
    tax_inclusive = bool(st.session_state.get("tsns_cp_budget_tax", True))
    c_in, c_tax, c_ex = st.columns([1.4, 0.55, 1.4])
    raw_budget = ui_common.money_input(
        budget_input_label(tax_inclusive=tax_inclusive),
        key="tsns_cp_budget",
        value=None,
        container=c_in,
    )
    # 顶开标签行高度，使勾选与两侧输入框本体垂直对齐
    c_tax.markdown(
        "<div style='height:1.9rem;min-height:1.9rem;margin:0;padding:0'></div>",
        unsafe_allow_html=True,
    )
    tax_inclusive = c_tax.checkbox(
        "含税",
        key="tsns_cp_budget_tax",
        help="勾选后按 录入额÷1.06 得到入库不含税预算（库内只存不含税）。",
    )
    ex_tax = to_ex_tax_budget(raw_budget, tax_inclusive=tax_inclusive)
    f["budget"] = ex_tax if ex_tax > 0 else None
    f["budget_tax_inclusive"] = bool(tax_inclusive)
    # 仅勾选含税时保留含税录入额；非含税则清空（项目确认表留空）
    try:
        _raw = float(raw_budget or 0)
    except (TypeError, ValueError):
        _raw = 0.0
    f["budget_gross"] = (_raw if tax_inclusive and _raw > 0 else None)
    ex_key = "tsns_cp_budget_ex"
    st.session_state[ex_key] = ui_common.fmt_money(ex_tax) if ex_tax > 0 else ""
    c_ex.text_input(
        "入库不含税预算（CNY）",
        key=ex_key,
        disabled=True,
        help="自动计算：含税则÷1.06，否则等于左侧录入；写库用此值。",
    )

    c2, c3 = st.columns(2)
    f["frr"] = c2.number_input("FRR *", min_value=0.0, max_value=1.0, step=0.01, key="tsns_cp_frr")
    # 字段下即时红字；Partner 点「下一步」另由 _validate_step1 拦截（Admin 不拦）
    if float(f.get("frr") or 0) < 0.2:
        c2.caption(":red[FRR过低，已记录，需通过Elaine审批]")
    f["occupancy_type"] = c3.selectbox(
        "Engagement Status *",
        occ_opts,
        key="tsns_cp_occ",
        format_func=lambda x: "请选择…" if not x else x,
        help=(
            "tentative=意向；confirmed=已确认（实占产能）。"
            if partner
            else "多数新项目应选 tentative。仅已敲定、要实占产能时选 confirmed。"
        ),
    )
    _occ_now = str(f.get("occupancy_type") or "").strip().lower()
    if _occ_now == "confirmed":
        ui_common.alert(
            "warning",
            "已选 confirmed",
            "将立即实占产能，且不可改回 tentative。意向项目请改选 tentative。",
        )
    elif not _occ_now:
        st.caption("请选择占用类型：意向选 tentative；已敲定选 confirmed。")
    elif partner and _occ_now == "tentative":
        st.caption("意向项目：提交后可在「修改项目」转为 confirmed。")

    if "tsns_cp_proj_begin" not in st.session_state:
        st.session_state.tsns_cp_proj_begin = f.get("begin") or date.today()
    if "tsns_cp_proj_end" not in st.session_state:
        st.session_state.tsns_cp_proj_end = f.get("end") or (date.today() + timedelta(days=7))
    begin_kw: dict = {}
    _begin_max = partner_begin_max() if partner else None
    if partner and _begin_max is not None:
        begin_kw["max_value"] = _begin_max
        _cur_b = st.session_state.get("tsns_cp_proj_begin")
        if isinstance(_cur_b, date) and _cur_b > _begin_max:
            st.session_state.tsns_cp_proj_begin = _begin_max
    c1, c2 = st.columns(2)
    f["begin"] = c1.date_input(
        "项目开始日期 *",
        key="tsns_cp_proj_begin",
        help=(
            f"Partner：最多选到 {_begin_max.isoformat()}（本周+往后4整周）；可选过去。"
            if partner and _begin_max is not None
            else "Admin：不限制上界。"
        ),
        **begin_kw,
    )
    f["end"] = c2.date_input("项目结束日期 *", key="tsns_cp_proj_end", help="须 ≥ 开始日期")
    ref = st.session_state.tsns_cp_proj_dates_ref
    if f["begin"] != ref["begin"] or f["end"] != ref["end"]:
        # 跟随写回后必须再 rerun 一帧：否则 EM/员工 date_input 仍持旧值，
        # 同轮末尾会把已同步的 form 盖回旧档期（表现为「EM 不跟着项目走」）。
        followed = _sync_slot_booking_with_project(
            ref["begin"], ref["end"], f["begin"], f["end"],
        )
        # 档期变了：产能窗口变了 → 清空 EM 人选与查询缓存，要求重查
        _invalidate_em_after_project_date_change(f)
        ref["begin"], ref["end"] = f["begin"], f["end"]
        if followed:
            st.rerun()

    sector_opts = [""] + list(en["sectors"])
    client_opts = [""] + list(en["clients"])
    dir_opts = [""] + list(en["dirs"])
    if "tsns_cp_sector" not in st.session_state:
        s0 = str(f.get("sector") or "")
        st.session_state.tsns_cp_sector = s0 if s0 in en["sectors"] else ""
    elif st.session_state.get("tsns_cp_sector") not in sector_opts:
        st.session_state.tsns_cp_sector = ""
    if "tsns_cp_client" not in st.session_state:
        c0 = str(f.get("client_type") or "")
        st.session_state.tsns_cp_client = c0 if c0 in en["clients"] else ""
    elif st.session_state.get("tsns_cp_client") not in client_opts:
        st.session_state.tsns_cp_client = ""
    if "tsns_cp_direction" not in st.session_state:
        d0 = str(f.get("direction") or "")
        st.session_state.tsns_cp_direction = d0 if d0 in en["dirs"] else ""
    elif st.session_state.get("tsns_cp_direction") not in dir_opts:
        st.session_state.tsns_cp_direction = ""
    _ph = lambda x: "请选择…" if not x else x
    c1, c2, c3 = st.columns(3)
    f["sector"] = c1.selectbox(
        "所属行业 Sector *", sector_opts, key="tsns_cp_sector", format_func=_ph,
    )
    f["client_type"] = c2.selectbox(
        "Client Type *", client_opts, key="tsns_cp_client", format_func=_ph,
    )
    f["direction"] = c3.selectbox(
        "Project Direction *", dir_opts, key="tsns_cp_direction", format_func=_ph,
    )

    # 顺序：项目资料（可隐）→ 共享要求 → EM 指定 → 个人要求
    if _SHOW_PROJECT_UPLOADS:
        st.divider()
        ui_common.section_title(
            "项目资料（可选）",
            "上传至 staffing_utils/uploads/{YYYYMMDD}_{Opp}_{Name}/",
        )
        up = st.file_uploader(
            "项目资料（可选）",
            accept_multiple_files=True,
            key="tsns_cp_file_uploader",
        )
        if up:
            st.session_state.tsns_cp_uploads = [
                {"name": fobj.name, "bytes": fobj.getvalue()} for fobj in up
            ]
        n_up = len(st.session_state.get("tsns_cp_uploads") or [])
        if n_up:
            names = "、".join(x.get("name", "") for x in st.session_state.tsns_cp_uploads)
            st.caption(f"已暂存 {n_up} 个文件（{names}），创建时写入 uploads/。")
        if n_up and st.button("清除已暂存资料", key="tsns_cp_clear_uploads"):
            st.session_state.tsns_cp_uploads = []
            st.rerun()
    else:
        st.session_state.tsns_cp_uploads = []

    st.divider()
    ui_common.section_title(
        "员工项目背景匹配",
        "匹配拥有类似项目经验的员工 · 空则跳过该筛选",
    )
    for _k, _v in (
        ("tsns_cp_ms_sectors", f.get("sectors") or []),
        ("tsns_cp_ms_client_types", f.get("client_types") or []),
        ("tsns_cp_ms_directions", f.get("directions") or []),
    ):
        if _k not in st.session_state:
            st.session_state[_k] = list(_v)
    prev = (
        tuple(f.get("sectors") or []),
        tuple(f.get("client_types") or []),
        tuple(f.get("directions") or []),
    )
    c1, c2, c3 = st.columns(3)
    f["sectors"] = c1.multiselect("所属行业 Sector（多选）", en["sectors"], key="tsns_cp_ms_sectors")
    f["client_types"] = c2.multiselect("Client Type（多选）", en["clients"], key="tsns_cp_ms_client_types")
    f["directions"] = c3.multiselect("Project Direction（多选）", en["dirs"], key="tsns_cp_ms_directions")
    if prev != (tuple(f["sectors"]), tuple(f["client_types"]), tuple(f["directions"])):
        st.session_state.pop("tsns_cp_rec_cache", None)

    # EM：tentative / confirmed 均可选；无 Member 员工时必填
    st.divider()
    n_slots_now = len(st.session_state.get("tsns_cp_slots") or [])
    _occ_gate = str(f.get("occupancy_type") or "").strip().lower()
    _em_picker_section(
        f, staff_df, name_by_no,
        em_required=(n_slots_now == 0) or (_occ_gate == "confirmed"),
    )
    if partner:
        _em_now = str(f.get("em_staff_no") or "").strip()
        if not _em_now and _occ_gate == "tentative" and n_slots_now > 0:
            st.caption(
                "未指定 EM：申请可提交，但之后无法自行「变为 confirmed」，需管理员补 EM。"
            )
        elif not _em_now and _occ_gate == "confirmed":
            st.caption(":red[confirmed 必须指定 EM，否则无法进入下一步。]")

    st.divider()
    ui_common.section_title("2. 团队指定")
    st.write("")
    _slot_editor()
    if st.button("增加员工", type="primary", key="tsns_cp_add_slot"):
        _clear_admin_member_picks()
        _add_slot_row()
        st.rerun()
    # Admin：查询选人并入本步（Partner 仍用抽签步定人）
    if not partner:
        st.write("")
        ui_common.section_title("指定人员", "按员工查询点选 · 不抽签")
        render_member_assign(embedded=True)


def _sync_slot_from_segments(slot: dict) -> None:
    """用 segments 回写 begin/end/allocation_pct（首段%作默认）。"""
    from src.booking_segments import apply_segments, norm_segments
    segs = norm_segments(slot)
    if not segs:
        b = slot.get("begin") or date.today()
        e = slot.get("end") or b
        p = int(slot.get("allocation_pct") or 100)
        if p not in (50, 100):
            p = 100
        segs = [(b, e, p)]
    slot.update(apply_segments(slot, segs))


def _slot_editor():
    from src.booking_segments import (
        apply_segments,
        fmt_segments_span,
        norm_segments,
        suggest_next_segment_span,
        validate_segments_no_overlap,
        will_collapse_on_merge,
    )
    from src.create_preview import (
        preview_member_slot_pool,
        slot_preview_fingerprint,
    )

    slots = list(st.session_state.get("tsns_cp_slots") or [])
    if not slots:
        st.info("尚无员工：可添加员工，也可留空（仅 EM 项目，EM 须在上方指定）。")
        return
    _ensure_slot_ids(slots)
    en = _stable_enums()
    grades, locations = en["grades"], en["locations"]
    pct_opts = [50, 100]
    # Partner Step1：行旁「查询」预检可订池（不定人）；Admin 用指定步名单
    show_q = bool(st.session_state.get("_tsns_cp_partner_ui"))
    if show_q:
        col_w = [0.3, 0.8, 1.05, 1.85, 0.7, 0.55]
        head_labels = ["#", "级别 Grade", "办公室 Location", "档期摘要", "", ""]
    else:
        col_w = [0.35, 0.9, 1.2, 2.2, 0.55]
        head_labels = ["#", "级别 Grade", "办公室 Location", "档期摘要", ""]
    head = st.columns(col_w)
    for i, t in enumerate(head_labels):
        if t == "级别 Grade":
            _col_label(head[i], "级别 Grade", required=True)
        elif t:
            _col_label(head[i], t)
        else:
            head[i].markdown("")

    del_id = None
    form = st.session_state.get("tsns_cp_form") or {}
    preview_cache = st.session_state.setdefault("tsns_cp_slot_preview", {})
    em_no = str(form.get("em_staff_no") or "").strip()
    occ = str(form.get("occupancy_type") or "confirmed").strip().lower()
    sectors = form.get("sectors") or []
    directions = form.get("directions") or []
    clients = form.get("client_types") or []
    grade_counts: dict[str, int] = {}
    for s in slots:
        g = str(s.get("grade") or "").strip()
        if g:
            grade_counts[g] = grade_counts.get(g, 0) + 1

    for idx, slot in enumerate(slots):
        sid = slot["id"]
        _sync_slot_from_segments(slot)
        cols = st.columns(col_w)
        c0, c1, c2, c3 = cols[0], cols[1], cols[2], cols[3]
        c_q = cols[4] if show_q else None
        c_del = cols[5] if show_q else cols[4]
        _col_label(c0, f"#{idx + 1}")

        gkey, okey = f"tsns_cp_g_{sid}", f"tsns_cp_slot_o_{sid}"
        if gkey not in st.session_state:
            g0 = slot.get("grade")
            st.session_state[gkey] = g0 if g0 in grades else grades[0]
        if okey not in st.session_state:
            st.session_state[okey] = [
                o for o in _normalize_slot_offices(slot.get("office")) if o in locations
            ]

        slot["grade"] = c1.selectbox(
            f"g_{sid}", grades, key=gkey, label_visibility="collapsed",
        )
        slot["office"] = c2.multiselect(
            f"o_{sid}", locations, key=okey, label_visibility="collapsed", placeholder="不限",
        )
        with c3:
            _booking_span_md(fmt_segments_span(slot))

        segs = norm_segments(slot)
        fp = slot_preview_fingerprint(
            grade=str(slot.get("grade") or ""),
            offices=slot.get("office"),
            segments=segs,
            occupancy_type=occ,
            sectors=sectors,
            directions=directions,
            clients=clients,
            exclude_staff=[em_no] if em_no else None,
        )
        if c_q is not None and c_q.button(
            "查询",
            type="primary",
            key=f"tsns_cp_slot_q_{sid}",
            help="按本行 Office / Grade / 档期预检可订人数（不定人、不抽签）",
        ):
            summary = preview_member_slot_pool(
                grade=str(slot.get("grade") or ""),
                offices=slot.get("office"),
                segments=segs,
                occupancy_type=occ,
                sectors=sectors,
                directions=directions,
                clients=clients,
                exclude_staff=[em_no] if em_no else None,
            )
            preview_cache[sid] = {
                "fp": fp,
                "available": summary.available,
                "grade": str(slot.get("grade") or ""),
                "rows": summary.as_table_rows(),
            }
            st.rerun()

        if c_del.button("删除", key=f"tsns_cp_del_{sid}"):
            del_id = sid

        prev = preview_cache.get(sid)
        if prev:
            if prev.get("fp") != fp:
                st.caption(f"员工 #{idx + 1}：条件已变，请重新查询。")
            else:
                _slot_preview_table(prev.get("rows") or [])
                g = str(prev.get("grade") or slot.get("grade") or "").strip()
                if g and grade_counts.get(g, 0) >= 2:
                    n_avail = int(prev.get("available") or 0)
                    st.markdown(
                        f"<p style='color:#c62828;font-weight:400;font-size:0.85rem;"
                        f"margin:0.15rem 0 0.4rem'>"
                        f"同职级多行共享候选人池，合计需求勿超过 {n_avail}"
                        f"</p>",
                        unsafe_allow_html=True,
                    )

        flash_k = f"tsns_cp_seg_flash_{sid}"
        with st.expander(f"员工 #{idx + 1} · 多段档期（共 {len(segs)} 段 · 每段可设占用%）", expanded=len(segs) > 1):
            flash = st.session_state.pop(flash_k, None)
            if flash:
                st.success(flash)
            err_k = f"tsns_cp_seg_err_{sid}"
            err = st.session_state.pop(err_k, None)
            if err:
                st.warning(err)

            st.markdown("**① 已有档期**")
            st.caption("已计入本员工。改日期/占用%立即生效；段与段日期不可重叠；至少保留一段。")
            new_segs = []
            remove_i = None
            for i, (sb, se, sp) in enumerate(segs):
                bk = f"tsns_cp_seg_b_{sid}_{i}"
                ek = f"tsns_cp_seg_e_{sid}_{i}"
                pk = f"tsns_cp_seg_p_{sid}_{i}"
                tok_k = f"tsns_cp_seg_tok_{sid}_{i}"
                tok = (str(sb), str(se), int(sp))
                # 仅 tok 变更/缺键时回灌；项目同步轮次才强制对齐控件（避免抹掉用户改期）
                from src.booking_segments import to_date as _to_date
                skip_slot_commit = bool(st.session_state.get("tsns_cp_slot_seg_skip_commit"))
                need_hydrate = (
                    st.session_state.get(tok_k) != tok
                    or bk not in st.session_state
                    or ek not in st.session_state
                )
                if skip_slot_commit:
                    cur_b = _to_date(st.session_state.get(bk))
                    cur_e = _to_date(st.session_state.get(ek))
                    if cur_b != sb or cur_e != se:
                        need_hydrate = True
                if need_hydrate:
                    st.session_state[bk] = sb
                    st.session_state[ek] = se
                    st.session_state[pk] = int(sp) if int(sp) in pct_opts else 100
                    st.session_state[tok_k] = tok
                r1, r2, r3, r4 = st.columns([2, 2, 1, 1])
                nb = r1.date_input(f"已有段 {i + 1} · 开始", key=bk)
                ne = r2.date_input(f"已有段 {i + 1} · 结束", key=ek)
                npct = r3.selectbox(
                    f"已有段 {i + 1} · 占用%", pct_opts, key=pk, format_func=lambda x: f"{x}%",
                )
                r4.markdown(
                    "<div style='font-size:0.875rem;line-height:1.6;margin-bottom:0.25rem;"
                    "color:transparent;user-select:none'>.</div>",
                    unsafe_allow_html=True,
                )
                if r4.button("删除此段", key=f"tsns_cp_seg_del_{sid}_{i}"):
                    remove_i = i
                if nb and ne and ne >= nb:
                    new_segs.append((nb, ne, int(npct)))
            skip_slot_commit = bool(st.session_state.get("tsns_cp_slot_seg_skip_commit"))
            if remove_i is not None:
                if len(new_segs) <= 1 and len(segs) <= 1:
                    st.warning("至少保留一段。")
                else:
                    keep = [x for j, x in enumerate(new_segs) if j != remove_i]
                    if not keep:
                        keep = new_segs[:1] or segs[:1]
                    why = validate_segments_no_overlap(keep)
                    if why:
                        st.session_state[err_k] = why
                    else:
                        slot.update(apply_segments(slot, keep))
                    st.rerun()
            elif new_segs and not skip_slot_commit:
                why = validate_segments_no_overlap(new_segs)
                if why:
                    st.warning(why)
                else:
                    from src.booking_segments import to_date as _to_date
                    model = [(b, e, int(p)) for b, e, p in segs]
                    got = [(_to_date(b), _to_date(e), int(p)) for b, e, p in new_segs]
                    if got != model:
                        slot.update(apply_segments(slot, new_segs))

            st.divider()
            st.markdown("**② 添加新段（草稿）**")
            st.caption(
                "默认从「已有段结束后下一天」起。"
                "填好后点「追加一段」。重叠、或与上一段相接且占用%相同，都会拒绝并保留你填写的日期。"
            )
            abk, aek, apk = f"tsns_cp_seg_add_b_{sid}", f"tsns_cp_seg_add_e_{sid}", f"tsns_cp_seg_add_p_{sid}"
            atok_k = f"tsns_cp_seg_add_tok_{sid}"
            # 默认：已有最后一段结束次日 → 项目结束（不再整段复制项目窗）
            add_b, add_e, has_room = suggest_next_segment_span(
                segs,
                project_begin=form.get("begin") or slot.get("begin"),
                project_end=form.get("end") or slot.get("end"),
            )
            if not has_room:
                st.info("已有档期已覆盖到项目结束日。请先缩短上方已有段，再追加；或把待添加占用%改成与上一段不同。")
            last_end = max((se for _, se, _ in segs), default=None)
            add_tok = (
                str(form.get("begin") or ""),
                str(form.get("end") or ""),
                str(last_end or ""),
                str(len(segs)),
            )
            if (
                st.session_state.get(atok_k) != add_tok
                or abk not in st.session_state
                or aek not in st.session_state
            ):
                st.session_state[abk] = add_b
                st.session_state[aek] = add_e
                st.session_state[atok_k] = add_tok
            if apk not in st.session_state:
                st.session_state[apk] = 100
            with st.container(border=True):
                a1, a2, a3, a4 = st.columns([2, 2, 1, 1.1])
                a1.date_input("待添加 · 开始", key=abk)
                a2.date_input("待添加 · 结束", key=aek)
                a3.selectbox("待添加 · 占用%", pct_opts, key=apk, format_func=lambda x: f"{x}%")
                a4.markdown(
                    "<div style='font-size:0.875rem;line-height:1.6;margin-bottom:0.25rem;"
                    "color:transparent;user-select:none'>.</div>",
                    unsafe_allow_html=True,
                )
                do_add = a4.button(
                    "追加一段", type="primary", key=f"tsns_cp_seg_add_{sid}",
                    use_container_width=True,
                )
            if do_add:
                nb = st.session_state.get(abk)
                ne = st.session_state.get(aek)
                npct = st.session_state.get(apk) or 100
                # 失败时不改 slot、不碰 atok/日期键，保留用户刚填的待添加日期
                if not (nb and ne and ne >= nb):
                    st.session_state[err_k] = "新段结束须 ≥ 开始。"
                    st.rerun()
                cur = list(norm_segments(slot))
                trial = cur + [(nb, ne, int(npct))]
                why = validate_segments_no_overlap(trial)
                if why:
                    st.session_state[err_k] = why
                    st.rerun()
                if will_collapse_on_merge(trial):
                    st.session_state[err_k] = (
                        "新段与已有段相接（或仅隔周末）且占用%相同，追加后会被合并成一段。"
                        "请直接改上方「已有段」的结束日期；或把待添加占用%改成不同值（如 50%）后再追加。"
                    )
                    st.rerun()
                slot.update(apply_segments(slot, trial))
                after_n = len(norm_segments(slot))
                st.session_state[flash_k] = f"已追加第 {after_n} 段。"
                st.session_state.pop(atok_k, None)
                st.rerun()

    st.session_state.tsns_cp_slots = slots
    st.session_state.pop("tsns_cp_slot_seg_skip_commit", None)
    if del_id:
        cache = st.session_state.get("tsns_cp_slot_preview")
        if isinstance(cache, dict):
            cache.pop(del_id, None)
        # 坑位下标变化，Admin 已选人须重查
        if not st.session_state.get("_tsns_cp_partner_ui"):
            _clear_admin_member_picks()
        _del_slot_row(del_id)
        st.rerun()