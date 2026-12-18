"""数据导出（只读备份）。

SQLite：从 staffing.db SELECT 后序列化为 Staff List.xlsx / Staff Calendar.csv /
Project List.xlsx（及 zip）。Excel 后端：仍读 0 Database 原文件。
不经 write_gateway。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from typing import Optional
from zipfile import ZIP_DEFLATED, ZipFile

import pandas as pd

from . import config
from .data_loader import (
    load_project_list_fresh,
    load_staff_calendar,
    load_staff_list,
    normalize_opp_code,
)
from .data_writer import _fmt_calendar_date, _fmt_date

# 逻辑名 → 下载文件名（对外保持旧名）
EXPORT_TARGETS: dict[str, str] = {
    "staff_list": config.STAFF_LIST_FILE,
    "calendar": "Staff Calendar.csv",
    "project_list": "Project List.xlsx",
}

EXPORT_LABELS: dict[str, str] = {
    "staff_list": "Staff List",
    "calendar": "Staff Calendar",
    "project_list": "Project List",
}


@dataclass(frozen=True)
class ExportTargetInfo:
    key: str
    label: str
    filename: str
    path: Path
    exists: bool
    size: int
    mtime: Optional[datetime]
    row_hint: Optional[int]
    fmt: str  # xlsx | csv
    source: str  # sqlite | file


def _fmt_of(filename: str) -> str:
    return "csv" if filename.lower().endswith(".csv") else "xlsx"


def _path_for(key: str) -> Path:
    if key not in EXPORT_TARGETS:
        raise KeyError(f"未知导出目标：{key}")
    return config.INPUT_DIR / EXPORT_TARGETS[key]


def _sqlite_available() -> bool:
    return config.DB_BACKEND == "sqlite" and Path(config.DATABASE_PATH).exists()


def _table_row_count(table: str) -> Optional[int]:
    if not _sqlite_available():
        return None
    try:
        from .db import connect

        c = connect(check_schema=True)
        try:
            row = c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
            return int(row[0]) if row else 0
        finally:
            c.close()
    except Exception:
        return None


def _load_frame(key: str) -> pd.DataFrame:
    if key == "staff_list":
        return load_staff_list()
    if key == "calendar":
        if config.DB_BACKEND == "sqlite":
            from .sqlite_store import load_staff_calendar_df

            return load_staff_calendar_df()
        return load_staff_calendar()
    if key == "project_list":
        return load_project_list_fresh()
    raise KeyError(f"未知导出目标：{key}")


def _prepare_staff_list_df(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in ("Plan_join_date", "Plan_leave_date"):
        if col in out.columns:
            out[col] = out[col].map(
                lambda v: _fmt_date(v) if v is not None and not (isinstance(v, float) and pd.isna(v)) else ""
            )
    return out


def _prepare_project_list_df(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if "Opp_code" in out.columns:
        out["Opp_code"] = out["Opp_code"].map(normalize_opp_code)
    for col in ("project_begin", "project_end", "actual_end_date"):
        if col in out.columns:
            out[col] = out[col].map(
                lambda v: _fmt_date(v) if v is not None and not (isinstance(v, float) and pd.isna(v)) else ""
            )
    return out


def _prepare_calendar_df(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if "work_date" in out.columns:
        out["work_date"] = out["work_date"].map(_fmt_calendar_date)
    if "Opp_code" in out.columns:
        out["Opp_code"] = out["Opp_code"].map(
            lambda v: "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(normalize_opp_code(v) or "")
        )
    return out


def _xlsx_bytes(df: pd.DataFrame, sheet_name: str) -> bytes:
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, sheet_name=sheet_name, index=False)
    return buf.getvalue()


def _csv_bytes(df: pd.DataFrame) -> bytes:
    buf = BytesIO()
    df.to_csv(buf, index=False, encoding="utf-8-sig")
    return buf.getvalue()


def build_export_bytes(key: str) -> bytes:
    """生成单表导出 bytes（sqlite 从库序列化；excel 优先读原文件）。"""
    if key not in EXPORT_TARGETS:
        raise KeyError(f"未知导出目标：{key}")

    # Excel 后端：有原文件则原样；否则从 loader 生成
    if config.DB_BACKEND != "sqlite":
        path = _path_for(key)
        if path.exists():
            return path.read_bytes()

    df = _load_frame(key)
    if key == "staff_list":
        return _xlsx_bytes(_prepare_staff_list_df(df), "Staff list")
    if key == "project_list":
        return _xlsx_bytes(_prepare_project_list_df(df), "Project List")
    if key == "calendar":
        return _csv_bytes(_prepare_calendar_df(df))
    raise KeyError(f"未知导出目标：{key}")


def list_export_targets() -> list[ExportTargetInfo]:
    out: list[ExportTargetInfo] = []
    if _sqlite_available():
        db_path = Path(config.DATABASE_PATH)
        mtime = datetime.fromtimestamp(db_path.stat().st_mtime)
        table_by_key = {
            "staff_list": "staff_list",
            "calendar": "staff_calendar",
            "project_list": "project_list",
        }
        for key, filename in EXPORT_TARGETS.items():
            rows = _table_row_count(table_by_key[key])
            out.append(
                ExportTargetInfo(
                    key=key,
                    label=EXPORT_LABELS[key],
                    filename=filename,
                    path=db_path,
                    exists=True,
                    size=0,  # 序列化后才有体积；页面用行数提示
                    mtime=mtime,
                    row_hint=rows,
                    fmt=_fmt_of(filename),
                    source="sqlite",
                )
            )
        return out

    for key, filename in EXPORT_TARGETS.items():
        path = config.INPUT_DIR / filename
        exists = path.exists()
        size = int(path.stat().st_size) if exists else 0
        mtime = datetime.fromtimestamp(path.stat().st_mtime) if exists else None
        row_hint = None
        if exists:
            try:
                if key == "staff_list":
                    row_hint = int(len(load_staff_list()))
                elif key == "calendar":
                    with path.open("rb") as f:
                        n = sum(1 for _ in f)
                    row_hint = max(n - 1, 0)
                elif key == "project_list":
                    row_hint = int(len(load_project_list_fresh()))
            except Exception:
                row_hint = None
        out.append(
            ExportTargetInfo(
                key=key,
                label=EXPORT_LABELS[key],
                filename=filename,
                path=path,
                exists=exists,
                size=size,
                mtime=mtime,
                row_hint=row_hint,
                fmt=_fmt_of(filename),
                source="file",
            )
        )
    return out


def read_file_bytes(key: str) -> bytes:
    """兼容旧名：返回可下载 bytes。"""
    return build_export_bytes(key)


def build_database_zip() -> tuple[bytes, str]:
    """打包三核心导出物。返回 (zip_bytes, suggested_filename)。"""
    buf = BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as zf:
        for key, filename in EXPORT_TARGETS.items():
            zf.writestr(filename, build_export_bytes(key))
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    return buf.getvalue(), f"database_{stamp}.zip"


def preview_frame(key: str, n: int = 20) -> pd.DataFrame:
    """头 n 行预览；日历在 sqlite 下用 LIMIT，避免全表进内存。"""
    n = max(1, int(n))
    if key == "calendar" and config.DB_BACKEND == "sqlite":
        from .db import connect
        from .sqlite_store import _CAL_EMPTY_COLS, _normalize_staff_calendar_df

        cols_sql = ", ".join(_CAL_EMPTY_COLS)
        c = connect(check_schema=True)
        try:
            raw = pd.read_sql_query(
                f"SELECT {cols_sql} FROM staff_calendar LIMIT ?",
                c,
                params=[n],
            )
        finally:
            c.close()
        return _normalize_staff_calendar_df(raw)

    df = _load_frame(key)
    if df is None or df.empty:
        return pd.DataFrame()
    return df.head(n).copy()


def mime_for(key: str) -> str:
    fmt = _fmt_of(EXPORT_TARGETS[key])
    if fmt == "csv":
        return "text/csv"
    return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def human_size(n: int) -> str:
    if n <= 0:
        return "—"
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"
