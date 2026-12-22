#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Timesheet 工时核对 — 单文件 Streamlit 模块

用法:
    streamlit run app.py
"""

from __future__ import annotations

import csv
import os
import re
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

APP_DIR = Path(__file__).resolve().parent
SITE_ROOT = APP_DIR.parent
OUTPUT_DIR = APP_DIR / "output"
DEFAULT_OUTPUT = OUTPUT_DIR / "timesheet_compare_result.xlsx"
DEFAULT_STAFFING_PLAN = OUTPUT_DIR / "staffing_plan.csv"
TEMPLATE_PATH = SITE_ROOT / "staffing_utils" / "template.xlsx"
if not TEMPLATE_PATH.exists():
    TEMPLATE_PATH = APP_DIR / "template.xlsx"

SHEET_NAME = None

# --- Excel 结构常量 ---
HEADER_ROW = 1          # 表头所在行
OFFICE_COL = 1          # Location 所在列（A列，从1开始计数）
STAFF_NAME_COL = 2     # 员工姓名所在列（B列 = Staff 英文名）
STAFF_NO_COL = 5        # Staff No. 所在列（E列）
DATE_START_COL = 1      # 日期列扫描起点（从表头自动识别，不再写死 K 列）
DATA_START_ROW = 2      # 第一条员工数据行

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

def process_employee_row(ws, row_idx, date_cols, merged_map):
    """
    处理单个员工行，生成该员工所有日期的记录列表。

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
    # 读取 Location（Col A）
    office = ws.cell(row=row_idx, column=OFFICE_COL).value
    if office:
        office = str(office).strip()
    else:
        office = ""

    # 读取员工姓名（Col B = Staff 英文名）
    staff_name = ws.cell(row=row_idx, column=STAFF_NAME_COL).value
    if staff_name:
        staff_name = str(staff_name).strip()
    else:
        staff_name = ""

    # 读取 Staff No.（Col E）
    staff_no = ws.cell(row=row_idx, column=STAFF_NO_COL).value
    if staff_no is not None:
        staff_no = str(staff_no).strip()
    else:
        staff_no = ""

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
            "StaffNo": staff_no,
            "work_date": work_date.strftime("%Y-%m-%d"),
            "day_type": info["day_type"],
            "occupancy_type": info["occupancy_type"],
            "occupancy_ref": info["occupancy_ref"],
            "is_bookable": str(info["is_bookable"]).upper(),
            "last_updated": "",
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

def process_workbook(filepath, sheet_name=None, verbose=True):
    """
    主处理函数: 加载 Excel，解析结构，逐行处理，返回全部记录。

    跳过没有 Staff 姓名且没有 Staff No. 的行（如分组标题 "NCN Group"）。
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

    date_cols = parse_date_headers(ws, ws.max_column)
    if not date_cols:
        _log("  错误: 未找到日期列，请检查表头行")
        wb.close()
        return []

    _log(f"  识别到 {len(date_cols)} 个日期列: {date_cols[0][1]} ~ {date_cols[-1][1]}")

    last_updated = get_workbook_last_modified(wb, filepath)
    _log(f"  文件最后修改时间: {last_updated}")

    all_records = []
    for row_idx in range(DATA_START_ROW, ws.max_row + 1):
        staff_name = ws.cell(row=row_idx, column=STAFF_NAME_COL).value
        staff_no = ws.cell(row=row_idx, column=STAFF_NO_COL).value
        if not staff_name and not staff_no:
            continue

        row_records = process_employee_row(ws, row_idx, date_cols, merged_map)
        all_records.extend(row_records)

    for record in all_records:
        record["last_updated"] = last_updated

    wb.close()
    return all_records

# ============================================================================
# 主入口
# ============================================================================

def write_csv(records, output_path, verbose=True):
    """将记录列表写入 CSV 文件（UTF-8 with BOM，Excel 友好）。"""
    if not records:
        if verbose:
            print("  警告: 无记录可写入")
        return

    fieldnames = ["office", "staff_name", "StaffNo", "work_date", "day_type",
                  "occupancy_type", "occupancy_ref", "is_bookable", "last_updated"]

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)

    if verbose:
        print(f"  中间表已写入: {output_path} （{len(records)} 行）")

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

            if not _is_workday(item):
                enriched.append(item)
                continue

            occ = item.get("occupancy_type") or ""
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
    """咨询常用周五作为 Week End Date（Mon-Fri 同周）。"""
    return work_d + timedelta(days=(4 - work_d.weekday()))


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


def write_excel_report(
    weekly_df: pd.DataFrame,
    daily_df: pd.DataFrame,
    output_path: str | Path,
    template_path: str | Path | None = None,
) -> Path:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    styles = load_template_styles(template_path)

    from openpyxl import Workbook

    wb = Workbook()
    ws_w = wb.active
    ws_w.title = "周汇总"
    _write_template_sheet(
        ws_w,
        weekly_df,
        styles,
        text_cols=TEXT_COLS_WEEKLY,
        add_total=True,
    )

    ws_d = wb.create_sheet("逐日对比")
    _write_template_sheet(
        ws_d,
        daily_df,
        styles,
        text_cols=TEXT_COLS_DAILY,
        add_total=False,
    )

    wb.save(output_path)
    return output_path


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def run_comparison(
    staffing_path: str | Path | None = None,
    timesheet_path: str | Path | None = None,
    output_path: str | Path | None = None,
    verbose: bool = True,
) -> dict:
    """
    主流程，供 Streamlit 调用。
    匹配以计划表 StaffNo 为基表，工时表只用于回填实际小时。
    """
    if not staffing_path or not timesheet_path:
        raise ValueError("必须提供计划表和实计表路径")
    staffing_path = Path(staffing_path)
    timesheet_path = Path(timesheet_path)
    output_path = Path(output_path or DEFAULT_OUTPUT)

    if not staffing_path.exists():
        raise FileNotFoundError(f"找不到计划表: {staffing_path}")
    if not timesheet_path.exists():
        raise FileNotFoundError(f"找不到实计表: {timesheet_path}")

    if verbose:
        print("=" * 60)
        print("  Staffing vs Timesheet 核对")
        print("=" * 60)
        print(f"  计划表: {staffing_path}")
        print(f"  实计表: {timesheet_path}")
        print("  读取 Staffing ...")

    raw_plan = process_workbook(str(staffing_path), sheet_name=None, verbose=verbose)
    if not raw_plan:
        raise ValueError("Staffing 未解析出任何记录，请检查日期列/工作表")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    staffing_plan_path = DEFAULT_STAFFING_PLAN
    write_csv(raw_plan, str(staffing_plan_path), verbose=verbose)

    plan_rows = compute_plan_hours(raw_plan)
    workday_plan = [r for r in plan_rows if _is_workday(r) and r.get("StaffNo")]
    work_dates = {r["work_date"] for r in workday_plan}
    staff_nos = {r["StaffNo"] for r in workday_plan}
    if not work_dates:
        raise ValueError("Staffing 中没有工作日记录")

    date_min, date_max = min(work_dates), max(work_dates)
    if verbose:
        print(f"  工作日范围: {date_min} ~ {date_max} （{len(work_dates)} 天）")
        print(f"  计划表员工数: {len(staff_nos)}")
        print("  读取 Timesheet（按计划表 StaffNo 匹配）...")

    actual_rows = load_timesheet(timesheet_path, work_dates=work_dates, staff_nos=staff_nos)
    weekly_df, daily_df = build_comparison(plan_rows, actual_rows)

    staff_count = int(weekly_df["StaffNo"].nunique()) if not weekly_df.empty else 0
    if daily_df is None or daily_df.empty:
        mismatch_days = 0
        mismatch_staff = 0
    else:
        mismatch_mask = ~(
            (daily_df["计划时间"] - daily_df["实际工时"]).abs().le(TOLERANCE)
            & (daily_df["计划休假"] - daily_df["实际休假"]).abs().le(TOLERANCE)
            & (daily_df["计划培训"] - daily_df["实际培训"]).abs().le(TOLERANCE)
            & (daily_df["计划GA"] - daily_df["实际GA"]).abs().le(TOLERANCE)
        )
        mismatch_days = int(mismatch_mask.sum())
        mismatch_staff = int(daily_df.loc[mismatch_mask, "StaffNo"].nunique()) if mismatch_days else 0

    meta = {
        "staffing": str(staffing_path),
        "timesheet": str(timesheet_path),
        "date_range": f"{date_min} ~ {date_max}",
        "workdays": ", ".join(sorted(work_dates)),
        "staff_count": staff_count,
        "mismatch_staff": mismatch_staff,
        "mismatch_days": mismatch_days,
        "staffing_plan_path": str(staffing_plan_path),
    }
    saved = write_excel_report(weekly_df, daily_df, output_path)

    if verbose:
        print(f"  员工数: {staff_count}")
        print(f"  不一致人数: {mismatch_staff}")
        print(f"  不一致人天: {mismatch_days}")
        print(f"  逐日行数: {0 if daily_df is None else len(daily_df)}")
        print(f"  输出: {saved}")
        print("=" * 60)

    return {
        "weekly": weekly_df,
        "daily": daily_df,
        "output_path": saved,
        "staffing_plan_path": staffing_plan_path,
        "meta": meta,
    }


# ---------------------------------------------------------------------------
# Streamlit UI
# ---------------------------------------------------------------------------

@st.cache_data(show_spinner=False)
def _compare(staffing_bytes: bytes, timesheet_bytes: bytes) -> dict:
    tmp_dir = Path(tempfile.mkdtemp())
    staffing_path = tmp_dir / "staffing.xlsx"
    timesheet_path = tmp_dir / "timesheet.xlsx"
    output_path = tmp_dir / "timesheet_compare_result.xlsx"

    staffing_path.write_bytes(staffing_bytes)
    timesheet_path.write_bytes(timesheet_bytes)

    result = run_comparison(
        staffing_path=staffing_path,
        timesheet_path=timesheet_path,
        output_path=output_path,
        verbose=False,
    )

    excel_bytes = output_path.read_bytes() if output_path.exists() else b""
    csv_path = Path(result.get("staffing_plan_path", ""))
    csv_bytes = csv_path.read_bytes() if csv_path.exists() else b""

    return {
        "weekly": result["weekly"].copy(),
        "meta": result["meta"],
        "excel": excel_bytes,
        "csv": csv_bytes,
    }


def _highlight_mismatches(df: pd.DataFrame):
    if df.empty:
        return df.style

    styler = df.style
    for plan_col, actual_col in PLAN_ACTUAL_PAIRS:
        if plan_col not in df.columns or actual_col not in df.columns:
            continue
        mismatch = (df[plan_col] - df[actual_col]).abs() > TOLERANCE
        for col in (plan_col, actual_col):
            styler = styler.apply(
                lambda _s, m=mismatch: [
                    "background-color:#EFF4FF;color:#1E49E2;font-weight:600" if v else ""
                    for v in m
                ],
                subset=[col],
            )

    num_cols = [c for c in df.columns if any(k in c for k in ("计划", "实际", "GA"))]
    if num_cols:
        styler = styler.format("{:.1f}", subset=num_cols)
    return styler


def _stat_card(value, label: str) -> str:
    return (
        '<div style="background:#fff;border:1px solid #E5E7EB;border-radius:10px;'
        'padding:16px 18px;border-left:3px solid #1E49E2;">'
        f'<div style="font-size:28px;font-weight:700;letter-spacing:-0.5px;'
        f'line-height:1.2;color:#111827;">{value}</div>'
        f'<div style="font-size:13px;color:#6B7280;margin-top:4px;">{label}</div>'
        "</div>"
    )


# Lucide 线框图标，统一 20px / 2px stroke / 主题色
_ICONS = {
    "upload": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>'
    ),
    "table": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="3" y="3" width="18" height="18" rx="2"/>'
        '<line x1="3" y1="9" x2="21" y2="9"/><line x1="9" y1="21" x2="9" y2="9"/></svg>'
    ),
    "download": (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>'
    ),
}


def _section(title: str, icon: str, extra: str = "") -> None:
    st.markdown(
        f'<div class="sl" style="{extra}">'
        f'<span class="sl-icon">{_ICONS[icon]}</span>{title}</div>',
        unsafe_allow_html=True,
    )


def _section_end() -> None:
    st.markdown('<div class="section-line"></div>', unsafe_allow_html=True)


st.set_page_config(
    page_title="Timesheet 工时核对",
    layout="centered",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
      /* 页面内覆盖主题：不依赖统一站点的 .streamlit/config.toml */
      .stApp, [data-testid="stAppViewContainer"] {
        --primary-color: #1E49E2;
        --background-color: #FAFBFC;
        --secondary-background-color: #FFFFFF;
        --text-color: #111827;
        background-color: #FAFBFC;
        color: #111827;
      }
      .block-container { padding-top: 2.4rem; padding-bottom: 3rem; max-width: 960px; }
      header[data-testid="stHeader"] { background: transparent; }
      #MainMenu, footer { visibility: hidden; }
      .page-title, h1#timesheet, [data-testid="stMarkdown"] h1, .stHeading h1 {
        font-size: 32px !important; font-weight: 800 !important; letter-spacing: -.4px;
        color: #1E49E2 !important; line-height: 1.25 !important; margin-bottom: 4px !important;
      }
      .sub { color: #6B7280; font-size: 14px; margin: 0 0 20px 0; }
      .header-line { height: 2px; background: #1E49E2; margin: 0 0 36px 0; }
      .sl { font-size: 20px; font-weight: 700; color: #1E49E2; margin: 0 0 12px 0;
            display: flex; align-items: center; gap: 8px; }
      .sl-icon { display: inline-flex; width: 24px; height: 24px; flex-shrink: 0; }
      .sl-icon svg { width: 24px; height: 24px; display: block; }
      .section-line { height: 0; border: none; border-bottom: 1px solid #E5E7EB; margin: 24px 0 20px; }
      .sum { font-size: 14px; color: #6B7280; margin: 8px 0 18px 0; }
      .ft { margin-top: 8px; text-align: center; color: #9CA3AF; font-size: 12px; line-height: 1.8; }
      .stButton > button,
      div[data-testid="stDownloadButton"] button {
        background-color: #1E49E2 !important; color: #fff !important; border: none !important;
        border-radius: 8px; font-weight: 600; padding: 0.4rem 2.2rem;
      }
      .stButton > button:hover,
      div[data-testid="stDownloadButton"] button:hover {
        background-color: #1639B8 !important; color: #fff !important;
      }
      .stButton > button:disabled,
      div[data-testid="stDownloadButton"] button:disabled {
        background-color: #C7D2FE !important; color: #fff !important;
      }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown('<div class="page-title">Timesheet 工时核对</div>', unsafe_allow_html=True)
st.markdown(
    '<p class="sub">Staffing 计划 vs Timesheet 实计 · 自动比对</p>'
    '<div class="header-line"></div>',
    unsafe_allow_html=True,
)

_section("上传文件", "upload")
col1, col2 = st.columns(2)
with col1:
    with st.container(border=True):
        st.markdown("**计划表 (Staffing)**")
        staffing_file = st.file_uploader(
            "计划表",
            type=["xlsx"],
            label_visibility="collapsed",
        )
        if staffing_file:
            st.markdown(
                f'<span style="color:#1E49E2;font-size:13px;">✓ {staffing_file.name}'
                f" · {staffing_file.size / 1024:.0f} KB</span>",
                unsafe_allow_html=True,
            )
with col2:
    with st.container(border=True):
        st.markdown("**实计表 (Timesheet)**")
        timesheet_file = st.file_uploader(
            "实计表",
            type=["xlsx"],
            label_visibility="collapsed",
        )
        if timesheet_file:
            st.markdown(
                f'<span style="color:#1E49E2;font-size:13px;">✓ {timesheet_file.name}'
                f" · {timesheet_file.size / 1024:.0f} KB</span>",
                unsafe_allow_html=True,
            )

can_run = staffing_file is not None and timesheet_file is not None
_, btn_col, _ = st.columns([1, 1, 1])
with btn_col:
    clicked = st.button("开始核对", disabled=not can_run, type="primary", use_container_width=True)

def _pair_sig(a, b) -> str:
    def _id(f) -> str:
        return getattr(f, "file_id", None) or f"{f.name}:{f.size}"
    return f"{_id(a)}|{_id(b)}"

# 清掉旧版 URL 参数，避免刷新/再上传同一对文件时自动核对
if "pj_ts" in st.query_params:
    del st.query_params["pj_ts"]

if not can_run:
    st.stop()

# 只在点过「开始核对」后展示结果；下载引起的 rerun 靠按钮自身的 clicked 不够
# 用当前这一对文件的 file_id 作为开关，换文件必须再点一次
if clicked:
    st.session_state["_pj_ts_sig"] = _pair_sig(staffing_file, timesheet_file)

if st.session_state.get("_pj_ts_sig") != _pair_sig(staffing_file, timesheet_file):
    st.stop()

try:
    with st.spinner("正在核对…"):
        result = _compare(staffing_file.getvalue(), timesheet_file.getvalue())
except Exception as e:
    st.error(f"核对失败：{e}")
    st.stop()

meta = result["meta"]
weekly_df: pd.DataFrame = result["weekly"]
staff_count = meta.get("staff_count", 0)
mismatch_staff = meta.get("mismatch_staff", 0)
workdays_str = meta.get("workdays", "")
workday_count = len([d for d in workdays_str.split(",") if d.strip()]) if workdays_str else 0

c1, c2, c3 = st.columns(3)
c1.markdown(_stat_card(staff_count, "员工数"), unsafe_allow_html=True)
c2.markdown(_stat_card(workday_count, "工作日天数"), unsafe_allow_html=True)
c3.markdown(_stat_card(f"{mismatch_staff}/{staff_count}", "不一致人数"), unsafe_allow_html=True)

_section_end()
_section("按周对比", "table")
st.dataframe(
    _highlight_mismatches(weekly_df),
    use_container_width=True,
    hide_index=True,
    height=min(560, 45 + max(len(weekly_df), 1) * 38),
)
_section_end()

_section("下载", "download")
d1, d2 = st.columns(2)
with d1:
    st.download_button(
        "下载核对结果 (Excel)",
        data=result["excel"],
        file_name="timesheet_compare_result.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
        use_container_width=True,
    )
with d2:
    st.download_button(
        "下载中间表 (CSV)",
        data=result["csv"],
        file_name="staffing_plan.csv",
        mime="text/csv",
        type="primary",
        use_container_width=True,
        disabled=not result["csv"],
    )
_section_end()

st.markdown(
    f'<div class="ft">生成时间 {datetime.now().strftime("%Y-%m-%d %H:%M")}'
    " · 规则：深绿/浅绿=工时，黄/红=休假，蓝=培训，其余=GA<br>"
    "计划时间含 UT% 拆分 · 实际GA = Internal Project + Administrative"
    " + Engagement Development + Other</div>",
    unsafe_allow_html=True,
)
