"""SQLite ↔ DataFrame 读写（D1）。对外列名/类型尽量与现 Excel loader 一致。"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Iterable

import pandas as pd

import sqlite3

from . import config
from .db import connect, replace_table, write_transaction


def _is_na(v: Any) -> bool:
    if v is None:
        return True
    try:
        if pd.isna(v):
            return True
    except (TypeError, ValueError):
        pass
    return False


def to_iso_date(v: Any) -> str | None:
    if _is_na(v):
        return None
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, pd.Timestamp):
        if pd.isna(v):
            return None
        return v.strftime("%Y-%m-%d")
    ts = pd.to_datetime(v, errors="coerce", dayfirst=True)
    if pd.isna(ts):
        # try ISO / slash already
        ts = pd.to_datetime(str(v).strip(), errors="coerce")
    if pd.isna(ts):
        return None
    return ts.strftime("%Y-%m-%d")


def _empty_to_none(v: Any) -> Any:
    if _is_na(v):
        return None
    if isinstance(v, str):
        s = v.strip()
        if s == "" or s.lower() in ("nan", "none", "<na>"):
            return None
        return s
    return v


def _txt_or_empty(v: Any) -> Any:
    """schema 文本列 NOT NULL DEFAULT '' — NA 一律落 ''，勿 NULL。"""
    if _is_na(v):
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "<na>", "nat") else s


def _series_dates_to_datetime(s: pd.Series) -> pd.Series:
    from .data_loader import parse_calendar_date_series

    return parse_calendar_date_series(s)


def read_sql_df(
    table: str,
    *,
    path=None,
    conn: sqlite3.Connection | None = None,
) -> pd.DataFrame:
    if conn is not None:
        return pd.read_sql_query(f"SELECT * FROM {table}", conn)
    c = connect(path, check_schema=True)
    try:
        return pd.read_sql_query(f"SELECT * FROM {table}", c)
    finally:
        c.close()


# ----- loaders (normalize like Excel path) -----

def load_staff_list_df(*, conn: sqlite3.Connection | None = None) -> pd.DataFrame:
    from .data_loader import derive_cn_hk, normalize_staff_no

    df = read_sql_df("staff_list", conn=conn)
    if df.empty:
        return df
    df["StaffNo"] = df["StaffNo"].map(normalize_staff_no)
    for c in ("Staff", "Chinese", "Grade", "Location", "Region", "Status", "CN_HK"):
        if c in df.columns:
            df[c] = df[c].astype(str).str.strip().replace({"None": "", "nan": ""})
    if "Status" in df.columns:
        df["Status"] = df["Status"].str.lower()
    if "Location" in df.columns:
        df["CN_HK"] = df["Location"].map(derive_cn_hk)
    for col in ("Plan_join_date", "Plan_leave_date"):
        if col in df.columns:
            df[col] = _series_dates_to_datetime(df[col])
    return df


def load_staff_list_by_nos_df(
    staff_nos: Iterable[str],
    *,
    conn: sqlite3.Connection | None = None,
) -> pd.DataFrame:
    """按工号列表读花名册（空列表→空表）。"""
    from .data_loader import normalize_staff_no

    nos = sorted({normalize_staff_no(x) for x in (staff_nos or []) if normalize_staff_no(x)})
    if not nos:
        return pd.DataFrame()
    own = conn is None
    c = conn if conn is not None else connect(check_schema=True)
    try:
        parts: list[pd.DataFrame] = []
        for i in range(0, len(nos), 400):
            chunk = nos[i : i + 400]
            ph = ", ".join("?" for _ in chunk)
            parts.append(
                pd.read_sql_query(
                    f"SELECT * FROM staff_list WHERE StaffNo IN ({ph})",
                    c,
                    params=chunk,
                )
            )
        raw = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    finally:
        if own:
            c.close()
    if raw.empty:
        return pd.DataFrame()
    # 走与全表相同的规范化
    tmp = raw
    # load_staff_list_df 期望从 read_sql；此处就地规范
    from .data_loader import derive_cn_hk

    df = tmp
    df["StaffNo"] = df["StaffNo"].map(normalize_staff_no)
    for cname in ("Staff", "Chinese", "Grade", "Location", "Region", "Status", "CN_HK"):
        if cname in df.columns:
            df[cname] = df[cname].astype(str).str.strip().replace({"None": "", "nan": ""})
    if "Status" in df.columns:
        df["Status"] = df["Status"].str.lower()
    if "Location" in df.columns:
        df["CN_HK"] = df["Location"].map(derive_cn_hk)
    for col in ("Plan_join_date", "Plan_leave_date"):
        if col in df.columns:
            df[col] = _series_dates_to_datetime(df[col])
    return df


def load_project_list_df(*, conn: sqlite3.Connection | None = None) -> pd.DataFrame:
    from .data_loader import normalize_opp_code, normalize_staff_no

    df = read_sql_df("project_list", conn=conn)
    if df.empty:
        return df
    df["Opp_code"] = df["Opp_code"].map(normalize_opp_code)
    for c in ("project_begin", "project_end", "actual_end_date"):
        if c in df.columns:
            # ISO in DB → datetime via calendar parser (handles YYYY-MM-DD)
            df[c] = _series_dates_to_datetime(df[c])
    for c in ("EP", "EM"):
        if c in df.columns:
            df[c] = df[c].astype(str).str.strip()
    for c in ("EP_StaffNo", "EM_StaffNo"):
        if c in df.columns:
            df[c] = df[c].map(normalize_staff_no)
    for c in ("created_by", "updated_by", "material_path", "status"):
        if c in df.columns:
            df[c] = df[c].astype(object).where(df[c].notna(), "")
    if "row_version" not in df.columns:
        df["row_version"] = 1
    else:
        df["row_version"] = pd.to_numeric(df["row_version"], errors="coerce").fillna(1).astype(int)
    return df


_CAL_EMPTY_COLS = [
    "staff_name", "StaffNo", "work_date", "day_type", "occupancy_type",
    "occupancy_ref", "Opp_code", "allocation_pct", "is_bookable",
    "last_updated", "office",
]


def _normalize_staff_calendar_df(df: pd.DataFrame) -> pd.DataFrame:
    from .data_loader import normalize_opp_code, normalize_staff_no

    if df is None or df.empty:
        return pd.DataFrame(columns=_CAL_EMPTY_COLS)
    out = df.copy()
    if "id" in out.columns:
        out = out.drop(columns=["id"])
    for c in _CAL_EMPTY_COLS:
        if c not in out.columns:
            out[c] = None
    out["StaffNo"] = out["StaffNo"].map(normalize_staff_no)
    out["staff_name"] = out["staff_name"].astype(str).str.strip()
    out["work_date"] = _series_dates_to_datetime(out["work_date"])
    for c in ["day_type", "occupancy_type", "occupancy_ref"]:
        out[c] = out[c].astype(object)
        out[c] = out[c].where(out[c].notna(), None)
        out[c] = out[c].apply(
            lambda x: None if x is None or str(x).strip().lower() in ("", "nan", "none")
            else str(x).strip()
        )
    out["Opp_code"] = out["Opp_code"].map(normalize_opp_code)
    out["allocation_pct"] = pd.to_numeric(out.get("allocation_pct"), errors="coerce")
    if "is_bookable" in out.columns:
        out["is_bookable"] = out["is_bookable"].fillna(1).astype(int).astype(bool)
    else:
        out["is_bookable"] = True
    if "office" not in out.columns:
        out["office"] = ""
    else:
        out["office"] = out["office"].fillna("").astype(str)
    return out[_CAL_EMPTY_COLS]


def load_staff_calendar_df(*, conn: sqlite3.Connection | None = None) -> pd.DataFrame:
    return _normalize_staff_calendar_df(read_sql_df("staff_calendar", conn=conn))


def load_staff_calendar_for_opp_df(
    opp_code: str,
    *,
    conn: sqlite3.Connection | None = None,
) -> pd.DataFrame:
    """某 Opp 的 confirmed/tentative 行（修改页草稿种子）。"""
    from .data_loader import normalize_opp_code

    key = normalize_opp_code(opp_code)
    key_s = "" if key is None else str(key).strip()
    if not key_s:
        return pd.DataFrame(columns=_CAL_EMPTY_COLS)
    cols_sql = ", ".join(_CAL_EMPTY_COLS)
    sql = (
        f"SELECT {cols_sql} FROM staff_calendar "
        f"WHERE Opp_code = ? AND lower(coalesce(occupancy_type,'')) IN ('confirmed','tentative')"
    )
    own = conn is None
    c = conn if conn is not None else connect(check_schema=True)
    try:
        raw = pd.read_sql_query(sql, c, params=[key_s])
    finally:
        if own:
            c.close()
    return _normalize_staff_calendar_df(raw)


def load_staff_calendar_slice_df(
    start,
    end,
    *,
    staff_nos: Iterable[str] | None = None,
    conn: sqlite3.Connection | None = None,
) -> pd.DataFrame:
    """按日期窗口 + 可选 StaffNo 列表从库切片读取（排班日历 2.2）。

    不走全表缓存；每次调用打库。staff_nos 空列表 → 空表；None → 窗口内全员。
    """
    from .data_loader import normalize_staff_no

    d0 = to_iso_date(start)
    d1 = to_iso_date(end)
    if not d0 or not d1:
        return pd.DataFrame(columns=_CAL_EMPTY_COLS)
    if d1 < d0:
        d0, d1 = d1, d0

    nos: list[str] | None
    if staff_nos is None:
        nos = None
    else:
        nos = sorted({normalize_staff_no(x) for x in staff_nos if normalize_staff_no(x)})
        if not nos:
            return pd.DataFrame(columns=_CAL_EMPTY_COLS)

    cols_sql = ", ".join(_CAL_EMPTY_COLS)
    base = (
        f"SELECT {cols_sql} FROM staff_calendar "
        f"WHERE work_date >= ? AND work_date <= ?"
    )
    params: list[Any] = [d0, d1]

    def _query(c: sqlite3.Connection, sql: str, p: list[Any]) -> pd.DataFrame:
        return pd.read_sql_query(sql, c, params=p)

    own = conn is None
    c = conn if conn is not None else connect(check_schema=True)
    try:
        if nos is None:
            raw = _query(c, base, params)
        elif len(nos) <= 400:
            ph = ", ".join("?" for _ in nos)
            raw = _query(c, f"{base} AND StaffNo IN ({ph})", params + nos)
        else:
            parts: list[pd.DataFrame] = []
            for i in range(0, len(nos), 400):
                chunk = nos[i : i + 400]
                ph = ", ".join("?" for _ in chunk)
                parts.append(_query(c, f"{base} AND StaffNo IN ({ph})", params + chunk))
            raw = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    finally:
        if own:
            c.close()

    return _normalize_staff_calendar_df(raw)


def staff_calendar_date_bounds(
    *,
    conn: sqlite3.Connection | None = None,
) -> tuple[date | None, date | None]:
    """全库日历 work_date 最小/最大（不读全表）。"""
    own = conn is None
    c = conn if conn is not None else connect(check_schema=True)
    try:
        row = c.execute(
            "SELECT MIN(work_date), MAX(work_date) FROM staff_calendar"
        ).fetchone()
    finally:
        if own:
            c.close()
    if not row:
        return None, None
    d0 = to_iso_date(row[0])
    d1 = to_iso_date(row[1])
    if not d0 or not d1:
        return None, None
    return (
        date.fromisoformat(d0),
        date.fromisoformat(d1),
    )


def staff_calendar_year_end_present(
    year: int,
    *,
    conn: sqlite3.Connection | None = None,
) -> bool:
    """是否存在目标年 12-31 任一日历行（不读全表）。"""
    own = conn is None
    c = conn if conn is not None else connect(check_schema=True)
    end = f"{int(year):04d}-12-31"
    try:
        row = c.execute(
            "SELECT 1 FROM staff_calendar WHERE work_date = ? LIMIT 1",
            (end,),
        ).fetchone()
    finally:
        if own:
            c.close()
    return row is not None


def staff_nos_present_in_calendar(
    *,
    conn: sqlite3.Connection | None = None,
) -> set[str]:
    """日历中出现过的 StaffNo 集合（DISTINCT，不读全表行）。"""
    from .data_loader import normalize_staff_no

    own = conn is None
    c = conn if conn is not None else connect(check_schema=True)
    try:
        rows = c.execute("SELECT DISTINCT StaffNo FROM staff_calendar").fetchall()
    finally:
        if own:
            c.close()
    out: set[str] = set()
    for (raw,) in rows or []:
        sn = normalize_staff_no(raw)
        if sn:
            out.add(sn)
    return out


def load_staff_calendar_for_staff_df(
    staff_no: str,
    *,
    conn: sqlite3.Connection | None = None,
) -> pd.DataFrame:
    """某人全部日历行（雇佣灰重画用）。"""
    from .data_loader import normalize_staff_no

    sn = normalize_staff_no(staff_no)
    if not sn:
        return pd.DataFrame(columns=_CAL_EMPTY_COLS)
    cols_sql = ", ".join(_CAL_EMPTY_COLS)
    own = conn is None
    c = conn if conn is not None else connect(check_schema=True)
    try:
        raw = pd.read_sql_query(
            f"SELECT {cols_sql} FROM staff_calendar WHERE StaffNo = ?",
            c,
            params=[sn],
        )
    finally:
        if own:
            c.close()
    return _normalize_staff_calendar_df(raw)


def load_project_experience_df(*, conn: sqlite3.Connection | None = None) -> pd.DataFrame:
    from .data_loader import normalize_opp_code, normalize_staff_no

    df = read_sql_df("project_experience", conn=conn)
    if "id" in df.columns:
        df = df.drop(columns=["id"])
    if df.empty:
        return df
    df["StaffNo"] = df["StaffNo"].map(normalize_staff_no)
    df["Opp_code"] = df["Opp_code"].map(normalize_opp_code)
    return df


def load_charge_rate_df() -> pd.DataFrame:
    return read_sql_df("charge_rate")


def load_sector_list_df() -> pd.DataFrame:
    return read_sql_df("sector_list")


def load_users_df() -> pd.DataFrame:
    df = read_sql_df("app_user")
    for c in ("account", "password", "role", "name", "staff_no"):
        if c not in df.columns:
            df[c] = ""
        df[c] = df[c].fillna("").astype(str).str.strip()
    return df.reset_index(drop=True)


# ----- savers -----

_STAFF_COLS = [
    "StaffNo", "Staff", "Chinese", "Grade", "Location", "Region",
    "Status", "CN_HK", "Plan_join_date", "Plan_leave_date",
]
_PL_COLS = [
    "Opp_code", "Engagement_Name", "EP", "EM", "EP_StaffNo", "EM_StaffNo",
    "Project_direction", "Client_type", "Sector", "project_begin", "project_end",
    "actual_end_date", "budget", "FRR", "occupancy_type", "status",
    "material_path", "created_by", "updated_by", "row_version",
]
_CAL_COLS = [
    "staff_name", "StaffNo", "work_date", "day_type", "occupancy_type",
    "occupancy_ref", "Opp_code", "allocation_pct", "is_bookable",
    "last_updated", "office",
]
_EXP_COLS = [
    "Staff", "StaffNo", "Project_Role", "Engagement name", "Opp_code",
    "EP", "EM", "Project_direction", "Client_type", "Sector",
]
_USER_COLS = ["account", "password", "role", "name", "staff_no"]
_OPLOG_COLS = list(config.OPERATION_LOG_COLUMNS)


def _row_values(df: pd.DataFrame, columns: list[str], converters: dict | None = None) -> list[tuple]:
    converters = converters or {}
    rows: list[tuple] = []
    for _, r in df.iterrows():
        vals = []
        for c in columns:
            v = r[c] if c in r.index else None
            if c in converters:
                v = converters[c](v)
            else:
                v = _empty_to_none(v)
            vals.append(v)
        rows.append(tuple(vals))
    return rows


def _replace_on_conn(
    conn: sqlite3.Connection | None,
    table: str,
    columns: list[str],
    rows: list[tuple],
) -> None:
    if conn is not None:
        replace_table(conn, table, columns, rows)
        return
    with write_transaction() as c:
        replace_table(c, table, columns, rows)


def _staff_list_row_tuples(df: pd.DataFrame) -> list[tuple]:
    from .data_loader import derive_cn_hk, normalize_staff_no

    out = df.copy()
    out["StaffNo"] = out["StaffNo"].map(normalize_staff_no)
    if "Location" in out.columns:
        out["CN_HK"] = out["Location"].map(derive_cn_hk)
    if "Status" in out.columns:
        out["Status"] = out["Status"].astype(str).str.strip().str.lower()
    for c in _STAFF_COLS:
        if c not in out.columns:
            out[c] = None if c.endswith("_date") else ""
    conv = {
        "Plan_join_date": to_iso_date,
        "Plan_leave_date": to_iso_date,
        **{c: _txt_or_empty for c in _STAFF_COLS if not c.endswith("_date")},
    }
    return _row_values(out, _STAFF_COLS, conv)


def save_staff_list_df(df: pd.DataFrame, *, conn: sqlite3.Connection | None = None) -> None:
    rows = _staff_list_row_tuples(df)
    _replace_on_conn(conn, "staff_list", _STAFF_COLS, rows)


def upsert_staff_list_df(df: pd.DataFrame, *, conn: sqlite3.Connection | None = None) -> int:
    """按 StaffNo 增量写入（INSERT OR REPLACE）；返回写入行数。"""
    from .data_loader import normalize_staff_no

    if df is None or df.empty:
        return 0
    out = df.copy()
    out["StaffNo"] = out["StaffNo"].map(normalize_staff_no)
    out = out[out["StaffNo"].astype(str).str.strip() != ""]
    if out.empty:
        return 0
    rows = _staff_list_row_tuples(out)
    cols_sql = ", ".join(_STAFF_COLS)
    placeholders = ", ".join("?" for _ in _STAFF_COLS)
    sql = f"INSERT OR REPLACE INTO staff_list ({cols_sql}) VALUES ({placeholders})"

    def _do(c: sqlite3.Connection) -> None:
        c.executemany(sql, rows)

    if conn is not None:
        _do(conn)
    else:
        with write_transaction() as c:
            _do(c)
    return len(rows)


def save_project_list_df(df: pd.DataFrame, *, conn: sqlite3.Connection | None = None) -> None:
    from .data_loader import normalize_opp_code, normalize_staff_no

    out = df.copy()
    out["Opp_code"] = out["Opp_code"].map(normalize_opp_code)
    for c in ("EP_StaffNo", "EM_StaffNo"):
        if c in out.columns:
            out[c] = out[c].map(normalize_staff_no)
    if "row_version" not in out.columns:
        out["row_version"] = 1
    out["row_version"] = pd.to_numeric(out["row_version"], errors="coerce").fillna(1).astype(int)
    for c in _PL_COLS:
        if c not in out.columns:
            out[c] = None if c in (
                "project_begin", "project_end", "actual_end_date", "budget", "FRR"
            ) else ""
    def _txt(v):
        if _is_na(v):
            return ""
        s = str(v).strip()
        return "" if s.lower() in ("nan", "none", "<na>") else s

    conv = {
        "project_begin": to_iso_date,
        "project_end": to_iso_date,
        "actual_end_date": to_iso_date,
        "budget": lambda v: None if _is_na(v) else float(v),
        "FRR": lambda v: None if _is_na(v) else float(v),
        "row_version": lambda v: int(v) if not _is_na(v) else 1,
        "Opp_code": _txt,
        "Engagement_Name": _txt,
        "EP": _txt,
        "EM": _txt,
        "EP_StaffNo": _txt,
        "EM_StaffNo": _txt,
        "Project_direction": _txt,
        "Client_type": _txt,
        "Sector": _txt,
        "occupancy_type": _txt,
        "status": _txt,
        "material_path": _txt,
        "created_by": _txt,
        "updated_by": _txt,
    }
    rows = _row_values(out, _PL_COLS, conv)
    _replace_on_conn(conn, "project_list", _PL_COLS, rows)


def _calendar_pct(v: Any) -> float | None:
    if _is_na(v):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _calendar_bookable(v: Any) -> int:
    if _is_na(v):
        return 1
    if isinstance(v, (bool, int, float)):
        return 1 if bool(v) else 0
    return 0 if str(v).strip().lower() in ("0", "false", "no") else 1


def _calendar_office(v: Any) -> str:
    # schema: office NOT NULL — 空串保留，勿落成 NULL
    if _is_na(v):
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "<na>") else s


def _calendar_insert_tuples(df: pd.DataFrame) -> list[tuple]:
    """DataFrame → staff_calendar INSERT 元组（跳过无 work_date 行）。"""
    from .data_loader import normalize_opp_code, normalize_staff_no

    out = df.copy() if df is not None else pd.DataFrame()
    if out.empty:
        return []
    if "office" not in out.columns:
        out["office"] = ""
    out["StaffNo"] = out["StaffNo"].map(normalize_staff_no)
    out["Opp_code"] = out["Opp_code"].map(normalize_opp_code)
    for c in _CAL_COLS:
        if c not in out.columns:
            out[c] = None
    conv = {
        "work_date": to_iso_date,
        "allocation_pct": _calendar_pct,
        "is_bookable": _calendar_bookable,
        "occupancy_type": _empty_to_none,
        "occupancy_ref": _empty_to_none,
        "Opp_code": _empty_to_none,
        "day_type": lambda v: (str(v).strip() if not _is_na(v) else "") or "",
        "office": _calendar_office,
        "staff_name": lambda v: (str(v).strip() if not _is_na(v) else "") or "",
        "last_updated": lambda v: (str(v).strip() if not _is_na(v) else "") or "",
    }
    rows: list[tuple] = []
    for t in _row_values(out, _CAL_COLS, conv):
        if t[2] is None:  # work_date
            continue
        rows.append(t)
    return rows


def save_staff_calendar_df(df: pd.DataFrame, *, conn: sqlite3.Connection | None = None) -> None:
    rows = _calendar_insert_tuples(df)
    _replace_on_conn(conn, "staff_calendar", _CAL_COLS, rows)


def replace_staff_calendar_days(
    staff_no: str,
    day_isos: Iterable[str],
    df: pd.DataFrame | None,
    *,
    conn: sqlite3.Connection | None = None,
) -> None:
    """按人+日期增量写：DELETE 这些日后 INSERT df（df 为空则只删）。

    用于 NPT 等非 Opp 合并场景；勿对全表调用。
    """
    from .data_loader import normalize_staff_no

    sn = normalize_staff_no(staff_no)
    days = sorted({str(d).strip() for d in (day_isos or []) if str(d).strip()})
    if not sn or not days:
        return
    rows = _calendar_insert_tuples(df if df is not None else pd.DataFrame())
    # 只保留该人、这些日的行，防止误写
    day_set = set(days)
    rows = [t for t in rows if t[1] == sn and t[2] in day_set]

    def _do(c: sqlite3.Connection) -> None:
        ph = ", ".join("?" for _ in days)
        c.execute(
            f"DELETE FROM staff_calendar WHERE StaffNo = ? AND work_date IN ({ph})",
            [sn, *days],
        )
        if rows:
            cols_sql = ", ".join(_CAL_COLS)
            placeholders = ", ".join("?" for _ in _CAL_COLS)
            c.executemany(
                f"INSERT INTO staff_calendar ({cols_sql}) VALUES ({placeholders})",
                rows,
            )

    if conn is not None:
        _do(conn)
        return
    with write_transaction() as c:
        _do(c)


def replace_staff_calendar_for_staff(
    staff_no: str,
    df: pd.DataFrame | None,
    *,
    conn: sqlite3.Connection | None = None,
) -> int:
    """整人增量：DELETE 该人全部日历行 → INSERT df（雇佣灰重画）。返回 INSERT 条数。"""
    from .data_loader import normalize_staff_no

    sn = normalize_staff_no(staff_no)
    if not sn:
        return 0
    rows = _calendar_insert_tuples(df if df is not None else pd.DataFrame())
    rows = [t for t in rows if t[1] == sn]

    def _do(c: sqlite3.Connection) -> None:
        c.execute("DELETE FROM staff_calendar WHERE StaffNo = ?", [sn])
        if rows:
            cols_sql = ", ".join(_CAL_COLS)
            placeholders = ", ".join("?" for _ in _CAL_COLS)
            c.executemany(
                f"INSERT INTO staff_calendar ({cols_sql}) VALUES ({placeholders})",
                rows,
            )

    if conn is not None:
        _do(conn)
    else:
        with write_transaction() as c:
            _do(c)
    return len(rows)


def replace_staff_calendar_day_keys(
    merged: pd.DataFrame | None,
    keys: Iterable[tuple[str, str]],
    *,
    conn: sqlite3.Connection | None = None,
) -> int:
    """按 (StaffNo, work_date) 键集增量落盘：DELETE 这些人日 → INSERT merged 中对应行。

    供 write_staffing_bundle 合并路径使用；返回写入行数（INSERT 条数）。
    keys 为空则 no-op。
    """
    from .data_loader import normalize_staff_no
    from collections import defaultdict

    key_set: set[tuple[str, str]] = set()
    by_staff: dict[str, list[str]] = defaultdict(list)
    for sn, d in keys or []:
        sno = normalize_staff_no(sn)
        iso = str(d or "").strip()
        if not sno or not iso:
            continue
        if (sno, iso) in key_set:
            continue
        key_set.add((sno, iso))
        by_staff[sno].append(iso)
    if not key_set:
        return 0

    # merged 中属于这些人日的完整行（可空：表示该人日被清空）
    patch = pd.DataFrame(columns=_CAL_COLS)
    if merged is not None and not merged.empty:
        tmp = merged.copy()
        if "office" not in tmp.columns:
            tmp["office"] = ""
        tmp["_sn"] = tmp["StaffNo"].map(normalize_staff_no)
        tmp["_d"] = tmp["work_date"].map(to_iso_date)
        mask = [
            (sn, d) in key_set
            for sn, d in zip(tmp["_sn"], tmp["_d"])
        ]
        patch = tmp.loc[mask].drop(columns=["_sn", "_d"], errors="ignore")

    rows = _calendar_insert_tuples(patch)
    # 再滤一次，防 convert 异常
    rows = [t for t in rows if (t[1], t[2]) in key_set]

    def _do(c: sqlite3.Connection) -> int:
        for sno, days in by_staff.items():
            days = sorted(set(days))
            ph = ", ".join("?" for _ in days)
            c.execute(
                f"DELETE FROM staff_calendar WHERE StaffNo = ? AND work_date IN ({ph})",
                [sno, *days],
            )
        if rows:
            cols_sql = ", ".join(_CAL_COLS)
            placeholders = ", ".join("?" for _ in _CAL_COLS)
            c.executemany(
                f"INSERT INTO staff_calendar ({cols_sql}) VALUES ({placeholders})",
                rows,
            )
        return len(rows)

    if conn is not None:
        return _do(conn)
    with write_transaction() as c:
        return _do(c)


def delete_staff_calendar_npt_days(
    staff_no: str,
    day_isos: Iterable[str],
    *,
    occ_types: Iterable[str] = ("leave", "training"),
    conn: sqlite3.Connection | None = None,
) -> int:
    """删除某人若干日上的 leave/training 行；返回删除行数。"""
    from .data_loader import normalize_staff_no

    sn = normalize_staff_no(staff_no)
    days = sorted({str(d).strip() for d in (day_isos or []) if str(d).strip()})
    occs = [str(o).strip().lower() for o in (occ_types or []) if str(o).strip()]
    if not sn or not days or not occs:
        return 0

    def _do(c: sqlite3.Connection) -> int:
        ph_d = ", ".join("?" for _ in days)
        ph_o = ", ".join("?" for _ in occs)
        cur = c.execute(
            f"DELETE FROM staff_calendar WHERE StaffNo = ? AND work_date IN ({ph_d}) "
            f"AND lower(coalesce(occupancy_type, '')) IN ({ph_o})",
            [sn, *days, *occs],
        )
        return int(cur.rowcount or 0)

    if conn is not None:
        return _do(conn)
    with write_transaction() as c:
        return _do(c)


def save_project_experience_df(df: pd.DataFrame, *, conn: sqlite3.Connection | None = None) -> None:
    from .data_loader import normalize_opp_code, normalize_staff_no

    out = df.copy()
    out.columns = [str(c).strip() for c in out.columns]
    if "Engagement name" not in out.columns and "Engagement_Name" in out.columns:
        out["Engagement name"] = out["Engagement_Name"]
    out["StaffNo"] = out["StaffNo"].map(normalize_staff_no)
    out["Opp_code"] = out["Opp_code"].map(normalize_opp_code)
    for c in _EXP_COLS:
        if c not in out.columns:
            out[c] = ""
    # NOT NULL 文本列：NA → ''
    conv = {c: _txt_or_empty for c in _EXP_COLS}
    rows = _row_values(out, _EXP_COLS, conv)
    _replace_on_conn(conn, "project_experience", _EXP_COLS, rows)


def save_users_df(df: pd.DataFrame, *, conn: sqlite3.Connection | None = None) -> None:
    out = df.copy()
    for c in _USER_COLS:
        if c not in out.columns:
            out[c] = ""
        out[c] = out[c].fillna("").astype(str).str.strip()
    rows = [tuple(r[c] for c in _USER_COLS) for _, r in out.iterrows()]
    _replace_on_conn(conn, "app_user", _USER_COLS, rows)


def append_operation_log_row(row: dict, *, conn: sqlite3.Connection | None = None) -> None:
    cols = _OPLOG_COLS
    vals = tuple(str(row.get(c, "") or "") for c in cols)
    placeholders = ", ".join("?" for _ in cols)
    col_sql = ", ".join(cols)
    sql = f"INSERT INTO operation_log ({col_sql}) VALUES ({placeholders})"
    if conn is not None:
        conn.execute(sql, vals)
        return
    with write_transaction() as c:
        c.execute(sql, vals)


def save_charge_rate_df(df: pd.DataFrame, *, conn: sqlite3.Connection | None = None) -> None:
    out = df.copy()
    cols = ["Grade", "Hourly standard", "CN_HK", "Currency"]
    for c in cols:
        if c not in out.columns:
            out[c] = "" if c != "Hourly standard" else 0
    rows = _row_values(
        out, cols,
        {
            "Hourly standard": lambda v: float(v) if not _is_na(v) else 0.0,
            **{c: _txt_or_empty for c in ("Grade", "CN_HK", "Currency")},
        },
    )
    _replace_on_conn(conn, "charge_rate", cols, rows)


def save_sector_list_df(df: pd.DataFrame, *, conn: sqlite3.Connection | None = None) -> None:
    out = df.copy()
    cols = ["Sector", "Type"]
    for c in cols:
        if c not in out.columns:
            out[c] = ""
    rows = _row_values(out, cols, {c: _txt_or_empty for c in cols})
    _replace_on_conn(conn, "sector_list", cols, rows)
