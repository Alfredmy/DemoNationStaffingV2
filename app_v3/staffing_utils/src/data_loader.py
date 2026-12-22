"""读取 0 Database 数据（Excel/CSV）。所有列名 strip 规范化。"""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

import pandas as pd

from . import config


def _strip_columns(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = [str(c).strip() for c in df.columns]
    return df


def _find_staff_list_xlsx() -> str:
    path = config.INPUT_DIR / config.STAFF_LIST_FILE
    if not path.exists():
        raise FileNotFoundError(f"未找到 Staff List 文件：{path}")
    return str(path)


def parse_date_series(s: pd.Series) -> pd.Series:
    """DD/MM/YYYY 字符串 -> datetime（Project List 等）。"""
    return pd.to_datetime(s, format=config.DATE_FMT, errors="coerce")


def parse_calendar_date_series(s: pd.Series) -> pd.Series:
    """Staff Calendar work_date：优先 YYYY/MM/DD，兼容 DD/MM/YYYY、YYYY-MM-DD。"""
    raw = s.copy()
    out = pd.to_datetime(raw, format=config.CALENDAR_DATE_FMT, errors="coerce")
    miss = out.isna() & raw.notna() & (raw.astype(str).str.strip() != "") & (raw.astype(str).str.lower() != "nat")
    if miss.any():
        out.loc[miss] = pd.to_datetime(raw.loc[miss], format="%d/%m/%Y", errors="coerce")
    miss = out.isna() & raw.notna() & (raw.astype(str).str.strip() != "") & (raw.astype(str).str.lower() != "nat")
    if miss.any():
        out.loc[miss] = pd.to_datetime(raw.loc[miss], format="%Y-%m-%d", errors="coerce")
    return out


@lru_cache(maxsize=1)
def _load_staff_workbook():
    path = _find_staff_list_xlsx()
    xl = pd.ExcelFile(path)
    sheets = {name: _strip_columns(pd.read_excel(xl, name)) for name in xl.sheet_names}
    return path, sheets


def clear_data_cache() -> None:
    _load_staff_workbook.cache_clear()
    load_all.cache_clear()
    _load_staff_calendar_cached.cache_clear()
    _load_project_list_cached.cache_clear()
    try:
        from .recommend import clear_recommend_cache

        clear_recommend_cache()
    except Exception:  # noqa: BLE001
        pass
    try:
        import streamlit as st

        st.session_state.pop("tsns_cp_rec_cache", None)
    except Exception:  # noqa: BLE001
        pass


def load_staff_list() -> pd.DataFrame:
    _, sheets = _load_staff_workbook()
    df = sheets["Staff list"].copy()
    df.columns = [c.strip() for c in df.columns]
    # 规范字段名（去尾空格的列）
    rename = {}
    if "Staff" not in df.columns and "Staff " in df.columns:
        rename["Staff "] = "Staff"
    if "Grade" not in df.columns and "Grade " in df.columns:
        rename["Grade "] = "Grade"
    if rename:
        df = df.rename(columns=rename)
    df["Staff"] = df["Staff"].astype(str).str.strip()
    df["Chinese"] = df["Chinese"].astype(str).str.strip()
    df["StaffNo"] = df["StaffNo"].map(normalize_staff_no)
    df["Grade"] = df["Grade"].astype(str).str.strip()
    df["Location"] = df["Location"].astype(str).str.strip()
    df["CN_HK"] = df["CN_HK"].astype(str).str.strip()
    # Status 缺失时补全为 active（勿用 df.get 默认字符串，否则无 .astype）
    if "Status" not in df.columns:
        df["Status"] = "active"
    df["Status"] = df["Status"].astype(str).str.strip().str.lower()
    return df


def active_staff() -> pd.DataFrame:
    df = load_staff_list()
    return df[df["Status"] != "inactive"].reset_index(drop=True)


def load_project_experience() -> pd.DataFrame:
    _, sheets = _load_staff_workbook()
    df = sheets["Project"].copy()
    df.columns = [c.strip() for c in df.columns]
    rename = {}
    if "Engagement name" not in df.columns and "Engagement name " in df.columns:
        rename["Engagement name "] = "Engagement name"
    if "EM" not in df.columns and "EM " in df.columns:
        rename["EM "] = "EM"
    if "Sector" not in df.columns and "Sector " in df.columns:
        rename["Sector "] = "Sector"
    if rename:
        df = df.rename(columns=rename)
    df["StaffNo"] = df["StaffNo"].map(normalize_staff_no)
    df["Staff"] = df["Staff"].astype(str).str.strip()
    for c in ["Project_direction", "Client_type", "Sector", "EP", "EM"]:
        if c in df.columns:
            df[c] = df[c].astype(str).str.strip().replace({"nan": None, "": None})
    return df


def load_charge_rate() -> pd.DataFrame:
    _, sheets = _load_staff_workbook()
    df = sheets["Charge rate"].copy()
    df.columns = [c.strip() for c in df.columns]
    rename = {}
    if "Hourly standard" not in df.columns and "Hourly standard " in df.columns:
        rename["Hourly standard "] = "Hourly standard"
    if rename:
        df = df.rename(columns=rename)
    df["Grade"] = df["Grade"].astype(str).str.strip()
    df["CN_HK"] = df["CN_HK"].astype(str).str.strip()
    df["Currency"] = df["Currency"].astype(str).str.strip()
    return df


def load_sector_list() -> pd.DataFrame:
    _, sheets = _load_staff_workbook()
    df = sheets["Sector list"].copy()
    df.columns = [c.strip() for c in df.columns]
    if "Sector" not in df.columns and "Sector " in df.columns:
        df = df.rename(columns={"Sector ": "Sector"})
    return df


def normalize_opp_code(x):
    """统一 Opp_code 为字符串：397.0 / '397' / 397 → '397'；字母数字原样保留。"""
    if x is None or (isinstance(x, float) and pd.isna(x)) or pd.isna(x):
        return pd.NA
    s = str(x).strip()
    if not s or s.lower() == "nan":
        return pd.NA
    try:
        f = float(s)
        if f == int(f):
            return str(int(f))
    except ValueError:
        pass
    return s


def normalize_staff_no(x) -> str:
    """统一 StaffNo 为字符串：80675896 / 80675896.0 / '80675896' → '80675896'。

    真实工号常为纯数字，Excel/CSV 会读成 int64/float64；测试环境多为 SHOFS* 字符串。
    全链路必须同为 str，否则 merge 报 int64 vs str。
    """
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return ""
    try:
        if pd.isna(x):
            return ""
    except (TypeError, ValueError):
        pass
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


@lru_cache(maxsize=1)
def _load_project_list_cached() -> pd.DataFrame:
    path = config.INPUT_DIR / "Project List.xlsx"
    df = _strip_columns(pd.read_excel(path))

    if "Opp_code" not in df.columns:
        df["Opp_code"] = pd.NA
    df["Opp_code"] = df["Opp_code"].map(normalize_opp_code)
    for c in ["project_begin", "project_end"]:
        df[c] = parse_date_series(df[c])
    df["EP"] = df["EP"].astype(str).str.strip()
    df["EM"] = df["EM"].astype(str).str.strip()
    return df


def load_project_list() -> pd.DataFrame:
    """返回 Project List 副本（内部有缓存；写回前请基于副本修改）。"""
    return _load_project_list_cached().copy()


@lru_cache(maxsize=1)
def _load_staff_calendar_cached() -> pd.DataFrame:
    path = config.INPUT_DIR / "Staff Calendar.csv"
    df = _strip_columns(pd.read_csv(path))
    df["StaffNo"] = df["StaffNo"].map(normalize_staff_no)
    df["staff_name"] = df["staff_name"].astype(str).str.strip()
    df["work_date"] = parse_calendar_date_series(df["work_date"])
    for c in ["day_type", "occupancy_type", "occupancy_ref"]:
        df[c] = df[c].astype(str).str.strip().replace({"nan": None, "": None})
    df["Opp_code"] = df["Opp_code"].map(normalize_opp_code)
    if "allocation_pct" not in df.columns:
        df["allocation_pct"] = pd.NA
    else:
        df["allocation_pct"] = pd.to_numeric(df["allocation_pct"], errors="coerce")
    if "is_bookable" in df.columns:
        df["is_bookable"] = df["is_bookable"].astype(bool)
    else:
        df["is_bookable"] = True
    return df


def load_staff_calendar() -> pd.DataFrame:
    """返回日历副本（内部有缓存；写回前请基于副本修改）。"""
    return _load_staff_calendar_cached().copy()


@lru_cache(maxsize=1)
def load_all():
    return {
        "staff": load_staff_list(),
        "experience": load_project_experience(),
        "charge_rate": load_charge_rate(),
        "sector_list": load_sector_list(),
        "project_list": load_project_list(),
        "calendar": load_staff_calendar(),
    }


def staff_display_name(row: pd.Series) -> str:
    """Sarah Thompson / 李娜（SHOFS2）。"""
    cn = row.get("Chinese", "") or ""
    no = row.get("StaffNo", "") or ""
    return f"{row['Staff']} / {cn}（{no}）" if cn and cn != "nan" else f"{row['Staff']}（{no}）"


def search_staff(query: str, pool: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """中英文 OR 模糊匹配。"""
    pool = pool if pool is not None else active_staff()
    q = (query or "").strip().lower()
    if not q:
        return pool
    mask = (
        pool["Staff"].str.lower().str.contains(q, na=False)
        | pool["Chinese"].str.lower().str.contains(q, na=False)
        | pool["StaffNo"].str.lower().str.contains(q, na=False)
    )
    return pool[mask].reset_index(drop=True)
