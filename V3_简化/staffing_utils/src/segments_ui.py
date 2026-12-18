"""多段档期 Streamlit 编辑器（员工 / EM 共用）。"""
from __future__ import annotations

from typing import Callable

import streamlit as st

from src.booking_segments import (
    apply_segments,
    fmt_seg_range,
    fmt_segments_span,
    norm_segments,
    suggest_next_segment_span,
    to_date,
    validate_segments_no_overlap,
    will_collapse_on_merge,
)

_PRIMARY = "#364add"


def _pct_html(p: int) -> str:
    return f"<span style='color:{_PRIMARY};font-weight:700'>{int(p)}%</span>"


def render_schedule_adjust_summary(booking: dict | None, *, empty: str = "—") -> None:
    """档期调整摘要：单段一行；多段「共 N 段」+ 分行列表；蓝加粗仅占用%。"""
    segs = norm_segments(booking)
    if not segs:
        st.markdown(
            "档期调整： 当前 "
            f"<span style='color:{_PRIMARY};font-weight:700'>{empty}</span>",
            unsafe_allow_html=True,
        )
        return
    if len(segs) == 1:
        b, e, p = segs[0]
        st.markdown(
            f"档期调整： 当前 {fmt_seg_range(b, e)} · {_pct_html(p)}",
            unsafe_allow_html=True,
        )
        return
    lines = [
        "档期调整 · 共 "
        f"<span style='color:{_PRIMARY};font-weight:700'>{len(segs)}</span> 段"
    ]
    for b, e, p in segs:
        lines.append(f"- {fmt_seg_range(b, e)} · {_pct_html(p)}")
    st.markdown("<br>".join(lines), unsafe_allow_html=True)


def render_segments_expander(
    booking: dict,
    *,
    key_prefix: str,
    project_begin=None,
    project_end=None,
    title: str | None = None,
    expanded: bool | None = None,
    on_apply: Callable[[dict], None] | None = None,
    show_summary: bool = True,
) -> None:
    """就地编辑 booking.segments（经 apply_segments 同步 begin/end/allocation_pct）。

    booking 须为可变 dict；与项目 begin/end 分离时请传入独立 booking 视图。
    on_apply：每次写回 booking 后回调（追加/删除会 st.rerun，须在 rerun 前持久化，
    否则外层 set_em_segs 来不及执行，已有档期会丢段）。
    show_summary：是否在 expander 上方显示「档期摘要」；外层已展示时可关。
    """
    pct_opts = [50, 100]
    store_k = f"{key_prefix}_store"

    def _commit(segs) -> None:
        booking.update(apply_segments(booking, list(segs)))
        # 跨 rerun 兜底：EM 等场景 booking 是 form 的拷贝视图，须在 rerun 前落盘
        st.session_state[store_k] = {
            "segments": list(booking.get("segments") or []),
            "begin": booking.get("begin"),
            "end": booking.get("end"),
            "allocation_pct": booking.get("allocation_pct"),
        }
        if on_apply is not None:
            on_apply(booking)

    # 若外层尚未写回（无 on_apply），用 store 补回；有 form 数据则以外层为准
    if not norm_segments(booking):
        stored = st.session_state.get(store_k)
        if isinstance(stored, dict) and stored.get("segments"):
            booking.update(dict(stored))

    segs = norm_segments(booking)
    if not segs and project_begin and project_end and project_end >= project_begin:
        _commit([(project_begin, project_end, 100)])
        segs = norm_segments(booking)

    n = len(segs)
    label = title or f"多段档期（共 {n} 段 · 每段可设占用%）"
    exp = bool(expanded) if expanded is not None else (n > 1)
    flash_k = f"{key_prefix}_flash"
    err_k = f"{key_prefix}_err"

    if show_summary:
        st.caption(f"档期摘要：{fmt_segments_span(booking)}")
    with st.expander(label, expanded=exp):
        flash = st.session_state.pop(flash_k, None)
        if flash:
            st.success(flash)
        err = st.session_state.pop(err_k, None)
        if err:
            st.warning(err)

        st.markdown("**① 已有档期**")
        st.caption("改日期/占用%立即生效；段与段日期不可重叠；至少保留一段。")
        # 项目日期同步后：本轮禁止用浏览器残留的旧 date_input 写回 booking
        skip_commit = bool(st.session_state.pop(f"{key_prefix}_skip_commit", None))
        new_segs = []
        remove_i = None
        for i, (sb, se, sp) in enumerate(segs):
            bk = f"{key_prefix}_b_{i}"
            ek = f"{key_prefix}_e_{i}"
            pk = f"{key_prefix}_p_{i}"
            tok_k = f"{key_prefix}_tok_{i}"
            tok = (str(sb), str(se), int(sp))
            # 仅 tok 变更/缺键时回灌；勿用 cur!=模型 回灌——会抹掉用户正在改的日期
            need_hydrate = (
                st.session_state.get(tok_k) != tok
                or bk not in st.session_state
                or ek not in st.session_state
            )
            if skip_commit:
                cur_b, cur_e = to_date(st.session_state.get(bk)), to_date(st.session_state.get(ek))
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
            if r4.button("删除此段", key=f"{key_prefix}_del_{i}"):
                remove_i = i
            if nb and ne and ne >= nb:
                new_segs.append((nb, ne, int(npct)))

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
                    _commit(keep)
                    _clear_seg_widget_keys(key_prefix)
                st.rerun()
        elif new_segs and not skip_commit:
            why = validate_segments_no_overlap(new_segs)
            if why:
                st.warning(why)
            else:
                # 与模型一致则无需写回；避免无意义 commit
                model = [(b, e, int(p)) for b, e, p in segs]
                got = [(to_date(b), to_date(e), int(p)) for b, e, p in new_segs]
                if got != model:
                    _commit(new_segs)

        st.divider()
        st.markdown("**② 添加新段（草稿）**")
        st.caption(
            "默认从「已有段结束后下一天」起。"
            "重叠、或与上一段相接且占用%相同，都会拒绝并保留填写。"
        )
        abk = f"{key_prefix}_add_b"
        aek = f"{key_prefix}_add_e"
        apk = f"{key_prefix}_add_p"
        atok_k = f"{key_prefix}_add_tok"
        add_b, add_e, has_room = suggest_next_segment_span(
            segs,
            project_begin=project_begin or booking.get("begin"),
            project_end=project_end or booking.get("end"),
        )
        if not has_room:
            st.info("已有档期已覆盖到项目结束日。请先缩短上方已有段，再追加；或改用不同占用%。")
        last_end = max((se for _, se, _ in segs), default=None)
        add_tok = (
            str(project_begin or ""),
            str(project_end or ""),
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
                "追加一段", type="primary", key=f"{key_prefix}_add_go",
                use_container_width=True,
            )
        if do_add:
            nb = st.session_state.get(abk)
            ne = st.session_state.get(aek)
            npct = st.session_state.get(apk) or 100
            if not (nb and ne and ne >= nb):
                st.session_state[err_k] = "新段结束须 ≥ 开始。"
                st.rerun()
            cur = list(norm_segments(booking))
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
            _commit(trial)
            after_n = len(norm_segments(booking))
            st.session_state[flash_k] = f"已追加第 {after_n} 段。"
            st.session_state.pop(atok_k, None)
            _clear_seg_widget_keys(key_prefix)
            st.rerun()


def _clear_seg_widget_keys(key_prefix: str) -> None:
    for k in list(st.session_state.keys()):
        if not isinstance(k, str):
            continue
        if k.startswith(f"{key_prefix}_b_") or k.startswith(f"{key_prefix}_e_"):
            del st.session_state[k]
        elif k.startswith(f"{key_prefix}_p_") or k.startswith(f"{key_prefix}_tok_"):
            del st.session_state[k]
        elif k.startswith(f"{key_prefix}_del_"):
            del st.session_state[k]
    for k in (
        f"{key_prefix}_add_b",
        f"{key_prefix}_add_e",
        f"{key_prefix}_add_p",
        f"{key_prefix}_add_tok",
    ):
        st.session_state.pop(k, None)
