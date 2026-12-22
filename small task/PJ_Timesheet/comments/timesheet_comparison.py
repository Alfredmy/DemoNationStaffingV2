#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
计划工时 (Staffing calendar) vs 实计工时 (Timesheet) 核对。

后期换成 Streamlit 时，直接 import 本文件的 run_comparison() 即可：
    from timesheet_comparison import run_comparison

用法:
    python timesheet_comparison.py
    python timesheet_comparison.py --staffing data/xxx.xlsx --timesheet data/yyy.xlsx
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from copy import copy as copy_style
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
from openpyxl.styles import Border, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.calendar_comparison import process_workbook, write_csv  # noqa: E402

DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"

DEFAULT_STAFFING = DATA_DIR / "Staffing for 0810-0814 匿名.xlsx"
DEFAULT_TIMESHEET = DATA_DIR / "工时 匿名.xlsx"
DEFAULT_OUTPUT = OUTPUT_DIR / "timesheet_compare_result.xlsx"
DEFAULT_STAFFING_PLAN = OUTPUT_DIR / "staffing_plan.csv"
TEMPLATE_PATH = ROOT / "template.xlsx"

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
    主流程，供 CLI 和后续 Streamlit 调用。

    返回 dict: weekly / daily DataFrame 以及 output_path、meta。
    匹配以计划表 StaffNo 为基表，工时表只用于回填实际小时。
    """
    staffing_path = Path(staffing_path or DEFAULT_STAFFING)
    timesheet_path = Path(timesheet_path or DEFAULT_TIMESHEET)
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


def main() -> None:
    parser = argparse.ArgumentParser(description="核对 Staffing 计划工时与 Timesheet 实计工时")
    parser.add_argument("--staffing", default=str(DEFAULT_STAFFING), help="计划表 Excel 路径")
    parser.add_argument("--timesheet", default=str(DEFAULT_TIMESHEET), help="实计表 Excel 路径")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="输出 Excel 路径")
    args = parser.parse_args()
    run_comparison(args.staffing, args.timesheet, args.output, verbose=True)


if __name__ == "__main__":
    main()
