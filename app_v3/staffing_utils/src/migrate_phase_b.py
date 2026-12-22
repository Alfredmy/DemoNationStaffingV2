"""阶段 B 幂等迁移：Staff Calendar 多占用主键 + allocation_pct。"""
from __future__ import annotations

import pandas as pd

from . import config


_OCC_REAL = set(config.REAL_CAPACITY_TYPES) | {"tentative"}


def _to_pct(val, occupancy_type) -> float | None:
    ot = "" if occupancy_type is None or (isinstance(occupancy_type, float) and pd.isna(occupancy_type)) else str(occupancy_type).strip()
    if ot.lower() in ("", "nan", "none", "<na>"):
        ot = ""
    if ot in ("weekend", "holiday") or not ot:
        return None
    if ot not in _OCC_REAL:
        return None
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return 100.0
    try:
        if pd.isna(val):
            return 100.0
    except (TypeError, ValueError):
        pass
    try:
        p = float(val)
    except (TypeError, ValueError):
        return 100.0
    if p in (50.0, 100.0):
        return p
    # 历史脏值：>50 → 100，否则 50
    return 100.0 if p > 50 else 50.0


def _migrate_staff_calendar() -> bool:
    from .data_writer import save_staff_calendar

    path = config.INPUT_DIR / "Staff Calendar.csv"
    if not path.exists():
        return False
    df = pd.read_csv(path)
    df.columns = [str(c).strip() for c in df.columns]
    changed = False

    if "allocation_pct" not in df.columns:
        df["allocation_pct"] = None
        changed = True

    occ = df["occupancy_type"] if "occupancy_type" in df.columns else pd.Series([None] * len(df))
    new_pct = [
        _to_pct(df["allocation_pct"].iloc[i] if "allocation_pct" in df.columns else None, occ.iloc[i])
        for i in range(len(df))
    ]
    # compare
    old = df["allocation_pct"].tolist() if "allocation_pct" in df.columns else [None] * len(df)

    def _eq(a, b):
        if a is None and b is None:
            return True
        try:
            if pd.isna(a) and (b is None or (isinstance(b, float) and pd.isna(b))):
                return True
        except (TypeError, ValueError):
            pass
        try:
            return float(a) == float(b)
        except (TypeError, ValueError):
            return a == b

    if len(old) != len(new_pct) or any(not _eq(old[i], new_pct[i]) for i in range(len(new_pct))):
        df["allocation_pct"] = new_pct
        changed = True

    if changed:
        save_staff_calendar(df)
    return changed


def run_phase_b_migration() -> dict:
    """幂等执行阶段 B 迁移。"""
    summary = {"calendar": _migrate_staff_calendar()}
    try:
        from .data_loader import clear_data_cache
        clear_data_cache()
    except Exception:
        pass
    return summary
