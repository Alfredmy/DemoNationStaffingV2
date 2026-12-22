"""模块二 · 修改项目（3 步）。预算仅警告，不阻断。"""
from __future__ import annotations

from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from src import config, enums, ui_common
from src.auth import current_account, current_role, current_staff_no, require_admin
from src.convert import convert_project_to_confirmed
from src.data_loader import load_all, load_project_list
from src.lifecycle import cancel_project, early_finish_project, is_overdue_active
from src.lottery import (
    list_locked_slot_keys,
    list_project_material_files,
    log_unlock,
    merge_material_paths,
    save_upload_files,
)
from src.modify_steps import do_save, step2, step3, staffing
from src.swap_guard import is_swap_locked, swap_locked_opp_set
from src.visibility import filter_by_visibility
from src.write_gateway import write_project_list


STEPS = [("筛选与修改", "项目信息 + 人员 Booking"), ("预算校验", "草稿核算"), ("确认修改", "通过后写入")]

# 生命周期筛选（默认「进行中」）
_LIFE_FILTERS = ("进行中", "已到期", "finished", "cancelled", "inactive", "全部")


def _init():
    s = st.session_state
    s.setdefault("tsns_mp_step", 1)
    s.setdefault("tsns_mp_filter", {
        "name": "", "opp": "", "ep": "", "sector": "",
        "direction": "", "client": "", "occ": "",
        "life": "进行中",
    })
    # 旧 session 缺 life 键时补上
    s["tsns_mp_filter"].setdefault("life", "进行中")
    s.setdefault("tsns_mp_selected_opp", None)
    s.setdefault("tsns_mp_form", {})
    s.setdefault("tsns_mp_drafts", {})
    # 按 Opp 分桶；兼容旧版 list
    if "tsns_mp_removed" not in s or isinstance(s.get("tsns_mp_removed"), list):
        s["tsns_mp_removed"] = {}
    s.setdefault("tsns_mp_budget_ok", False)


def render():
    _init()
    st.session_state.tsns_page_title = "模块二 · 查询及修改项目"
    st.caption("UI 初稿 · 示意数据 · 不含业务逻辑")
    # 锁定项目（inactive / 疑似换人）不可进入 Step 2/3 编辑流
    if _selected_is_locked() and int(st.session_state.tsns_mp_step) > 1:
        st.session_state.tsns_mp_step = 1
    ui_common.stepper(STEPS, st.session_state.tsns_mp_step)
    {1: _step1, 2: step2, 3: step3}[st.session_state.tsns_mp_step]()
    _footer()


def _selected_is_inactive() -> bool:
    opp = st.session_state.get("tsns_mp_selected_opp")
    if opp is None:
        return False
    pl = load_project_list()
    if "status" not in pl.columns:
        return False
    hit = pl[pl["Opp_code"].astype(str) == str(opp)]
    if hit.empty:
        return False
    return str(hit.iloc[0].get("status") or "").strip().lower() == "inactive"


def _selected_is_locked() -> bool:
    """拒绝锁死 / 疑似换人：partner 整项目锁定；admin 修改页拥有绝对编辑权（不挡）。"""
    if require_admin():
        return False
    if _selected_is_inactive():
        return True
    opp = st.session_state.get("tsns_mp_selected_opp")
    return bool(opp is not None and is_swap_locked(opp))


def _footer():
    step = st.session_state.tsns_mp_step
    locked = _selected_is_locked()
    hints = {1: "Step 1 / 3 · 改期/新增写入草稿，不落库",
             2: "Step 2 / 3 · 按草稿核算预算；须通过才能保存",
             3: "Step 3 / 3 · 预算通过后确认写入 Calendar"}
    st.divider()
    c1, c2 = st.columns([3, 2])
    if locked:
        c1.caption("当前项目已锁定 · 须管理员解锁后才能继续修改/保存")
    elif require_admin() and (_selected_is_inactive() or is_swap_locked(st.session_state.get("tsns_mp_selected_opp"))):
        c1.caption("管理员特权：可直接编辑锁定项目 · 建议操作后仍点解锁以恢复 partner")
    else:
        c1.caption(hints[step])
    cols = c2.columns(2)
    if cols[0].button("上一步", disabled=(step == 1), use_container_width=True, key="tsns_mp_prev"):
        st.session_state.tsns_mp_step = step - 1
        st.rerun()
    if step < 3:
        if cols[1].button(
            "下一步", type="primary", use_container_width=True, key="tsns_mp_next",
            disabled=locked,
        ):
            st.session_state.tsns_mp_step = step + 1
            st.rerun()
    else:
        if cols[1].button(
            "确认修改并保存", type="primary", use_container_width=True, key="tsns_mp_save",
            disabled=locked,
        ):
            opp = st.session_state.tsns_mp_selected_opp
            form = st.session_state.tsns_mp_form.get(str(opp), {})
            err = do_save(opp, form)
            if err:
                st.error(err)
            else:
                st.success("已写入 Project List / Staff Calendar / Project Experience。")
                st.session_state.tsns_mp_step = 1
                st.rerun()


def _admin_unlock_panel():
    """唯一解锁入口：按 Opp 写 unlock（清 draw 占用 + reject 窗口；含未创建）。"""
    if not require_admin():
        return
    with st.expander("管理员 · 按 Opp 解锁（含未创建项目）", expanded=False):
        st.caption(
            "解锁会追加 unlock 日志（不删旧记录），同时关闭：抽签 session 占用、拒绝锁死计数；"
            "若 Project List 已有该 Opp 且为 inactive，一并改为 active。"
        )
        locked = list_locked_slot_keys()
        if locked:
            st.dataframe(pd.DataFrame(locked), use_container_width=True, hide_index=True)
        else:
            st.caption("当前无抽签占用 / 拒绝锁死坑位。")
        opp_in = st.text_input("Opp. code", key="tsns_mp_unlock_opp_in", placeholder="输入要解锁的 Opp")
        if st.button("解锁该 Opp", type="primary", key="tsns_mp_unlock_opp_btn"):
            opp_s = (opp_in or "").strip()
            if opp_s.isdigit():
                opp_s = str(int(opp_s))
            if not opp_s:
                st.error("请填写 Opp. code")
            else:
                pl = load_project_list()
                m = pl["Opp_code"].astype(str) == opp_s
                if "status" in pl.columns and m.any():
                    pl.loc[m, "status"] = "active"
                    write_project_list(
                        pl, action_type="unlock", source="ui", opp_code=opp_s,
                        summary=f"解锁项目 status→active · Opp {opp_s}", level="P1",
                    )
                log_unlock(
                    opp_code=opp_s,
                    operator=current_account(),
                    role=current_role(),
                    note="admin unlock by Opp (may be pre-create)",
                )
                st.success(f"已解锁 Opp {opp_s}（抽签占用与拒绝锁死窗口已清）。")
                st.rerun()


def _step1():
    ui_common.step_heading("Step 1 · 筛选并修改项目")
    st.caption("筛选项目 → 编辑基本信息 → 在甘特图中新增 / 删除 / 调整 Booking。")
    _admin_unlock_panel()
    _filters()
    st.divider()
    proj = _filtered_projects()
    if proj.empty:
        st.info("无匹配项目。")
        return
    c1, c2 = st.columns([1, 3.2])
    with c1:
        ui_common.section_title("筛选结果")
        opts = proj["Opp_code"].tolist()
        cur = st.session_state.tsns_mp_selected_opp or opts[0]
        cur = cur if cur in opts else opts[0]
        swap_locked = swap_locked_opp_set(opts)
        st.session_state.tsns_mp_selected_opp = st.radio(
            "选择项目", opts,
            format_func=lambda o: _proj_label(proj, o, swap_locked=swap_locked),
            index=opts.index(cur), key="tsns_mp_proj_radio",
        )
        st.caption(f"共 {len(proj)} 个项目")
    with c2:
        _info_editor(proj)


def _filters():
    ui_common.section_title(
        "筛选条件",
        "partner 仅本人项目 · 默认「进行中」",
    )
    f = st.session_state.tsns_mp_filter
    cols = st.columns(3)
    f["name"] = cols[0].text_input("项目名称", value=f["name"], placeholder="关键词，如 Galaxy", key="tsns_mp_f_name")
    f["opp"] = cols[1].text_input("Opp. code", value=f["opp"], placeholder="如 652", key="tsns_mp_f_opp")
    f["ep"] = cols[2].text_input("EP", value=f["ep"], placeholder="如 Michael Johnson", key="tsns_mp_f_ep")
    cols = st.columns(5)
    f["life"] = cols[0].selectbox(
        "项目状态",
        list(_LIFE_FILTERS),
        index=_idx(list(_LIFE_FILTERS), f.get("life") or "进行中"),
        key="tsns_mp_f_life",
        help="进行中 = active / in_progress 且未过期；已到期 = 仍在跑但已过 project_end",
    )
    f["sector"] = cols[1].selectbox(
        "Sector", [""] + enums.SECTORS,
        index=_idx([""] + enums.SECTORS, f.get("sector", "")), key="tsns_mp_f_sector",
    )
    f["direction"] = cols[2].selectbox(
        "Project Direction", [""] + enums.PROJECT_DIRECTIONS,
        index=_idx([""] + enums.PROJECT_DIRECTIONS, f.get("direction", "")), key="tsns_mp_f_direction",
    )
    f["client"] = cols[3].selectbox(
        "Client Type", [""] + enums.CLIENT_TYPES,
        index=_idx([""] + enums.CLIENT_TYPES, f.get("client", "")), key="tsns_mp_f_client",
    )
    f["occ"] = cols[4].selectbox(
        "Occupancy Type", [""] + enums.OCCUPANCY_TYPES_PROJECT,
        index=_idx([""] + enums.OCCUPANCY_TYPES_PROJECT, f.get("occ", "")), key="tsns_mp_f_occ",
    )


def _idx(opts, val, default=0):
    try:
        return opts.index(val)
    except (ValueError, AttributeError, TypeError):
        return default


def _life_mask(df: pd.DataFrame, life: str) -> pd.Series:
    """按生命周期类别筛项目。"""
    life_s = (life or "进行中").strip()
    if life_s == "全部" or df.empty:
        return pd.Series([True] * len(df), index=df.index)
    st_col = (
        df["status"].astype(str).str.strip().str.lower()
        if "status" in df.columns
        else pd.Series([""] * len(df), index=df.index)
    )
    terminal = {"cancelled", "expired", "finished", "inactive"}
    if "project_end" in df.columns:
        ends = pd.to_datetime(df["project_end"], errors="coerce")
        overdue = ends.notna() & (ends < pd.Timestamp(date.today())) & (~st_col.isin(terminal))
    else:
        overdue = pd.Series(False, index=df.index)
    live = st_col.isin(["", "active", "in_progress", "nan", "none"])
    if life_s == "进行中":
        return live & (~overdue)
    if life_s == "已到期":
        return overdue
    if life_s in ("finished", "cancelled", "inactive"):
        return st_col == life_s
    return pd.Series([True] * len(df), index=df.index)


def _filtered_projects() -> pd.DataFrame:
    pl = filter_by_visibility(
        load_project_list(),
        current_role(),
        table="project_list",
        viewer_staff_no=current_staff_no(),
        viewer_account=current_account(),
    )
    f = st.session_state.tsns_mp_filter
    df = pl.copy()
    if f.get("name"):
        df = df[df["Engagement_Name"].str.contains(f["name"], case=False, na=False)]
    if f.get("opp"):
        df = df[df["Opp_code"].astype(str).str.contains(f["opp"], na=False)]
    if f.get("ep"):
        df = df[df["EP"].str.contains(f["ep"], case=False, na=False)]
    if f.get("sector"):
        df = df[df["Sector"].astype(str).str.contains(f["sector"], case=False, na=False)]
    if f.get("direction"):
        df = df[df["Project_direction"] == f["direction"]]
    if f.get("client"):
        df = df[df["Client_type"] == f["client"]]
    if f.get("occ"):
        df = df[df["occupancy_type"] == f["occ"]]
    df = df.loc[_life_mask(df, f.get("life") or "进行中")]
    return df.reset_index(drop=True)


def _row_status(r) -> str:
    if "status" not in getattr(r, "index", []):
        return ""
    return str(r.get("status") or "").strip().lower()


def _proj_label(proj, opp, *, swap_locked: set | None = None):
    r = proj[proj["Opp_code"] == opp].iloc[0]
    base = f"{r['Engagement_Name']} · Opp {opp} · {r['EP']}"
    st_s = _row_status(r)
    tags = []
    if st_s == "inactive":
        tags.append("锁定·inactive")
    locked = (
        str(opp) in swap_locked
        if swap_locked is not None
        else is_swap_locked(opp)
    )
    if locked:
        tags.append("疑似换人")
    if is_overdue_active(r):
        tags.append("已到期")
    if st_s in ("cancelled", "finished", "expired"):
        tags.append(st_s)
    if tags:
        return f"[{' · '.join(tags)}] {base}"
    return base


def _render_unlock_controls(opp) -> None:
    """管理员解锁：status→active + unlock 日志（清除拒绝计数与疑似换人窗口）。"""
    if not require_admin():
        return
    st.divider()
    ui_common.section_title("解锁本项目", "status→active · 清除拒绝锁死 / 疑似换人整项目锁")
    st.caption("仅管理员可见。解锁后 Partner 可恢复编辑。")
    if st.button("解锁本项目（unlock）", key=f"tsns_mp_unlock_{opp}"):
        pl = load_project_list()
        m = pl["Opp_code"].astype(str) == str(opp)
        if "status" in pl.columns and m.any():
            pl.loc[m, "status"] = "active"
            write_project_list(
                pl, action_type="unlock", source="ui", opp_code=str(opp),
                summary=f"解锁项目 status→active · Opp {opp}", level="P1",
            )
        log_unlock(
            opp_code=str(opp),
            operator=current_account(),
            role=current_role(),
            note="admin unlock",
        )
        st.success("已写入 unlock 日志，项目已可编辑。")
        st.rerun()


def _render_lifecycle_controls(opp, form) -> None:
    """结束项目：confirmed 可提前结束或取消；tentative 仅取消（全量释放占用）。"""
    st.divider()
    occ = str((form or {}).get("occ") or "").strip().lower()
    is_tent = occ == "tentative"
    pending_key = f"tsns_mp_life_pending_{opp}"
    pending = st.session_state.get(pending_key)  # None | "cancel" | "early_finish"

    # tentative 不适用「提前结束」：清掉误留的 pending
    if is_tent and pending == "early_finish":
        st.session_state.pop(pending_key, None)
        st.session_state.pop(f"tsns_mp_life_ae_{opp}", None)
        pending = None

    if is_tent:
        ui_common.section_title("结束项目", "意向项目仅支持取消 · 释放全部占用")
        st.caption("意向项目无「正常/提前结束」：结案请用取消，将立刻清空本 Opp 全部预定。")
        # 与 confirmed 取消按钮同宽（右半列）
        _, c_cancel = st.columns(2)
        if c_cancel.button(
            "取消项目（cancelled）",
            key=f"tsns_mp_cancel_{opp}",
            disabled=pending is not None,
            use_container_width=True,
        ):
            st.session_state[pending_key] = "cancel"
            st.rerun()
    else:
        ui_common.section_title("结束项目", "正常/提前结束 · 取消项目")
        # 结束日期仅占左半；两主按钮横跨整画幅
        d_left, _ = st.columns(2)
        with d_left:
            ae = st.date_input(
                "结束日期",
                value=date.today(),
                key=f"tsns_mp_early_end_{opp}",
                help="默认今天；用于「正常/提前结束」，该日之后的占用将被释放。取消项目不使用此日期。",
                disabled=pending is not None,
            )
        c1, c2 = st.columns(2)
        if c1.button(
            "正常/提前结束（finished）",
            key=f"tsns_mp_early_go_{opp}",
            disabled=pending is not None,
            use_container_width=True,
        ):
            st.session_state[pending_key] = "early_finish"
            st.session_state[f"tsns_mp_life_ae_{opp}"] = ae
            st.rerun()
        if c2.button(
            "取消项目（cancelled）",
            key=f"tsns_mp_cancel_{opp}",
            disabled=pending is not None,
            use_container_width=True,
        ):
            st.session_state[pending_key] = "cancel"
            st.rerun()

    if pending == "early_finish" and not is_tent:
        ae_pending = st.session_state.get(f"tsns_mp_life_ae_{opp}") or date.today()
        ae_s = ae_pending.strftime("%d/%m/%Y") if hasattr(ae_pending, "strftime") else str(ae_pending)
        ui_common.alert(
            "warning",
            "确认正常/提前结束？",
            f"Opp {opp} · 结束日期 {ae_s}：确认后该日之后的人员占用将立刻释放，且不可自动恢复；"
            f"{ae_s} 及以前仍保留。若要立刻清空全部占用请改用「取消项目」。",
        )
        b1, b2 = st.columns(2)
        if b1.button(
            "确认结束并释放占用", type="primary",
            key=f"tsns_mp_early_yes_{opp}", use_container_width=True,
        ):
            st.session_state.pop(pending_key, None)
            st.session_state.pop(f"tsns_mp_life_ae_{opp}", None)
            ok, msg = early_finish_project(str(opp), ae_pending)
            if ok:
                st.success(msg)
                st.rerun()
            st.error(msg)
        if b2.button("返回", key=f"tsns_mp_early_no_{opp}", use_container_width=True):
            st.session_state.pop(pending_key, None)
            st.session_state.pop(f"tsns_mp_life_ae_{opp}", None)
            st.rerun()

    elif pending == "cancel":
        cancel_hint = (
            f"Opp {opp}：确认后本意向项目全部人员占用将立刻释放，且不可自动恢复。"
            if is_tent
            else (
                f"Opp {opp}：确认后本项目全部人员占用将立刻释放，且不可自动恢复。"
                "仅在确定不再使用该项目时继续。"
            )
        )
        ui_common.alert("warning", "确认取消项目？", cancel_hint)
        b1, b2 = st.columns(2)
        if b1.button(
            "确认取消并释放占用", type="primary",
            key=f"tsns_mp_cancel_yes_{opp}", use_container_width=True,
        ):
            st.session_state.pop(pending_key, None)
            ok, msg = cancel_project(str(opp))
            if ok:
                st.success(msg)
                st.rerun()
            st.error(msg)
        if b2.button("返回", key=f"tsns_mp_cancel_no_{opp}", use_container_width=True):
            st.session_state.pop(pending_key, None)
            st.rerun()


def _material_path_of(row) -> str:
    if "material_path" not in row.index:
        return ""
    v = row.get("material_path")
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("", "nan", "none") else s


def _fmt_file_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def _render_materials_download(opp, files: list[dict]) -> None:
    """下载 Tab：列出磁盘上仍存在的文件。"""
    st.caption("仅列出 uploads 中仍存在的文件。")
    if not files:
        st.caption("暂无资料，或记录中的路径在磁盘上已不存在。")
        return
    for i, meta in enumerate(files):
        path = meta["path"]
        if not path.is_file():
            st.warning(f"文件已不存在：{meta['name']}")
            continue
        try:
            data = path.read_bytes()
        except OSError:
            st.caption(f"读取失败：{meta['name']}")
            continue
        c1, c2 = st.columns([5, 1], vertical_alignment="center")
        with c1:
            st.markdown(
                f'<div class="mat-file-row">'
                f'<div class="mat-file-main">'
                f'<div class="mat-file-name" title="{escape(meta["name"])}">{escape(meta["name"])}</div>'
                f'<div class="mat-file-meta" title="{escape(meta["rel"])}">{escape(meta["rel"])}</div>'
                f"</div>"
                f'<div class="mat-file-size">{_fmt_file_size(meta["size"])}</div>'
                f"</div>",
                unsafe_allow_html=True,
            )
        c2.download_button(
            "下载",
            data=data,
            file_name=meta["name"],
            key=f"tsns_mp_dl_{opp}_{i}_{meta['name']}",
            use_container_width=True,
        )


def _render_materials_upload(opp, row, files: list[dict]) -> None:
    """上传 Tab：confirmed 追加上传，复用已有 Opp 文件夹。"""
    st.caption("复用本 Opp 已有文件夹；同名文件将覆盖。")
    up = st.file_uploader(
        "选择要追加的文件",
        accept_multiple_files=True,
        key=f"tsns_mp_mat_up_{opp}",
    )
    if st.button("上传并保存", type="primary", key=f"tsns_mp_mat_save_{opp}"):
        if not up:
            st.warning("请先选择至少一个文件。")
            return
        existing_names = {m["name"] for m in files}
        overwritten = [f.name for f in up if f.name in existing_names]
        eng = ""
        if "Engagement_Name" in row.index and pd.notna(row.get("Engagement_Name")):
            eng = str(row.get("Engagement_Name") or "")
        rels = save_upload_files(
            str(opp),
            eng,
            [(f.name, f.getvalue()) for f in up],
        )
        pl = load_project_list()
        if "material_path" not in pl.columns:
            pl["material_path"] = ""
        pl["material_path"] = pl["material_path"].astype(object)
        m = pl["Opp_code"].astype(str) == str(opp)
        if not m.any():
            st.error("未找到该 Opp，无法写入 material_path。")
            return
        old = _material_path_of(pl.loc[m].iloc[0])
        proj_name = str(pl.loc[m, "Engagement_Name"].iloc[0] or "") if "Engagement_Name" in pl.columns else ""
        pl.loc[m, "material_path"] = merge_material_paths(old, rels)
        write_project_list(
            pl,
            action_type="modify",
            source="ui",
            opp_code=str(opp),
            summary=f"追加上传 · {proj_name or opp} · {len(rels)} 个文件",
            level="P1",
        )
        msg = f"已上传 {len(rels)} 个文件并写入 material_path。"
        if overwritten:
            msg += f" 同名覆盖：{', '.join(overwritten)}。"
        st.success(msg)
        st.rerun()


def _render_project_materials(opp, row, *, allow_append: bool = False) -> None:
    """方案 A：下载 / 上传分 Tab（confirmed 才显示上传）。"""
    ui_common.section_title("项目资料", "uploads 文件夹")
    files = list_project_material_files(str(opp), _material_path_of(row))
    if allow_append:
        tab_dl, tab_up = st.tabs(["下载", "上传"])
        with tab_dl:
            _render_materials_download(opp, files)
        with tab_up:
            _render_materials_upload(opp, row, files)
    else:
        _render_materials_download(opp, files)


def _info_editor(proj):
    opp = st.session_state.tsns_mp_selected_opp
    if opp is None:
        return
    r = proj[proj["Opp_code"] == opp].iloc[0]

    st_s = _row_status(r)
    swap_locked = is_swap_locked(opp)
    # partner：inactive / 疑似换人只读；admin：可继续编辑（绝对选人/调整权）
    if (st_s == "inactive" or swap_locked) and not require_admin():
        if swap_locked:
            lock_why = "疑似换人"
            lock_detail = (
                f"{r['Engagement_Name']} · Opp {opp}：{config.SWAP_WINDOW_DAYS} 日内"
                "同时存在人员新增与取消，项目已整单锁定。"
                "不可改期、增删或改项目信息；管理员解锁后恢复。"
            )
        else:
            lock_why = "拒绝锁死"
            lock_detail = (
                f"{r['Engagement_Name']} · Opp {opp}：因抽签拒绝达上限已锁定。"
                "可查看，但不能修改；管理员解锁后恢复。"
            )
        ui_common.section_title("项目已锁定", f"status = {st_s or '—'} · {lock_why}")
        ui_common.alert("warning", f"{lock_why} · 待管理员解锁", lock_detail)
        st.markdown(
            f"- **Engagement**：{r['Engagement_Name']}\n"
            f"- **Opp. code**：{opp}\n"
            f"- **EP / EM**：{r.get('EP', '')} / {r.get('EM', '')}\n"
            f"- **Occupancy**：{r.get('occupancy_type', '')}\n"
            f"- **status**：{st_s or '—'}"
        )
        st.caption("请联系管理员在本页解锁。")
        _render_project_materials(opp, r)
        return
    if (st_s == "inactive" or swap_locked) and require_admin():
        why = "疑似换人" if swap_locked else "拒绝锁死 / inactive"
        ui_common.alert(
            "warning",
            f"锁定中 · {why}（管理员可直接编辑）",
            "Partner 仍被拦截。可在本页下方「解锁本项目」恢复对方编辑；您的增删不触发疑似换人锁。",
        )

    if st_s in ("cancelled", "finished", "expired"):
        ui_common.section_title("项目已终局", f"status = {st_s}")
        st.markdown(
            f"- **Engagement**：{r['Engagement_Name']}\n"
            f"- **Opp. code**：{opp}\n"
            f"- **Occupancy**：{r.get('occupancy_type', '')}\n"
            f"- **status**：{st_s}\n"
            f"- **actual_end_date**：{r.get('actual_end_date', '') or '—'}"
        )
        st.info("终局项目不可再改人员 Booking；同 Opp 新建规则见创建模块（复用）。")
        _render_project_materials(opp, r)
        return

    if is_overdue_active(r):
        ui_common.alert(
            "warning",
            "已到期",
            "当前日期已超过 project_end，status 仍为进行中（派生标记，未自动 finish）。"
            "可改结束日延期，或使用下方「提前结束 / 撤销」。",
        )

    form = st.session_state.tsns_mp_form.setdefault(str(opp), {})
    form.setdefault("name", r["Engagement_Name"])
    form.setdefault("ep", r["EP"])
    form.setdefault("em", r["EM"])
    ep_no0 = ""
    em_no0 = ""
    if "EP_StaffNo" in r.index and pd.notna(r.get("EP_StaffNo")):
        ep_no0 = str(r.get("EP_StaffNo") or "").strip()
    if "EM_StaffNo" in r.index and pd.notna(r.get("EM_StaffNo")):
        em_no0 = str(r.get("EM_StaffNo") or "").strip()
    form.setdefault("ep_staff_no", ep_no0)
    form.setdefault("em_staff_no", em_no0)
    form.setdefault("budget", float(r["budget"]) if pd.notna(r["budget"]) else 200000)
    form.setdefault("frr", float(r["FRR"]) if pd.notna(r["FRR"]) else 0.2)
    form.setdefault("begin", r["project_begin"].date() if pd.notna(r["project_begin"]) else __import__("datetime").date(2026, 7, 2))
    form.setdefault("end", r["project_end"].date() if pd.notna(r["project_end"]) else __import__("datetime").date(2026, 7, 31))
    form.setdefault("sector", r["Sector"] if pd.notna(r["Sector"]) else enums.SECTORS[0])
    form.setdefault("client", r["Client_type"] if pd.notna(r["Client_type"]) else "Other")
    form.setdefault("direction", r["Project_direction"] if pd.notna(r["Project_direction"]) else "Outbound")
    # 以库中 occupancy 为准（单向：confirmed 不可改回 tentative）
    db_occ = str(r["occupancy_type"]).strip() if pd.notna(r["occupancy_type"]) else "confirmed"
    form.setdefault("occ", db_occ)
    form["occ"] = db_occ

    ui_common.section_title("项目信息修改", "字段同新建 · 可编辑")
    c1, c2 = st.columns(2)
    form["name"] = c1.text_input("项目名称 Engagement Name *", value=form["name"], key=f"tsns_mp_name_{opp}")
    c2.text_input("Opp. code *", value=str(opp), disabled=True, help="主键一般不可改（UI 示意锁定）", key=f"tsns_mp_opp_{opp}")
    staff_df = load_all()["staff"].copy()
    staff_df["StaffNo"] = staff_df["StaffNo"].astype(str).str.strip()
    staff_df["Staff"] = staff_df["Staff"].astype(str).str.strip()
    name_by_no = dict(zip(staff_df["StaffNo"], staff_df["Staff"]))
    # 无工号时用姓名反查（历史行）；重名取第一个并提示
    if not form.get("ep_staff_no") and form.get("ep"):
        hit = staff_df[staff_df["Staff"] == str(form["ep"]).strip()]
        if len(hit) == 1:
            form["ep_staff_no"] = str(hit.iloc[0]["StaffNo"])
    if not form.get("em_staff_no") and form.get("em"):
        hit = staff_df[staff_df["Staff"] == str(form["em"]).strip()]
        if len(hit) == 1:
            form["em_staff_no"] = str(hit.iloc[0]["StaffNo"])

    from src.em_rules import EM_GRADES, list_em_candidates

    ep_df = staff_df[staff_df["Grade"].astype(str).str.strip().str.upper() == "P"]
    ep_nos = ep_df["StaffNo"].tolist()
    cur_ep_no = (form.get("ep_staff_no") or "").strip()
    cur_em_no = (form.get("em_staff_no") or "").strip()
    # 库内原始 EM（tentative 锁定 / confirmed 换人比对）
    db_em_no = em_no0 or cur_em_no
    form["_db_em_staff_no"] = db_em_no
    if cur_ep_no and cur_ep_no not in ep_nos:
        ep_nos = [cur_ep_no] + ep_nos
    if not ep_nos:
        ep_nos = [cur_ep_no] if cur_ep_no else [""]

    def _fmt(no, _m=name_by_no):
        return f"{_m.get(no, no)} · {no}" if no else "（空）"

    form["ep_staff_no"] = st.selectbox(
        "EP *", ep_nos, index=_idx(ep_nos, cur_ep_no),
        format_func=_fmt, key=f"tsns_mp_ep_no_{opp}",
        help="按工号唯一标识",
    )
    form["ep"] = name_by_no.get(form["ep_staff_no"], form.get("ep") or "")

    c1, c2, c3 = st.columns(3)
    form["budget"] = c1.number_input(
        "项目预算（CNY）*", value=float(form["budget"]), step=10000.0, key=f"tsns_mp_budget_{opp}",
    )
    form["frr"] = c2.number_input(
        "FRR *", min_value=0.0, max_value=1.0, value=float(form["frr"]), step=0.01, key=f"tsns_mp_frr_{opp}",
    )
    c3.text_input(
        "Occupancy Type",
        value=db_occ,
        disabled=True,
        help="仅允许 tentative→confirmed（下方按钮）；confirmed 不可改回 tentative",
        key=f"tsns_mp_occ_ro_{opp}",
    )
    c1, c2 = st.columns(2)
    form["begin"] = c1.date_input("项目开始日期 *", value=form["begin"], key=f"tsns_mp_begin_{opp}")
    form["end"] = c2.date_input("项目结束日期 *", value=form["end"], key=f"tsns_mp_end_{opp}")
    c1, c2, c3 = st.columns(3)
    form["sector"] = c1.selectbox(
        "Sector *", enums.SECTORS, index=_idx(enums.SECTORS, form["sector"]), key=f"tsns_mp_sector_{opp}",
    )
    form["client"] = c2.selectbox(
        "Client Type *", enums.CLIENT_TYPES, index=_idx(enums.CLIENT_TYPES, form["client"]), key=f"tsns_mp_client_{opp}",
    )
    form["direction"] = c3.selectbox(
        "Project Direction *", enums.PROJECT_DIRECTIONS,
        index=_idx(enums.PROJECT_DIRECTIONS, form["direction"]), key=f"tsns_mp_direction_{opp}",
    )

    # —— EM：放在 Sector/Dir 之后，便于按项目属性打分；tentative 锁定至转化 ——
    is_tent_proj = db_occ == "tentative"
    st.markdown("**EM 指定**")
    if is_tent_proj:
        form["em_staff_no"] = db_em_no
        form["em"] = name_by_no.get(db_em_no, form.get("em") or "")
        st.text_input(
            "EM *（意向项目锁定）",
            value=_fmt(db_em_no),
            disabled=True,
            key=f"tsns_mp_em_ro_{opp}",
            help="tentative 创建后不可改 EM；转化为 confirmed 时可再指定。",
        )
        st.caption("意向项目 EM 已锁定，须「变为 confirmed」后才能更换。")
    else:
        eg_key, eo_key = f"tsns_mp_em_grades_{opp}", f"tsns_mp_em_offices_{opp}"
        if eg_key not in st.session_state:
            st.session_state[eg_key] = list(form.get("em_grades") or [])
        if eo_key not in st.session_state:
            st.session_state[eo_key] = list(form.get("em_offices") or [])
        c1, c2 = st.columns(2)
        form["em_grades"] = c1.multiselect(
            "EM 级别（多选，空=不限）", list(EM_GRADES), key=eg_key,
        )
        form["em_offices"] = c2.multiselect(
            "EM 办公室（多选，空=不限）", list(enums.LOCATIONS), key=eo_key,
        )
        sec = [form["sector"]] if form.get("sector") else []
        cli = [form["client"]] if form.get("client") else []
        direc = [form["direction"]] if form.get("direction") else []
        cand = list_em_candidates(
            form.get("begin"), form.get("end"), "confirmed", 100,
            grades=form.get("em_grades") or [],
            offices=form.get("em_offices") or [],
            sectors=sec, directions=direc, client_types=cli,
            exclude_opp=str(opp), include_staff_no=cur_em_no or db_em_no,
        )
        em_nos = cand["StaffNo"].astype(str).tolist() if not cand.empty else []
        if cur_em_no and cur_em_no not in em_nos:
            em_nos = [cur_em_no] + em_nos
        if db_em_no and db_em_no not in em_nos:
            em_nos = [db_em_no] + em_nos
        if not em_nos:
            em_nos = [cur_em_no or db_em_no or ""]

        def _fmt_em_scored(no, _c=cand, _m=name_by_no):
            if not no:
                return "（空）"
            if _c is not None and not _c.empty:
                hit = _c[_c["StaffNo"].astype(str) == str(no)]
                if not hit.empty:
                    r0 = hit.iloc[0]
                    return (
                        f"{r0.get('Staff') or no} · {no} · Grade {r0.get('Grade') or ''} · "
                        f"{r0.get('Location') or ''} · 得分 {int(r0.get('score') or 0)}"
                    )
            return f"{_m.get(no, no)} · {no}"

        form["em_staff_no"] = st.selectbox(
            "EM *",
            em_nos,
            index=_idx(em_nos, cur_em_no or db_em_no),
            format_func=_fmt_em_scored,
            key=f"tsns_mp_em_no_{opp}",
            help=f"职级限 {'/'.join(EM_GRADES)}；按项目 Sector/Dir/Client 得分降序；更换后硬锁。",
        )
        form["em"] = name_by_no.get(form["em_staff_no"], form.get("em") or "")
        if str(form.get("em_staff_no") or "") != str(db_em_no or ""):
            st.warning("将更换 EM：保存后项目会锁定为 inactive，须管理员解锁。")
        elif not cand.empty:
            st.caption(f"可选 {len(em_nos)} 人（按得分降序）。")

    st.divider()
    _render_project_materials(opp, r, allow_append=(db_occ == "confirmed"))

    # —— 转化 / 解锁 / 终局 / 甘特 ——
    conv_key = f"tsns_mp_converting_{opp}"
    st.session_state.setdefault(conv_key, False)
    _render_unlock_controls(opp)
    _render_lifecycle_controls(opp, form)

    if db_occ == "tentative":
        ui_common.alert(
            "info",
            "意向项目",
            "可编辑人员 Booking。"
            + (
                "管理员可见真实姓名/工号；合伙人仅见 ***。"
                if require_admin()
                else "合伙人视图下姓名与 StaffNo 脱敏为 ***。"
            )
            + "补位失败留下的空坑可在此新增抽签；点「变为 confirmed」进入转化确认时不展示甘特。",
        )
        if not st.session_state[conv_key]:
            # 与「取消项目」同宽、同右半列位置
            _, c_conv = st.columns(2)
            if c_conv.button(
                "变为 confirmed", type="primary", key=f"tsns_mp_to_conf_{opp}",
                use_container_width=True,
            ):
                st.session_state[conv_key] = True
                st.rerun()
            st.divider()
            # 常态可改 tentative；展示脱敏甘特，便于补 slot_pending / 空项目
            staffing(opp, form)
            return

        # 转化确认区：不展示甘特（取消转化前看见人选会泄露）
        st.subheader("转化为 confirmed")
        from src.em_rules import EM_GRADES, list_em_candidates
        st.caption("转化时可确认或更换 EM（更换将硬锁 inactive）。Member 名单转化后可见。")
        cg_key, co_key = f"tsns_mp_conv_em_g_{opp}", f"tsns_mp_conv_em_o_{opp}"
        if cg_key not in st.session_state:
            st.session_state[cg_key] = []
        if co_key not in st.session_state:
            st.session_state[co_key] = []
        c1, c2 = st.columns(2)
        conv_grades = c1.multiselect(
            "EM 级别（多选，空=不限）", list(EM_GRADES), key=cg_key,
        )
        conv_offices = c2.multiselect(
            "EM 办公室（多选，空=不限）", list(enums.LOCATIONS), key=co_key,
        )
        sec = [form["sector"]] if form.get("sector") else []
        cli = [form["client"]] if form.get("client") else []
        direc = [form["direction"]] if form.get("direction") else []
        conv_cand = list_em_candidates(
            form.get("begin"), form.get("end"), "confirmed", 100,
            grades=conv_grades, offices=conv_offices,
            sectors=sec, directions=direc, client_types=cli,
            exclude_opp=str(opp), include_staff_no=str(form.get("em_staff_no") or db_em_no),
        )
        conv_em_nos = conv_cand["StaffNo"].astype(str).tolist() if not conv_cand.empty else []
        seed_em = str(form.get("em_staff_no") or db_em_no or "").strip()
        if seed_em and seed_em not in conv_em_nos:
            conv_em_nos = [seed_em] + conv_em_nos
        if not conv_em_nos:
            conv_em_nos = [seed_em] if seed_em else [""]
        conv_em_key = f"tsns_mp_conv_em_{opp}"
        if conv_em_key not in st.session_state:
            st.session_state[conv_em_key] = seed_em if seed_em in conv_em_nos else conv_em_nos[0]
        if st.session_state.get(conv_em_key) not in conv_em_nos:
            st.session_state[conv_em_key] = conv_em_nos[0] if conv_em_nos else ""

        def _fmt_conv_em(no, _c=conv_cand, _m=name_by_no):
            if not no:
                return "（空）"
            if _c is not None and not _c.empty:
                hit = _c[_c["StaffNo"].astype(str) == str(no)]
                if not hit.empty:
                    r0 = hit.iloc[0]
                    return (
                        f"{r0.get('Staff') or no} · {no} · Grade {r0.get('Grade') or ''} · "
                        f"{r0.get('Location') or ''} · 得分 {int(r0.get('score') or 0)}"
                    )
            return f"{_m.get(no, no)} · {no}"

        conv_em_sel = st.selectbox(
            "转化后 EM *",
            conv_em_nos,
            format_func=_fmt_conv_em,
            key=conv_em_key,
            help=f"职级限 {'/'.join(EM_GRADES)}；按得分降序；与创建时不同则硬锁。",
        )
        if str(conv_em_sel or "") != str(db_em_no or ""):
            st.warning("将更换 EM：转化后项目会锁定为 inactive，须管理员解锁。")
        up = st.file_uploader(
            "项目资料（可选）",
            accept_multiple_files=True,
            key=f"tsns_mp_conv_files_{opp}",
        )
        st.caption(
            "转化将：本项目改为 confirmed → 从其它意向移除同人 → "
            "Layer1 先同级再邻档（同 Office）→ Layer2 放开 Office → 失败写 slot_pending。"
            "写库成功后再以真实姓名查看/编辑。"
        )
        if st.button("确认转化并写库", type="primary", key=f"tsns_mp_conv_go_{opp}"):
            material = ""
            if up:
                rels = save_upload_files(
                    str(opp),
                    form.get("name") or "",
                    [(fobj.name, fobj.getvalue()) for fobj in up],
                )
                material = ";".join(rels)
            ok, msg = convert_project_to_confirmed(
                str(opp), material_path=material, em_staff_no=str(conv_em_sel or ""),
            )
            if ok:
                st.session_state[conv_key] = False
                form["occ"] = "confirmed"
                form["em_staff_no"] = str(conv_em_sel or "")
                form["em"] = name_by_no.get(form["em_staff_no"], form.get("em") or "")
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)
        if st.button("取消转化", key=f"tsns_mp_conv_cancel_{opp}"):
            st.session_state[conv_key] = False
            st.rerun()
        return

    st.divider()
    staffing(opp, form)
