#!/usr/bin/env python3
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


# =============================================================================
# calendar_comparison (inlined)
# =============================================================================

# --- Excel 结构常量 ---
HEADER_ROW = 1          # 表头所在行
DATE_START_COL = 1      # 日期列扫描起点（从表头自动识别，不再写死 K 列）
DATA_START_ROW = 2      # 第一条员工数据行

# 元数据列：按第 1 行表头名定位（先 trim / 规范化，不写死列号）
# key = 内部字段；value = 可接受表头（规范化后精确匹配，或前缀规则见 map_staffing_meta_cols）
_STAFFING_META_ALIASES = {
    "office": ("loca-tion", "location"),
    "staff_name": ("staff", "employee", "employee name", "name"),
    "grade": ("grade",),
    "staff_no": ("staff no.", "staff no", "staffno.", "staffno", "staff_no.", "staff_no", "staff #"),
}


def _norm_staffing_header(value) -> str:
    """表头规范化：去前后空白、换行压空格、小写，便于 StaffNo / Staff No. 等匹配。"""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\n", " ")).strip().lower()


def map_staffing_meta_cols(ws, header_row=HEADER_ROW):
    """按表头名定位 Location / Staff / Grade / Staff No.；表头先 trim 再匹配。"""
    mapping = {}
    for c in range(1, ws.max_column + 1):
        h = _norm_staffing_header(ws.cell(row=header_row, column=c).value)
        if not h:
            continue
        compact = re.sub(r"[^a-z0-9#]", "", h)  # Staff_No. / StaffNo → staffno

        # Staff No. 必须先于 Staff，避免误匹配
        if "staff_no" not in mapping and (
            h in _STAFFING_META_ALIASES["staff_no"]
            or "staff no" in h
            or compact in {"staffno", "staff#"}
            or compact.startswith("staffno")
        ):
            mapping["staff_no"] = c
            continue
        if "office" not in mapping and (
            h in _STAFFING_META_ALIASES["office"] or compact == "location"
        ):
            mapping["office"] = c
            continue
        if "grade" not in mapping and h in _STAFFING_META_ALIASES["grade"]:
            mapping["grade"] = c
            continue
        if "staff_name" not in mapping and h in _STAFFING_META_ALIASES["staff_name"]:
            mapping["staff_name"] = c
            continue
    return mapping


def _require_staffing_meta_cols(meta_cols, header_labels):
    """必填 Location / Staff No.；缺则简版报错。"""
    required = {
        "office": (
            "Loca-tion",
            "请补上 Loca-tion / Location 表头后重新上传。",
        ),
        "staff_no": (
            "Staff No.",
            "请补上 Staff No. 表头后重新上传。",
        ),
    }
    missing = [k for k in required if k not in meta_cols]
    if not missing:
        return
    headers = ", ".join(header_labels) if header_labels else "（无）"
    labels = "、".join(f"`{required[k][0]}`" for k in missing)
    tip = (
        required[missing[0]][1]
        if len(missing) == 1
        else "请补全上述表头列后重新上传。"
    )
    raise ValueError(
        f"计划 timesheet 缺少列：{labels}\n\n"
        f"{tip}\n\n"
        f"当前表头：{headers}"
    )


def _staffing_header_display_list(ws, header_row=HEADER_ROW):
    labels = []
    for c in range(1, ws.max_column + 1):
        v = ws.cell(row=header_row, column=c).value
        if v is None:
            continue
        s = " ".join(str(v).split())
        if s:
            labels.append(s)
    return labels

# ============================================================================
# 颜色映射表
# ============================================================================
# key = "#RRGGBB" 格式的颜色值
# value = 对应的 occupancy_type
COLOR_TO_TYPE_MAP = {
    "#00FF00": "engagement",              # Confirmed job (绿色)
    "#DAF2D0": "opportunity",             # Opportunity (浅绿色)
    "#FFC000": "opportunity_tentative",   # Tentative job (橙色)
    "#00B0F0": "training",                # Training (蓝色)
    "#FFFF00": "leave",                   # Annual Leave / 各类假期 (黄色)
    "#FF0000": "leave",                   # Sick Leave (红色)
    "#FFCCCC": "leave",                   # 灵活年休假 (粉色)
    "#FFFFFF": "",                        # 无填充 (白色) → 空白
    "NONE": "",                           # 无背景色
}

# 特殊 theme 颜色标记（周末/假日灰色底）
# openpyxl 中 weekend/holiday 单元格的 fgColor 类型是 theme, theme=0, tint=-0.25
THEME_WEEKEND_KEY = "THEME_GRAY"

# 工作日空白底色: theme=0, tint=0 (白色主题色, fill_type=solid)
THEME_BLANK_KEY = "THEME_BLANK"

# ============================================================================
# is_bookable 规则
# ============================================================================
IS_BOOKABLE_MAP = {
    "leave":                 False,
    "training":              False,
    "engagement":            False,
    "opportunity":           False,
    "opportunity_tentative": False,
    "weekend":               False,
    "holiday":               False,
    "":                      True,   # 空白 → 可计费
}

# ============================================================================
# 工具函数
# ============================================================================

def get_cell_color(cell):
    """
    提取单元格背景色，返回标准化的 key 用于映射。

    返回值:
        "#RRGGBB"       — ARGB 类型，截取后6位
        "THEME_GRAY"    — theme 类型且 tint < 0（灰色，周末/假日）
        "THEME_BLANK"   — theme 类型且 tint == 0（白色，工作日空白）
        "NONE"          — 无填充或无法识别

    支持两种填充类型:
        1. PatternFill (纯色) — 绝大多数情况，读 fgColor
        2. GradientFill (渐变) — 半天事件，遍历 stop 取第一个非白色
    """
    fill = cell.fill
    if not fill or fill.fill_type is None:
        return "NONE"

    # ================================================================
    # 情况0: 渐变填充 (GradientFill) — 半天事件
    # ================================================================
    if hasattr(fill, "stop") and fill.stop:
        for stop in fill.stop:
            sc = stop.color
            if sc is None:
                continue
            if sc.type == "rgb":
                hex_part = str(sc.rgb)[-6:]
                if hex_part.upper() != "FFFFFF":
                    return f"#{hex_part.upper()}"
            elif sc.type == "theme":
                theme_key = _theme_to_color_key(sc.theme, sc.tint)
                if theme_key not in ("NONE", THEME_BLANK_KEY):
                    return theme_key
            elif sc.type == "indexed":
                if sc.indexed not in (15, 64):
                    return "#FFFFFF"
        return "NONE"

    # ================================================================
    # 情况1~3: 纯色填充 (PatternFill)
    # ================================================================
    if not hasattr(fill, "fgColor"):
        return "NONE"
    fg = fill.fgColor
    if fg is None:
        return "NONE"

    # 情况1: ARGB 颜色 → 截取后6位
    if fg.type == "rgb":
        rgb_str = str(fg.rgb)  # 如 "FF00FF00"
        if rgb_str and len(rgb_str) >= 6:
            hex_part = rgb_str[-6:].upper()
            return f"#{hex_part}"
        return "NONE"

    # 情况2: theme 颜色
    elif fg.type == "theme":
        return _theme_to_color_key(fg.theme, fg.tint)

    # 情况3: indexed 索引色
    elif fg.type == "indexed":
        if fg.indexed == 64:
            return "NONE"
        if fg.indexed == 15:
            return "#FFFFFF"
        return "NONE"

    return "NONE"


def _theme_to_color_key(theme, tint):
    """
    Excel theme 色转内部 color key。
    浅绿 booking 常用 accent6（theme=9）+ 正向 tint，不会写成 #DAF2D0 RGB。
    """
    tint = tint or 0
    if theme == 0 and tint < 0:
        return THEME_WEEKEND_KEY
    if theme == 0 and tint == 0:
        return THEME_BLANK_KEY
    if theme == 9:
        return "#DAF2D0"
    return "NONE"


def get_cell_text(cell):
    """
    提取单元格文本，处理 None 和空字符串。
    返回 strip 后的字符串，空值为 ""。
    """
    val = cell.value
    if val is None:
        return ""
    text = str(val).strip()
    return text

def extract_ref(text, occupancy_type):
    """
    根据 occupancy_type 和文本内容提取 occupancy_ref。

    规则:
    - 所有类型: 直接返回原始 strip 文本（取全文，不截取括号）
    - 空白: 返回 ""
    """
    if not text:
        return ""
    return text.strip()

def classify_cell(color_key, text):
    """
    根据颜色和文本，判断单元格的 occupancy_type, day_type。

    返回 dict:
    {
        "occupancy_type": str,
        "day_type": str,         # "workday"/"weekend"/"holiday"
        "occupancy_ref": str,
        "is_bookable": bool,
        "is_empty": bool,
    }

    判断优先级:
    1. 灰色(THEME_GRAY) + "PH" → holiday
    2. 灰色(THEME_GRAY) + 空  → weekend
    3. THEME_BLANK (白色工作日底) → 空白
    4. 其他颜色 → 查 COLOR_TO_TYPE_MAP
    5. 无颜色 + 无文本 → 空白
    """
    result = {
        "occupancy_type": "",
        "day_type": "workday",
        "occupancy_ref": "",
        "is_bookable": False,
        "is_empty": False,
    }

    text_upper = text.upper().strip() if text else ""

    # --- 灰色背景 → 周末/假日 ---
    if color_key == THEME_WEEKEND_KEY:
        if text_upper == "PH":
            result["occupancy_type"] = "holiday"
            result["day_type"] = "holiday"
            result["occupancy_ref"] = "PH"
            result["is_bookable"] = False
        else:
            result["occupancy_type"] = "weekend"
            result["day_type"] = "weekend"
            result["occupancy_ref"] = ""
            result["is_bookable"] = False
        return result

    # --- 白色工作日底色 (theme=0, tint=0) → 空白 ---
    if color_key == THEME_BLANK_KEY:
        result["is_empty"] = True
        result["day_type"] = "workday"
        result["is_bookable"] = IS_BOOKABLE_MAP.get("", True)
        return result

    # --- 其他颜色 → 查映射表 ---
    if color_key in COLOR_TO_TYPE_MAP:
        occ_type = COLOR_TO_TYPE_MAP[color_key]

        # 特殊处理: #FF0000 (红色) → Sick Leave
        if color_key == "#FF0000":
            occ_type = "leave"

        result["occupancy_type"] = occ_type
        result["day_type"] = "workday"
        result["occupancy_ref"] = extract_ref(text, occ_type)
        result["is_bookable"] = IS_BOOKABLE_MAP.get(occ_type, False)
        return result

    # --- 无颜色 + 无文本 → 空白 ---
    if color_key == "NONE" or color_key == "#FFFFFF":
        if not text:
            result["is_empty"] = True
            result["day_type"] = "workday"
            result["is_bookable"] = IS_BOOKABLE_MAP.get("", True)
        else:
            # 有文本但无颜色 → 无法识别，归为空白
            result["is_empty"] = True
        return result

    # --- 未识别的颜色 → 空白 ---
    result["is_empty"] = True
    return result

# ============================================================================
# 核心处理逻辑
# ============================================================================

def build_merged_cell_map(ws):
    """
    构建合并单元格映射表，用于快速查找某个格子是否属于合并区域。

    返回: dict  { (row, col): (anchor_row, anchor_col) }
    对于非合并单元格，不在字典中（调用时用 .get((r,c), (r,c)) 回退到自身）。
    """
    merged_map = {}
    for merged_range in ws.merged_cells.ranges:
        min_row = merged_range.min_row
        min_col = merged_range.min_col
        max_row = merged_range.max_row
        max_col = merged_range.max_col
        for r in range(min_row, max_row + 1):
            for c in range(min_col, max_col + 1):
                merged_map[(r, c)] = (min_row, min_col)
    return merged_map

def get_effective_cell(ws, row_idx, col_idx, merged_map):
    """
    获取格子的"有效单元格"：如果该格属于合并区域，返回左上角 anchor 格；
    否则返回自身。
    """
    anchor = merged_map.get((row_idx, col_idx))
    if anchor is not None:
        return ws.cell(row=anchor[0], column=anchor[1])
    return ws.cell(row=row_idx, column=col_idx)

def parse_date_headers(ws, max_col):
    """
    解析表头行，提取日期列信息。

    从表头第 DATE_START_COL 列起扫描，凡值为日期（或 YYYY-MM-DD 字符串）的列都纳入。
    这样全年模板（日期从 K 列起）和周切片（日期从 F 列起）都能正确识别。

    返回: list of (col_index, date_obj)
    """
    from datetime import date as date_type
    date_cols = []
    for col_idx in range(DATE_START_COL, max_col + 1):
        cell_val = ws.cell(row=HEADER_ROW, column=col_idx).value
        if cell_val is None:
            continue

        if isinstance(cell_val, (date_type, datetime)):
            d = cell_val.date() if isinstance(cell_val, datetime) else cell_val
            date_cols.append((col_idx, d))
            continue

        try:
            parsed = datetime.strptime(str(cell_val)[:10], "%Y-%m-%d").date()
            date_cols.append((col_idx, parsed))
        except (ValueError, TypeError):
            continue

    return date_cols

def process_employee_row(ws, row_idx, date_cols, merged_map, meta_cols=None):
    """
    处理单个员工行，生成该员工所有日期的记录列表。

    meta_cols: map_staffing_meta_cols 结果（按表头名定位的列号）。
    合并单元格处理:
    - 通过 merged_map 查找每个日期格的有效 anchor 格
    - 合并区域内的所有日期列都读取 anchor 格的值和颜色

    连续区间合并逻辑（针对非合并的相邻同色格）:
    - 逐格读取 (颜色, 文本)
    - 如果当前格颜色 == 上一格颜色 且 (文本相同 或 当前文本为空) → 属于同一事件块
    - 否则 → 新事件块
    - 空文本继承上一格同色块的文本（用于 occupancy_ref）

    返回: list[dict] — 每个日期一条记录
    """
    meta_cols = meta_cols or {}

    def _cell_str(col_key):
        c = meta_cols.get(col_key)
        if not c:
            return ""
        v = ws.cell(row=row_idx, column=c).value
        if v is None:
            return ""
        return str(v).strip()

    office = _cell_str("office")
    staff_name = _cell_str("staff_name")
    grade = _cell_str("grade")
    staff_no = _cell_str("staff_no")

    records = []
    current_block_text = ""

    for col_idx, work_date in date_cols:
        cell = get_effective_cell(ws, row_idx, col_idx, merged_map)
        color_key = get_cell_color(cell)
        raw_text = get_cell_text(cell)

        # 连续区间合并: 如果颜色相同且文本为空，继承上一格的文本
        if color_key != getattr(process_employee_row, '_prev_color', None):
            current_block_text = raw_text
            process_employee_row._prev_color = color_key
        else:
            if raw_text:
                current_block_text = raw_text

        info = classify_cell(color_key, current_block_text if current_block_text else raw_text)

        record = {
            "office": office,
            "staff_name": staff_name,
            "grade": grade,
            "StaffNo": staff_no,
            "work_date": work_date.strftime("%Y-%m-%d"),
            "day_type": info["day_type"],
            "occupancy_type": info["occupancy_type"],
            "occupancy_ref": info["occupancy_ref"],
            "is_bookable": str(info["is_bookable"]).upper(),
            "last_updated": "",
            "_src_row": cell.row,
            "_src_col": cell.column,
        }
        records.append(record)

    process_employee_row._prev_color = None
    return records

def get_workbook_last_modified(wb, filepath):
    """获取 Excel 文件的最后修改时间。"""
    try:
        modified = wb.properties.modified
        if modified:
            if isinstance(modified, datetime):
                return modified.strftime("%Y-%m-%d %H:%M:%S")
            return str(modified)
    except (AttributeError, TypeError):
        pass

    import os
    try:
        mtime = os.path.getmtime(filepath)
        return datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, IOError):
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def process_workbook(filepath, sheet_name=None, verbose=True, warnings=None):
    """
    主处理函数: 加载 Excel，解析结构，逐行处理，返回全部记录。

    跳过没有 Staff 姓名且没有 Staff No. 的行（如分组标题 "NCN Group"）。
    有姓名但 Staff No. 为空的行跳过，不中止；写入 warnings（若传入 list）。
    """
    def _log(msg):
        if verbose:
            print(msg)

    wb = openpyxl.load_workbook(filepath, data_only=True)

    if sheet_name and sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
    else:
        ws = wb.active
        if sheet_name:
            _log(f"  警告: 未找到 sheet '{sheet_name}'，使用活动 sheet '{ws.title}'")

    _log(f"  工作表: {ws.title}")
    _log(f"  范围: {ws.dimensions} (行: {ws.max_row}, 列: {ws.max_column})")

    merged_map = build_merged_cell_map(ws)
    if merged_map:
        _log(f"  识别到 {len(ws.merged_cells.ranges)} 个合并单元格区域")

    header_labels = _staffing_header_display_list(ws)
    meta_cols = map_staffing_meta_cols(ws)
    try:
        _require_staffing_meta_cols(meta_cols, header_labels)
    except ValueError:
        wb.close()
        raise
    _log(
        "  元数据列: "
        + ", ".join(f"{k}=Col{v}" for k, v in sorted(meta_cols.items(), key=lambda x: x[1]))
    )

    date_cols = parse_date_headers(ws, ws.max_column)
    if not date_cols:
        wb.close()
        raise ValueError(
            "未找到计划 timesheet 的日期表头。\n\n"
            "请在第 1 行放入日期列（Excel 日期，或 YYYY-MM-DD 文本）后重新上传。"
        )

    _log(f"  识别到 {len(date_cols)} 个日期列: {date_cols[0][1]} ~ {date_cols[-1][1]}")

    last_updated = get_workbook_last_modified(wb, filepath)
    _log(f"  文件最后修改时间: {last_updated}")

    all_records = []
    skipped_empty_sno = []
    name_col = meta_cols.get("staff_name")
    no_col = meta_cols.get("staff_no")
    for row_idx in range(DATA_START_ROW, ws.max_row + 1):
        staff_name = ws.cell(row=row_idx, column=name_col).value if name_col else None
        staff_no = ws.cell(row=row_idx, column=no_col).value if no_col else None
        name_s = str(staff_name).strip() if staff_name is not None else ""
        no_s = str(staff_no).strip() if staff_no is not None else ""
        if not name_s and not no_s:
            continue
        if name_s and not no_s:
            skipped_empty_sno.append(name_s)
            continue

        row_records = process_employee_row(
            ws, row_idx, date_cols, merged_map, meta_cols=meta_cols)
        all_records.extend(row_records)

    if skipped_empty_sno:
        seen = set()
        uniq = []
        for n in skipped_empty_sno:
            if n not in seen:
                seen.add(n)
                uniq.append(n)
        if len(uniq) <= 10:
            names = "、".join(uniq)
        else:
            names = "、".join(uniq[:10]) + f" 等共 {len(uniq)} 人"
        warn = f"有 {len(uniq)} 名员工 Staff No. 为空，已跳过：{names}"
        _log(f"  警告: {warn}")
        if warnings is not None:
            warnings.append(warn)

    for record in all_records:
        record["last_updated"] = last_updated

    wb.close()
    return all_records


# =============================================================================
# timesheet_comparison (inlined)
# =============================================================================

DAY_HOURS = 8.0
TOLERANCE = 0.01

PLAN_TIME_TYPES = {"engagement", "opportunity"}
LEAVE_TYPES = {"leave"}
TRAINING_TYPES = {"training"}
SKIP_DAY_TYPES = {"weekend", "holiday"}

WEEKDAY_CN = {
    0: "周一",
    1: "周二",
    2: "周三",
    3: "周四",
    4: "周五",
    5: "周六",
    6: "周日",
}

OCC_CN = {
    "engagement": "项目Booking(深绿)",
    "opportunity": "项目Booking(浅绿)",
    "opportunity_tentative": "Tentative(橙色)",
    "training": "培训",
    "leave": "休假",
    "weekend": "周末",
    "holiday": "公共假日",
    "": "空白",
}

UT_RE = re.compile(
    r"(?P<a>\d+(?:\.\d+)?)\s*%",
)


# ---------------------------------------------------------------------------
# Staffing hours
# ---------------------------------------------------------------------------

def parse_ut_rate(occupancy_ref: str) -> float:
    """格子文本中的百分比（如 50%、60% UT）视为 chargeable 比例。"""
    text = occupancy_ref or ""
    m = UT_RE.search(text)
    if not m:
        return 1.0
    return min(max(float(m.group("a")) / 100.0, 0.0), 1.0)


def parse_day_fraction(occupancy_type: str, occupancy_ref: str) -> float:
    """leave/training 格子: 0.5 → 半天; 1 / S / 空 / 其它文字 → 全天。"""
    if occupancy_type not in (LEAVE_TYPES | TRAINING_TYPES):
        return 1.0
    text = (occupancy_ref or "").strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        val = float(text)
        if val <= 1.0:
            return val
        if val <= DAY_HOURS:
            return val / DAY_HOURS
        return 1.0
    return 1.0


def _is_workday(rec: dict) -> bool:
    return rec.get("day_type") not in SKIP_DAY_TYPES


def _find_adjacent_plan_time(records: list[dict], idx: int) -> dict | None:
    prev = None
    nxt = None
    for j in range(idx - 1, -1, -1):
        if _is_workday(records[j]):
            prev = records[j]
            break
    for j in range(idx + 1, len(records)):
        if _is_workday(records[j]):
            nxt = records[j]
            break
    for cand in (prev, nxt):
        if cand and cand.get("occupancy_type") in PLAN_TIME_TYPES:
            return cand
    return None


def staffing_situation_text(rec: dict) -> str:
    occ = rec.get("occupancy_type") or ""
    ref = rec.get("occupancy_ref") or ""
    label = OCC_CN.get(occ, occ or "其他")
    parts = [label]
    if ref:
        parts.append(str(ref))
    extra = rec.get("_situation_extra") or ""
    if extra:
        parts.append(extra)
    hours = (
        f"计划时间{rec['plan_time']:g}h / "
        f"休假{rec['plan_leave']:g}h / "
        f"培训{rec['plan_training']:g}h / "
        f"GA{rec['plan_ga']:g}h"
    )
    parts.append(hours)
    return "；".join(parts)


def compute_plan_hours(records: list[dict]) -> list[dict]:
    """在 calendar_comparison 的逐日 occupancy 上计算四类计划小时。"""
    grouped: dict[str, list[dict]] = defaultdict(list)
    for rec in records:
        grouped[rec["StaffNo"]].append(rec)

    result = []
    for _staff_no, rows in grouped.items():
        rows = sorted(rows, key=lambda r: r["work_date"])
        enriched = []
        for i, rec in enumerate(rows):
            item = dict(rec)
            item["plan_time"] = 0.0
            item["plan_leave"] = 0.0
            item["plan_training"] = 0.0
            item["plan_ga"] = 0.0
            item["_situation_extra"] = ""

            occ = item.get("occupancy_type") or ""
            # 周末/假日默认不计计划；调休时若格子有项目/休假/培训色则仍计算
            if not _is_workday(item) and occ not in (
                    PLAN_TIME_TYPES | LEAVE_TYPES | TRAINING_TYPES | {"opportunity_tentative"}):
                enriched.append(item)
                continue

            ref = item.get("occupancy_ref") or ""
            fraction = parse_day_fraction(occ, ref)
            ut = parse_ut_rate(ref)
            primary = DAY_HOURS * fraction
            remainder = DAY_HOURS * (1.0 - fraction)

            if occ in LEAVE_TYPES:
                item["plan_leave"] = primary
                if remainder > 0:
                    adj = _find_adjacent_plan_time(rows, i)
                    if adj:
                        adj_ut = parse_ut_rate(adj.get("occupancy_ref") or "")
                        item["plan_time"] = remainder * adj_ut
                        item["plan_ga"] = remainder * (1.0 - adj_ut)
                        adj_ref = adj.get("occupancy_ref") or ""
                        item["_situation_extra"] = (
                            f"另一半{remainder:g}h跟进相邻项目{(' ' + adj_ref) if adj_ref else ''}"
                        ).strip()
                    else:
                        item["plan_ga"] = remainder
                        item["_situation_extra"] = f"另一半{remainder:g}h无相邻项目，记GA"
            elif occ in TRAINING_TYPES:
                item["plan_training"] = primary
                if remainder > 0:
                    adj = _find_adjacent_plan_time(rows, i)
                    if adj:
                        adj_ut = parse_ut_rate(adj.get("occupancy_ref") or "")
                        item["plan_time"] = remainder * adj_ut
                        item["plan_ga"] = remainder * (1.0 - adj_ut)
                    else:
                        item["plan_ga"] = remainder
            elif occ in PLAN_TIME_TYPES:
                item["plan_time"] = DAY_HOURS * ut
                item["plan_ga"] = DAY_HOURS * (1.0 - ut)
            else:
                item["plan_ga"] = DAY_HOURS

            enriched.append(item)

        for item in enriched:
            item["staffing_situation"] = staffing_situation_text(item)
            result.append(item)
    return result


# ---------------------------------------------------------------------------
# Timesheet
# ---------------------------------------------------------------------------

def _norm_header(value) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\n", " ")).strip().lower()


def _to_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _to_float(value) -> float:
    if value is None or value == "":
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _find_header_row(ws, max_search: int = 40) -> int | None:
    for r in range(1, min(max_search, ws.max_row) + 1):
        texts = [_norm_header(ws.cell(r, c).value) for c in range(1, ws.max_column + 1)]
        if any("work date" in t for t in texts) or any(t == "chargeable hours" for t in texts):
            return r
    return None


def _map_timesheet_columns(ws, header_row: int) -> dict[str, int]:
    mapping: dict[str, int] = {}
    employee_col = None
    for c in range(1, ws.max_column + 1):
        h = _norm_header(ws.cell(header_row, c).value)
        if not h:
            continue
        if h in {"employee", "employee name"} or h == "员工":
            mapping["name"] = c
            employee_col = c
        elif "week ending" in h:
            mapping["week_ending"] = c
        elif h == "work date" or h == "工作日期":
            mapping["work_date"] = c
        elif h.startswith("chargeable"):
            mapping["chargeable"] = c
        elif h in {"leave", "休假"}:
            mapping["leave"] = c
        elif h.startswith("training"):
            mapping["training"] = c
        elif h.startswith("internal"):
            mapping["internal"] = c
        elif h.startswith("admin"):
            mapping["admin"] = c
        elif "engagement" in h and "development" in h:
            mapping["ed"] = c
        elif h in {"other", "其它", "其他"}:
            mapping["other"] = c
        elif h.startswith("total"):
            mapping["total"] = c
        elif "staff no" in h or h in {"staffno", "staff #"}:
            mapping["staff_no"] = c

    if "staff_no" not in mapping and employee_col:
        mapping["staff_no"] = employee_col + 1
    return mapping


def load_timesheet(
    filepath: str | Path,
    work_dates: set[str] | None = None,
    staff_nos: set[str] | None = None,
) -> list[dict]:
    import openpyxl

    wb = openpyxl.load_workbook(filepath, data_only=True)
    ws = wb.active
    header_row = _find_header_row(ws)
    if header_row is None:
        wb.close()
        raise ValueError(f"未在 {filepath} 中找到 Timesheet 表头（Work Date / Chargeable Hours）")

    cols = _map_timesheet_columns(ws, header_row)
    required = ["staff_no", "work_date", "chargeable", "leave", "training"]
    missing = [k for k in required if k not in cols]
    if missing:
        wb.close()
        raise ValueError(f"Timesheet 缺少列: {missing}")

    records = []
    for r in range(header_row + 1, ws.max_row + 1):
        work_d = _to_date(ws.cell(r, cols["work_date"]).value)
        if work_d is None:
            continue
        work_key = work_d.strftime("%Y-%m-%d")
        if work_dates and work_key not in work_dates:
            continue

        staff_no = ws.cell(r, cols["staff_no"]).value
        if staff_no is None:
            continue
        staff_no = str(staff_no).strip()
        if not staff_no:
            continue
        if staff_nos and staff_no not in staff_nos:
            continue

        name = ""
        if "name" in cols:
            name = str(ws.cell(r, cols["name"]).value or "").strip()

        chargeable = _to_float(ws.cell(r, cols["chargeable"]).value)
        leave = _to_float(ws.cell(r, cols["leave"]).value)
        training = _to_float(ws.cell(r, cols["training"]).value)

        extra_ga = 0.0
        extra_bits = []
        for key, label in (
            ("internal", "Internal Project"),
            ("admin", "Administrative"),
            ("ed", "Engagement Development"),
            ("other", "Other"),
        ):
            if key in cols:
                val = _to_float(ws.cell(r, cols[key]).value)
                extra_ga += val
                if abs(val) > TOLERANCE:
                    extra_bits.append(f"{label}={val:g}")

        actual_ga = extra_ga
        if "total" in cols:
            total = _to_float(ws.cell(r, cols["total"]).value)
        else:
            total = chargeable + leave + training + extra_ga

        ga_detail = "，".join(extra_bits) if extra_bits else ""
        situation = (
            f"Chargeable={chargeable:g}；Leave={leave:g}；Training={training:g}；"
            f"GA={actual_ga:g}（{ga_detail or '无拆分类'}）；Total={total:g}"
        )

        records.append(
            {
                "StaffNo": staff_no,
                "staff_name": name,
                "work_date": work_key,
                "actual_chargeable": chargeable,
                "actual_leave": leave,
                "actual_training": training,
                "actual_ga": actual_ga,
                "actual_total": total,
                "actual_ga_detail": ga_detail,
                "timesheet_situation": situation,
            }
        )
    wb.close()
    return records


# ---------------------------------------------------------------------------
# Compare
# ---------------------------------------------------------------------------

def _almost_equal(a: float, b: float) -> bool:
    return abs(a - b) <= TOLERANCE


def week_end_date(work_d: date) -> date:
    """单日归属的 Week Ending（周五）。

    业务周 = 上周六、日 + 本周一～五；Week Ending = 本周五。
    - Mon–Fri → 本周五
    - Sat/Sun → 下一个周五（不能回落到上一周五）
    """
    wd = work_d.weekday()  # Mon=0 … Sun=6
    if wd <= 4:
        return work_d + timedelta(days=(4 - wd))
    return work_d + timedelta(days=(11 - wd))  # Sat+6, Sun+5


def infer_week_ending(dates) -> date:
    """从日期集合推断 Week Ending：对各日做 week_end_date，取众数；并列取较晚的周五。"""
    from collections import Counter

    dates = [d for d in dates if d is not None]
    if not dates:
        raise ValueError("无法推断 Week Ending：日期集合为空")
    counts = Counter(week_end_date(d) for d in dates)
    max_n = max(counts.values())
    return max(we for we, n in counts.items() if n == max_n)


def business_week_dates(week_ending: date) -> list[date]:
    """业务周 7 天：上周六、日 + 本周一～五（Week Ending = 本周五）。"""
    # WE-6=Sat … WE=Fri
    return [week_ending - timedelta(days=offset) for offset in range(6, -1, -1)]


def core_weekdays(week_ending: date) -> list[date]:
    """业务周内的周一～周五（用于 MISSING_FULL_WEEK / FULL_WEEK_GA）。"""
    return [d for d in business_week_dates(week_ending) if d.weekday() < 5]


def build_comparison(plan_rows: list[dict], actual_rows: list[dict]) -> tuple[pd.DataFrame, pd.DataFrame]:
    actual_map = {(r["StaffNo"], r["work_date"]): r for r in actual_rows}

    daily = []
    # 以计划表员工 + 工作日为基表，只回表匹配工时，不补入工时表多出来的人/天
    workday_plan = [r for r in plan_rows if _is_workday(r) and r.get("StaffNo")]

    for rec in workday_plan:
        key = (rec["StaffNo"], rec["work_date"])
        act = actual_map.get(key, {})
        work_d = datetime.strptime(rec["work_date"], "%Y-%m-%d").date()
        week_end = week_end_date(work_d).strftime("%Y-%m-%d")
        row = {
            "Week End Date": week_end,
            "StaffNo": rec["StaffNo"],
            "姓名": rec.get("staff_name") or "",
            "日期": rec["work_date"],
            "星期": WEEKDAY_CN[work_d.weekday()],
            "计划时间": rec["plan_time"],
            "实际工时": act.get("actual_chargeable", 0.0),
            "计划休假": rec["plan_leave"],
            "实际休假": act.get("actual_leave", 0.0),
            "计划培训": rec["plan_training"],
            "实际培训": act.get("actual_training", 0.0),
            "计划GA": rec["plan_ga"],
            "实际GA": act.get("actual_ga", 0.0),
        }
        row["工时差异"] = row["计划时间"] - row["实际工时"]
        row["休假差异"] = row["计划休假"] - row["实际休假"]
        row["培训差异"] = row["计划培训"] - row["实际培训"]
        row["GA差异"] = row["计划GA"] - row["实际GA"]
        row["是否一致"] = (
            "是"
            if (
                _almost_equal(row["计划时间"], row["实际工时"])
                and _almost_equal(row["计划休假"], row["实际休假"])
                and _almost_equal(row["计划培训"], row["实际培训"])
                and _almost_equal(row["计划GA"], row["实际GA"])
            )
            else "否"
        )
        daily.append(row)

    daily_df = pd.DataFrame(daily)
    if daily_df.empty:
        weekly_df = pd.DataFrame()
        return weekly_df, daily_df

    daily_df = daily_df.sort_values(["Week End Date", "StaffNo", "日期"]).reset_index(drop=True)

    weekly_df = daily_df.groupby(["Week End Date", "StaffNo"], as_index=False).agg(
        {
            "姓名": "first",
            "计划时间": "sum",
            "实际工时": "sum",
            "计划休假": "sum",
            "实际休假": "sum",
            "计划培训": "sum",
            "实际培训": "sum",
            "计划GA": "sum",
            "实际GA": "sum",
        }
    )
    weekly_df = weekly_df[
        [
            "Week End Date",
            "StaffNo",
            "姓名",
            "计划时间",
            "实际工时",
            "计划休假",
            "实际休假",
            "计划培训",
            "实际培训",
            "计划GA",
            "实际GA",
        ]
    ]

    daily_out = daily_df[
        [
            "StaffNo",
            "姓名",
            "日期",
            "星期",
            "计划时间",
            "实际工时",
            "计划休假",
            "实际休假",
            "计划培训",
            "实际培训",
            "计划GA",
            "实际GA",
        ]
    ].reset_index(drop=True)
    return weekly_df, daily_out


# ---------------------------------------------------------------------------
# Excel output (styles from template.xlsx)
# ---------------------------------------------------------------------------

HOURS_NUM_FMT = '_(* #,##0.0_);_(* \\(#,##0.0\\);_(* "-"??_);@'
TEXT_COLS_WEEKLY = {"Week End Date", "StaffNo", "姓名"}
TEXT_COLS_DAILY = {"StaffNo", "姓名", "日期", "星期"}
MISMATCH_FILL = PatternFill("solid", fgColor="FFFF00")
PLAN_ACTUAL_PAIRS = (
    ("计划时间", "实际工时"),
    ("计划休假", "实际休假"),
    ("计划培训", "实际培训"),
    ("计划GA", "实际GA"),
)


def _style_snapshot(cell) -> dict:
    return {
        "font": copy_style(cell.font),
        "fill": copy_style(cell.fill),
        "alignment": copy_style(cell.alignment),
        "border": copy_style(cell.border),
        "number_format": cell.number_format,
    }


def load_template_styles(template_path: str | Path | None = None) -> dict:
    import openpyxl

    path = Path(template_path or TEMPLATE_PATH)
    if not path.exists():
        raise FileNotFoundError(f"找不到格式模板: {path}")

    wb = openpyxl.load_workbook(path)
    ws = wb["Sheet1"] if "Sheet1" in wb.sheetnames else wb.active
    styles = {
        "header_text": _style_snapshot(ws["A1"]),
        "header_num": _style_snapshot(ws["B1"]),
        "data_text": _style_snapshot(ws["A2"]),
        "data_num": _style_snapshot(ws["B2"]),
        "total_text": _style_snapshot(ws["A5"]),
        "total_num": _style_snapshot(ws["B5"]),
        "header_height": ws.row_dimensions[1].height or 18.6,
        "data_height": ws.row_dimensions[2].height or 12.0,
        "total_height": ws.row_dimensions[5].height or 12.0,
    }
    wb.close()
    return styles


def _apply_snapshot(cell, snap: dict, *, number: bool = False, wrap: bool = False) -> None:
    cell.font = copy_style(snap["font"])
    cell.fill = copy_style(snap["fill"])
    cell.border = copy_style(snap["border"])
    align = copy_style(snap["alignment"])
    align.vertical = "center"
    if wrap:
        align.wrap_text = True
    cell.alignment = align
    if number:
        cell.number_format = HOURS_NUM_FMT
    else:
        cell.number_format = "General"


def _col_width(name: str, series: pd.Series) -> float:
    if name == "Week End Date":
        return 15
    if name == "StaffNo":
        return 14
    if name in {"日期"}:
        return 12
    if name in {"星期", "姓名"}:
        return 8
    if "计划" in name or "实际" in name or "差异" in name or "GA" in name:
        return 11
    sample = [str(name)] + [str(v) for v in series.head(20).tolist()]
    return min(max(len(s) + 2 for s in sample), 18)


def _mismatch_columns(row_map: dict) -> set[str]:
    highlighted = set()
    for plan_col, actual_col in PLAN_ACTUAL_PAIRS:
        if plan_col not in row_map or actual_col not in row_map:
            continue
        plan = float(row_map.get(plan_col) or 0)
        actual = float(row_map.get(actual_col) or 0)
        if abs(plan - actual) > TOLERANCE:
            highlighted.add(plan_col)
            highlighted.add(actual_col)
    return highlighted


def _write_template_sheet(
    ws,
    df: pd.DataFrame,
    styles: dict,
    text_cols: set[str],
    add_total: bool = False,
    wrap_cols: set[str] | None = None,
) -> None:
    wrap_cols = wrap_cols or set()
    columns = list(df.columns) if df is not None else []
    if not columns:
        ws["A1"] = "（无数据）"
        return

    ws.append(columns)
    ws.row_dimensions[1].height = styles["header_height"]
    n_cols = len(columns)
    for c_idx, name in enumerate(columns, start=1):
        cell = ws.cell(1, c_idx)
        is_text = name in text_cols
        _apply_snapshot(cell, styles["header_text"] if is_text else styles["header_num"])
        if c_idx < n_cols:
            cell.border = Border(
                left=cell.border.left,
                right=Side(style="thin", color="FFFFFF"),
                top=cell.border.top,
                bottom=cell.border.bottom,
            )

    empty = df is None or df.empty
    r_idx = 2
    if not empty:
        for _, rec in df.iterrows():
            ws.append([rec[name] for name in columns])
            mismatch_cols = _mismatch_columns(rec.to_dict())
            has_wrap = False
            for c_idx, name in enumerate(columns, start=1):
                cell = ws.cell(r_idx, c_idx)
                is_text = name in text_cols
                wrap = name in wrap_cols
                has_wrap = has_wrap or wrap
                _apply_snapshot(
                    cell,
                    styles["data_text"] if is_text else styles["data_num"],
                    number=not is_text,
                    wrap=wrap,
                )
                if name in mismatch_cols:
                    cell.fill = MISMATCH_FILL
            ws.row_dimensions[r_idx].height = 24 if has_wrap else styles["data_height"]
            r_idx += 1

    if add_total and not empty:
        totals = ["total"] + [""] * (len(columns) - 1)
        total_map = {}
        for c_idx, name in enumerate(columns, start=1):
            if name not in text_cols:
                totals[c_idx - 1] = float(df[name].sum())
                total_map[name] = totals[c_idx - 1]
        ws.append(totals)
        mismatch_cols = _mismatch_columns(total_map)
        for c_idx, name in enumerate(columns, start=1):
            cell = ws.cell(r_idx, c_idx)
            is_text = name in text_cols
            _apply_snapshot(
                cell,
                styles["total_text"] if is_text else styles["total_num"],
                number=not is_text,
            )
            if name in mismatch_cols:
                cell.fill = MISMATCH_FILL
        ws.row_dimensions[r_idx].height = styles["total_height"]

    ws.freeze_panes = "A2"

    for c_idx, name in enumerate(columns, start=1):
        series = df[name] if not empty else pd.Series(dtype=object)
        ws.column_dimensions[get_column_letter(c_idx)].width = _col_width(name, series)


# =============================================================================
# notes_generator (inlined)
# =============================================================================

OUTPUT_DIR = PROJECT_ROOT / "output"
UT_TIERS = [0.50, 0.60, 0.65, 0.75, 0.80, 1.00]
WEEKDAY_SHORT = {0: "一", 1: "二", 2: "三", 3: "四", 4: "五", 5: "六", 6: "日"}

# ---------------------------------------------------------------------------
# 默认路径 / 工作表 —— 改这里即可，然后直接: python notes_generator.py
# ---------------------------------------------------------------------------
STAFFING = r"data/每周工时差异分析示例 dummy dev.xlsx"   # 计划表
TIMESHEET = r"data/实际工时 dummy dev.xlsx"           # 实际工时表
OUTPUT = r"output/notes_result.xlsx"                   # 输出结果
TEMPLATE = PROJECT_ROOT / "staffing_utils" / "template.xlsx"                            # 格式模板
STAFFING_SHEET = 'July W5'    # 计划表工作表名，None = 活动表；例: "Sheet1"
TIMESHEET_SHEET = 'UT by work date'   # 实际表工作表名，None = 活动表；例: "Sheet1"

FOLLOWUP_FILL = openpyxl.styles.PatternFill("solid", fgColor="FFFF00")
NUM_COLS = {
    "【Actual】chargeable hours",
    "【Actual】Leave",
    "【Cal】Non-chargeable",
    "【Plan】Booked hours",
    "【Actual】Actual charged hours",
    "【Cal】delta",
}

# Location（Staffing A 列）→ Region
LOCATION_TO_REGION = {
    "BJ": "NCN",
    "QD": "NCN",
    "ZZ": "NCN",
    "SH": "SH",
    "HZ": "SH",
    "NJ": "NJ",
    "CD": "CD",
    "SZ": "SCN",
    "GZ": "SCN",
    "HK": "HK",
    "FS - HK": "FS-HK",
    "FS-SH": "FS-Mainland",
    "FS-SZ": "FS-Mainland",
    "FS-BJ": "FS-Mainland",
}

MISSING_HOUR_COLUMNS = [
    "Period", "Staff No.", "Staff", "Grade",
    "Plan chargeable", "Actual chargeable", "Hours",
    "Hourly rate", "FRR", "Expected NI", "Region", "Remark",
]

# 模块二：在 Missing hour log 上追加最新 Timesheet 分项
RECHECK_LATEST_COLUMNS = [
    "Latest chargeable",
    "Latest GA",
    "Latest Training",
    "Latest Leave",
]
# 模块二最终输出仅保留这些列
RECHECK_OUTPUT_COLUMNS = [
    "Period", "Staff No.", "Staff", "Grade", "Region",
    "Latest chargeable", "Latest GA", "Latest Training", "Latest Leave",
]
MISSING_HOUR_SHEET = "Missing hour log by week"


# ---------------------------------------------------------------------------
# Timesheet loading (with Week Ending + Work Date)
# ---------------------------------------------------------------------------

# 必填列：内部 key → (业务列名, 修改提示)
_TS_REQUIRED_FIELDS = {
    "staff_no": (
        "Staff No.",
        "请在 Employee 右侧保留工号列（系统导出无表头）后重新上传。",
    ),
    "work_date": ("Work Date", "请在表头增加 Work Date（工作日期）后重新上传。"),
    "chargeable": ("Chargeable Hours", "请在表头增加 Chargeable Hours（列名以 Chargeable 开头）后重新上传。"),
    "leave": ("Leave", "请在表头增加 Leave（休假）后重新上传。"),
    "training": ("Training", "请在表头增加 Training（培训）后重新上传。"),
}


def _find_header_row(ws, max_search=40):
    for r in range(1, min(max_search, ws.max_row) + 1):
        texts = [_norm_header(ws.cell(r, c).value) for c in range(1, ws.max_column + 1)]
        if any("work date" in t for t in texts) or any(t == "chargeable hours" for t in texts):
            return r
    return None


def _header_display_list(ws, header_row):
    """表头行展示用列名（保留用户原文，换行压成空格）。"""
    labels = []
    for c in range(1, ws.max_column + 1):
        v = ws.cell(header_row, c).value
        if v is None:
            continue
        s = " ".join(str(v).split())
        if s:
            labels.append(s)
    return labels


def _format_missing_columns_error(file_label, missing_keys, header_labels, field_map):
    """简版：缺什么 + 怎么改 + 当前表头。"""
    labels = [field_map[k][0] for k in missing_keys if k in field_map]
    missing_str = "、".join(f"`{n}`" for n in labels) if labels else "、".join(missing_keys)
    if len(missing_keys) == 1 and missing_keys[0] in field_map:
        tip = field_map[missing_keys[0]][1]
    else:
        tip = "请补全上述表头列后重新上传。"
    headers = ", ".join(header_labels) if header_labels else "（无）"
    return (
        f"{file_label}缺少列：{missing_str}\n\n"
        f"{tip}\n\n"
        f"当前表头：{headers}"
    )


def _map_ts_cols(ws, header_row):
    """映射 Timesheet 列。

    Staff No.：系统导出无表头，固定取 Employee 右侧一列；该列表头必须为空。
    若右侧已是 Week Ending 等有表头列，视为工号列缺失。
    """
    mapping = {}
    emp_col = None
    for c in range(1, ws.max_column + 1):
        h = _norm_header(ws.cell(header_row, c).value)
        if not h:
            continue
        if h in {"employee", "employee name"} or h == "员工":
            mapping["name"] = c
            emp_col = c
        elif "week ending" in h:
            mapping["week_ending"] = c
        elif h == "work date" or h == "工作日期":
            mapping["work_date"] = c
        elif h.startswith("chargeable"):
            mapping["chargeable"] = c
        elif h in {"leave", "休假"}:
            mapping["leave"] = c
        elif h.startswith("training"):
            mapping["training"] = c
        elif h.startswith("internal"):
            mapping["internal"] = c
        elif h.startswith("admin"):
            mapping["admin"] = c
        elif "engagement" in h and "development" in h:
            mapping["ed"] = c
        elif h in {"other", "其它", "其他"}:
            mapping["other"] = c
        elif h.startswith("total"):
            mapping["total"] = c
    # 工号列：仅按位置（Employee 右侧 + 空表头）
    if emp_col is not None:
        sno_col = emp_col + 1
        if sno_col <= ws.max_column:
            h_next = _norm_header(ws.cell(header_row, sno_col).value)
            if not h_next:
                mapping["staff_no"] = sno_col
    return mapping


def _require_ts_columns(ws, header_row, cols, file_label="实际工时表"):
    missing = [k for k in _TS_REQUIRED_FIELDS if k not in cols]
    if missing:
        raise ValueError(_format_missing_columns_error(
            file_label, missing, _header_display_list(ws, header_row), _TS_REQUIRED_FIELDS))


def load_timesheet_full(filepath, week_ending, staff_nos=None, sheet_name=None):
    """按 Week Ending 过滤，保留 Work Date 用于跨周判断。"""
    wb = openpyxl.load_workbook(filepath, data_only=True)
    if sheet_name and sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
    else:
        ws = wb.active
        if sheet_name:
            print(f"  警告: 未找到实际表 sheet '{sheet_name}'，使用活动 sheet '{ws.title}'")
    header_row = _find_header_row(ws)
    if header_row is None:
        wb.close()
        raise ValueError(
            "实际工时表未找到表头行。\n\n"
            "请确认表中含 Work Date 或 Chargeable Hours 列名后重新上传。"
        )
    cols = _map_ts_cols(ws, header_row)
    try:
        _require_ts_columns(ws, header_row, cols, file_label="实际工时表")
    except ValueError:
        wb.close()
        raise

    records = []
    for r in range(header_row + 1, ws.max_row + 1):
        wd = _to_date(ws.cell(r, cols["work_date"]).value)
        if wd is None:
            continue
        sno = ws.cell(r, cols["staff_no"]).value
        if sno is None:
            continue
        sno = str(sno).strip()
        if not sno or (staff_nos and sno not in staff_nos):
            continue
        we = _to_date(ws.cell(r, cols["week_ending"]).value) if "week_ending" in cols else None
        if we is None:
            we = week_end_date(wd)
        if we != week_ending:
            continue
        ch = _to_float(ws.cell(r, cols["chargeable"]).value)
        lv = _to_float(ws.cell(r, cols["leave"]).value)
        tr = _to_float(ws.cell(r, cols["training"]).value)
        ga = sum(_to_float(ws.cell(r, cols[k]).value) for k in ("internal", "admin", "ed", "other") if k in cols)
        name = str(ws.cell(r, cols["name"]).value or "").strip() if "name" in cols else ""
        records.append({"StaffNo": sno, "staff_name": name, "work_date": wd,
                        "week_ending": we, "chargeable": ch, "leave": lv,
                        "training": tr, "ga": ga,
                        "total": ch + lv + tr + ga})
    wb.close()
    return records


# ---------------------------------------------------------------------------
# Pass A: completeness (Follow-up reason codes)
# ---------------------------------------------------------------------------

def _is_modification_row(rec):
    """该行是否为 timesheet 修改行（任一类别为负）。"""
    for k in ("chargeable", "leave", "training", "ga"):
        if rec.get(k, 0) < -TOLERANCE:
            return True
    return False


def check_cross_week(all_actual, week_dates):
    """跨周补填行（Work Date 不在本周 且 非修改行）。
    返回 (cross_week_hours, cross_week_range_str) 或 (0, None)。"""
    cross = [r for r in all_actual
             if r["work_date"] not in week_dates and not _is_modification_row(r)]
    if not cross:
        return 0.0, None
    hrs = sum(r["chargeable"] + r["leave"] for r in cross)
    dates = sorted(r["work_date"] for r in cross)
    rng = f"{dates[0].month}月{dates[0].day}–{dates[-1].month}月{dates[-1].day}日"
    return hrs, rng


def check_modifications(all_actual):
    """timesheet 修改行（任一类别为负，本周或跨周）。返回排序后的 work_date 列表。"""
    dates = sorted(r["work_date"] for r in all_actual if _is_modification_row(r))
    return dates


def _day_is_filled(actual_by_date, wd):
    """该日是否已填 timesheet：有聚合记录 且 合计>0。（合计 0 视为未填）"""
    rec = actual_by_date.get(wd)
    if not rec:
        return False
    return rec.get("total", 0) > TOLERANCE


def check_missing_full_week(plan_days, actual_by_date, work_dates):
    """plan 有占用且每个工作日都未填 timesheet。"""
    has_plan = any(d["plan_time"] + d["plan_leave"] + d["plan_training"] + d["plan_ga"] > TOLERANCE
                   for d in plan_days)
    if not has_plan:
        return False
    return all(not _day_is_filled(actual_by_date, wd) for wd in work_dates)


def check_missing_partial(plan_days, actual_by_date, work_dates):
    """部分工作日计划有占用但当日未填，且非整周未填。"""
    missing_days = []
    for d in plan_days:
        wd = datetime.strptime(d["work_date"], "%Y-%m-%d").date()
        if wd not in work_dates:
            continue
        has_plan = d["plan_time"] + d["plan_leave"] + d["plan_training"] + d["plan_ga"] > TOLERANCE
        if has_plan and not _day_is_filled(actual_by_date, wd):
            missing_days.append(wd)
    return missing_days


def check_leave_not_charged(plan_leave, act_leave):
    return plan_leave > TOLERANCE and act_leave <= TOLERANCE


def _day_is_ga_only(rec):
    """该日实际是否仅为 GA（有填写、无 charge/leave/training）。"""
    if not rec or rec.get("total", 0) <= TOLERANCE:
        return False
    return (rec.get("chargeable", 0) <= TOLERANCE and rec.get("leave", 0) <= TOLERANCE
            and rec.get("training", 0) <= TOLERANCE and rec.get("ga", 0) > TOLERANCE)


def check_full_week_ga_mismatch(plan_days, actual_by_date, work_dates):
    """实际 5 天均为 GA-only，但计划至少 1 天有非 GA（charge/leave/training）。"""
    if not all(_day_is_ga_only(actual_by_date.get(wd)) for wd in work_dates):
        return False
    for d in plan_days:
        wd = datetime.strptime(d["work_date"], "%Y-%m-%d").date()
        if wd not in work_dates:
            continue
        if (d["plan_time"] > TOLERANCE or d["plan_leave"] > TOLERANCE
                or d["plan_training"] > TOLERANCE):
            return True
    return False


def _has_daily_mismatch(plan_days, actual_by_date, work_dates, tol=0.5):
    """逐日类别对比：业务周内任一日 (charge/leave/training/ga) 与计划不一致即算 mismatch。
    Staffing 无该日时计划按 0（与标蓝逻辑一致，覆盖调休周末有实际无计划）。"""
    plan_by_date = {}
    for d in plan_days:
        wd = datetime.strptime(d["work_date"], "%Y-%m-%d").date()
        plan_by_date[wd] = d
    for wd in work_dates:
        p = plan_by_date.get(wd)
        a = actual_by_date.get(wd)
        p_ch = p["plan_time"] if p else 0.0
        p_lv = p["plan_leave"] if p else 0.0
        p_tr = p["plan_training"] if p else 0.0
        p_ga = p["plan_ga"] if p else 0.0
        a_ch = a.get("chargeable", 0) if a else 0.0
        a_lv = a.get("leave", 0) if a else 0.0
        a_tr = a.get("training", 0) if a else 0.0
        a_ga = a.get("ga", 0) if a else 0.0
        if (abs(p_ch - a_ch) > tol or abs(p_lv - a_lv) > tol
                or abs(p_tr - a_tr) > tol or abs(p_ga - a_ga) > tol):
            return True
    return False


def _aggregate_actual_by_date(this_week_actual):
    """按 work_date 求和聚合实际行（同一日期多行：修改行 + 原行，按类别累加）。"""
    agg = {}
    for r in this_week_actual:
        wd = r["work_date"]
        if wd not in agg:
            agg[wd] = {"chargeable": 0.0, "leave": 0.0, "training": 0.0, "ga": 0.0, "total": 0.0}
        for k in ("chargeable", "leave", "training", "ga", "total"):
            agg[wd][k] += r.get(k, 0.0)
    return agg


def _per_day_mismatch_flags(plan_days, actual_by_date, work_dates, tol=0.5):
    """返回 {wd: bool}：该日 plan 与 actual 任一类别不一致为 True。"""
    plan_by_date = {}
    for d in plan_days:
        wd = datetime.strptime(d["work_date"], "%Y-%m-%d").date()
        plan_by_date[wd] = d
    flags = {}
    for wd in work_dates:
        p = plan_by_date.get(wd)
        a = actual_by_date.get(wd)
        p_ch = p["plan_time"] if p else 0.0
        p_lv = p["plan_leave"] if p else 0.0
        p_tr = p["plan_training"] if p else 0.0
        p_ga = p["plan_ga"] if p else 0.0
        a_ch = a.get("chargeable", 0) if a else 0.0
        a_lv = a.get("leave", 0) if a else 0.0
        a_tr = a.get("training", 0) if a else 0.0
        a_ga = a.get("ga", 0) if a else 0.0
        flags[wd] = (abs(p_ch - a_ch) > tol or abs(p_lv - a_lv) > tol
                     or abs(p_tr - a_tr) > tol or abs(p_ga - a_ga) > tol)
    return flags


def _day_actual_str(rec):
    """单日实际填写字符串：'C 8h' / 'C 4.8h\\nG 3.2h' / '0h'（多类别换行连）。"""
    if not rec or rec.get("total", 0) <= TOLERANCE:
        return "0h"
    parts = []
    if rec.get("chargeable", 0) > TOLERANCE:
        parts.append(f"C {rec['chargeable']:g}h")
    if rec.get("ga", 0) > TOLERANCE:
        parts.append(f"G {rec['ga']:g}h")
    if rec.get("training", 0) > TOLERANCE:
        parts.append(f"T {rec['training']:g}h")
    if rec.get("leave", 0) > TOLERANCE:
        parts.append(f"L {rec['leave']:g}h")
    return "\n".join(parts) if parts else "0h"


# ---------------------------------------------------------------------------
# 差异说明：把标蓝（mismatch）的天翻译成文字
# ---------------------------------------------------------------------------

_PLAN_CAT = {0: "项目", 1: "休假", 2: "培训", 3: "GA"}
_ACT_CAT = {"C": "项目", "G": "GA", "T": "培训", "L": "休假"}


def _day_plan_category(plan_day):
    """计划日的主类别：0=项目, 1=休假, 2=培训, 3=GA。"""
    if plan_day["plan_time"] > TOLERANCE:
        return 0
    if plan_day["plan_leave"] > TOLERANCE:
        return 1
    if plan_day["plan_training"] > TOLERANCE:
        return 2
    return 3


def _day_actual_category(rec):
    """实际日的主类别码：'C'/'G'/'T'/'L'/'0'(未填)。单类别取该码，多类别取 charge 优先。"""
    if not rec or rec.get("total", 0) <= TOLERANCE:
        return "0"
    if rec.get("chargeable", 0) > TOLERANCE:
        return "C"
    if rec.get("leave", 0) > TOLERANCE:
        return "L"
    if rec.get("training", 0) > TOLERANCE:
        return "T"
    return "G"


def _day_actual_desc(rec):
    """实际日的简述：'项目8h' / 'GA 8h' / '项目4.8h+GA3.2h' / '未填'。"""
    if not rec or rec.get("total", 0) <= TOLERANCE:
        return "未填"
    parts = []
    if rec.get("chargeable", 0) > TOLERANCE:
        parts.append(f"项目{rec['chargeable']:g}h")
    if rec.get("ga", 0) > TOLERANCE:
        parts.append(f"GA{rec['ga']:g}h")
    if rec.get("training", 0) > TOLERANCE:
        parts.append(f"培训{rec['training']:g}h")
    if rec.get("leave", 0) > TOLERANCE:
        parts.append(f"休假{rec['leave']:g}h")
    return "+".join(parts) if parts else "未填"


def _build_diff_summary(plan_days, actual_by_date, work_dates, mismatch_flags,
                        delta, ut_info=None):
    """生成差异说明文字：遍历标蓝的天，按类别错位合并，末尾加 charge 差异汇总。"""
    plan_by_date = {}
    for d in plan_days:
        wd = datetime.strptime(d["work_date"], "%Y-%m-%d").date()
        plan_by_date[wd] = d

    # 1. 收集标蓝天的 (plan_cat, actual_cat) 错位
    shifts = []  # [(wd, plan_cat_idx, actual_cat_code)]
    for wd in work_dates:
        if not mismatch_flags.get(wd):
            continue
        p = plan_by_date.get(wd)
        a = actual_by_date.get(wd)
        p_cat = _day_plan_category(p) if p else 3
        a_cat = _day_actual_category(a)
        shifts.append((wd, p_cat, a_cat))

    if not shifts:
        # 无标蓝 → 全一致（或无实际数据）
        if abs(delta) > TOLERANCE:
            return f"charge 差异 {delta:+g}h"
        return ""

    # 2. 按 (plan_cat, actual_cat) 分组，合并连续天
    segments = []  # [(plan_cat, actual_cat, [wd_list])]
    for wd, pc, ac in shifts:
        if segments and segments[-1][0] == pc and segments[-1][1] == ac:
            segments[-1][2].append(wd)
        else:
            segments.append((pc, ac, [wd]))

    # 3. 生成文字
    parts = []
    for pc, ac, wds in segments:
        p_name = _PLAN_CAT[pc]
        a_name = _ACT_CAT.get(ac, ac)
        if len(wds) == 1:
            day_label = f"周{WEEKDAY_SHORT[wds[0].weekday()]}"
        else:
            day_label = f"周{WEEKDAY_SHORT[wds[0].weekday()]}至周{WEEKDAY_SHORT[wds[-1].weekday()]}"
        if ac == "0":
            parts.append(f"{day_label}应为{p_name}，实际未填")
        elif _PLAN_CAT[pc] == _ACT_CAT.get(ac):
            # 类别相同但小时不同
            parts.append(f"{day_label}应为{p_name}，实际小时不同")
        else:
            parts.append(f"{day_label}应为{p_name}，实际为{a_name}")

    # 4. charge 差异汇总
    if abs(delta) > TOLERANCE:
        parts.append(f"{'少' if delta < 0 else '多'}charge {abs(delta):g}h")

    return "，".join(parts)


def _ai_enabled():
    return bool(str(api_key).strip() and str(base_url).strip())


def _get_ai_client():
    import httpx
    from openai import OpenAI

    return OpenAI(
        api_key=api_key,
        base_url=base_url,
        http_client=httpx.Client(verify=False),
    )


def _ai_chat_completion(messages, stream=True):
    """调用 qwen3_chat，流式累积并返回完整回复文本。"""
    client = _get_ai_client()
    completion = client.chat.completions.create(
        model=AI_MODEL,
        messages=messages,
        stream=stream,
        extra_body={
            "chat_template_kwargs": {"enable_thinking": AI_ENABLE_THINKING},
        },
    )
    parts = []
    for chunk in completion:
        chunk_dict = json.loads(chunk.model_dump_json())
        if "choices" not in chunk_dict or not chunk_dict["choices"]:
            continue
        delta = chunk_dict["choices"][0].get("delta", {})
        text = delta.get("content", "")
        if text:
            parts.append(text)
    return "".join(parts).strip()


def _plan_day_breakdown(plan_day):
    """计划日各类别及小时（仅类别+时间）。"""
    if not plan_day:
        return []
    items = []
    if plan_day.get("plan_time", 0) > TOLERANCE:
        items.append({"类别": "项目", "小时": round(plan_day["plan_time"], 2)})
    if plan_day.get("plan_leave", 0) > TOLERANCE:
        items.append({"类别": "休假", "小时": round(plan_day["plan_leave"], 2)})
    if plan_day.get("plan_training", 0) > TOLERANCE:
        items.append({"类别": "培训", "小时": round(plan_day["plan_training"], 2)})
    if plan_day.get("plan_ga", 0) > TOLERANCE:
        items.append({"类别": "GA", "小时": round(plan_day["plan_ga"], 2)})
    return items


def _actual_day_breakdown(rec):
    """实际日各类别及小时（仅类别+时间）。"""
    if not rec or rec.get("total", 0) <= TOLERANCE:
        return [{"类别": "未填", "小时": 0}]
    items = []
    if rec.get("chargeable", 0) > TOLERANCE:
        items.append({"类别": "项目", "小时": round(rec["chargeable"], 2)})
    if rec.get("leave", 0) > TOLERANCE:
        items.append({"类别": "休假", "小时": round(rec["leave"], 2)})
    if rec.get("training", 0) > TOLERANCE:
        items.append({"类别": "培训", "小时": round(rec["training"], 2)})
    if rec.get("ga", 0) > TOLERANCE:
        items.append({"类别": "GA", "小时": round(rec["ga"], 2)})
    return items


_AI_SYSTEM_PROMPT = """你是工时核对助手。你将收到 JSON「差异日」：每天仅有「计划」「实际」两类列表，每项为 {类别, 小时}。
类别仅限：项目、休假、培训、GA、未填。

---

## 任务
用中文写「差异说明」（1～3 句，逗号连接），只描述输入中与计划不一致之处。

---

## 硬性规则（违反任意一条即视为错误输出）

### A. 严禁编造（最高优先级）
1. **只能使用输入 JSON 里出现过的**：星期、类别名、小时数。
2. **禁止**添加输入中不存在的：日期、类别、小时、项目名、UT%、员工行为、原因猜测。
3. **禁止**使用：忘记填、未沟通、code未开、可能、疑似、估计、大概、应该、建议、请核对、更新Staffing。
4. **禁止**描述输入未包含的「一致」「正确」「符合」「无差异」。

### B. 严格按数据对比
1. 对每一天：逐类比较「计划」与「实际」的小时数；仅写不同的部分。
2. 计划有、实际无（或未填）→ 写计划侧；实际有、计划无 → 写实际侧；小时不同 → 写双方具体小时。
3. 多类别并存时分别写出（如「5.2h项目+2.8h GA」），小时必须与输入完全一致，不可四舍五入改写。
4. 连续多天模式完全相同 → 可合并为「周X至周Y」一句。

### C. 输出格式
1. 只输出正文，不要标题、引号、markdown、编号、bullet。
2. 必须量化：写「Xh」时 X 必须来自输入中的某一项小时或同日合计。

---

## 正确示例（输入已给定 5.2h项目+2.8h GA vs 8h项目）
周一至周三计划5.2h项目+2.8h GA，实际各8h项目；周四计划5.2h项目+2.8h GA，实际8h GA

## 错误示例
- 员工忘记按65%填写（编造原因）
- 周一至周三与计划一致，周四…（提一致/输入外信息）
- 计划8h项目（小时与输入5.2不符，编造）
"""

_AI_USER_TEMPLATE = """以下 JSON 是与 Staffing 不一致的工作日。请严格按数据写差异说明，只输出正文：

{payload}
"""


def _build_diff_ai_context(work_plan, actual_by_date, work_dates, mismatch_flags):
    """仅传入有差异日的计划/实际「类别+小时」，不传 Notes、原因码等。"""
    plan_by_date = {}
    for d in work_plan:
        wd = datetime.strptime(d["work_date"], "%Y-%m-%d").date()
        plan_by_date[wd] = d

    diff_days = []
    for wd in work_dates:
        if not mismatch_flags.get(wd):
            continue
        diff_days.append({
            "星期": f"周{WEEKDAY_SHORT[wd.weekday()]}",
            "计划": _plan_day_breakdown(plan_by_date.get(wd)),
            "实际": _actual_day_breakdown(actual_by_date.get(wd)),
        })
    return {"差异日": diff_days}


def _ai_generate_diff_summary(context, verbose=False, staff_name="",
                              progress_callback=None):
    """调用 AI 生成差异说明；仅返回 AI 文本（失败则为空）。"""
    if not context.get("差异日"):
        msg = f"AI 跳过（{staff_name or '?'}）：无差异日上下文"
        if verbose:
            print(f"    {msg}")
        if progress_callback:
            progress_callback(msg, None)
        return ""
    user_payload = json.dumps(context, ensure_ascii=False, indent=2)
    messages = [
        {"role": "system", "content": _AI_SYSTEM_PROMPT},
        {"role": "user", "content": _AI_USER_TEMPLATE.format(payload=user_payload)},
    ]
    try:
        text = _ai_chat_completion(messages)
        return (text or "").strip()
    except Exception as exc:
        msg = f"AI 失败（{staff_name or '?'}）：{exc}"
        if verbose:
            print(f"    {msg}")
        if progress_callback:
            progress_callback(msg, None)
        return ""


def _fill_diff_summaries_with_ai(out_rows, ai_tasks, verbose=False,
                                 progress_callback=None,
                                 progress_start=0.45, progress_end=0.90):
    """批量为待处理行调用 AI 填充「差异说明」。"""
    total = len(ai_tasks)
    for i, task in enumerate(ai_tasks, start=1):
        row_idx = task["row_idx"]
        name = task.get("name", "")
        if progress_callback and total:
            pct = progress_start + (progress_end - progress_start) * (i - 1) / total
            _progress(
                progress_callback,
                f"AI 差异说明 [{i}/{total}] {name}…",
                pct,
                verbose=verbose,
            )
        elif verbose:
            print(f"  AI 差异说明 [{i}/{total}] {name}")
        summary = _ai_generate_diff_summary(
            task["context"],
            verbose=verbose,
            staff_name=name,
            progress_callback=progress_callback,
        )
        out_rows[row_idx]["差异说明"] = summary
    if progress_callback and total:
        _progress(
            progress_callback,
            f"AI 差异说明完成（{total} 人）",
            progress_end,
            verbose=verbose,
        )


def run_pass_a(staff_no, plan_days, all_actual, week_dates, actual_this_week,
               actual_by_date, delta, daily_ch=None, daily_mismatch=False,
               core_dates=None):
    """返回 (codes: list[str], notes_a: list[str])。

    week_dates: 业务周（上六～本五），用于跨周判定。
    core_dates: 周一～周五，用于 MISSING_* / FULL_WEEK_GA；默认等于 week_dates。
    """
    codes = []
    notes_a = []
    core = list(core_dates) if core_dates is not None else list(week_dates)

    # 1. CROSS_WEEK（含跨周补填 + timesheet 修改）
    cw_hrs, cw_rng = check_cross_week(all_actual, set(week_dates))
    mod_dates = check_modifications(all_actual)
    if cw_hrs > TOLERANCE or mod_dates:
        codes.append("CROSS_WEEK")
        if cw_hrs > TOLERANCE:
            notes_a.append(f"补填 {cw_rng} timesheet（{cw_hrs:g}h）")
        if mod_dates:
            labels = "/".join(f"{wd.month}月{wd.day}日" for wd in mod_dates)
            notes_a.append(f"补填/修改 {labels} timesheet")

    # 2. MISSING_FULL_WEEK（仅看周一～周五）
    mfw = check_missing_full_week(plan_days, actual_by_date, core)
    if mfw:
        codes.append("MISSING_FULL_WEEK")
        if "CROSS_WEEK" not in codes:
            notes_a.append("本周未填 timesheet")
        return codes, notes_a  # 跳过后续 Pass A 和 Pass B

    # 3. MISSING_PARTIAL（仅看周一～周五）
    missing_days = check_missing_partial(plan_days, actual_by_date, core)
    if missing_days:
        codes.append("MISSING_PARTIAL")
        labels = "/".join(f"周{WEEKDAY_SHORT[wd.weekday()]}" for wd in missing_days)
        notes_a.append(f"{labels}没填 timesheet")

    # 4. LEAVE_NOT_CHARGED
    plan_leave = sum(d["plan_leave"] for d in plan_days)
    act_leave = sum(v.get("leave", 0) for v in actual_by_date.values())
    if check_leave_not_charged(plan_leave, act_leave):
        codes.append("LEAVE_NOT_CHARGED")
        notes_a.append("没 charge 休假")

    # 5. FULL_WEEK_GA（仅看周一～周五实际均为 GA）
    if check_full_week_ga_mismatch(plan_days, actual_by_date, core):
        codes.append("FULL_WEEK_GA")
        notes_a.append("全周 GA 但计划有非 GA，请核对")

    # 6. OTHER_REVIEW（无已知原因码 且 逐日类别与计划不一致）
    if not codes and daily_mismatch:
        codes.append("OTHER_REVIEW")
        if abs(delta) > TOLERANCE:
            notes_a.append(f"计划与实际 chargeable 差异 {delta:g}h，请核对")
        else:
            notes_a.append("实际与计划不一致，请核对")

    return codes, notes_a


# ---------------------------------------------------------------------------
# Pass B: content differences (Notes facts + update suggestion)
# ---------------------------------------------------------------------------

def _detect_ut(daily_ch_values):
    """检测实际是否按固定 UT% 填写。只有所有有 charge 的天都一致才算固定 UT。
    返回 (ut_float, ut_pct_int) 或 None。"""
    positive = [v for v in daily_ch_values if v > TOLERANCE]
    if not positive:
        return None
    first = round(positive[0], 2)
    if not all(abs(round(v, 2) - first) <= TOLERANCE for v in positive):
        return None  # 混合，不输出 UT
    ratio = first / DAY_HOURS
    for tier in UT_TIERS:
        if abs(ratio - tier) <= 0.02:
            return (tier, round(tier * 100))
    return None


def run_pass_b(plan_days, actual_by_date, work_dates, week_dates_set, this_week_actual=None, codes=None):
    """返回 (notes_b: list[str], suggest: bool)。
    Pass B 只产出「结论」级事实：UT%、OT。逐日明细由 build_notes_table 单独拼接。"""
    notes_b = []
    suggest = False

    plan_time = sum(d["plan_time"] for d in plan_days)

    # 按天汇总 chargeable（同一天可能多行）
    daily_ch = defaultdict(float)
    for r in (this_week_actual or []):
        daily_ch[r["work_date"]] += r["chargeable"]

    # 1. UT% mismatch（100% 不提示；混合 UT 不输出 UT，交由逐日明细体现）
    # 计划 UT 只按「计划有 charge 的天」算：plan_time / (charge天数×8)
    # 例：4 天满 charge + 1 天 GA → plan_ut=100%，而非周平均 80%
    ut_info = _detect_ut(list(daily_ch.values()))
    if ut_info and ut_info[0] < 1.0 - TOLERANCE:
        charge_days = sum(1 for d in plan_days if d["plan_time"] > TOLERANCE)
        if charge_days > 0:
            plan_ut = plan_time / (charge_days * DAY_HOURS)
        else:
            plan_ut = 0.0  # 计划无 charge，实际有固定 UT → 一律提示
        if abs(ut_info[0] - plan_ut) > TOLERANCE:
            notes_b.append(f"timesheet按 UT {ut_info[1]}% 填写")
            suggest = True

    # 2. OT（按天：每天 chargeable 超过 8h 的部分累加）— 不触发更新
    ot_hours = sum(max(0.0, daily_ch.get(wd, 0.0) - DAY_HOURS) for wd in work_dates)
    if ot_hours > TOLERANCE:
        notes_b.append(f"OT {ot_hours:g}h")

    return notes_b, suggest


# ---------------------------------------------------------------------------
# Output table builder
# ---------------------------------------------------------------------------

def _day_cell_display(rec):
    """日格内容：项目名 / 1 / 0.5 / S / None。周末无占用则为空；调休有占用则照常显示。"""
    ref = (rec.get("occupancy_ref") or "").strip()
    if ref:
        return ref
    if not _is_workday(rec):
        return None
    return None


def _grade_notes_prefix(grade, daily_ch, work_dates):
    """本周任一日实际 charge > 8h 时，按 Grade 在 Notes 最前加标记（A/B→【OT】，C/D→【异常】）。"""
    has_over_8 = any(daily_ch.get(wd, 0.0) > DAY_HOURS + TOLERANCE for wd in work_dates)
    if not has_over_8:
        return ""
    g = (grade or "").strip().upper()
    if g.startswith(("A", "B")):
        return "【OT】"
    if g.startswith(("C", "D")):
        return "【异常】"
    return ""


def build_notes_table(plan_rows, actual_rows, week_dates, week_ending, use_ai=None,
                      verbose=False, progress_callback=None, core_dates=None):
    """生成单周 Notes 分析表 DataFrame。

    week_dates: 业务周（上六～本五），Notes 固定输出这 7 列（无数据则空白）。
    core_dates: 周一～周五，用于 MISSING_* / FULL_WEEK_GA。
    use_ai: None=有 api_key 时自动启用 AI；True/False 强制开关。
    """
    if use_ai is None:
        use_ai = _ai_enabled()
    work_dates = sorted(week_dates)
    week_dates_set = set(work_dates)
    core = sorted(core_dates) if core_dates is not None else [d for d in work_dates if d.weekday() < 5]

    # 按 StaffNo 分组计划
    plan_by_staff = defaultdict(list)
    for r in plan_rows:
        if r.get("StaffNo"):
            plan_by_staff[r["StaffNo"]].append(r)

    # 按员工 + work_date 索引实际（本周行）
    actual_by_staff_date = defaultdict(dict)
    for r in actual_rows:
        actual_by_staff_date[r["StaffNo"]][r["work_date"]] = r
    # 按员工的所有行（含跨周）
    actual_by_staff = defaultdict(list)
    for r in actual_rows:
        actual_by_staff[r["StaffNo"]].append(r)

    out_rows = []
    _day_mismatch_list = []
    ai_tasks = []
    for staff_no, plan_days in plan_by_staff.items():
        plan_days = sorted(plan_days, key=lambda r: r["work_date"])
        # 业务周内全部计划行（含上周六/日；Staffing 无该列则为空）
        work_plan = [
            d for d in plan_days
            if datetime.strptime(d["work_date"], "%Y-%m-%d").date() in week_dates_set
        ]
        # 至少要有一个周一～周五计划行，才纳入（避免纯空周末行）
        if not any(
            datetime.strptime(d["work_date"], "%Y-%m-%d").date().weekday() < 5
            for d in work_plan
        ):
            continue

        # 取员工信息
        first = work_plan[0]
        name = first.get("staff_name") or ""
        grade = (first.get("grade") or "").strip()
        location = (first.get("office") or "").strip()
        region = _region_for_location(location)

        # 实际本周行 = Work Date 落在业务周 7 天内（含上六/日）
        staff_actual = actual_by_staff.get(staff_no, [])
        this_week_actual = [r for r in staff_actual if r["work_date"] in week_dates_set]
        actual_by_date = _aggregate_actual_by_date(this_week_actual)

        # 前置计算（计划/实际均按业务周 7 天）
        plan_time = sum(d["plan_time"] for d in work_plan)
        plan_leave = sum(d["plan_leave"] for d in work_plan)
        plan_training = sum(d["plan_training"] for d in work_plan)
        plan_ga = sum(d["plan_ga"] for d in work_plan)

        act_ch = sum(r["chargeable"] for r in this_week_actual)
        act_lv = sum(r["leave"] for r in this_week_actual)
        act_tr = sum(r["training"] for r in this_week_actual)
        act_ga = sum(r["ga"] for r in this_week_actual)
        delta = act_ch - plan_time
        # 按人 base：业务周非灰天数 × 8（白底空白计入；无周六/日列视为灰不计）
        plan_by_date = {
            datetime.strptime(d["work_date"], "%Y-%m-%d").date(): d for d in work_plan
        }
        base_days = sum(
            1 for wd in work_dates
            if (p := plan_by_date.get(wd)) is not None and _is_workday(p)
        )
        non_charge = base_days * DAY_HOURS - act_ch - act_lv

        # 按天汇总 chargeable
        daily_ch = defaultdict(float)
        for r in this_week_actual:
            daily_ch[r["work_date"]] += r["chargeable"]

        # 逐日类别 mismatch（用于 OTHER_REVIEW 触发与「更新 Staffing」建议）
        daily_mismatch = _has_daily_mismatch(work_plan, actual_by_date, work_dates)

        # Pass A（跨周用 7 天；未填/全周 GA 用周一～周五）
        codes, notes_a = run_pass_a(
            staff_no, work_plan, staff_actual, work_dates, this_week_actual,
            actual_by_date, delta, daily_ch=daily_ch, daily_mismatch=daily_mismatch,
            core_dates=core)

        # Pass B (skip if MISSING_FULL_WEEK)
        notes_b = []
        if "MISSING_FULL_WEEK" not in codes:
            notes_b, _ = run_pass_b(
                work_plan, actual_by_date, work_dates, week_dates_set,
                this_week_actual=this_week_actual, codes=codes)

        # 建议更新 Staffing：内容差异（daily_mismatch）且非完整性问题
        # OT 不触发更新（计划没错，是实际多干）；UT 差异已被 daily_mismatch 覆盖
        suppress = ("CROSS_WEEK" in codes or "MISSING_FULL_WEEK" in codes
                    or "MISSING_PARTIAL" in codes)
        suggest = daily_mismatch and not suppress

        # 拼接：Notes（结论 + 更新Staffing）
        # 结论 = Pass A 判定句 + Pass B 汇总事实（UT%、OT）
        conclusion_parts = list(notes_a) + list(notes_b)
        notes = "，".join(conclusion_parts) if conclusion_parts else ""
        prefix = _grade_notes_prefix(grade, daily_ch, work_dates)
        if prefix:
            notes = f"{prefix}{notes}" if notes else prefix
        if suggest and "CROSS_WEEK" not in codes and "MISSING_FULL_WEEK" not in codes and "MISSING_PARTIAL" not in codes:
            notes = (notes + ". 更新Staffing") if notes else "更新Staffing"

        # 逐日实际明细（业务周 7 列）：CROSS_WEEK 行不列；其余有差异且有实际数据时给
        show_detail = (bool(this_week_actual) and (bool(codes) or suggest)
                        and "CROSS_WEEK" not in codes)
        # 逐日 mismatch 标记（仅内容差异行标蓝：排除 CROSS_WEEK / MISSING_*）
        apply_blue = (show_detail
                      and "CROSS_WEEK" not in codes
                      and "MISSING_FULL_WEEK" not in codes
                      and "MISSING_PARTIAL" not in codes)
        if apply_blue:
            mismatch_flags = _per_day_mismatch_flags(work_plan, actual_by_date, work_dates)
        else:
            mismatch_flags = {}
        # 日格内容（AI / 规则均需；周末实际 0h 是否留空也依赖此）
        day_cells = {}
        for d in work_plan:
            wd = datetime.strptime(d["work_date"], "%Y-%m-%d").date()
            day_cells[wd] = _day_cell_display(d)

        day_actual = {}
        for wd in work_dates:
            if not show_detail:
                day_actual[wd] = ""
                continue
            s = _day_actual_str(actual_by_date.get(wd))
            # 计划周六/日为空时不写 0h（有真实实际工时仍显示）
            if wd.weekday() >= 5 and not day_cells.get(wd) and s == "0h":
                day_actual[wd] = ""
            else:
                day_actual[wd] = s
        day_mismatch_row = [bool(mismatch_flags.get(wd)) for wd in work_dates]

        # 差异说明：标蓝天 → AI（仅 AI 输出）或规则模板（--no-ai）
        diff_summary = ""
        if apply_blue:
            if use_ai:
                ai_tasks.append({
                    "row_idx": len(out_rows),
                    "name": name,
                    "context": _build_diff_ai_context(
                        work_plan, actual_by_date, work_dates, mismatch_flags),
                })
            else:
                diff_summary = _build_diff_summary(
                    work_plan, actual_by_date, work_dates, mismatch_flags, delta)

        row = {
            "Region": region,
            "location": location,
            "Staff No.": staff_no,
            "Staff": name,
            "Grade": grade,
            "Week Ending": week_ending.isoformat(),
        }
        for wd in work_dates:
            row[f"周{WEEKDAY_SHORT[wd.weekday()]}"] = day_cells.get(wd)
        for wd in work_dates:
            row[f"周{WEEKDAY_SHORT[wd.weekday()]}实际"] = day_actual.get(wd)
        row["【Actual】chargeable hours"] = round(act_ch, 2)
        row["【Actual】Leave"] = round(act_lv, 2)
        row["【Cal】Non-chargeable"] = round(non_charge, 2)
        row["【Plan】Booked hours"] = round(plan_time, 2)
        row["【Actual】Actual charged hours"] = round(act_ch, 2)
        row["【Cal】delta"] = round(delta, 2)
        row["Notes"] = notes
        row["差异说明"] = diff_summary
        row["原因码"] = ",".join(codes)
        out_rows.append(row)
        _day_mismatch_list.append(day_mismatch_row)

    if use_ai and ai_tasks:
        _progress(
            progress_callback,
            f"AI 生成差异说明：0/{len(ai_tasks)}",
            0.45,
            verbose=verbose,
        )
        _fill_diff_summaries_with_ai(
            out_rows, ai_tasks, verbose=verbose, progress_callback=progress_callback)

    cols = (["Region", "location", "Staff No.", "Staff", "Grade", "Week Ending"]
            + [f"周{WEEKDAY_SHORT[wd.weekday()]}" for wd in work_dates]
            + [f"周{WEEKDAY_SHORT[wd.weekday()]}实际" for wd in work_dates]
            + ["【Actual】chargeable hours", "【Actual】Leave", "【Cal】Non-chargeable",
               "【Plan】Booked hours", "【Actual】Actual charged hours", "【Cal】delta",
               "Notes", "差异说明", "原因码"])
    return pd.DataFrame(out_rows, columns=cols), _day_mismatch_list


# ---------------------------------------------------------------------------
# Missing hour log（仅记录计划 charge > 实际 charge 的差额）
# ---------------------------------------------------------------------------

def _region_for_location(location: str) -> str:
    return LOCATION_TO_REGION.get((location or "").strip(), "")


def _staffing_staff_order(plan_rows, work_dates):
    """Staffing 表中的员工顺序（与 Notes 主表一致，按 Excel 行号）。"""
    week_dates_set = set(work_dates)
    order = []
    seen = set()
    candidates = [
        r for r in plan_rows
        if r.get("StaffNo") and _is_workday(r)
        and datetime.strptime(r["work_date"], "%Y-%m-%d").date() in week_dates_set
    ]
    candidates.sort(key=lambda r: (r.get("_src_row") or 999999, r["work_date"]))
    for r in candidates:
        sno = r["StaffNo"]
        if sno not in seen:
            seen.add(sno)
            order.append(sno)
    return order


def build_missing_hour_log(plan_rows, actual_rows, work_dates, week_ending,
                           core_dates=None):
    """按员工、按周写入 Missing hour log。进表条件（并集）：
    1) Hours = max(0, 计划 charge − 实际 charge) > 0；
    2) 业务周任一天：计划 engagement/leave/training 且实际 GA-only；
    其中周一～周五实际全 GA-only 且计划有非 GA → Remark 标 All GA。

    work_dates: 业务周 7 天；core_dates: 周一～周五（All GA Remark 判定）。
    """
    week_dates_set = set(work_dates)
    core = list(core_dates) if core_dates is not None else [d for d in work_dates if d.weekday() < 5]
    core_set = set(core)
    staff_order = _staffing_staff_order(plan_rows, work_dates)

    plan_total = defaultdict(float)
    plan_has_non_ga = defaultdict(bool)  # 周一～周五至少一天有 engagement/leave/training
    # 业务周内计划非 GA 日：sno -> set(work_date)
    plan_non_ga_days = defaultdict(set)
    staff_meta = {}
    for r in plan_rows:
        sno = r.get("StaffNo")
        if not sno:
            continue
        wd = datetime.strptime(r["work_date"], "%Y-%m-%d").date()
        if wd not in week_dates_set:
            continue
        plan_total[sno] += r.get("plan_time", 0.0)
        has_non_ga = (
            r.get("plan_time", 0.0) > TOLERANCE
            or r.get("plan_leave", 0.0) > TOLERANCE
            or r.get("plan_training", 0.0) > TOLERANCE
        )
        if has_non_ga:
            plan_non_ga_days[sno].add(wd)
            if wd in core_set:
                plan_has_non_ga[sno] = True
        if sno not in staff_meta:
            staff_meta[sno] = {
                "staff_name": r.get("staff_name") or "",
                "grade": (r.get("grade") or "").strip(),
                "office": (r.get("office") or "").strip(),
            }

    act_total = defaultdict(float)
    act_by_staff = defaultdict(list)
    for r in actual_rows:
        if r["work_date"] not in week_dates_set:
            continue
        act_total[r["StaffNo"]] += r.get("chargeable", 0.0)
        act_by_staff[r["StaffNo"]].append(r)

    out_rows = []
    for sno in staff_order:
        plan_ch = plan_total.get(sno, 0.0)
        act_ch = act_total.get(sno, 0.0)
        missing = plan_ch - act_ch
        if missing < 0:
            missing = 0.0
        actual_by_date = _aggregate_actual_by_date(act_by_staff.get(sno, []))
        # 业务周任一天：计划非 GA 且实际 GA-only
        plan_vs_ga = any(
            _day_is_ga_only(actual_by_date.get(wd))
            for wd in plan_non_ga_days.get(sno, ())
        )
        # All GA Remark：周一～周五实际全 GA-only，且计划至少一天有非 GA
        all_ga = (
            bool(core)
            and plan_has_non_ga.get(sno, False)
            and all(_day_is_ga_only(actual_by_date.get(wd)) for wd in core)
        )
        if missing <= TOLERANCE and not plan_vs_ga and not all_ga:
            continue
        if missing <= TOLERANCE:
            missing = 0.0
        meta = staff_meta.get(sno, {})
        out_rows.append({
            "Period": week_ending.isoformat(),
            "Staff No.": sno,
            "Staff": meta.get("staff_name", ""),
            "Grade": meta.get("grade", ""),
            "Plan chargeable": round(plan_ch, 2),
            "Actual chargeable": round(act_ch, 2),
            "Hours": round(missing, 2),
            "Hourly rate": "",
            "FRR": "",
            "Expected NI": "",
            "Region": _region_for_location(meta.get("office", "")),
            "Remark": "All GA" if all_ga else "",
        })

    # 输出列序：Staff No. 在 Staff 前（见 MISSING_HOUR_COLUMNS）
    return pd.DataFrame(out_rows, columns=MISSING_HOUR_COLUMNS)


def load_timesheet_multi(filepath, week_endings, staff_nos=None, sheet_name=None):
    """按 Staff No. 读取 Timesheet；不按行上 Week Ending 过滤。

    week_endings：模块一 Period（本周五）集合，展开为各业务周 Work Date 窗口
    （上周六～本周五，含周末）；只保留 Work Date 落在任一窗口内的行。
    后补改填（提交周已变）只要干活日落在窗口内即计入。
    """
    week_endings = {we if isinstance(we, date) else _to_date(we) for we in week_endings}
    week_endings = {we for we in week_endings if we is not None}
    work_date_window = set()
    for we in week_endings:
        work_date_window.update(business_week_dates(we))

    wb = openpyxl.load_workbook(filepath, data_only=True)
    if sheet_name and sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
    else:
        ws = wb.active
    header_row = _find_header_row(ws)
    if header_row is None:
        wb.close()
        raise ValueError(
            "实际工时表未找到表头行。\n\n"
            "请确认表中含 Work Date 或 Chargeable Hours 列名后重新上传。"
        )
    cols = _map_ts_cols(ws, header_row)
    try:
        _require_ts_columns(ws, header_row, cols, file_label="实际工时表")
    except ValueError:
        wb.close()
        raise

    records = []
    for r in range(header_row + 1, ws.max_row + 1):
        wd = _to_date(ws.cell(r, cols["work_date"]).value)
        if wd is None:
            continue
        if work_date_window and wd not in work_date_window:
            continue
        sno = ws.cell(r, cols["staff_no"]).value
        if sno is None:
            continue
        sno = str(sno).strip()
        if not sno or (staff_nos and sno not in staff_nos):
            continue
        ch = _to_float(ws.cell(r, cols["chargeable"]).value)
        lv = _to_float(ws.cell(r, cols["leave"]).value)
        tr = _to_float(ws.cell(r, cols["training"]).value)
        ga = sum(_to_float(ws.cell(r, cols[k]).value) for k in ("internal", "admin", "ed", "other") if k in cols)
        records.append({
            "StaffNo": sno, "work_date": wd,
            "chargeable": ch, "leave": lv, "training": tr, "ga": ga,
        })
    wb.close()
    return records


def read_missing_hour_log(filepath, sheet_name=MISSING_HOUR_SHEET):
    """读取模块一输出中的 Missing hour log by week。"""
    # Windows 下必须关闭 ExcelFile，否则 TemporaryDirectory 清理会 WinError 32
    with pd.ExcelFile(filepath) as xl:
        if sheet_name not in xl.sheet_names:
            available = "、".join(f"`{s}`" for s in xl.sheet_names) or "（无）"
            raise ValueError(
                f"模块一结果未找到工作表 `{sheet_name}`。\n\n"
                f"请上传含该 Sheet 的模块一导出文件。可用：{available}"
            )
        df = pd.read_excel(xl, sheet_name=sheet_name)
    if df.empty:
        return df
    df.columns = [str(c).strip() for c in df.columns]
    required = {
        "Staff No.": "请使用模块一完整导出（勿删 Staff No.），或把工号列名改回 `Staff No.` 后重新上传。",
        "Period": "请使用模块一完整导出（勿删 Period），或把周期列名改回 `Period` 后重新上传。",
    }
    missing = [c for c in required if c not in df.columns]
    if missing:
        labels = "、".join(f"`{c}`" for c in missing)
        tip = required[missing[0]] if len(missing) == 1 else "请补全上述列后重新上传。"
        headers = ", ".join(df.columns.astype(str).tolist()) or "（无）"
        raise ValueError(
            f"Missing hour log 缺少列：{labels}\n\n"
            f"{tip}\n\n"
            f"当前表头：{headers}"
        )
    df["Staff No."] = df["Staff No."].astype(str).str.strip()
    df["Period"] = pd.to_datetime(df["Period"]).dt.date
    return df


def enrich_missing_hour_recheck(missing_df, timesheet_path, timesheet_sheet=None):
    """按 Staff No. + 模块一 Period 对应业务周的 Work Date，从最新 Timesheet 汇总 Latest。

    不用行上 Week Ending；无匹配行时 Latest 写 0。输出仅保留 RECHECK_OUTPUT_COLUMNS。
    """
    if missing_df is None or missing_df.empty:
        return pd.DataFrame(columns=list(RECHECK_OUTPUT_COLUMNS))

    staff_nos = set(missing_df["Staff No."].astype(str).str.strip())
    periods = {p for p in missing_df["Period"].tolist() if p is not None}
    period_dates = {p: set(business_week_dates(p)) for p in periods}
    records = load_timesheet_multi(
        timesheet_path, periods, staff_nos=staff_nos, sheet_name=timesheet_sheet)

    by_staff = defaultdict(list)
    for r in records:
        by_staff[r["StaffNo"]].append(r)

    out = missing_df.copy()
    latest_ch, latest_ga, latest_tr, latest_lv = [], [], [], []
    for _, row in out.iterrows():
        sno = str(row["Staff No."]).strip()
        period = row["Period"]
        week_dates = period_dates.get(period) or set()
        tot = {"chargeable": 0.0, "leave": 0.0, "training": 0.0, "ga": 0.0}
        for rec in by_staff.get(sno, []):
            if rec["work_date"] in week_dates:
                tot["chargeable"] += rec["chargeable"]
                tot["leave"] += rec["leave"]
                tot["training"] += rec["training"]
                tot["ga"] += rec["ga"]
        latest_ch.append(round(tot["chargeable"], 2))
        latest_ga.append(round(tot["ga"], 2))
        latest_tr.append(round(tot["training"], 2))
        latest_lv.append(round(tot["leave"], 2))
    out["Latest chargeable"] = latest_ch
    out["Latest GA"] = latest_ga
    out["Latest Training"] = latest_tr
    out["Latest Leave"] = latest_lv

    # 输出 Period 固定为 YYYY-MM-DD 文本，避免 Excel 显示成序列号
    out["Period"] = out["Period"].map(_period_to_text)

    # 仅保留复核输出列
    for col in RECHECK_OUTPUT_COLUMNS:
        if col not in out.columns:
            out[col] = None
    return out[list(RECHECK_OUTPUT_COLUMNS)]


def _period_to_text(value) -> str:
    """统一为 YYYY-MM-DD 字符串。"""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()[:10]
    d = _to_date(value)
    if d is not None:
        return d.isoformat()
    s = str(value).strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    try:
        return pd.to_datetime(value).strftime("%Y-%m-%d")
    except Exception:
        return s


def _apply_period_text_format(ws, df):
    """把 Period 列写成 YYYY-MM-DD 文本格式。"""
    if df is None or "Period" not in getattr(df, "columns", []):
        return
    col_idx = list(df.columns).index("Period") + 1
    for r_idx in range(2, ws.max_row + 1):
        cell = ws.cell(r_idx, col_idx)
        cell.value = _period_to_text(cell.value)
        cell.number_format = "@"


def write_recheck_excel(df, output_path, template_path=None):
    """写入模块二复检结果 Excel。"""
    from openpyxl import Workbook

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    styles = load_template_styles(template_path or TEMPLATE)
    out = df.copy()
    if "Period" in out.columns:
        out["Period"] = out["Period"].map(_period_to_text)
    wb = Workbook()
    ws = wb.active
    ws.title = MISSING_HOUR_SHEET
    text_cols = {"Period", "Staff", "Staff No.", "Grade", "Region"}
    _write_template_sheet(ws, out, styles, text_cols=text_cols, add_total=False)
    _apply_period_text_format(ws, out)
    wb.save(output_path)
    return output_path


def run_missing_hour_recheck(module1_path, timesheet_path, output_path=None,
                             timesheet_sheet=None, template_path=None):
    """模块二主流程：Missing hour log + 最新 Timesheet → 复检表。"""
    missing_df = read_missing_hour_log(module1_path)
    enriched = enrich_missing_hour_recheck(
        missing_df, timesheet_path, timesheet_sheet=timesheet_sheet)
    output_path = Path(output_path) if output_path else (OUTPUT_DIR / "missing_hour_recheck.xlsx")
    saved = write_recheck_excel(enriched, output_path, template_path=template_path or TEMPLATE)
    return {"df": enriched, "output_path": saved}


def _write_missing_hour_sheet(wb, title, log_df, styles):
    ws = wb.create_sheet(title)
    df = log_df if log_df is not None else pd.DataFrame(columns=MISSING_HOUR_COLUMNS)
    if "Period" in df.columns:
        df = df.copy()
        df["Period"] = df["Period"].map(_period_to_text)
    log_text_cols = {
        "Period", "Staff", "Staff No.", "Grade",
        "Hourly rate", "FRR", "Expected NI", "Region", "Remark",
    }
    _write_template_sheet(ws, df, styles, text_cols=log_text_cols, add_total=False)
    _apply_period_text_format(ws, df)


# ---------------------------------------------------------------------------
# Excel output (styles from template.xlsx)
# ---------------------------------------------------------------------------

# 复制到 openpyxl 新建工作簿时，theme 索引色会按新文件主题显示错位；
# 按解析后的语义色写成固定 ARGB，保证与 Staffing 原表视觉一致。
_STAFFING_FILL_ARGB = {
    "#00FF00": "FF00FF00",   # engagement 深绿
    "#DAF2D0": "FFDAF2D0",   # opportunity 浅绿
    "#FFC000": "FFFFC000",   # tentative 橙
    "#00B0F0": "FF00B0F0",   # training 蓝
    "#FFFF00": "FFFFFF00",   # leave 黄
    "#FF0000": "FFFF0000",   # sick leave 红
    "#FFCCCC": "FFFFCCCC",   # 灵活休假 粉
    "#FFFFFF": "FFFFFFFF",   # 白
}
_THEME_WEEKEND_ARGB = "FFD9D9D9"   # 周末/假日灰
_THEME_BLANK_ARGB = "FFFFFFFF"     # 工作日空白


def _fill_for_staffing_copy(src_cell):
    """将 Staffing 单元格背景转为固定 RGB PatternFill（避免 theme 跨簿变色）。"""
    from copy import copy as copy_style
    from openpyxl.styles import PatternFill

    key = get_cell_color(src_cell)
    if key == THEME_WEEKEND_KEY:
        argb = _THEME_WEEKEND_ARGB
    elif key == THEME_BLANK_KEY:
        argb = _THEME_BLANK_ARGB
    else:
        argb = _STAFFING_FILL_ARGB.get(key)
    if argb:
        return PatternFill(fill_type="solid", fgColor=argb)
    if src_cell.fill and src_cell.fill.fill_type:
        return copy_style(src_cell.fill)
    return None


def _copy_staffing_date_cells(ws_out, df, work_dates, staffing_path, staffing_sheet, src_map):
    """从 Staffing 原表复制日期列单元格（值+填充+字体+边框）到输出表。"""
    from copy import copy as copy_style
    import openpyxl

    if not src_map or not staffing_path or not Path(staffing_path).exists():
        return
    wb = openpyxl.load_workbook(staffing_path, data_only=True)
    ws_src = wb[staffing_sheet] if staffing_sheet and staffing_sheet in wb.sheetnames else wb.active

    date_cols = [c for c in df.columns if c.startswith("周") and not c.endswith("实际")]
    out_date_col_start = list(df.columns).index(date_cols[0]) + 1  # 1-indexed

    for r_idx, (_, row) in enumerate(df.iterrows(), start=2):
        sno = str(row["Staff No."])
        for i, wd in enumerate(work_dates):
            key = (sno, wd.isoformat())
            src = src_map.get(key)
            if not src:
                continue
            src_cell = ws_src.cell(row=src[0], column=src[1])
            out_cell = ws_out.cell(r_idx, out_date_col_start + i)
            out_cell.value = src_cell.value
            fill = _fill_for_staffing_copy(src_cell)
            if fill is not None:
                out_cell.fill = fill
            if src_cell.font:
                out_cell.font = copy_style(src_cell.font)
            if src_cell.border:
                out_cell.border = copy_style(src_cell.border)
            if src_cell.alignment:
                out_cell.alignment = copy_style(src_cell.alignment)
    wb.close()


def write_notes_excel(df, output_path, template_path=None, staffing_path=None,
                     staffing_sheet=None, src_map=None, work_dates=None,
                     day_mismatch_list=None, missing_hour_df=None):
    """按 template.xlsx 样式写入 Notes 分析表；日期列从 Staffing 原表复制带色单元格；
    5 列实际明细，不匹配日整格字体标蓝 #1E49E2，字号 9。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    BLUE = "FF1E49E2"
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    styles = load_template_styles(template_path or TEMPLATE)

    text_cols = {c for c in df.columns if c not in NUM_COLS}
    wrap_cols = {"Notes", "差异说明"}

    wb = Workbook()
    ws = wb.active
    ws.title = "Notes"
    _write_template_sheet(
        ws,
        df,
        styles,
        text_cols=text_cols,
        add_total=False,
        wrap_cols=wrap_cols,
    )

    from openpyxl.styles import Alignment, Border, Side

    # 从 Staffing 原表复制日期列（值+颜色+字体）
    if work_dates and src_map:
        _copy_staffing_date_cells(ws, df, work_dates, staffing_path, staffing_sheet, src_map)

    plan_day_cols = [
        c for c in df.columns
        if isinstance(c, str) and c.startswith("周") and not c.endswith("实际")
    ]
    actual_day_cols = [c for c in df.columns if isinstance(c, str) and c.endswith("实际")]

    thin = Side(style="thin", color="FF000000")
    thick = Side(style="medium", color="FF000000")

    def _block_border(is_first, is_last):
        """区段内细边框；仅最左/最右竖线加粗。"""
        return Border(
            left=thick if is_first else thin,
            right=thick if is_last else thin,
            top=thin,
            bottom=thin,
        )

    # 1. Staffing 计划周六–周五：靠左对齐 + 黑边框（区段左右外围加粗）
    plan_left = Alignment(horizontal="left", vertical="center")
    n_plan = len(plan_day_cols)
    for pi, col in enumerate(plan_day_cols):
        c_idx = list(df.columns).index(col) + 1
        border = _block_border(pi == 0, pi == n_plan - 1)
        for r_idx in range(2, ws.max_row + 1):
            cell = ws.cell(r_idx, c_idx)
            cell.alignment = plan_left
            cell.border = border

    # 2. 实际 timesheet 周六–周五：垂直居中 + 左对齐 + 换行；不匹配日标蓝；区段左右外围加粗
    actual_align = Alignment(horizontal="left", vertical="center", wrap_text=True)
    n_act = len(actual_day_cols)
    if actual_day_cols:
        for r_idx in range(2, ws.max_row + 1):
            flags = (day_mismatch_list[r_idx - 2]
                     if day_mismatch_list and r_idx - 2 < len(day_mismatch_list)
                     else [])
            for ci, col in enumerate(actual_day_cols):
                c_idx = list(df.columns).index(col) + 1
                cell = ws.cell(r_idx, c_idx)
                if ci < len(flags) and flags[ci]:
                    cell.font = Font(name="Calibri", size=9, color=BLUE)
                else:
                    cell.font = Font(name="Calibri", size=9)
                cell.alignment = actual_align
                cell.border = _block_border(ci == 0, ci == n_act - 1)

    if "Notes" in df.columns:
        notes_col = list(df.columns).index("Notes") + 1
        ws.column_dimensions[get_column_letter(notes_col)].width = 42
    if "差异说明" in df.columns:
        diff_col = list(df.columns).index("差异说明") + 1
        ws.column_dimensions[get_column_letter(diff_col)].width = 42

    # 默认隐藏 三个 cal 列（按列名定位，避免列序变动错位）
    for hide_name in ("【Actual】chargeable hours", "【Actual】Leave", "【Cal】Non-chargeable"):
        if hide_name in df.columns:
            c_idx = list(df.columns).index(hide_name) + 1
            ws.column_dimensions[get_column_letter(c_idx)].hidden = True

    # 3. 周一–周五（计划 + 实际）列宽 ≈ 50px（openpyxl：pixels ≈ width*7+5）
    date_col_width = (50 - 5) / 7  # ≈ 6.43
    for c_idx, col in enumerate(df.columns, start=1):
        if isinstance(col, str) and (col.startswith("周") or col.endswith("实际")):
            ws.column_dimensions[get_column_letter(c_idx)].width = date_col_width

    # Missing hour log（按周汇总）
    _write_missing_hour_sheet(wb, "Missing hour log by week", missing_hour_df, styles)

    wb.save(output_path)
    return output_path


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def _progress(progress_callback, message, percent=None, *, verbose=False):
    """Streamlit 进度回调或终端 print。"""
    if progress_callback:
        progress_callback(message, percent)
    elif verbose:
        print(message)


def generate_notes(
    staffing_path,
    timesheet_path,
    output_path=None,
    staffing_sheet=None,
    timesheet_sheet=None,
    template_path=None,
    verbose=True,
    use_ai=None,
    progress_callback=None,
):
    """主流程：生成单周 Notes 分析表。"""
    staffing_path = Path(staffing_path)
    timesheet_path = Path(timesheet_path)
    if not staffing_path.exists():
        raise FileNotFoundError(f"找不到计划表: {staffing_path}")
    if not timesheet_path.exists():
        raise FileNotFoundError(f"找不到实际表: {timesheet_path}")

    if verbose:
        print("=" * 60)
        print("  Timesheet Notes 生成")
        print("=" * 60)
        print(f"  计划表: {staffing_path}")
        print(f"  计划 sheet: {staffing_sheet or '(活动表)'}")
        print(f"  实际表: {timesheet_path}")
        print(f"  实际 sheet: {timesheet_sheet or '(活动表)'}")
        print(f"  模板: {template_path or TEMPLATE}")
        ai_on = use_ai if use_ai is not None else _ai_enabled()
        print(f"  差异说明: {'AI' if ai_on else '规则模板'}")
        print("  读取 Staffing ...")

    _progress(progress_callback, "读取 Staffing 计划表…", 0.05, verbose=verbose)
    plan_warnings = []
    raw_plan = process_workbook(
        str(staffing_path), sheet_name=staffing_sheet, verbose=verbose,
        warnings=plan_warnings)
    if not raw_plan:
        if plan_warnings:
            raise ValueError(
                plan_warnings[0]
                + "\n\n请为这些员工补上 Staff No. 后重新上传。"
            )
        raise ValueError(
            "未找到计划 timesheet 的员工行。\n\n"
            "请确认员工行有姓名或 Staff No. 后重新上传。"
        )

    plan_rows = compute_plan_hours(raw_plan)
    workday_any = [r for r in plan_rows if _is_workday(r)]
    workday_plan = [r for r in workday_any if r.get("StaffNo")]
    if not workday_plan:
        has_name = any((r.get("staff_name") or "").strip() for r in plan_rows)
        has_sno = any((r.get("StaffNo") or "").strip() for r in plan_rows)
        if has_name and not has_sno:
            raise ValueError(
                "计划 timesheet 缺少 Staff No.（工号）。\n\n"
                "请补上每位员工的 Staff No. 后重新上传。"
            )
        if has_sno and not workday_any:
            raise ValueError(
                "计划 timesheet 没有可用工作日。\n\n"
                "请确认日期列不全为灰色周末/假日后重新上传。"
            )
        raise ValueError(
            "计划 timesheet 没有可用的工作日员工记录。\n\n"
            "请确认有员工行与 Staff No.，且日期列不全为灰色后重新上传。"
        )

    staff_nos = {r["StaffNo"] for r in workday_plan}
    # 用计划表全部日期投票推断 Week Ending（含六日，避免 earliest 落到上一周五）
    all_plan_dates = sorted({
        datetime.strptime(r["work_date"], "%Y-%m-%d").date()
        for r in plan_rows if r.get("work_date")
    })
    week_ending = infer_week_ending(all_plan_dates)
    # 业务周固定 7 天：上周六～本周五；Notes 无数据列留空
    work_dates = business_week_dates(week_ending)
    core_dates = core_weekdays(week_ending)

    if verbose:
        print(f"  业务周: {work_dates[0]} ~ {work_dates[-1]}（含上六/日）")
        print(f"  核心工作日: {core_dates[0]} ~ {core_dates[-1]}")
        print(f"  Week Ending: {week_ending}")
        print(f"  计划表员工数: {len(staff_nos)}")
        print("  读取 Timesheet ...")
    _progress(
        progress_callback,
        f"已解析计划：{len(staff_nos)} 人，业务周 {work_dates[0]} ~ {work_dates[-1]}",
        0.15,
        verbose=verbose,
    )

    _progress(progress_callback, "读取 Timesheet 实际表…", 0.25, verbose=verbose)
    actual_rows = load_timesheet_full(
        timesheet_path, week_ending, staff_nos=staff_nos, sheet_name=timesheet_sheet
    )
    if verbose:
        print(f"  实际行数 (Week Ending={week_ending}): {len(actual_rows)}")

    _progress(progress_callback, f"已读取 Timesheet：{len(actual_rows)} 行", 0.35, verbose=verbose)
    _progress(progress_callback, "生成 Notes 分析表…", 0.40, verbose=verbose)
    df, day_mismatch_list = build_notes_table(
        plan_rows, actual_rows, work_dates, week_ending,
        use_ai=use_ai, verbose=verbose, progress_callback=progress_callback,
        core_dates=core_dates)
    missing_hour_df = build_missing_hour_log(
        plan_rows, actual_rows, work_dates, week_ending, core_dates=core_dates)

    # 构建 (StaffNo, work_date) -> (src_row, src_col) 映射，用于复制 Staffing 带色日期格
    src_map = {}
    for r in workday_plan:
        if r.get("_src_row") and r.get("StaffNo"):
            src_map[(r["StaffNo"], r["work_date"])] = (r["_src_row"], r["_src_col"])

    output_path = Path(output_path) if output_path else (OUTPUT_DIR / "notes_result.xlsx")
    _progress(progress_callback, "写入 Excel…", 0.92, verbose=verbose)
    saved = write_notes_excel(
        df, output_path, template_path=template_path or TEMPLATE,
        staffing_path=str(staffing_path), staffing_sheet=staffing_sheet,
        src_map=src_map, work_dates=work_dates,
        day_mismatch_list=day_mismatch_list,
        missing_hour_df=missing_hour_df,
    )

    if verbose:
        print(f"  输出行数: {len(df)}")
        print(f"  Missing hour log by week: {len(missing_hour_df)} 行")
        print(f"  输出: {saved}")
        print("=" * 60)
    _progress(progress_callback, f"完成，共 {len(df)} 行", 1.0, verbose=verbose)

    return {"df": df, "missing_hour_df": missing_hour_df,
            "output_path": saved, "week_ending": week_ending,
            "work_dates": work_dates, "warnings": plan_warnings}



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
