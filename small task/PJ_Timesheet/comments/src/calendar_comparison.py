#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
Staff Calendar Excel → 结构化数据转换脚本  (v2 — 适配新模板)
================================================================================
将员工 Calendar Excel（行=员工，列=日期，单元格=颜色+文本标记）
转换为按天按员工的扁平结构化 CSV 数据。

表头结构（按第 1 行表头名定位，列位可变；表头前后空格会 trim）:
  Location / Loca-tion, Staff, Grade, Staff No.（及 StaffNo / Staff_No. 等别名）
  其余为日期列（Excel 日期或 YYYY-MM-DD）

使用方式:
    1. 作为库: from src.calendar_comparison import process_workbook
    2. 命令行: python -m src.calendar_comparison [input.xlsx] [output.csv]
    3. 直接运行: 修改下方 INPUT_FILE / OUTPUT_FILE 常量后执行

日期列: 按表头自动识别 datetime，兼容
    - 全年模板: K 列起为日期
    - 周切片模板: F 列起即为日期（如 Staffing for 0810-0814）

依赖:  pip install openpyxl
================================================================================
"""

import sys
import re
import csv
import argparse
from datetime import datetime
from pathlib import Path

try:
    import openpyxl
except ImportError:
    print("错误: 需要安装 openpyxl  →  pip install openpyxl")
    sys.exit(1)

# ============================================================================
# 配置区 — 后期维护主要改这里
# ============================================================================

# --- 文件路径（直接运行模式时使用，命令行模式会被参数覆盖） ---
# INPUT_FILE = r"C:\01 Project\PJ National Staffing\00 raw data\Staff list 20270730.xlsx"
# SHEET_NAME = "Staffing"
# OUTPUT_FILE = r"C:\01 Project\PJ National Staffing\00 raw data\ss\2.csv"


_PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_FILE = str(_PROJECT_ROOT / "data" / "Staffing for 0810-0814 匿名.xlsx")
SHEET_NAME = None       # None = 使用活动 sheet
OUTPUT_FILE = str(_PROJECT_ROOT / "output" / "staffing_plan.csv")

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

# ============================================================================
# 主入口
# ============================================================================

def write_csv(records, output_path, verbose=True):
    """将记录列表写入 CSV 文件（UTF-8 with BOM，Excel 友好）。"""
    if not records:
        if verbose:
            print("  警告: 无记录可写入")
        return

    fieldnames = ["office", "staff_name", "grade", "StaffNo", "work_date", "day_type",
                  "occupancy_type", "occupancy_ref", "is_bookable", "last_updated"]

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)

    if verbose:
        print(f"  中间表已写入: {output_path} （{len(records)} 行）")

def main():
    """主入口: 解析命令行参数，执行转换。"""
    parser = argparse.ArgumentParser(
        description="将员工 Calendar Excel 转换为结构化 CSV 数据"
    )
    parser.add_argument("input", nargs="?", default=INPUT_FILE,
                        help=f"输入 Excel 文件路径 (默认: {INPUT_FILE})")
    parser.add_argument("output", nargs="?", default=OUTPUT_FILE,
                        help=f"输出 CSV 文件路径 (默认: {OUTPUT_FILE})")
    parser.add_argument("--sheet", nargs="?", default=SHEET_NAME,
                        help=f"工作表名称 (默认: {SHEET_NAME})")
    args = parser.parse_args()

    input_path = args.input
    output_path = args.output
    sheet_name = args.sheet

    print(f"\n{'=' * 60}")
    print(f"  Staff Calendar 转换器")
    print(f"{'=' * 60}")
    print(f"  输入: {input_path}")
    print(f"  输出: {output_path}")
    print(f"  Sheet: {sheet_name}")
    print(f"  处理中...")

    records = process_workbook(input_path, sheet_name)

    if records:
        print(f"\n  --- 统计 ---")
        staff_set = set(r["staff_name"] for r in records if r["staff_name"])
        print(f"  员工数: {len(staff_set)}")

        type_count = {}
        for r in records:
            t = r["occupancy_type"] or "(空白)"
            type_count[t] = type_count.get(t, 0) + 1
        print(f"  类型分布:")
        for t, c in sorted(type_count.items()):
            print(f"    {t}: {c}")

        write_csv(records, output_path)
    else:
        print("\n  未生成任何记录")

    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()