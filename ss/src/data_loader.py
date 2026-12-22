"""从 0 Input 加载五张业务表，并规范化列名。"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

import pandas as pd

from .config import INPUT_DIR, DATE_FMT_DISPLAY


def _strip_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    return df


def _find_staff_list_xlsx() -> Path:
    matches = list(INPUT_DIR.glob("Staff List updated*.xlsx"))
    if not matches:
        raise FileNotFoundError(f"未找到 Staff List updated*.xlsx于 {INPUT_DIR}")
    return matches[0]


def parse_date_series(s: pd.Series) -> pd.Series:
    """解析 DD/MM/YYYY 或已是 datetime 的列。"""
    if pd.api.types.is_datetime64_any_dtype(s):
        return pd.to_datetime(s)
    return pd.to_datetime(s, dayfirst=True, errors="coerce")


@lru_cache(maxsize=1)
def _load_staff_workbook() -> dict[str, pd.DataFrame]:
    path = _find_staff_list_xlsx()
    xl = pd.ExcelFile(path)
    out = {}
    for name in xl.sheet_names:
        out[name.strip()] = _strip_columns(pd.read_excel(path, sheet_name=name))
    return out


def clear_data_cache() -> None:
    _load_staff_workbook.cache_clear()
    load_all.cache_clear()


def load_staff_list() -> pd.DataFrame:
    df = _load_staff_workbook()["Staff list"].copy()
    # 统一关键列
    rename = {}
    for c in df.columns:
        key = c.strip()
        if key.lower() == "staff":
            rename[c] = "Staff"
        elif key.lower() == "grade":
            rename[c] = "Grade"
        elif key.lower() == "status":
            rename[c] = "Status"
    df = df.rename(columns=rename)
    df["StaffNo"] = df["StaffNo"].astype(str).str.strip()
    if "Status" in df.columns:
        df["Status"] = df["Status"].astype(str).str.strip()
    return df


def active_staff(staff_list: pd.DataFrame) -> pd.DataFrame:
    """排除 Status=inactive 的离职员工（question.md Q7）。无 Status 列则全保留。"""
    df = staff_list.copy()
    if "Status" not in df.columns:
        return df
    status = df["Status"].astype(str).str.strip().str.lower()
    return df.loc[status != "inactive"].copy()


def load_project_experience() -> pd.DataFrame:
    df = _load_staff_workbook()["Project"].copy()
    rename_map = {
        "Engagement name": "Engagement_name",
        "Engagement name ": "Engagement_name",
        "EM": "EM",
        "Sector": "Sector",
    }
    # strip already done; fix engagement name
    cols = {c: c.strip() for c in df.columns}
    df = df.rename(columns=cols)
    if "Engagement name" in df.columns:
        df = df.rename(columns={"Engagement name": "Engagement_name"})
    if "Sector" in df.columns:
        pass
    df["StaffNo"] = df["StaffNo"].astype(str).str.strip()
    if "Opp_code" in df.columns:
        df["Opp_code"] = df["Opp_code"].apply(lambda x: str(int(x)) if pd.notna(x) and str(x).replace(".0", "").isdigit() else (str(x).strip() if pd.notna(x) else x))
    return df


def load_charge_rate() -> pd.DataFrame:
    df = _load_staff_workbook()["Charge rate"].copy()
    cols = {c: c.strip() for c in df.columns}
    df = df.rename(columns=cols)
    if "Hourly standard" in df.columns:
        df = df.rename(columns={"Hourly standard": "Hourly_standard"})
    df["Grade"] = df["Grade"].astype(str).str.strip()
    df["CN_HK"] = df["CN_HK"].astype(str).str.strip()
    return df


def load_project_list() -> pd.DataFrame:
    path = INPUT_DIR / "Project List.xlsx"
    df = _strip_columns(pd.read_excel(path, sheet_name=0))
    if "Opp_code" in df.columns:
        df["Opp_code"] = df["Opp_code"].apply(
            lambda x: str(int(x)) if pd.notna(x) and float(x) == int(float(x)) else str(x).strip()
            if pd.notna(x)
            else x
        )
    for col in ("project_begin", "project_end"):
        if col in df.columns:
            df[col] = parse_date_series(df[col])
    return df


def load_staff_calendar() -> pd.DataFrame:
    path = INPUT_DIR / "Staff Calendar.csv"
    df = _strip_columns(pd.read_csv(path))
    if "StaffNo" in df.columns:
        df["StaffNo"] = df["StaffNo"].astype(str).str.strip()
    elif "staffNo" in df.columns:
        df = df.rename(columns={"staffNo": "StaffNo"})
        df["StaffNo"] = df["StaffNo"].astype(str).str.strip()
    df["work_date"] = parse_date_series(df["work_date"])
    # normalize bool
    if "is_bookable" in df.columns:
        df["is_bookable"] = df["is_bookable"].astype(str).str.upper().map(
            {"TRUE": True, "FALSE": False, "1": True, "0": False}
        ).fillna(df["is_bookable"])
        if df["is_bookable"].dtype != bool:
            df["is_bookable"] = df["is_bookable"].astype(bool)
    return df


def load_sector_list() -> pd.DataFrame:
    wb = _load_staff_workbook()
    if "Sector list" in wb:
        return wb["Sector list"].copy()
    return pd.DataFrame(columns=["Sector", "Type"])


@lru_cache(maxsize=1)
def load_all() -> dict[str, pd.DataFrame]:
    """一次性加载；调用 clear_data_cache() 后可刷新。"""
    return {
        "staff_list": load_staff_list(),
        "project_experience": load_project_experience(),
        "charge_rate": load_charge_rate(),
        "project_list": load_project_list(),
        "staff_calendar": load_staff_calendar(),
        "sector_list": load_sector_list(),
    }


def staff_display_name(row: pd.Series) -> str:
    en = str(row.get("Staff", "")).strip()
    zh = str(row.get("Chinese", "")).strip()
    no = str(row.get("StaffNo", "")).strip()
    if zh and zh != "nan":
        return f"{en} / {zh} ({no})"
    return f"{en} ({no})"
