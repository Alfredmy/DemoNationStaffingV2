"""阶段 A 幂等迁移：Project List 新列、occupancy 二态、user/operation_log 种子。"""
from __future__ import annotations

import json

import pandas as pd

from . import config


_OCC_MAP = {
    "engagement": "confirmed",
    "opportunity": "tentative",
    "opportunity_tentative": "tentative",
    "confirmed": "confirmed",
    "tentative": "tentative",
}

_PL_EXTRA_COLS = [
    "status",
    "material_path",
    "actual_end_date",
    "created_by",
    "updated_by",
    "EP_StaffNo",
    "EM_StaffNo",
]


def _map_occ(val) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return "confirmed"
    try:
        if pd.isna(val):
            return "confirmed"
    except (TypeError, ValueError):
        pass
    s = str(val).strip()
    if not s or s.lower() in ("nan", "none", "<na>"):
        return "confirmed"
    return _OCC_MAP.get(s, "confirmed" if s not in ("confirmed", "tentative") else s)


def ensure_user_csv() -> None:
    path = config.USER_CSV
    if path.exists() and path.stat().st_size > 0:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(config.SEED_USERS).to_csv(path, index=False, encoding="utf-8-sig")


def ensure_operation_log_csv() -> None:
    path = config.OPERATION_LOG_CSV
    if path.exists() and path.stat().st_size > 0:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(columns=config.OPERATION_LOG_COLUMNS).to_csv(
        path, index=False, encoding="utf-8-sig",
    )


def _migrate_enums_json() -> bool:
    path = config.ENUMS_JSON
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    target = ["confirmed", "tentative"]
    if list(data.get("occupancy_type") or []) == target:
        return False
    data["occupancy_type"] = target
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return True


def _migrate_project_list() -> bool:
    from .data_writer import save_project_list

    path = config.INPUT_DIR / "Project List.xlsx"
    if not path.exists():
        return False
    df = pd.read_excel(path)
    df.columns = [str(c).strip() for c in df.columns]
    changed = False

    if "occupancy_type" in df.columns:
        new_occ = df["occupancy_type"].map(_map_occ)
        if not new_occ.astype(str).equals(df["occupancy_type"].astype(str)):
            df["occupancy_type"] = new_occ
            changed = True

    for col in _PL_EXTRA_COLS:
        if col not in df.columns:
            df[col] = ""
            changed = True

    if "status" in df.columns:
        blank = (
            df["status"].isna()
            | (df["status"].astype(str).str.strip() == "")
            | (df["status"].astype(str).str.lower() == "nan")
        )
        if blank.any():
            df.loc[blank, "status"] = "in_progress"
            changed = True

    if changed:
        save_project_list(df)
    return changed


def _migrate_staff_calendar() -> bool:
    from .data_writer import save_staff_calendar

    path = config.INPUT_DIR / "Staff Calendar.csv"
    if not path.exists():
        return False
    df = pd.read_csv(path)
    df.columns = [str(c).strip() for c in df.columns]
    if "occupancy_type" not in df.columns:
        return False

    keep = {"leave", "training", "weekend", "holiday"}

    def _map_cal(v):
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return v
        try:
            if pd.isna(v):
                return v
        except (TypeError, ValueError):
            pass
        s = str(v).strip()
        if not s or s.lower() in ("nan", "none", "<na>"):
            return v
        if s in keep:
            return s
        return _OCC_MAP.get(s, s)

    new_occ = df["occupancy_type"].map(_map_cal)
    if df["occupancy_type"].astype(str).equals(new_occ.astype(str)):
        return False
    df["occupancy_type"] = new_occ
    save_staff_calendar(df)
    return True


def run_phase_a_migration() -> dict:
    """幂等执行阶段 A 迁移。返回变更摘要。"""
    ensure_user_csv()
    ensure_operation_log_csv()
    summary = {
        "enums": _migrate_enums_json(),
        "project_list": _migrate_project_list(),
        "calendar": _migrate_staff_calendar(),
    }
    try:
        from . import enums as enums_mod
        if hasattr(enums_mod, "clear_cache"):
            enums_mod.clear_cache()
    except Exception:
        pass
    try:
        from .data_loader import clear_data_cache
        clear_data_cache()
    except Exception:
        pass
    return summary
