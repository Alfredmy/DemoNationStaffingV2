#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
Staff Calendar Excel → Staff Calendar.csv  (v3)
================================================================================
将员工 Calendar Excel（行=员工，列=日期，单元格=颜色+文本）
转为按天按员工的扁平 CSV，适配 app_v3 Staff Calendar 多占用模型。

规则（相对旧版一天一行）:
  a. confirmed/tentative 单元格文本用 "/" 最多拆成两段 → 两行，allocation_pct=50
  b. leave/training 文本含 "0.5" → 半天 NPT + 上一段非空项目（各 50%）共两行
  c. 单占用日 allocation_pct=100；空闲/周末/假日不写 %
  d. Opp_code 列先留空，手工回填

用法:
    python staff_calendar_converter.py [input.xlsx] [output.csv] [--sheet Sheet1]

依赖:  pip install openpyxl
================================================================================
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import date, datetime
from pathlib import Path

try:
    import openpyxl
except ImportError:
    print("错误: 需要安装 openpyxl  →  pip install openpyxl")
    sys.exit(1)

# ============================================================================
# 配置
# ============================================================================

_HERE = Path(__file__).resolve().parent

INPUT_FILE = str(_HERE / "Copy of Staffing 20261020_to Fred for testing v2 enc.xlsx")
SHEET_NAME = "Sheet1"
OUTPUT_FILE = str(_HERE / "Staff Calendar.csv")

HEADER_ROW = 1
OFFICE_COL = 1
STAFF_NAME_COL = 2
STAFF_NO_COL = 5
DATE_START_COL = 11
DATA_START_ROW = 2

# 颜色 → App 现行 occupancy_type（不再写 engagement / opportunity_*）
COLOR_TO_TYPE_MAP = {
    "#00FF00": "confirmed",              # Confirmed / engagement
    "#DAF2D0": "tentative",              # Opportunity（浅青绿，RGB 存盘时）
    "#FFC000": "tentative",              # Tentative 橙
    "#00B0F0": "training",
    "#FFFF00": "leave",
    "#FF0000": "leave",                  # Sick
    "#FFCCCC": "leave",
    "#FFFFFF": "",
    "NONE": "",
}

THEME_WEEKEND_KEY = "THEME_GRAY"
THEME_BLANK_KEY = "THEME_BLANK"
# 本文件浅绿色 Opportunity 常存为 theme=9 + tint≈0.8（显示近似 #DAF2D0），而非直写 RGB
THEME_TENTATIVE_KEY = "THEME_TENTATIVE"
COLOR_TO_TYPE_MAP[THEME_TENTATIVE_KEY] = "tentative"


def _is_theme_tentative(theme, tint) -> bool:
    """Excel 主题色浅青绿（Opportunity / #DAF2D0 外观）。"""
    try:
        t = int(theme) if theme is not None else -1
    except (TypeError, ValueError):
        return False
    if t != 9:
        return False
    try:
        tn = float(tint) if tint is not None else 0.0
    except (TypeError, ValueError):
        return False
    return tn >= 0.5  # 实测 ≈0.79998

IS_BOOKABLE_MAP = {
    "leave": False,
    "training": False,
    "confirmed": False,
    "tentative": False,
    "weekend": False,
    "holiday": False,
    "": True,
}

PROJECT_OCC = frozenset({"confirmed", "tentative"})
NPT_OCC = frozenset({"leave", "training"})

CSV_FIELDS = [
    "staff_name", "StaffNo", "work_date", "day_type",
    "occupancy_type", "occupancy_ref", "Opp_code", "allocation_pct",
    "is_bookable", "last_updated", "office",
]


# ============================================================================
# 工具
# ============================================================================

def normalize_staff_no(x) -> str:
    if x is None:
        return ""
    s = str(x).strip()
    if not s or s.lower() in ("nan", "none", "<na>"):
        return ""
    try:
        f = float(s)
        if f == int(f):
            return str(int(f))
    except ValueError:
        pass
    return s


def get_cell_color(cell) -> str:
    """返回 #RRGGBB / THEME_* / NONE。浅青绿 #DAF2D0 在本表多为 THEME_TENTATIVE。"""
    fill = cell.fill
    if not fill or fill.fill_type is None:
        return "NONE"

    if hasattr(fill, "stop") and fill.stop:
        for stop in fill.stop:
            sc = stop.color
            if sc is None:
                continue
            if sc.type == "rgb":
                hex_part = str(sc.rgb)[-6:].upper()
                if hex_part != "FFFFFF":
                    return f"#{hex_part}"
            elif sc.type == "theme":
                if _is_theme_tentative(sc.theme, sc.tint):
                    return THEME_TENTATIVE_KEY
                if sc.theme == 0 and sc.tint and sc.tint < 0:
                    return THEME_WEEKEND_KEY
            elif sc.type == "indexed":
                if sc.indexed not in (15, 64):
                    return "#FFFFFF"
        return "NONE"

    if not hasattr(fill, "fgColor"):
        return "NONE"
    fg = fill.fgColor
    if fg is None:
        return "NONE"

    if fg.type == "rgb":
        rgb_str = str(fg.rgb)
        if rgb_str and len(rgb_str) >= 6:
            return f"#{rgb_str[-6:].upper()}"
        return "NONE"
    if fg.type == "theme":
        if _is_theme_tentative(fg.theme, fg.tint):
            return THEME_TENTATIVE_KEY
        if fg.theme == 0 and fg.tint and fg.tint < 0:
            return THEME_WEEKEND_KEY
        if fg.theme == 0 and (fg.tint is None or fg.tint == 0):
            return THEME_BLANK_KEY
        return "NONE"
    if fg.type == "indexed":
        if fg.indexed == 64:
            return "NONE"
        if fg.indexed == 15:
            return "#FFFFFF"
        return "NONE"
    return "NONE"


def get_cell_text(cell) -> str:
    val = cell.value
    if val is None:
        return ""
    return str(val).strip()


def split_project_refs(text: str) -> list[str]:
    """按 '/' 最多拆成两段；超过两段只取前两段。无分隔则单段。"""
    if not text or not str(text).strip():
        return []
    parts = [p.strip() for p in str(text).split("/") if p.strip()]
    if not parts:
        return []
    if len(parts) == 1:
        return parts
    return parts[:2]


def is_half_npt(text: str) -> bool:
    return "0.5" in (text or "")


def classify_cell(color_key: str, text: str) -> dict:
    result = {
        "occupancy_type": "",
        "day_type": "workday",
        "occupancy_ref": "",
        "is_bookable": False,
        "is_empty": False,
    }
    text_upper = text.upper().strip() if text else ""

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

    if color_key == THEME_BLANK_KEY:
        result["is_empty"] = True
        result["day_type"] = "workday"
        result["is_bookable"] = IS_BOOKABLE_MAP.get("", True)
        return result

    if color_key in COLOR_TO_TYPE_MAP:
        occ_type = COLOR_TO_TYPE_MAP[color_key]
        if color_key == "#FF0000":
            occ_type = "leave"
        result["occupancy_type"] = occ_type
        result["day_type"] = "workday"
        result["occupancy_ref"] = (text or "").strip()
        result["is_bookable"] = IS_BOOKABLE_MAP.get(occ_type, False)
        return result

    if color_key in ("NONE", "#FFFFFF"):
        result["is_empty"] = True
        result["day_type"] = "workday"
        result["is_bookable"] = IS_BOOKABLE_MAP.get("", True)
        return result

    result["is_empty"] = True
    return result


def build_merged_cell_map(ws) -> dict:
    merged_map = {}
    for merged_range in ws.merged_cells.ranges:
        for r in range(merged_range.min_row, merged_range.max_row + 1):
            for c in range(merged_range.min_col, merged_range.max_col + 1):
                merged_map[(r, c)] = (merged_range.min_row, merged_range.min_col)
    return merged_map


def get_effective_cell(ws, row_idx, col_idx, merged_map):
    anchor = merged_map.get((row_idx, col_idx))
    if anchor is not None:
        return ws.cell(row=anchor[0], column=anchor[1])
    return ws.cell(row=row_idx, column=col_idx)


def parse_date_headers(ws, max_col):
    date_cols = []
    for col_idx in range(DATE_START_COL, max_col + 1):
        cell_val = ws.cell(row=HEADER_ROW, column=col_idx).value
        if cell_val is None:
            continue
        if isinstance(cell_val, datetime):
            date_cols.append((col_idx, cell_val.date()))
            continue
        if isinstance(cell_val, date):
            date_cols.append((col_idx, cell_val))
            continue
        try:
            parsed = datetime.strptime(str(cell_val)[:10], "%Y-%m-%d").date()
            date_cols.append((col_idx, parsed))
        except (ValueError, TypeError):
            continue
    return date_cols


def _base_record(
    *,
    office: str,
    staff_name: str,
    staff_no: str,
    work_date: date,
    day_type: str,
    occupancy_type: str,
    occupancy_ref: str,
    allocation_pct,
    is_bookable: bool,
) -> dict:
    return {
        "staff_name": staff_name,
        "StaffNo": staff_no,
        "work_date": work_date.strftime("%Y/%m/%d"),
        "day_type": day_type,
        "occupancy_type": occupancy_type,
        "occupancy_ref": occupancy_ref,
        "Opp_code": "",
        "allocation_pct": allocation_pct if allocation_pct is not None else "",
        "is_bookable": bool(is_bookable),
        "last_updated": "",
        "office": office,
    }


def expand_day_records(
    *,
    office: str,
    staff_name: str,
    staff_no: str,
    work_date: date,
    info: dict,
    last_projects: list[dict],
) -> tuple[list[dict], list[dict]]:
    """
    将单日 classify 结果展开为 1~N 行。
    返回 (rows, new_last_projects)。
    last_projects: [{"occupancy_type", "occupancy_ref"}, ...] 上一段非空项目（1~2）。
    """
    rows: list[dict] = []

    if info.get("is_empty"):
        rows.append(_base_record(
            office=office, staff_name=staff_name, staff_no=staff_no,
            work_date=work_date, day_type=info["day_type"],
            occupancy_type="", occupancy_ref="",
            allocation_pct=None, is_bookable=True,
        ))
        return rows, last_projects

    occ = (info.get("occupancy_type") or "").strip()
    ref = (info.get("occupancy_ref") or "").strip()
    day_type = info.get("day_type") or "workday"

    # 周末 / 假日
    if occ in ("weekend", "holiday"):
        rows.append(_base_record(
            office=office, staff_name=staff_name, staff_no=staff_no,
            work_date=work_date, day_type=day_type,
            occupancy_type=occ, occupancy_ref=ref,
            allocation_pct=None, is_bookable=False,
        ))
        return rows, last_projects

    # NPT：leave / training
    if occ in NPT_OCC:
        if is_half_npt(ref) and last_projects:
            # 半天 NPT + 上一段项目的第一项（保证恰好两行、各 50%）
            rows.append(_base_record(
                office=office, staff_name=staff_name, staff_no=staff_no,
                work_date=work_date, day_type=day_type,
                occupancy_type=occ, occupancy_ref=ref,
                allocation_pct=50, is_bookable=False,
            ))
            prev = last_projects[0]
            rows.append(_base_record(
                office=office, staff_name=staff_name, staff_no=staff_no,
                work_date=work_date, day_type="workday",
                occupancy_type=prev["occupancy_type"],
                occupancy_ref=prev["occupancy_ref"],
                allocation_pct=50, is_bookable=False,
            ))
        else:
            rows.append(_base_record(
                office=office, staff_name=staff_name, staff_no=staff_no,
                work_date=work_date, day_type=day_type,
                occupancy_type=occ, occupancy_ref=ref,
                allocation_pct=100, is_bookable=False,
            ))
        return rows, last_projects  # NPT 不更新 last_projects

    # 项目：confirmed / tentative
    if occ in PROJECT_OCC:
        parts = split_project_refs(ref)
        if not parts:
            parts = [ref] if ref else [""]
        pct = 50 if len(parts) == 2 else 100
        new_last: list[dict] = []
        for part in parts:
            rows.append(_base_record(
                office=office, staff_name=staff_name, staff_no=staff_no,
                work_date=work_date, day_type=day_type,
                occupancy_type=occ, occupancy_ref=part,
                allocation_pct=pct, is_bookable=False,
            ))
            new_last.append({"occupancy_type": occ, "occupancy_ref": part})
        return rows, new_last

    # 未知：当空白
    rows.append(_base_record(
        office=office, staff_name=staff_name, staff_no=staff_no,
        work_date=work_date, day_type=day_type,
        occupancy_type="", occupancy_ref="",
        allocation_pct=None, is_bookable=True,
    ))
    return rows, last_projects


def process_employee_row(ws, row_idx, date_cols, merged_map) -> list[dict]:
    office = ws.cell(row=row_idx, column=OFFICE_COL).value
    office = str(office).strip() if office else ""

    staff_name = ws.cell(row=row_idx, column=STAFF_NAME_COL).value
    staff_name = str(staff_name).strip() if staff_name else ""

    staff_no = normalize_staff_no(ws.cell(row=row_idx, column=STAFF_NO_COL).value)

    records: list[dict] = []
    last_projects: list[dict] = []
    prev_color = None
    current_block_text = ""

    for col_idx, work_date in date_cols:
        cell = get_effective_cell(ws, row_idx, col_idx, merged_map)
        color_key = get_cell_color(cell)
        raw_text = get_cell_text(cell)

        if color_key != prev_color:
            current_block_text = raw_text
            prev_color = color_key
        elif raw_text:
            current_block_text = raw_text

        info = classify_cell(color_key, current_block_text if current_block_text else raw_text)
        day_rows, last_projects = expand_day_records(
            office=office,
            staff_name=staff_name,
            staff_no=staff_no,
            work_date=work_date,
            info=info,
            last_projects=last_projects,
        )
        records.extend(day_rows)

    return records


def get_workbook_last_modified(wb, filepath: str) -> str:
    try:
        modified = wb.properties.modified
        if modified:
            if isinstance(modified, datetime):
                return modified.strftime("%Y-%m-%d %H:%M:%S")
            return str(modified)
    except (AttributeError, TypeError):
        pass
    try:
        return datetime.fromtimestamp(os.path.getmtime(filepath)).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, IOError):
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def process_workbook(filepath: str, sheet_name: str) -> list[dict]:
    wb = openpyxl.load_workbook(filepath, data_only=True)
    if sheet_name and sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
    else:
        ws = wb.active
        print(f"  警告: 未找到 sheet '{sheet_name}'，使用活动 sheet '{ws.title}'")

    print(f"  工作表: {ws.title}")
    print(f"  范围: {ws.dimensions} (行: {ws.max_row}, 列: {ws.max_column})")

    merged_map = build_merged_cell_map(ws)
    if merged_map:
        print(f"  识别到 {len(ws.merged_cells.ranges)} 个合并单元格区域")

    date_cols = parse_date_headers(ws, ws.max_column)
    if not date_cols:
        print("  错误: 未找到日期列，请检查表头行")
        wb.close()
        return []

    print(f"  识别到 {len(date_cols)} 个日期列: {date_cols[0][1]} ~ {date_cols[-1][1]}")
    last_updated = get_workbook_last_modified(wb, filepath)
    print(f"  文件最后修改时间: {last_updated}")

    all_records: list[dict] = []
    for row_idx in range(DATA_START_ROW, ws.max_row + 1):
        staff_no = normalize_staff_no(ws.cell(row=row_idx, column=STAFF_NO_COL).value)
        staff_name = ws.cell(row=row_idx, column=STAFF_NAME_COL).value
        # 跳过无工号且无姓名的分组标题行
        if not staff_no and not (staff_name and str(staff_name).strip()):
            continue

        row_records = process_employee_row(ws, row_idx, date_cols, merged_map)
        all_records.extend(row_records)

    for record in all_records:
        record["last_updated"] = last_updated

    wb.close()
    return all_records


def write_csv(records: list[dict], output_path: str) -> None:
    if not records:
        print("  警告: 无记录可写入")
        return
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)
    print(f"\n  输出: {output_path}")
    print(f"  总记录数: {len(records)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="将员工 Calendar Excel 转换为 Staff Calendar.csv")
    parser.add_argument("input", nargs="?", default=INPUT_FILE, help="输入 Excel")
    parser.add_argument("output", nargs="?", default=OUTPUT_FILE, help="输出 CSV")
    parser.add_argument("--sheet", nargs="?", default=SHEET_NAME, help="工作表名")
    args = parser.parse_args()

    print(f"\n{'=' * 60}")
    print("  Staff Calendar 转换器 v3")
    print(f"{'=' * 60}")
    print(f"  输入: {args.input}")
    print(f"  输出: {args.output}")
    print(f"  Sheet: {args.sheet}")
    print("  处理中...")

    records = process_workbook(args.input, args.sheet)
    if not records:
        print("\n  未生成任何记录")
        print(f"{'=' * 60}\n")
        return

    print("\n  --- 统计 ---")
    staff_set = {r["StaffNo"] for r in records if r["StaffNo"]}
    print(f"  员工数(有 StaffNo): {len(staff_set)}")

    type_count: dict[str, int] = {}
    pct_count: dict[str, int] = {}
    multi_day = 0
    # 按 StaffNo+date 计行数
    from collections import Counter
    day_rows = Counter((r["StaffNo"], r["work_date"]) for r in records if r["StaffNo"])
    multi_day = sum(1 for _, n in day_rows.items() if n > 1)

    for r in records:
        t = r["occupancy_type"] or "(空白)"
        type_count[t] = type_count.get(t, 0) + 1
        p = r["allocation_pct"] if r["allocation_pct"] != "" else "(空)"
        pct_count[str(p)] = pct_count.get(str(p), 0) + 1

    print("  类型分布:")
    for t, c in sorted(type_count.items()):
        print(f"    {t}: {c}")
    print("  allocation_pct 分布:")
    for p, c in sorted(pct_count.items(), key=lambda x: str(x[0])):
        print(f"    {p}: {c}")
    print(f"  同人同日多行天数: {multi_day}")

    write_csv(records, args.output)
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
