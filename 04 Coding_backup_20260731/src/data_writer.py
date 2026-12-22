"""写回 0 Input 文件。原型：原地覆盖，无并发锁。"""
from __future__ import annotations

from datetime import datetime

import pandas as pd

from . import config


def _fmt_date(d) -> str:
    if d is None or pd.isna(d):
        return ""
    if isinstance(d, datetime):
        return d.strftime(config.DATE_FMT)
    if isinstance(d, pd.Timestamp):
        return d.strftime(config.DATE_FMT)
    return str(d)


def now_stamp() -> str:
    return datetime.now().strftime(config.DATETIME_FMT)


def save_staff_calendar(df: pd.DataFrame) -> None:
    out = df.copy()
    if "work_date" in out.columns:
        out["work_date"] = out["work_date"].map(_fmt_date)
    if "last_updated" in out.columns:
        out["last_updated"] = out["last_updated"].map(lambda x: _fmt_date(x) if isinstance(x, datetime) else x)
    out.to_csv(config.INPUT_DIR / "Staff Calendar.csv", index=False, encoding="utf-8-sig")


def save_project_list(df: pd.DataFrame) -> None:
    out = df.copy()
    for c in ["project_begin", "project_end"]:
        if c in out.columns:
            out[c] = out[c].map(_fmt_date)
    out.to_excel(config.INPUT_DIR / "Project List.xlsx", index=False)


def save_project_experience(df: pd.DataFrame, path: str | None = None) -> None:
    # Project Experience 位于 Staff List 工作簿的 Project sheet
    from .data_loader import _find_staff_list_xlsx, _load_staff_workbook, clear_data_cache

    xlsx_path = path or _find_staff_list_xlsx()
    _, sheets = _load_staff_workbook()
    sheets["Project"] = df
    with pd.ExcelWriter(xlsx_path, engine="openpyxl", mode="w") as w:
        for name, frame in sheets.items():
            frame.to_excel(w, sheet_name=name, index=False)
    clear_data_cache()
