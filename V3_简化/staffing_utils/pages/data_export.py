"""模块七 · 数据导出。原样下载 Staff List / Calendar / Project List，或打包 zip。"""
from __future__ import annotations

import streamlit as st

from src import data_export as dx
from src import ui_common
from src.auth import require_admin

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
                "<p class='dx-zip-note'>从当前库即时打包三表；适合换机备份或交给同事。"
                "日历较大时首次生成 ZIP 可能稍慢。</p>",
                unsafe_allow_html=True,
            )
        with z2:
            try:
                zip_bytes, zip_name = dx.build_database_zip()
                st.download_button(
                    "⬇ 下载 ZIP",
                    data=zip_bytes,
                    file_name=zip_name,
                    mime="application/zip",
                    type="primary",
                    use_container_width=True,
                    key="tsns_dx_zip",
                )
            except FileNotFoundError as e:
                st.error(str(e))
            except OSError as e:
                st.error(f"导出失败：{e}")
            except Exception as e:
                st.error(f"导出失败：{e}")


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
                try:
                    data = dx.read_file_bytes(info.key)
                    st.download_button(
                        "⬇ 下载",
                        data=data,
                        file_name=info.filename,
                        mime=dx.mime_for(info.key),
                        type="primary",
                        use_container_width=True,
                        key=f"tsns_dx_dl_{info.key}",
                    )
                except OSError as e:
                    st.error(f"导出失败：{e}")
                except Exception as e:
                    st.error(f"导出失败：{e}")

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
