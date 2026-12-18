"""写库网关：业务写一律经 approve_and_write / write_staffing_bundle，并 append operation_log。"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Any

import pandas as pd

from . import config
from .data_writer import (
    save_project_experience,
    save_project_list,
    save_staff_calendar,
    save_staff_list,
)


def _ensure_log_file() -> None:
    if config.DB_BACKEND == "sqlite":
        return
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
    conn=None,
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
    if config.DB_BACKEND == "sqlite":
        from .sqlite_store import append_operation_log_row
        append_operation_log_row(row, conn=conn)
        return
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


def _excel_save(target_table: str, df: pd.DataFrame) -> None:
    if target_table == "project_list":
        save_project_list(df)
    elif target_table == "staff_calendar":
        save_staff_calendar(df)
    elif target_table == "project_experience":
        save_project_experience(df)
    elif target_table == "staff_list":
        save_staff_list(df)
    else:
        raise ValueError(f"未知 target_table: {target_table}")


def write_staffing_bundle(
    *,
    project_list: pd.DataFrame | None = None,
    staff_calendar: pd.DataFrame | None = None,
    project_experience: pd.DataFrame | None = None,
    staff_list: pd.DataFrame | None = None,
    touched_opps: list[str] | None = None,
    expected_versions: dict[str, int] | None = None,
    capacity_check: bool = True,
    log: dict[str, Any] | None = None,
) -> None:
    """多表一单写库。

    SQLite：BEGIN IMMEDIATE → 同连接读最新 → 按 touched_opps 合并 →
    row_version / check_capacity → DELETE+INSERT → operation_log → COMMIT。
    Excel：顺序整表覆盖（无事务，与旧行为一致）。
    """
    from .write_txn import (
        merge_project_experience,
        merge_project_list,
        merge_staff_calendar,
        normalize_touched_opps,
        recheck_capacity_for_touched,
    )

    touched = normalize_touched_opps(touched_opps)
    need_merge = bool(touched) and (
        project_list is not None or staff_calendar is not None or project_experience is not None
    )

    from .data_loader import clear_data_cache

    # Excel：内存合并后再整表覆盖（无事务）；SQLite：同连接事务
    if config.DB_BACKEND != "sqlite":
        from .data_loader import (
            load_project_experience,
            load_project_list,
            load_staff_calendar,
        )

        if staff_list is not None:
            save_staff_list(staff_list)

        if need_merge:
            merged_pl = None
            if project_list is not None:
                merged_pl = merge_project_list(
                    load_project_list(), project_list, touched, expected_versions,
                )
                save_project_list(merged_pl)
            else:
                merged_pl = load_project_list()

            if staff_calendar is not None:
                merged_cal = merge_staff_calendar(
                    load_staff_calendar(), staff_calendar, touched,
                )
                if capacity_check:
                    recheck_capacity_for_touched(
                        merged_cal, touched, merged_pl=merged_pl,
                    )
                save_staff_calendar(merged_cal)

            if project_experience is not None:
                merged_exp = merge_project_experience(
                    load_project_experience(), project_experience, touched,
                )
                save_project_experience(merged_exp)
        else:
            if project_list is not None:
                save_project_list(project_list)
            if staff_calendar is not None:
                save_staff_calendar(staff_calendar)
            if project_experience is not None:
                save_project_experience(project_experience)

        if log:
            append_operation_log(**log)
        clear_data_cache()
        return

    from .db import write_transaction
    from .sqlite_store import (
        load_project_experience_df,
        load_project_list_df,
        load_staff_calendar_df,
        save_project_experience_df,
        save_project_list_df,
        save_staff_calendar_df,
        save_staff_list_df,
    )

    with write_transaction() as conn:
        merged_pl = None

        if staff_list is not None:
            save_staff_list_df(staff_list, conn=conn)

        if need_merge:
            if project_list is not None:
                latest_pl = load_project_list_df(conn=conn)
                merged_pl = merge_project_list(
                    latest_pl, project_list, touched, expected_versions,
                )
                save_project_list_df(merged_pl, conn=conn)
            else:
                merged_pl = load_project_list_df(conn=conn)

            if staff_calendar is not None:
                from .sqlite_store import replace_staff_calendar_day_keys
                from .write_txn import touched_calendar_day_keys

                latest_cal = load_staff_calendar_df(conn=conn)
                merged_cal = merge_staff_calendar(latest_cal, staff_calendar, touched)
                if capacity_check:
                    recheck_capacity_for_touched(
                        merged_cal, touched, merged_pl=merged_pl,
                    )
                # 增量落盘：只改 touched Opp 相关人日（避免整表 DELETE+INSERT）
                day_keys = touched_calendar_day_keys(latest_cal, staff_calendar, touched)
                if day_keys:
                    replace_staff_calendar_day_keys(merged_cal, day_keys, conn=conn)
                else:
                    # 无日历键（极少）：退回整表，保证不丢提交
                    save_staff_calendar_df(merged_cal, conn=conn)

            if project_experience is not None:
                latest_exp = load_project_experience_df(conn=conn)
                merged_exp = merge_project_experience(
                    latest_exp, project_experience, touched,
                )
                save_project_experience_df(merged_exp, conn=conn)
        else:
            # 无 touched：整表替换（日历扩年、Admin 全量等）
            if project_list is not None:
                save_project_list_df(project_list, conn=conn)
            if staff_calendar is not None:
                save_staff_calendar_df(staff_calendar, conn=conn)
            if project_experience is not None:
                save_project_experience_df(project_experience, conn=conn)

        if log:
            append_operation_log(conn=conn, **log)

    clear_data_cache()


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
    touched_opps: list[str] | None = None,
    expected_versions: dict[str, int] | None = None,
    expected_version: int | None = None,
    capacity_check: bool = True,
) -> None:
    """阶段 A：恒 approved → 底层 save_* → append operation_log。

    skip_log=True 时只写盘不记日志（用于多表合并成 1 条汇总的场景）。
    SQLite + touched_opps：走 write_staffing_bundle（合并最新 / row_version / 产能）。
    """
    op, rl = _resolve_actor(operator, role)

    from .write_txn import normalize_touched_opps

    # 仅显式 touched_opps 走合并路径；勿从 opp_code 推断（日志里可能是多 Opp 拼接）
    touched = normalize_touched_opps(touched_opps)

    # None=新建；dict（可空）=更新（空=强制 bump；有键=乐观锁）
    if expected_versions is None and expected_version is None:
        ver_kw: dict[str, int] | None = None
    else:
        ver_kw = dict(expected_versions or {})
        if expected_version is not None and touched:
            ver_kw.setdefault(touched[0], int(expected_version))

    use_merge = (
        bool(touched)
        and target_table in ("project_list", "staff_calendar", "project_experience")
    )

    if use_merge:
        kwargs: dict[str, Any] = {
            "touched_opps": touched,
            "expected_versions": ver_kw,
            "capacity_check": capacity_check and target_table == "staff_calendar",
        }
        if target_table == "project_list":
            kwargs["project_list"] = df
        elif target_table == "staff_calendar":
            kwargs["staff_calendar"] = df
        else:
            kwargs["project_experience"] = df
        if not skip_log:
            kwargs["log"] = dict(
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
        write_staffing_bundle(**kwargs)
        return

    # excel / sqlite 无 touched：整表覆盖（经 data_writer → save_*）
    _excel_save(target_table, df)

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


def write_staff_calendar_append_rows(
    rows: pd.DataFrame,
    *,
    action_type: str = "calendar_year_extend",
    source: str = "ui",
    summary: str = "",
    level: str = "P1",
    operator: str | None = None,
    role: str | None = None,
    flags: str = "",
) -> int:
    """只追加尚不存在的 (StaffNo, work_date) 行，不整表覆盖。

    sqlite：事务内重读最新日历，过滤已存在键后再 INSERT（避免扩年覆盖并发预订）。
    excel：内存合入缺失键后整表写。
    返回实际写入行数。
    """
    from .data_loader import clear_data_cache, load_staff_calendar, normalize_staff_no
    from .sqlite_store import to_iso_date

    op, rl = _resolve_actor(operator, role)
    if rows is None or rows.empty:
        return 0

    def _row_keys(df: pd.DataFrame) -> set[tuple[str, str]]:
        out: set[tuple[str, str]] = set()
        if df is None or df.empty:
            return out
        for sn, wd in zip(
            df["StaffNo"].map(normalize_staff_no),
            df["work_date"],
        ):
            iso = to_iso_date(wd)
            if sn and iso:
                out.add((str(sn), iso))
        return out

    if config.DB_BACKEND == "sqlite":
        from .db import write_transaction
        from .sqlite_store import load_staff_calendar_df, replace_staff_calendar_day_keys

        with write_transaction() as conn:
            latest = load_staff_calendar_df(conn=conn)
            existing = _row_keys(latest)
            cand = rows.copy()
            cand["_sn"] = cand["StaffNo"].map(normalize_staff_no)
            cand["_d"] = cand["work_date"].map(to_iso_date)
            mask = [
                bool(sn) and bool(d) and (sn, d) not in existing
                for sn, d in zip(cand["_sn"], cand["_d"])
            ]
            add = cand.loc[mask].drop(columns=["_sn", "_d"], errors="ignore")
            if add.empty:
                append_operation_log(
                    operator=op,
                    role=rl,
                    source=source,
                    action_type=action_type,
                    target_table="staff_calendar",
                    summary=summary or f"{action_type} → 无新行（均已存在）",
                    flags=flags or "calendar_append;noop=1",
                    level=level,
                    conn=conn,
                )
                n_written = 0
            else:
                keys = sorted(_row_keys(add))
                replace_staff_calendar_day_keys(add, keys, conn=conn)
                append_operation_log(
                    operator=op,
                    role=rl,
                    source=source,
                    action_type=action_type,
                    target_table="staff_calendar",
                    summary=summary or f"{action_type} → 追加 {len(keys)} 人日",
                    flags=flags or "calendar_append",
                    level=level,
                    after_snapshot={"rows": len(keys)},
                    conn=conn,
                )
                n_written = len(keys)
        clear_data_cache()
        return n_written

    cal = load_staff_calendar()
    existing = _row_keys(cal)
    cand = rows.copy()
    cand["_sn"] = cand["StaffNo"].map(normalize_staff_no)
    cand["_d"] = cand["work_date"].map(to_iso_date)
    mask = [
        bool(sn) and bool(d) and (sn, d) not in existing
        for sn, d in zip(cand["_sn"], cand["_d"])
    ]
    add = cand.loc[mask].drop(columns=["_sn", "_d"], errors="ignore")
    if add.empty:
        return 0
    merged = pd.concat([cal, add], ignore_index=True) if cal is not None and not cal.empty else add
    approve_and_write(
        target_table="staff_calendar",
        df=merged,
        action_type=action_type,
        source=source,
        summary=summary,
        level=level,
        operator=op,
        role=rl,
        flags=flags or "calendar_append",
    )
    return int(len(add))


def write_staff_calendar_day_patch(
    *,
    staff_no: str,
    day_isos: list[str],
    rows: pd.DataFrame | None,
    action_type: str = "npt_add",
    source: str = "ui",
    summary: str = "",
    level: str = "P2",
    operator: str | None = None,
    role: str | None = None,
    flags: str = "",
    before_snapshot: Any = "",
    after_snapshot: Any = "",
) -> None:
    """按人+日期增量写日历（NPT 新增等）；sqlite 只动这些日，excel 仍整表合入。"""
    from .data_loader import clear_data_cache, load_staff_calendar, normalize_staff_no

    op, rl = _resolve_actor(operator, role)
    sn = normalize_staff_no(staff_no)
    days = sorted({str(d).strip() for d in (day_isos or []) if str(d).strip()})
    if not sn or not days:
        raise ValueError("write_staff_calendar_day_patch: staff_no / days 不能为空")

    if config.DB_BACKEND == "sqlite":
        from .db import write_transaction
        from .sqlite_store import replace_staff_calendar_days

        with write_transaction() as conn:
            replace_staff_calendar_days(sn, days, rows, conn=conn)
            append_operation_log(
                operator=op,
                role=rl,
                source=source,
                action_type=action_type,
                staff_no=sn,
                target_table="staff_calendar",
                target_key=sn,
                summary=summary or f"{action_type} → staff_calendar (day patch)",
                before_snapshot=before_snapshot,
                after_snapshot=after_snapshot,
                flags=flags or "calendar_day_patch",
                level=level,
                conn=conn,
            )
        clear_data_cache()
        return

    # excel 逃生：内存合入后再整表写
    cal = load_staff_calendar()
    cal["work_date"] = pd.to_datetime(cal["work_date"], errors="coerce")
    day_ts = {pd.Timestamp(d) for d in days}
    keep = ~(
        (cal["StaffNo"].map(normalize_staff_no) == sn)
        & (cal["work_date"].isin(day_ts))
    )
    parts = [cal.loc[keep]]
    if rows is not None and not rows.empty:
        parts.append(rows)
    merged = pd.concat(parts, ignore_index=True)
    approve_and_write(
        target_table="staff_calendar",
        df=merged,
        action_type=action_type,
        source=source,
        staff_no=sn,
        summary=summary,
        level=level,
        operator=op,
        role=rl,
        flags=flags or "calendar_day_patch",
        before_snapshot=before_snapshot,
        after_snapshot=after_snapshot,
    )


def write_staff_calendar_npt_delete(
    *,
    staff_no: str,
    day_isos: list[str],
    action_type: str = "npt_del",
    source: str = "ui",
    summary: str = "",
    level: str = "P2",
    operator: str | None = None,
    role: str | None = None,
) -> int:
    """删除某人若干日上的 leave/training；若人日变空则重建可订工作日行。"""
    from .data_loader import clear_data_cache, load_staff_calendar, normalize_staff_no
    from .data_writer import now_stamp
    from .sqlite_store import to_iso_date

    op, rl = _resolve_actor(operator, role)
    sn = normalize_staff_no(staff_no)
    days = sorted({str(d).strip() for d in (day_isos or []) if str(d).strip()})
    if not sn or not days:
        raise ValueError("write_staff_calendar_npt_delete: staff_no / days 不能为空")

    def _free_rows_for_empty_days(
        frame: pd.DataFrame,
        *,
        staff_name: str,
        office: str,
    ) -> pd.DataFrame:
        present: set[str] = set()
        if frame is not None and not frame.empty:
            for wd in frame["work_date"]:
                iso = to_iso_date(wd)
                if iso:
                    present.add(iso)
        stamp = now_stamp()
        rows = []
        for iso in days:
            if iso in present:
                continue
            rows.append({
                "staff_name": staff_name,
                "StaffNo": sn,
                "work_date": pd.Timestamp(iso),
                "day_type": "workday",
                "occupancy_type": None,
                "occupancy_ref": None,
                "Opp_code": None,
                "allocation_pct": None,
                "is_bookable": True,
                "last_updated": stamp,
                "office": office or "",
            })
        return pd.DataFrame(rows) if rows else pd.DataFrame()

    if config.DB_BACKEND == "sqlite":
        from .db import write_transaction
        from .sqlite_store import (
            delete_staff_calendar_npt_days,
            load_staff_calendar_for_staff_df,
            replace_staff_calendar_days,
        )

        with write_transaction() as conn:
            before_df = load_staff_calendar_for_staff_df(sn, conn=conn)
            name = ""
            office = ""
            if before_df is not None and not before_df.empty:
                name = str(before_df.iloc[0].get("staff_name") or "")
                if "office" in before_df.columns:
                    office = str(before_df.iloc[0].get("office") or "")
            n = delete_staff_calendar_npt_days(sn, days, conn=conn)
            after_df = load_staff_calendar_for_staff_df(sn, conn=conn)
            free = _free_rows_for_empty_days(after_df, staff_name=name, office=office)
            if not free.empty:
                free_days = sorted({to_iso_date(d) for d in free["work_date"] if to_iso_date(d)})
                replace_staff_calendar_days(sn, free_days, free, conn=conn)
            append_operation_log(
                operator=op,
                role=rl,
                source=source,
                action_type=action_type,
                staff_no=sn,
                target_table="staff_calendar",
                target_key=sn,
                summary=summary or f"{action_type} → staff_calendar",
                flags="calendar_npt_delete;restore_free=1",
                level=level,
                conn=conn,
            )
        clear_data_cache()
        return n

    cal = load_staff_calendar()
    cal["work_date"] = pd.to_datetime(cal["work_date"], errors="coerce")
    day_ts = {pd.Timestamp(d) for d in days}
    staff_mask = cal["StaffNo"].map(normalize_staff_no) == sn
    name = ""
    office = ""
    if staff_mask.any():
        name = str(cal.loc[staff_mask].iloc[0].get("staff_name") or "")
        if "office" in cal.columns:
            office = str(cal.loc[staff_mask].iloc[0].get("office") or "")
    before_n = len(cal)
    cal = cal[~(
        staff_mask
        & (cal["work_date"].isin(day_ts))
        & (cal["occupancy_type"].astype(str).str.lower().isin(["leave", "training"]))
    )]
    n_deleted = before_n - len(cal)
    # 人日若已空：补回可订工作日
    remain = cal[cal["StaffNo"].map(normalize_staff_no) == sn]
    free = _free_rows_for_empty_days(remain, staff_name=name, office=office)
    if not free.empty:
        cal = pd.concat([cal, free], ignore_index=True)
    approve_and_write(
        target_table="staff_calendar",
        df=cal,
        action_type=action_type,
        source=source,
        staff_no=sn,
        summary=summary,
        level=level,
        operator=op,
        role=rl,
        flags="calendar_npt_delete;restore_free=1",
    )
    return n_deleted


def write_project_experience(df: pd.DataFrame, **kwargs: Any) -> None:
    approve_and_write(target_table="project_experience", df=df, **kwargs)


def write_staff_list(df: pd.DataFrame, **kwargs: Any) -> None:
    approve_and_write(target_table="staff_list", df=df, **kwargs)


def write_staff_list_rows(df: pd.DataFrame, **kwargs: Any) -> None:
    """只写涉及员工行（sqlite UPSERT；excel 合入全表后再整表存）。"""
    from .data_loader import clear_data_cache, load_staff_list, normalize_staff_no

    op, rl = _resolve_actor(kwargs.get("operator"), kwargs.get("role"))
    if df is None or df.empty:
        raise ValueError("write_staff_list_rows: df 不能为空")
    out = df.copy()
    out["StaffNo"] = out["StaffNo"].map(normalize_staff_no)
    nos = [x for x in out["StaffNo"].tolist() if x]
    if not nos:
        raise ValueError("write_staff_list_rows: 无有效 StaffNo")

    action_type = str(kwargs.get("action_type") or "staff_update")
    source = str(kwargs.get("source") or "ui")
    staff_no = str(kwargs.get("staff_no") or ",".join(list(dict.fromkeys(nos))[:20]))
    summary = str(kwargs.get("summary") or f"{action_type} → staff_list (rows)")
    level = str(kwargs.get("level") or "P2")
    skip_log = bool(kwargs.get("skip_log") or False)

    if config.DB_BACKEND == "sqlite":
        from .db import write_transaction
        from .sqlite_store import upsert_staff_list_df

        with write_transaction() as conn:
            upsert_staff_list_df(out, conn=conn)
            if not skip_log:
                append_operation_log(
                    operator=op,
                    role=rl,
                    source=source,
                    action_type=action_type,
                    staff_no=staff_no,
                    target_table="staff_list",
                    target_key=staff_no,
                    summary=summary,
                    before_snapshot=kwargs.get("before_snapshot", ""),
                    after_snapshot=kwargs.get("after_snapshot", ""),
                    flags=str(kwargs.get("flags") or "staff_list_upsert"),
                    level=level,
                    conn=conn,
                )
        clear_data_cache()
        return

    # excel：合入全表后整表写
    pl = load_staff_list()
    for _, r in out.iterrows():
        sn = normalize_staff_no(r.get("StaffNo"))
        if not sn:
            continue
        m = pl["StaffNo"].map(normalize_staff_no) == sn
        if m.any():
            for c in out.columns:
                if c in pl.columns:
                    pl.loc[m, c] = r.get(c)
        else:
            pl = pd.concat([pl, pd.DataFrame([r])], ignore_index=True)
    approve_and_write(
        target_table="staff_list",
        df=pl,
        action_type=action_type,
        source=source,
        staff_no=staff_no,
        summary=summary,
        before_snapshot=kwargs.get("before_snapshot", ""),
        after_snapshot=kwargs.get("after_snapshot", ""),
        flags=kwargs.get("flags") or "staff_list_upsert",
        level=level,
        operator=op,
        role=rl,
        skip_log=skip_log,
    )


def write_staff_calendar_for_staff(
    *,
    staff_no: str,
    rows: pd.DataFrame | None,
    action_type: str = "staff_cal_paint",
    source: str = "ui",
    summary: str = "",
    level: str = "P1",
    operator: str | None = None,
    role: str | None = None,
    flags: str = "",
) -> None:
    """重写某人全部日历行（sqlite DELETE+INSERT 该人；excel 合入整表）。"""
    from .data_loader import clear_data_cache, load_staff_calendar, normalize_staff_no

    op, rl = _resolve_actor(operator, role)
    sn = normalize_staff_no(staff_no)
    if not sn:
        raise ValueError("write_staff_calendar_for_staff: staff_no 无效")

    if config.DB_BACKEND == "sqlite":
        from .db import write_transaction
        from .sqlite_store import replace_staff_calendar_for_staff

        with write_transaction() as conn:
            replace_staff_calendar_for_staff(sn, rows, conn=conn)
            append_operation_log(
                operator=op,
                role=rl,
                source=source,
                action_type=action_type,
                staff_no=sn,
                target_table="staff_calendar",
                target_key=sn,
                summary=summary or f"{action_type} → staff_calendar (staff replace)",
                flags=flags or "calendar_staff_replace",
                level=level,
                conn=conn,
            )
        clear_data_cache()
        return

    cal = load_staff_calendar()
    keep = cal["StaffNo"].map(normalize_staff_no) != sn
    parts = [cal.loc[keep]]
    if rows is not None and not rows.empty:
        parts.append(rows)
    merged = pd.concat(parts, ignore_index=True)
    approve_and_write(
        target_table="staff_calendar",
        df=merged,
        action_type=action_type,
        source=source,
        staff_no=sn,
        summary=summary,
        level=level,
        operator=op,
        role=rl,
        flags=flags or "calendar_staff_replace",
    )


def load_operation_log(
    *,
    begin: date | None = None,
    end: date | None = None,
    level: str | None = None,
    action_types: list[str] | None = None,
    opp_contains: str | None = None,
) -> pd.DataFrame:
    """读取 operation_log（CSV 或 SQLite）。

    可选 begin/end（含首尾日）、level、action_types、opp 模糊匹配；
    sqlite 在 SQL 侧过滤，避免全表进内存。
    """
    from datetime import timedelta

    def _normalize(df: pd.DataFrame) -> pd.DataFrame:
        out = df.fillna("")
        out.columns = [str(c).strip() for c in out.columns]
        for c in config.OPERATION_LOG_COLUMNS:
            if c not in out.columns:
                out[c] = ""
        return out[config.OPERATION_LOG_COLUMNS].copy()

    def _filter_memory(df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df
        view = df
        if begin is not None or end is not None:
            ts = pd.to_datetime(view["created_at"], errors="coerce")
            mask = ts.notna()
            if begin is not None:
                mask &= ts >= pd.Timestamp(begin)
            if end is not None:
                mask &= ts < pd.Timestamp(end) + pd.Timedelta(days=1)
            view = view.loc[mask]
        if level:
            view = view[view["level"].astype(str).str.upper() == str(level).upper()]
        if action_types:
            acts = {str(a) for a in action_types if str(a).strip()}
            if acts:
                view = view[view["action_type"].astype(str).isin(acts)]
        opp_s = (opp_contains or "").strip()
        if opp_s:
            view = view[
                view["opp_code"].astype(str).str.contains(opp_s, case=False, na=False)
            ]
        return view.reset_index(drop=True)

    if config.DB_BACKEND == "sqlite":
        from .db import connect

        clauses: list[str] = []
        params: list[Any] = []
        if begin is not None:
            clauses.append("created_at >= ?")
            params.append(f"{begin.isoformat()} 00:00:00")
        if end is not None:
            end_excl = end + timedelta(days=1)
            clauses.append("created_at < ?")
            params.append(f"{end_excl.isoformat()} 00:00:00")
        if level:
            clauses.append("upper(level) = ?")
            params.append(str(level).upper())
        if action_types:
            acts = [str(a) for a in action_types if str(a).strip()]
            if acts:
                ph = ", ".join("?" for _ in acts)
                clauses.append(f"action_type IN ({ph})")
                params.extend(acts)
        opp_s = (opp_contains or "").strip()
        if opp_s:
            clauses.append("opp_code LIKE ? COLLATE NOCASE")
            params.append(f"%{opp_s}%")

        sql = "SELECT * FROM operation_log"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC"

        conn = connect(check_schema=True)
        try:
            df = pd.read_sql_query(sql, conn, params=params)
        finally:
            conn.close()
        return _normalize(df)

    _ensure_log_file()
    try:
        df = pd.read_csv(config.OPERATION_LOG_CSV, dtype=str).fillna("")
    except pd.errors.EmptyDataError:
        return pd.DataFrame(columns=config.OPERATION_LOG_COLUMNS)
    return _filter_memory(_normalize(df))
