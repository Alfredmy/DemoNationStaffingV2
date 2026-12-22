#!/usr/bin/env python3
"""一次性脚本：合并 calendar / timesheet / notes 为单文件 app.py。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent
COMMENTS = ROOT.parent / "comments"
PAGES_DIR = ROOT / "pages"
OUT = PAGES_DIR / "app.py"

STREAMLIT_UI = r'''
# =============================================================================
# Streamlit UI
# =============================================================================

PRIMARY = "#1e49e2"
FAILURE_UI_MODE = "banner"  # 以后可改为 "dialog"


def _show_check_failure(title: str, detail: str):
    """核对/复检失败的醒目提示；mode=banner 现用，dialog 预留。"""
    text = str(detail).strip() or "未知错误"
    if FAILURE_UI_MODE == "dialog":
        @st.dialog(title)
        def _dlg():
            st.markdown(text)
            if st.button("知道了", type="primary", use_container_width=True):
                st.rerun()
        _dlg()
        return
    st.markdown(
        f'<div class="fail-banner"><div class="fail-title">{html.escape(title)}</div>'
        f'<div class="fail-body">{html.escape(text)}</div></div>',
        unsafe_allow_html=True,
    )


def _sheet_names(uploaded) -> list[str]:
    wb = openpyxl.load_workbook(io.BytesIO(uploaded.getvalue()), read_only=True)
    names = wb.sheetnames
    wb.close()
    return names


def _run_from_uploads(staffing_upload, timesheet_upload, staffing_sheet=None,
                      timesheet_sheet=None, use_ai=False, progress_callback=None):
    with tempfile.TemporaryDirectory() as tmp:
        sp = Path(tmp) / "staffing.xlsx"
        tp = Path(tmp) / "timesheet.xlsx"
        op = Path(tmp) / "notes_result.xlsx"
        sp.write_bytes(staffing_upload.getvalue())
        tp.write_bytes(timesheet_upload.getvalue())
        result = generate_notes(
            sp, tp, op,
            staffing_sheet=staffing_sheet,
            timesheet_sheet=timesheet_sheet,
            template_path=TEMPLATE,
            verbose=progress_callback is None,
            use_ai=use_ai,
            progress_callback=progress_callback,
        )
        result["excel_bytes"] = op.read_bytes()
        return result


def _run_recheck_from_uploads(module1_upload, timesheet_upload, timesheet_sheet=None):
    with tempfile.TemporaryDirectory() as tmp:
        mp = Path(tmp) / "module1.xlsx"
        tp = Path(tmp) / "timesheet.xlsx"
        op = Path(tmp) / "missing_hour_recheck.xlsx"
        mp.write_bytes(module1_upload.getvalue())
        tp.write_bytes(timesheet_upload.getvalue())
        result = run_missing_hour_recheck(
            mp, tp, op,
            timesheet_sheet=timesheet_sheet,
            template_path=TEMPLATE,
        )
        result["excel_bytes"] = op.read_bytes()
        return result


st.set_page_config(page_title="TS 工时分析工具", page_icon="📋", layout="wide")

st.markdown(f"""
<style>
    .block-container {{ padding-top: 2rem; max-width: 1100px; }}
    h1 {{ color: {PRIMARY}; font-weight: 600; font-size: 1.75rem; }}
    .sl {{ font-size: 0.72rem; font-weight: 600; letter-spacing: 0.08em;
           text-transform: uppercase; color: #6b7280; margin: 1.75rem 0 0.5rem;
           padding-bottom: 0.35rem; border-bottom: 1px solid #e5e7eb; }}
    div[data-testid="stMetric"] {{
        background: #f9fafb; border: 1px solid #e5e7eb; border-radius: 8px; padding: 0.5rem; }}
    .fail-banner {{
        margin: 0.75rem 0 1.25rem; padding: 1rem 1.15rem;
        background: #fef2f2; border: 2px solid #dc2626; border-radius: 8px;
        color: #7f1d1d; }}
    .fail-banner .fail-title {{
        font-size: 1.05rem; font-weight: 700; margin-bottom: 0.45rem;
        color: #b91c1c; }}
    .fail-banner .fail-body {{
        font-size: 0.98rem; line-height: 1.55; white-space: pre-wrap; }}
</style>
""", unsafe_allow_html=True)

st.title("TS 工时分析工具")
st.caption("模块一：初次核对 · 模块二：复核（是否已改 Timesheet）")

tab1, tab2 = st.tabs(["初次核对", "复核"])

with tab1:
    st.markdown('<div class="sl">上传文件</div>', unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    with c1:
        staffing_file = st.file_uploader("Staffing 计划表 (.xlsx)", type=["xlsx"], key="m1_staffing")
        staffing_sheets = _sheet_names(staffing_file) if staffing_file else []
        staffing_sheet = st.selectbox(
            "计划表 Sheet", staffing_sheets or ["(默认活动表)"],
            index=0, disabled=not staffing_sheets, key="m1_staffing_sheet")
    with c2:
        timesheet_file = st.file_uploader("Timesheet 实际表 (.xlsx)", type=["xlsx"], key="m1_timesheet")
        ts_sheets = _sheet_names(timesheet_file) if timesheet_file else []
        timesheet_sheet = st.selectbox(
            "实际表 Sheet", ts_sheets or ["(默认活动表)"],
            index=0, disabled=not ts_sheets, key="m1_timesheet_sheet")

    run = st.button("开始核对", type="primary", disabled=not (staffing_file and timesheet_file), key="m1_run")

    if run and staffing_file and timesheet_file:
        ss = None if staffing_sheet == "(默认活动表)" else staffing_sheet
        ts = None if timesheet_sheet == "(默认活动表)" else timesheet_sheet
        with st.status("正在核对…", expanded=True) as status:
            bar = st.progress(0, text="准备中…")

            def on_progress(message, percent=None):
                status.write(message)
                if percent is not None:
                    bar.progress(min(max(float(percent), 0.0), 1.0), text=message)

            try:
                result = _run_from_uploads(
                    staffing_file, timesheet_file,
                    staffing_sheet=ss, timesheet_sheet=ts,
                    use_ai=None,
                    progress_callback=on_progress,
                )
            except Exception as e:
                status.update(label="核对失败", state="error")
                err = e
            else:
                err = None
                status.update(label="核对完成", state="complete")
                bar.progress(1.0, text="完成")
        if err is not None:
            _show_check_failure("核对失败", str(err))
            st.stop()
        for w in result.get("warnings") or []:
            st.warning(w)
        df = result["df"]
        flagged = df[df["Notes"].notna() & (df["Notes"] != "")]
        st.markdown('<div class="sl">汇总</div>', unsafe_allow_html=True)
        m1, m2, m3 = st.columns(3)
        m1.metric("员工数", len(df))
        m2.metric("有 Notes 人数", len(flagged))
        m3.metric("Week Ending", str(result["week_ending"]))
        st.markdown('<div class="sl">按周对比</div>', unsafe_allow_html=True)
        display = flagged if not flagged.empty else df
        st.dataframe(display, use_container_width=True, height=420)
        st.markdown('<div class="sl">下载</div>', unsafe_allow_html=True)
        st.download_button(
            "下载核对结果 (Excel)",
            data=result["excel_bytes"],
            file_name="notes_result.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="m1_download",
        )

with tab2:
    st.caption("上传模块一结果（含 Missing hour log by week）与最新 Timesheet，检查员工是否已修改工时。")
    st.markdown('<div class="sl">上传文件</div>', unsafe_allow_html=True)
    r1, r2 = st.columns(2)
    with r1:
        module1_file = st.file_uploader(
            "模块一结果 (.xlsx)", type=["xlsx"], key="m2_module1")
    with r2:
        latest_ts_file = st.file_uploader(
            "最新 Timesheet (.xlsx)", type=["xlsx"], key="m2_timesheet")
        latest_ts_sheets = _sheet_names(latest_ts_file) if latest_ts_file else []
        latest_ts_sheet = st.selectbox(
            "Timesheet Sheet", latest_ts_sheets or ["(默认活动表)"],
            index=0, disabled=not latest_ts_sheets, key="m2_timesheet_sheet")

    run2 = st.button(
        "开始复检", type="primary",
        disabled=not (module1_file and latest_ts_file), key="m2_run")

    if run2 and module1_file and latest_ts_file:
        lts = None if latest_ts_sheet == "(默认活动表)" else latest_ts_sheet
        with st.status("正在复检…", expanded=True) as status2:
            status2.write("读取 Missing hour log by week…")
            try:
                result2 = _run_recheck_from_uploads(
                    module1_file, latest_ts_file, timesheet_sheet=lts)
            except Exception as e:
                status2.update(label="复检失败", state="error")
                err2 = e
            else:
                err2 = None
                status2.update(label="复检完成", state="complete")
        if err2 is not None:
            _show_check_failure("复检失败", str(err2))
            st.stop()
        df2 = result2["df"]
        st.markdown('<div class="sl">汇总</div>', unsafe_allow_html=True)
        n1, n2 = st.columns(2)
        n1.metric("复检人数", len(df2))
        matched = 0
        if "Latest chargeable" in df2.columns:
            matched = int(df2["Latest chargeable"].notna().sum())
        n2.metric("匹配到最新 Timesheet", matched)
        st.markdown('<div class="sl">复检结果</div>', unsafe_allow_html=True)
        st.dataframe(df2, use_container_width=True, height=420)
        st.markdown('<div class="sl">下载</div>', unsafe_allow_html=True)
        st.download_button(
            "下载复检结果 (Excel)",
            data=result2["excel_bytes"],
            file_name="missing_hour_recheck.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="m2_download",
        )
'''

HEADER = '''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TS 工时分析工具 — Streamlit 子页面（由 main.py 导航进入）

用法:
    pip install -r requirements.txt
    streamlit run main.py
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# AI 配置 —— 在下方填写；留空则差异说明使用规则模板
# ---------------------------------------------------------------------------
api_key = ''
base_url = r''
AI_MODEL = "qwen3_chat"
AI_ENABLE_THINKING = False

import html
import io
import json
import re
import sys
import tempfile
from collections import defaultdict
from copy import copy as copy_style
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl
import pandas as pd
import streamlit as st
from openpyxl.styles import Border, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl import Workbook

APP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = APP_DIR.parent
TEMPLATE = PROJECT_ROOT / "staffing_utils" / "template.xlsx"
OUTPUT_DIR = PROJECT_ROOT / "output"
OUTPUT_DIR.mkdir(exist_ok=True)

'''


def _strip_block(text: str, start: str, end: str | None = None) -> str:
    i = text.find(start)
    if i < 0:
        raise ValueError(f"marker not found: {start!r}")
    text = text[i:]
    if end:
        j = text.find(end)
        if j > 0:
            text = text[:j]
    return text


def _calendar_section() -> str:
    raw = (COMMENTS / "src" / "calendar_comparison.py").read_text(encoding="utf-8")
    start = raw.find("# --- Excel 结构常量 ---")
    end = raw.find("# ============================================================================\n# 主入口")
    body = raw[start:end]
    return "# " + "=" * 77 + "\n# calendar_comparison (inlined)\n# " + "=" * 77 + "\n\n" + body


def _timesheet_section() -> str:
    raw = (COMMENTS / "timesheet_comparison.py").read_text(encoding="utf-8")
    start = raw.find("DAY_HOURS = 8.0")
    end = raw.find("\ndef write_excel_report")
    body = raw[start:end]
    body = body.replace(
        "TEMPLATE_PATH = ROOT / \"template.xlsx\"",
        "TEMPLATE_PATH = TEMPLATE",
    )
    body = body.replace(
        "from src.calendar_comparison import process_workbook, write_csv  # noqa: E402\n\n",
        "",
    )
    body = body.replace("ROOT = Path(__file__).resolve().parent\n", "")
    body = body.replace(
        "if str(ROOT) not in sys.path:\n    sys.path.insert(0, str(ROOT))\n\n",
        "",
    )
    return "# " + "=" * 77 + "\n# timesheet_comparison (inlined)\n# " + "=" * 77 + "\n\n" + body


def _notes_section() -> str:
    raw = (COMMENTS / "notes_generator.py").read_text(encoding="utf-8")
    # skip file header through imports
    start = raw.find("OUTPUT_DIR = ROOT / \"output\"")
    end = raw.find("\ndef main():")
    body = raw[start:end]
    body = body.replace("OUTPUT_DIR = ROOT / \"output\"", "OUTPUT_DIR = PROJECT_ROOT / \"output\"")
    body = body.replace("ROOT = Path(__file__).resolve().parent\n", "ROOT = APP_DIR\n")
    body = body.replace(
        "if str(ROOT) not in sys.path:\n    sys.path.insert(0, str(ROOT))\n\n",
        "",
    )
    body = body.replace(
        "from src.calendar_comparison import process_workbook  # noqa: E402\n",
        "",
    )
    body = body.replace(
        "from timesheet_comparison import (  # noqa: E402\n"
        "    DAY_HOURS,\n"
        "    LEAVE_TYPES,\n"
        "    PLAN_TIME_TYPES,\n"
        "    SKIP_DAY_TYPES,\n"
        "    TOLERANCE,\n"
        "    TRAINING_TYPES,\n"
        "    WEEKDAY_CN,\n"
        "    _is_workday,\n"
        "    _norm_header,\n"
        "    _to_date,\n"
        "    _to_float,\n"
        "    _write_template_sheet,\n"
        "    compute_plan_hours,\n"
        "    load_template_styles,\n"
        "    parse_ut_rate,\n"
        "    business_week_dates,\n"
        "    core_weekdays,\n"
        "    infer_week_ending,\n"
        "    week_end_date,\n"
        ")\n\n",
        "",
    )
    body = body.replace(
        'TEMPLATE = r"template.xlsx"',
        'TEMPLATE = PROJECT_ROOT / "staffing_utils" / "template.xlsx"',
    )
    # remove duplicate AI config at top of notes section
    for marker in [
        "# ---------------------------------------------------------------------------\n# AI 配置",
        "import argparse\n",
    ]:
        if marker in body:
            pass
    # Remove AI block duplicated from notes (already in HEADER)
    ai_start = body.find("# ---------------------------------------------------------------------------\n# AI 配置")
    if ai_start >= 0:
        ai_end = body.find("\n\nOUTPUT_DIR", ai_start)
        body = body[:ai_start] + body[ai_end + 2:]
    body = body.replace("import argparse\n", "")
    return "# " + "=" * 77 + "\n# notes_generator (inlined)\n# " + "=" * 77 + "\n\n" + body


def main():
    PAGES_DIR.mkdir(exist_ok=True)
    parts = [
        HEADER,
        _calendar_section(),
        _timesheet_section(),
        _notes_section(),
        STREAMLIT_UI,
    ]
    OUT.write_text("\n".join(parts), encoding="utf-8")
    print(f"Wrote {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
