"""模块七 · 数据导出。原样下载 Staff List / Calendar / Project List，或打包 zip。"""
from __future__ import annotations

import base64

import streamlit as st
import streamlit.components.v1 as components

from src import data_export as dx
from src import ui_common
from src.auth import require_admin
from src.create_guard import (
    busy_message,
    finish_write,
    is_write_busy,
    pending_write_kind,
    request_write,
    show_busy_banner,
)

_EXPORT_KIND_TABLE = {
    "export_staff_list": "staff_list",
    "export_calendar": "calendar",
    "export_project_list": "project_list",
}
_EXPORT_KIND_ZIP = "export_zip"

_BLURBS = {
    "staff_list": "员工主数据：姓名、工号、职级、Office、在职状态等花名册信息。",
    "calendar": "排班日历明细：每人每日占用类型、项目 Opp、占用比例等。",
    "project_list": "项目主数据：Opp、Engagement、起止日、FRR、EP/EM 与占用状态等。",
}

_TITLES = {
    "staff_list": ("01", "员工花名册", "Staff List"),
    "calendar": ("02", "排班日历", "Staff Calendar"),
    "project_list": ("03", "项目列表", "Project List"),
}

_PREVIEW_N = 10

_CSS = """
<style>
.dx-sec{display:flex;align-items:baseline;gap:10px;margin:16px 0 8px;
  border-left:3px solid #00338D;padding-left:10px;}
.dx-sec b{font-size:1rem;color:#0C233C;}
.dx-sec span{font-size:.72rem;color:#6B7280;}
.dx-heading{display:flex;align-items:center;gap:12px;margin:0 0 6px;}
.dx-num{flex:0 0 auto;min-width:36px;height:28px;padding:0 8px;
  border-radius:8px;background:#EEF2FF;color:#364add;font-size:.72rem;
  font-weight:800;letter-spacing:.04em;display:inline-flex;align-items:center;
  justify-content:center;font-variant-numeric:tabular-nums;}
.dx-heading .main{display:flex;flex-direction:column;gap:1px;min-width:0;}
.dx-heading .cn{font-size:1.08rem;font-weight:800;color:#0C233C;line-height:1.25;
  letter-spacing:.01em;}
.dx-heading .en{font-size:.72rem;font-weight:600;color:#79808F;line-height:1.2;
  letter-spacing:.02em;}
.dx-blurb{font-size:.8rem;color:#5B6470;margin:0 0 8px;line-height:1.45;}
.dx-meta{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 2px;}
.dx-chip{display:inline-flex;align-items:center;
  background:#F5F7FB;border:1px solid #E8ECF3;border-radius:999px;
  padding:3px 10px;font-size:.7rem;color:#5B6470;line-height:1.3;}
.dx-chip b{color:#0C233C;font-weight:600;}
.dx-prev-lbl{font-size:.68rem;font-weight:700;color:#79808F;text-transform:uppercase;
  letter-spacing:.04em;margin:2px 0 4px;}
.dx-zip-head{display:flex;align-items:center;gap:12px;margin:0 0 4px;}
.dx-zip-head .main{display:flex;flex-direction:column;gap:1px;min-width:0;}
.dx-zip-head .cn{font-size:1.08rem;font-weight:800;color:#0C233C;line-height:1.25;
  letter-spacing:.01em;}
.dx-zip-head .en{font-size:.72rem;font-weight:600;color:#79808F;line-height:1.2;
  letter-spacing:.02em;}
.dx-zip-list{margin:0 0 8px;padding:0;list-style:none;}
.dx-zip-list li{display:flex;align-items:baseline;gap:8px;
  font-size:.8rem;color:#5B6470;line-height:1.55;margin:0;}
.dx-zip-list li::before{content:"";flex:0 0 5px;height:5px;border-radius:50%;
  background:#364add;opacity:.55;transform:translateY(-1px);}
.dx-zip-list .cn{color:#0C233C;font-weight:600;}
.dx-zip-list .en{color:#79808F;font-size:.72rem;}
.dx-zip-note{font-size:.68rem;color:#79808F;margin:0;line-height:1.4;}
div[data-testid="stVerticalBlockBorderWrapper"]:has(.dx-heading),
div[data-testid="stVerticalBlockBorderWrapper"]:has(.dx-zip-head){
  border-color:#E4E8F0 !important;border-radius:14px !important;
  box-shadow:0 1px 2px rgba(12,35,60,.04);
}
</style>
"""


def render():
    st.session_state.tsns_page_title = "模块七 · 数据导出"
    if not require_admin():
        st.error("仅管理员可导出数据库文件。")
        return

    ui_common.section_title(
        "数据导出",
        "只读备份 · 从 staffing.db 导出为 Excel/CSV（兼容旧文件名）",
    )
    st.markdown(_CSS, unsafe_allow_html=True)
    _run_pending_export()

    st.markdown(
        "<div class='dx-sec'><b>核心表</b>"
        "<span>Staff List · Calendar · Project List</span></div>",
        unsafe_allow_html=True,
    )
    for info in dx.list_export_targets():
        _row(info)

    st.markdown(
        "<div class='dx-sec'><b>整库打包</b>"
        "<span>三表打入同一 zip</span></div>",
        unsafe_allow_html=True,
    )
    with st.container(border=True):
        z1, z2 = st.columns([3.2, 1], vertical_alignment="top")
        with z1:
            st.markdown(
                "<div class='dx-zip-head'>"
                "<span class='dx-num'>ZIP</span>"
                "<span class='main'><span class='cn'>整库压缩包</span>"
                "<span class='en'>database.zip</span></span></div>"
                "<ul class='dx-zip-list'>"
                "<li><span class='cn'>员工花名册</span>"
                "<span class='en'>Staff List.xlsx</span></li>"
                "<li><span class='cn'>排班日历</span>"
                "<span class='en'>Staff Calendar.csv</span></li>"
                "<li><span class='cn'>项目列表</span>"
                "<span class='en'>Project List.xlsx</span></li>"
                "</ul>"
                "<p class='dx-zip-note'>点击下载后再从当前库打包三表；适合换机备份或交给同事。"
                "日历较大时生成可能稍慢。</p>",
                unsafe_allow_html=True,
            )
        with z2:
            _zip_download_controls()


def _heading_html(key: str) -> str:
    num, cn, en = _TITLES.get(key, ("—", key, ""))
    return (
        f"<div class='dx-heading'><span class='dx-num'>{num}</span>"
        f"<span class='main'><span class='cn'>{cn}</span>"
        f"<span class='en'>{en}</span></span></div>"
    )


def _row(info: dx.ExportTargetInfo) -> None:
    blurb = _BLURBS.get(info.key, "")
    head = _heading_html(info.key)
    with st.container(border=True):
        left, right = st.columns([3.2, 1], vertical_alignment="top")
        with left:
            if not info.exists:
                st.markdown(
                    f"{head}<div class='dx-blurb'>{blurb}</div>",
                    unsafe_allow_html=True,
                )
                st.warning(f"不可用：`{info.filename}`（库或文件缺失）")
                return
            mtime_s = info.mtime.strftime("%Y-%m-%d %H:%M") if info.mtime else "—"
            rows_s = f"{info.row_hint:,}" if info.row_hint is not None else "—"
            src_s = "SQLite" if getattr(info, "source", "") == "sqlite" else "文件"
            size_chip = ""
            if info.size and info.size > 0:
                size_chip = f"<span class='dx-chip'><b>{dx.human_size(info.size)}</b></span>"
            chips = (
                f"<span class='dx-chip'><b>{info.fmt.upper()}</b></span>"
                f"<span class='dx-chip'>{info.filename}</span>"
                f"<span class='dx-chip'>{src_s}</span>"
                f"{size_chip}"
                f"<span class='dx-chip'>约 <b>{rows_s}</b> 行</span>"
                f"<span class='dx-chip'>{mtime_s}</span>"
            )
            st.markdown(
                f"{head}<div class='dx-blurb'>{blurb}</div>"
                f"<div class='dx-meta'>{chips}</div>",
                unsafe_allow_html=True,
            )
        with right:
            if info.exists:
                _table_download_controls(info)

        if not info.exists:
            return
        st.markdown(
            f"<div class='dx-prev-lbl'>预览 · 前 {_PREVIEW_N} 行</div>",
            unsafe_allow_html=True,
        )
        try:
            prev = dx.preview_frame(info.key, n=_PREVIEW_N)
            if prev.empty:
                st.caption("无预览数据。")
            else:
                st.dataframe(prev, use_container_width=True, hide_index=True, height=320)
        except Exception as e:
            st.caption(f"预览失败：{e}")


def _blob_key(kind: str) -> str:
    return f"tsns_dx_blob_{kind}"


def _maybe_auto_download(kind: str, blob: dict) -> None:
    """生成完成后尽量自动保存；浏览器拦截时仍可点「下载」。"""
    done = f"tsns_dx_autodl_{kind}"
    if st.session_state.get(done):
        return
    st.session_state[done] = True
    raw = blob.get("data") or b""
    if not isinstance(raw, (bytes, bytearray)):
        return
    b64 = base64.b64encode(bytes(raw)).decode("ascii")
    mime = str(blob.get("mime") or "application/octet-stream")
    name = str(blob.get("name") or "export.bin").replace('"', "").replace("\\", "_")
    aid = f"tsns-dx-dl-{kind}"
    components.html(
        f"""
        <a id="{aid}" href="data:{mime};base64,{b64}"
           download="{name}" style="display:none"></a>
        <script>
        (function() {{
          var a = document.getElementById("{aid}");
          if (a) {{ a.click(); }}
        }})();
        </script>
        """,
        height=0,
    )


def _run_pending_export() -> None:
    kind = pending_write_kind() or ""
    if kind not in (*_EXPORT_KIND_TABLE, _EXPORT_KIND_ZIP):
        return
    show_busy_banner(kind)
    succeeded = False
    try:
        with st.spinner(busy_message(kind)):
            if kind == _EXPORT_KIND_ZIP:
                data, name = dx.build_database_zip()
                st.session_state[_blob_key(kind)] = {
                    "data": data,
                    "name": name,
                    "mime": "application/zip",
                }
            else:
                table = _EXPORT_KIND_TABLE[kind]
                st.session_state[_blob_key(kind)] = {
                    "data": dx.read_file_bytes(table),
                    "name": dx.EXPORT_TARGETS[table],
                    "mime": dx.mime_for(table),
                }
            succeeded = True
    except Exception as e:
        st.session_state.pop(_blob_key(kind), None)
        st.error(f"导出失败：{e}")
    finally:
        finish_write()
    if succeeded:
        st.rerun()


def _table_download_controls(info: dx.ExportTargetInfo) -> None:
    kind = f"export_{info.key}"
    blob = st.session_state.get(_blob_key(kind))
    busy = is_write_busy()
    if blob:
        _maybe_auto_download(kind, blob)
        st.download_button(
            "⬇ 下载",
            data=blob["data"],
            file_name=blob["name"],
            mime=blob["mime"],
            type="primary",
            use_container_width=True,
            key=f"tsns_dx_dl_{info.key}",
        )
        if st.button(
            "重新生成",
            key=f"tsns_dx_regen_{info.key}",
            use_container_width=True,
            disabled=busy,
        ):
            st.session_state.pop(_blob_key(kind), None)
            st.session_state.pop(f"tsns_dx_autodl_{kind}", None)
            request_write(kind)
            st.rerun()
        return
    if st.button(
        "⬇ 下载",
        type="primary",
        use_container_width=True,
        key=f"tsns_dx_gen_{info.key}",
        disabled=busy,
        help="点击后从当前库生成文件，生成完成即可下载。",
    ):
        request_write(kind)
        st.rerun()


def _zip_download_controls() -> None:
    kind = _EXPORT_KIND_ZIP
    blob = st.session_state.get(_blob_key(kind))
    busy = is_write_busy()
    if blob:
        _maybe_auto_download(kind, blob)
        st.download_button(
            "⬇ 下载 ZIP",
            data=blob["data"],
            file_name=blob["name"],
            mime=blob["mime"],
            type="primary",
            use_container_width=True,
            key="tsns_dx_zip",
        )
        if st.button(
            "重新生成",
            key="tsns_dx_regen_zip",
            use_container_width=True,
            disabled=busy,
        ):
            st.session_state.pop(_blob_key(kind), None)
            st.session_state.pop(f"tsns_dx_autodl_{kind}", None)
            request_write(kind)
            st.rerun()
        return
    if st.button(
        "⬇ 下载 ZIP",
        type="primary",
        use_container_width=True,
        key="tsns_dx_gen_zip",
        disabled=busy,
        help="点击后再打包三表。",
    ):
        request_write(kind)
        st.rerun()
