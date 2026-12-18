"""SQLite 连接工厂与 schema 校验（D1/D2）。

默认 journal_mode=DELETE（本机 3.49.1 避 WAL-reset）。
写事务一律显式 BEGIN IMMEDIATE；嵌套复用同一连接（D2 多表一单）。
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator

from . import config
from .write_errors import WriteConflictError

_active_write_conn: ContextVar[sqlite3.Connection | None] = ContextVar(
    "staffing_active_write_conn", default=None,
)


class DatabaseError(RuntimeError):
    """路径 / schema 问题：启动或 ETL 应直接展示给操作者。"""


def connect(path: Path | str | None = None, *, check_schema: bool = True) -> sqlite3.Connection:
    db_path = Path(path or config.DATABASE_PATH)
    if not db_path.is_file():
        raise DatabaseError(
            f"SQLite 库不存在：{db_path}\n"
            f"请先运行 tools/migrate_excel_to_sqlite.py，或检查 STAFFING_DATABASE_PATH。"
        )
    conn = sqlite3.connect(
        str(db_path),
        timeout=30.0,
        isolation_level=None,  # 手动管事务
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = OFF")
    # 开发/测试 3.49.1：DELETE；≥3.51.3 时可改为 WAL
    conn.execute("PRAGMA journal_mode = DELETE")
    if check_schema:
        require_schema(conn)
    return conn


def require_schema(conn: sqlite3.Connection, expected: int | None = None) -> int:
    expected = int(expected if expected is not None else config.EXPECTED_SCHEMA_VERSION)
    try:
        row = conn.execute(
            "SELECT MAX(version) AS v FROM schema_version"
        ).fetchone()
    except sqlite3.Error as e:
        raise DatabaseError(
            f"无法读取 schema_version（库可能损坏或不是本系统库）：{e}"
        ) from e
    ver = int(row["v"] or 0) if row is not None else 0
    if ver != expected:
        raise DatabaseError(
            f"数据库 schema 版本不匹配：库内={ver}，应用期望={expected}。\n"
            f"请使用匹配的 ETL/迁移，或更新应用后再打开。"
        )
    return ver


def init_schema(path: Path | str | None = None) -> Path:
    """对空路径执行 schema.sql（仅 ETL 建库用）。"""
    db_path = Path(path or config.DATABASE_PATH)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    sql = Path(config.SCHEMA_SQL_PATH).read_text(encoding="utf-8")
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(sql)
        conn.commit()
    finally:
        conn.close()
    return db_path


def get_active_write_conn() -> sqlite3.Connection | None:
    return _active_write_conn.get()


def _is_busy_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


@contextmanager
def write_transaction(path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """短写事务：BEGIN IMMEDIATE → yield → COMMIT；异常 ROLLBACK。

    嵌套调用复用外层连接（不二次 BEGIN），供多表一单 / save_* 同连接写。
    busy_timeout 仍拿不到锁 → WriteConflictError(BUSY)。
    """
    existing = _active_write_conn.get()
    if existing is not None:
        yield existing
        return

    conn = connect(path, check_schema=True)
    token = _active_write_conn.set(conn)
    try:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as e:
            if _is_busy_error(e):
                raise WriteConflictError(
                    WriteConflictError.BUSY,
                    "系统忙，请稍后重试",
                ) from e
            raise
        try:
            yield conn
            conn.execute("COMMIT")
        except WriteConflictError:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        except Exception as e:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            if isinstance(e, sqlite3.OperationalError) and _is_busy_error(e):
                raise WriteConflictError(
                    WriteConflictError.BUSY,
                    "系统忙，请稍后重试",
                ) from e
            raise
    finally:
        _active_write_conn.reset(token)
        conn.close()


@contextmanager
def write_connection(path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """兼容旧名：等同 write_transaction。"""
    with write_transaction(path) as conn:
        yield conn


def replace_table(
    conn: sqlite3.Connection,
    table: str,
    columns: list[str],
    rows: list[tuple],
) -> None:
    """事务内整表替换：DELETE + 参数化 INSERT。禁止 pandas to_sql(replace)。"""
    if not columns:
        raise ValueError(f"replace_table({table}): empty columns")
    # 仅允许 schema 内已知表名，防注入
    allowed = {
        "staff_list", "project_list", "staff_calendar", "project_experience",
        "charge_rate", "sector_list", "operation_log", "app_user", "holiday_calendar",
    }
    if table not in allowed:
        raise ValueError(f"replace_table: table not allowed: {table}")
    cols_sql = ", ".join(f'"{c}"' if " " in c else c for c in columns)
    placeholders = ", ".join("?" for _ in columns)
    conn.execute(f"DELETE FROM {table}")
    if rows:
        conn.executemany(
            f"INSERT INTO {table} ({cols_sql}) VALUES ({placeholders})",
            rows,
        )
