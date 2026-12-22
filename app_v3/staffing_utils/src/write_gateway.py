"""写库网关：业务写一律经 approve_and_write，并 append operation_log。"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

import pandas as pd

from . import config
from .data_writer import save_project_experience, save_project_list, save_staff_calendar


def _ensure_log_file() -> None:
    path = config.OPERATION_LOG_CSV
    if path.exists() and path.stat().st_size > 0:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(columns=config.OPERATION_LOG_COLUMNS).to_csv(
        path, index=False, encoding="utf-8-sig",
    )


def _snap(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    try:
        return json.dumps(val, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(val)


def append_operation_log(
    *,
    operator: str = "",
    role: str = "",
    source: str = "ui",
    action_type: str = "",
    opp_code: str = "",
    staff_no: str = "",
    target_table: str = "",
    target_key: str = "",
    summary: str = "",
    before_snapshot: Any = "",
    after_snapshot: Any = "",
    flags: str = "",
    level: str = "P2",
) -> None:
    _ensure_log_file()
    row = {
        "log_id": str(uuid.uuid4()),
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "operator": operator,
        "role": role,
        "source": source,
        "action_type": action_type,
        "opp_code": opp_code,
        "staff_no": staff_no,
        "target_table": target_table,
        "target_key": target_key,
        "summary": summary,
        "before_snapshot": _snap(before_snapshot),
        "after_snapshot": _snap(after_snapshot),
        "flags": flags,
        "level": level,
    }
    path = config.OPERATION_LOG_CSV
    pd.DataFrame([row]).to_csv(
        path, mode="a", header=False, index=False, encoding="utf-8-sig",
    )


def _resolve_actor(
    operator: str | None,
    role: str | None,
) -> tuple[str, str]:
    if operator is not None and role is not None:
        return operator, role
    try:
        from .auth import operator_context
        ctx = operator_context()
        return (
            operator if operator is not None else ctx["operator"],
            role if role is not None else ctx["role"],
        )
    except Exception:
        return operator or "system", role or "system"


def approve_and_write(
    *,
    target_table: str,
    df: pd.DataFrame,
    action_type: str,
    source: str = "ui",
    opp_code: str = "",
    staff_no: str = "",
    target_key: str = "",
    summary: str = "",
    before_snapshot: Any = "",
    after_snapshot: Any = "",
    flags: str = "",
    level: str = "P2",
    operator: str | None = None,
    role: str | None = None,
    skip_log: bool = False,
) -> None:
    """阶段 A：恒 approved → 底层 save_* → append operation_log。

    skip_log=True 时只写盘不记日志（用于多表合并成 1 条汇总的场景）。
    """
    op, rl = _resolve_actor(operator, role)

    if target_table == "project_list":
        save_project_list(df)
    elif target_table == "staff_calendar":
        save_staff_calendar(df)
    elif target_table == "project_experience":
        save_project_experience(df)
    else:
        raise ValueError(f"未知 target_table: {target_table}")

    if skip_log:
        return

    append_operation_log(
        operator=op,
        role=rl,
        source=source,
        action_type=action_type,
        opp_code=opp_code,
        staff_no=staff_no,
        target_table=target_table,
        target_key=target_key or opp_code or staff_no,
        summary=summary or f"{action_type} → {target_table}",
        before_snapshot=before_snapshot,
        after_snapshot=after_snapshot,
        flags=flags,
        level=level,
    )


def write_project_list(df: pd.DataFrame, **kwargs: Any) -> None:
    approve_and_write(target_table="project_list", df=df, **kwargs)


def write_staff_calendar(df: pd.DataFrame, **kwargs: Any) -> None:
    approve_and_write(target_table="staff_calendar", df=df, **kwargs)


def write_project_experience(df: pd.DataFrame, **kwargs: Any) -> None:
    approve_and_write(target_table="project_experience", df=df, **kwargs)


def load_operation_log() -> pd.DataFrame:
    """全量读取 operation_log.csv（原型阶段足够；过大后再考虑归档/分表）。"""
    _ensure_log_file()
    try:
        df = pd.read_csv(config.OPERATION_LOG_CSV, dtype=str).fillna("")
    except pd.errors.EmptyDataError:
        return pd.DataFrame(columns=config.OPERATION_LOG_COLUMNS)
    df.columns = [str(c).strip() for c in df.columns]
    for c in config.OPERATION_LOG_COLUMNS:
        if c not in df.columns:
            df[c] = ""
    return df[config.OPERATION_LOG_COLUMNS].copy()
