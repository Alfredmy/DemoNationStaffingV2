"""写回 0 Input（原地更新）。待 question.md Q3 最终确认。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from .config import DATE_FMT_DISPLAY, DATETIME_FMT, INPUT_DIR
from .data_loader import _find_staff_list_xlsx, clear_data_cache


def _fmt_date(d) -> str:
    if pd.isna(d):
        return ""
    ts = pd.to_datetime(d)
    return ts.strftime(DATE_FMT_DISPLAY)


def save_staff_calendar(df: pd.DataFrame) -> Path:
    path = INPUT_DIR / "Staff Calendar.csv"
    out = df.copy()
    if "work_date" in out.columns:
        out["work_date"] = out["work_date"].map(_fmt_date)
    if "last_updated" in out.columns:
        out["last_updated"] = out["last_updated"].apply(
            lambda x: x if isinstance(x, str) else (pd.to_datetime(x).strftime(DATETIME_FMT) if pd.notna(x) else "")
        )
    if "is_bookable" in out.columns:
        out["is_bookable"] = out["is_bookable"].map(lambda x: "TRUE" if bool(x) else "FALSE")
    out.to_csv(path, index=False)
    clear_data_cache()
    return path


def save_project_list(df: pd.DataFrame) -> Path:
    path = INPUT_DIR / "Project List.xlsx"
    out = df.copy()
    for col in ("project_begin", "project_end"):
        if col in out.columns:
            out[col] = out[col].map(_fmt_date)
    out.to_excel(path, index=False)
    clear_data_cache()
    return path


def save_project_experience(df: pd.DataFrame) -> Path:
    """写回 Staff List workbook 的 Project sheet，保留其他 sheet。"""
    path = _find_staff_list_xlsx()
    xl = pd.ExcelFile(path)
    sheets = {name: pd.read_excel(path, sheet_name=name) for name in xl.sheet_names}
    # 找到 Project sheet 原名
    proj_key = None
    for name in sheets:
        if name.strip().lower() == "project":
            proj_key = name
            break
    if proj_key is None:
        proj_key = "Project"
    sheets[proj_key] = df
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for name, sdf in sheets.items():
            sdf.to_excel(writer, sheet_name=name, index=False)
    clear_data_cache()
    return path


def now_stamp() -> str:
    return datetime.now().strftime(DATETIME_FMT)
