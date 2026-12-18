"""D2：事务内合并最新 + row_version + 产能再验（SQLite）。"""
from __future__ import annotations

from typing import Any, Iterable

import pandas as pd

from . import config
from .data_loader import normalize_opp_code, normalize_staff_no
from .write_errors import WriteConflictError


def _opp_str(v: Any) -> str:
    o = normalize_opp_code(v)
    if o is None or (isinstance(o, float) and pd.isna(o)):
        return ""
    try:
        if pd.isna(o):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(o).strip()
    return "" if s.lower() in ("nan", "none", "<na>") else s


def normalize_touched_opps(touched_opps: Iterable[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in touched_opps or []:
        s = _opp_str(raw)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _is_project_occ(ot: Any) -> bool:
    if ot is None or (isinstance(ot, float) and pd.isna(ot)):
        return False
    try:
        if pd.isna(ot):
            return False
    except (TypeError, ValueError):
        pass
    return str(ot).strip().lower() in config.PROJECT_OCCUPANCY_TYPES


def _is_free_occ(ot: Any) -> bool:
    if ot is None or (isinstance(ot, float) and pd.isna(ot)):
        return True
    try:
        if pd.isna(ot):
            return True
    except (TypeError, ValueError):
        pass
    s = str(ot).strip().lower()
    return s in ("", "nan", "none", "<na>")


def read_row_version(row: Any) -> int:
    """从 PL 行 / Series / dict 读 row_version，缺省 1。"""
    try:
        if row is None:
            return 1
        if isinstance(row, dict):
            v = row.get("row_version", 1)
        else:
            v = row["row_version"] if "row_version" in getattr(row, "index", []) else getattr(row, "row_version", 1)
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return 1
        return int(v)
    except (TypeError, ValueError, KeyError):
        return 1


def merge_project_list(
    latest: pd.DataFrame,
    submitted: pd.DataFrame,
    touched_opps: list[str],
    expected_versions: dict[str, int] | None = None,
) -> pd.DataFrame:
    """将 submitted 中 touched Opp 合入 latest；校验/递增 row_version。

    expected_versions:
      - None → 新建模式：touched Opp 不得已存在
      - {} → 强制更新：存在则 bump，不比对版本（lifecycle / 系统）
      - {opp: n} → 乐观锁：必须等于库内当前版本
    """
    from .sqlite_store import _PL_COLS

    touched = normalize_touched_opps(touched_opps)
    if not touched:
        raise ValueError("merge_project_list: touched_opps 不能为空")

    create_mode = expected_versions is None
    ver_map: dict[str, int] = dict(expected_versions) if expected_versions is not None else {}

    result = latest.copy() if latest is not None else pd.DataFrame(columns=_PL_COLS)
    for c in _PL_COLS:
        if c not in result.columns:
            result[c] = 1 if c == "row_version" else (
                None if c in ("project_begin", "project_end", "actual_end_date", "budget", "FRR") else ""
            )
    if "row_version" not in result.columns:
        result["row_version"] = 1
    result["row_version"] = pd.to_numeric(result["row_version"], errors="coerce").fillna(1).astype(int)
    result["_opp"] = result["Opp_code"].map(_opp_str)

    sub = submitted.copy() if submitted is not None else pd.DataFrame()
    if not sub.empty:
        sub["_opp"] = sub["Opp_code"].map(_opp_str)

    for opp in touched:
        sub_rows = sub.loc[sub["_opp"] == opp] if not sub.empty else sub
        if sub_rows.empty:
            continue
        sub_row = sub_rows.iloc[0]
        mask = result["_opp"] == opp

        if mask.any():
            cur_ver = int(result.loc[mask, "row_version"].iloc[0])
            if create_mode:
                raise WriteConflictError(
                    WriteConflictError.STALE,
                    "该项目已被他人更新，请刷新后重试",
                )
            if opp in ver_map and int(ver_map[opp]) != cur_ver:
                raise WriteConflictError(
                    WriteConflictError.STALE,
                    "该项目已被他人更新，请刷新后重试",
                )
            for c in _PL_COLS:
                if c == "row_version":
                    continue
                if c in sub_row.index:
                    result.loc[mask, c] = sub_row[c]
            result.loc[mask, "row_version"] = cur_ver + 1
            result.loc[mask, "_opp"] = opp
        else:
            if not create_mode and opp in ver_map:
                raise WriteConflictError(
                    WriteConflictError.STALE,
                    "该项目已被他人更新，请刷新后重试",
                )
            new = {c: (sub_row[c] if c in sub_row.index else "") for c in _PL_COLS}
            new["Opp_code"] = opp
            new["row_version"] = 1
            new["_opp"] = opp
            result = pd.concat([result, pd.DataFrame([new])], ignore_index=True)

    return result.drop(columns=["_opp"], errors="ignore").reset_index(drop=True)


def touched_calendar_day_keys(
    latest: pd.DataFrame | None,
    submitted: pd.DataFrame | None,
    touched_opps: list[str] | None,
) -> list[tuple[str, str]]:
    """合并写日历时需增量落盘的 (StaffNo, work_date ISO) 集合。

    取 latest ∪ submitted 中「touched Opp 的项目占用」所在人日；
    含删除旧档期、新占档期、以及同日清 free 的冲突日。
    """
    from .sqlite_store import to_iso_date

    touched = set(normalize_touched_opps(touched_opps))
    if not touched:
        return []

    keys: set[tuple[str, str]] = set()

    def _absorb(df: pd.DataFrame | None) -> None:
        if df is None or df.empty:
            return
        if "StaffNo" not in df.columns or "work_date" not in df.columns:
            return
        opp_s = df["Opp_code"].map(_opp_str) if "Opp_code" in df.columns else pd.Series("", index=df.index)
        proj = df["occupancy_type"].map(_is_project_occ) if "occupancy_type" in df.columns else pd.Series(False, index=df.index)
        hit = proj & opp_s.isin(touched)
        if not hit.any():
            return
        sub = df.loc[hit]
        for sn, wd in zip(sub["StaffNo"].map(normalize_staff_no), sub["work_date"]):
            sno = normalize_staff_no(sn)
            iso = to_iso_date(wd)
            if sno and iso:
                keys.add((sno, iso))

    _absorb(latest)
    _absorb(submitted)
    return sorted(keys)


def merge_staff_calendar(
    latest: pd.DataFrame,
    submitted: pd.DataFrame,
    touched_opps: list[str],
) -> pd.DataFrame:
    """用 submitted 中 touched Opp 的项目行替换 latest 同 Opp 项目行；清冲突 free。"""
    from .sqlite_store import _CAL_COLS

    touched = set(normalize_touched_opps(touched_opps))
    if not touched:
        raise ValueError("merge_staff_calendar: touched_opps 不能为空")

    lat = latest.copy() if latest is not None else pd.DataFrame(columns=_CAL_COLS)
    for c in _CAL_COLS:
        if c not in lat.columns:
            lat[c] = None
    if not lat.empty and "work_date" in lat.columns:
        lat["work_date"] = pd.to_datetime(lat["work_date"], errors="coerce")

    sub = submitted.copy() if submitted is not None else pd.DataFrame(columns=_CAL_COLS)
    for c in _CAL_COLS:
        if c not in sub.columns:
            sub[c] = None
    if not sub.empty and "work_date" in sub.columns:
        sub["work_date"] = pd.to_datetime(sub["work_date"], errors="coerce")

    lat["_opp"] = lat["Opp_code"].map(_opp_str) if not lat.empty else pd.Series(dtype=str)
    sub["_opp"] = sub["Opp_code"].map(_opp_str) if not sub.empty else pd.Series(dtype=str)

    dropped_keys: set[tuple[str, pd.Timestamp]] = set()
    if lat.empty:
        keep = lat
    else:
        drop = lat["_opp"].isin(touched) & lat["occupancy_type"].map(_is_project_occ)
        if drop.any():
            dsub = lat.loc[drop]
            for sn, wd in zip(
                dsub["StaffNo"].map(normalize_staff_no),
                pd.to_datetime(dsub["work_date"], errors="coerce").dt.normalize(),
            ):
                if sn and pd.notna(wd):
                    dropped_keys.add((str(sn), wd))
        keep = lat.loc[~drop].copy()

    add = sub.loc[sub["_opp"].isin(touched)].copy() if not sub.empty else sub
    if not add.empty:
        add_wd = pd.to_datetime(add["work_date"], errors="coerce").dt.normalize()
        add_mi = pd.MultiIndex.from_arrays([
            add["StaffNo"].map(normalize_staff_no), add_wd,
        ])
        if len(add_mi) and not keep.empty:
            keep_keys = pd.MultiIndex.from_arrays([
                keep["StaffNo"].map(normalize_staff_no),
                pd.to_datetime(keep["work_date"], errors="coerce").dt.normalize(),
            ])
            free = keep["occupancy_type"].map(_is_free_occ)
            conflict = free & keep_keys.isin(add_mi)
            if conflict.any():
                keep = keep.loc[~conflict].copy()

    # 释放占用后 lifecycle 写入的空闲行（Opp 为空）也要合入，否则增量 DELETE 后人日整行消失
    free_add = pd.DataFrame(columns=sub.columns)
    if dropped_keys and not sub.empty:
        free_mask = sub["occupancy_type"].map(_is_free_occ)
        if free_mask.any():
            fsub = sub.loc[free_mask].copy()
            f_sn = fsub["StaffNo"].map(normalize_staff_no)
            f_wd = pd.to_datetime(fsub["work_date"], errors="coerce").dt.normalize()
            keep_present: set[tuple[str, pd.Timestamp]] = set()
            if not keep.empty:
                for sn, wd in zip(
                    keep["StaffNo"].map(normalize_staff_no),
                    pd.to_datetime(keep["work_date"], errors="coerce").dt.normalize(),
                ):
                    if sn and pd.notna(wd):
                        keep_present.add((str(sn), wd))
            pick = []
            for i, (sn, wd) in enumerate(zip(f_sn.tolist(), f_wd.tolist())):
                if not sn or pd.isna(wd):
                    continue
                key = (str(sn), wd)
                if key in dropped_keys and key not in keep_present:
                    pick.append(fsub.index[i])
            if pick:
                free_add = fsub.loc[pick].copy()

    parts = [
        keep.drop(columns=["_opp"], errors="ignore"),
        add.drop(columns=["_opp"], errors="ignore"),
        free_add.drop(columns=["_opp"], errors="ignore"),
    ]
    out = pd.concat([p for p in parts if p is not None and not p.empty], ignore_index=True)
    if out.empty:
        return pd.DataFrame(columns=_CAL_COLS)
    return out.reset_index(drop=True)


def merge_project_experience(
    latest: pd.DataFrame,
    submitted: pd.DataFrame,
    touched_opps: list[str],
) -> pd.DataFrame:
    """替换 touched Opp 的经历行。"""
    from .sqlite_store import _EXP_COLS

    touched = set(normalize_touched_opps(touched_opps))
    lat = latest.copy() if latest is not None else pd.DataFrame(columns=_EXP_COLS)
    for c in _EXP_COLS:
        if c not in lat.columns:
            lat[c] = ""
    sub = submitted.copy() if submitted is not None else pd.DataFrame(columns=_EXP_COLS)
    for c in _EXP_COLS:
        if c not in sub.columns:
            sub[c] = ""

    if not lat.empty:
        lat_opp = lat["Opp_code"].map(_opp_str)
        keep = lat.loc[~lat_opp.isin(touched)].copy()
    else:
        keep = lat

    if not sub.empty:
        sub_opp = sub["Opp_code"].map(_opp_str)
        add = sub.loc[sub_opp.isin(touched)].copy()
    else:
        add = sub

    parts = [keep, add]
    out = pd.concat([p for p in parts if p is not None and not p.empty], ignore_index=True)
    if out.empty:
        return pd.DataFrame(columns=_EXP_COLS)
    return out.reset_index(drop=True)


def recheck_capacity_for_touched(
    merged_cal: pd.DataFrame,
    touched_opps: list[str],
    *,
    merged_pl: pd.DataFrame | None = None,
) -> None:
    """对合并后日历中 touched Opp 的项目占用再验产能；失败抛 CAPACITY。"""
    from .booking_segments import segments_from_calendar_sub
    from .capacity import check_capacity
    from .visibility import em_staff_by_opp

    touched = normalize_touched_opps(touched_opps)
    if not touched or merged_cal is None or merged_cal.empty:
        return

    cal = merged_cal.copy()
    cal["work_date"] = pd.to_datetime(cal["work_date"], errors="coerce")
    cal["_opp"] = cal["Opp_code"].map(_opp_str)
    em_map = em_staff_by_opp(merged_pl) if merged_pl is not None else em_staff_by_opp()

    for opp in touched:
        sub = cal.loc[
            (cal["_opp"] == opp) & cal["occupancy_type"].map(_is_project_occ)
        ]
        if sub.empty:
            continue
        for staff_no, g in sub.groupby(sub["StaffNo"].map(normalize_staff_no)):
            sn = str(staff_no or "").strip()
            if not sn:
                continue
            segs = segments_from_calendar_sub(g)
            if not segs:
                continue
            occ = str(g["occupancy_type"].iloc[0] or "confirmed").strip().lower()
            for_em = sn in em_map.get(opp, set())
            for b, e, pct in segs:
                cap = check_capacity(
                    sn, b, e, occ, pct,
                    cal=cal, holidays=None, exclude_opp=opp, for_em=for_em, em_map=em_map,
                )
                if not cap.ok:
                    reason = cap.reasons[0] if cap.reasons else "产能不足或档期冲突"
                    raise WriteConflictError(
                        WriteConflictError.CAPACITY,
                        f"产能不足或档期冲突，请调整后重试（{reason}）",
                    )
