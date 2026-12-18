"""Excel/CSV → staffing.db 一次性 / 可重跑 ETL（D1）。

用法（在 staffing_utils 目录或任意目录）:
  python tools/migrate_excel_to_sqlite.py
  python tools/migrate_excel_to_sqlite.py --db "D:/path/staffing.db"
  python tools/migrate_excel_to_sqlite.py --force   # 覆盖已有 .db

只读规范文件名；忽略「副本」与时间戳备份文件。
产出：staffing.db + 同目录 migrate_report_*.txt
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

# allow `python tools/migrate_excel_to_sqlite.py` from staffing_utils
_UTILS = Path(__file__).resolve().parents[1]
if str(_UTILS) not in sys.path:
    sys.path.insert(0, str(_UTILS))

from src import config  # noqa: E402
from src.data_loader import (  # noqa: E402
    clear_data_cache,
    derive_cn_hk,
    load_charge_rate,
    load_project_experience,
    load_project_list,
    load_sector_list,
    load_staff_calendar,
    load_staff_list,
    normalize_opp_code,
    normalize_staff_no,
)
from src.db import init_schema  # noqa: E402
from src.sqlite_store import (  # noqa: E402
    to_iso_date,
    _empty_to_none,
    _is_na,
)


def _report_lines() -> list[str]:
    return []


def _load_users_csv() -> pd.DataFrame:
    path = config.USER_CSV
    if not path.exists():
        return pd.DataFrame(columns=["account", "password", "role", "name", "staff_no"])
    df = pd.read_csv(path, dtype=str).fillna("")
    df.columns = [str(c).strip() for c in df.columns]
    for c in ("account", "password", "role", "name", "staff_no"):
        if c not in df.columns:
            df[c] = ""
    return df


def _load_oplog_csv() -> pd.DataFrame:
    path = config.OPERATION_LOG_CSV
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame(columns=config.OPERATION_LOG_COLUMNS)
    df = pd.read_csv(path, dtype=str).fillna("")
    df.columns = [str(c).strip() for c in df.columns]
    for c in config.OPERATION_LOG_COLUMNS:
        if c not in df.columns:
            df[c] = ""
    return df[list(config.OPERATION_LOG_COLUMNS)]


def _load_holidays() -> pd.DataFrame:
    path = config.INPUT_DIR / "calendar_year_holiday_template.xlsx"
    if not path.exists():
        return pd.DataFrame(columns=["region", "kind", "date", "note"])
    xl = pd.ExcelFile(path)
    mapping = {
        "CN_holiday": ("CN", "holiday"),
        "CN_workday": ("CN", "workday"),
        "HK_holiday": ("HK", "holiday"),
    }
    rows = []
    for sheet, (region, kind) in mapping.items():
        if sheet not in xl.sheet_names:
            continue
        df = pd.read_excel(xl, sheet)
        df.columns = [str(c).strip().lower() for c in df.columns]
        date_col = "date" if "date" in df.columns else df.columns[0]
        note_col = "note(optional)" if "note(optional)" in df.columns else (
            "note" if "note" in df.columns else None
        )
        for _, r in df.iterrows():
            iso = to_iso_date(r.get(date_col))
            if not iso:
                continue
            note = ""
            if note_col:
                note = str(r.get(note_col) or "").strip()
                if note.lower() == "nan":
                    note = ""
            rows.append((region, kind, iso, note))
    return pd.DataFrame(rows, columns=["region", "kind", "date", "note"])


def _insert_df(conn: sqlite3.Connection, table: str, columns: list[str], rows: list[tuple]) -> int:
    if not rows:
        conn.execute(f"DELETE FROM {table}")
        return 0
    cols_sql = ", ".join(f'"{c}"' if " " in c else c for c in columns)
    ph = ", ".join("?" for _ in columns)
    conn.execute(f"DELETE FROM {table}")
    conn.executemany(f"INSERT INTO {table} ({cols_sql}) VALUES ({ph})", rows)
    return len(rows)


def migrate(db_path: Path, *, force: bool) -> Path:
    report: list[str] = []
    report.append(f"ETL start {datetime.now().isoformat(timespec='seconds')}")
    report.append(f"source dir: {config.INPUT_DIR}")
    report.append(f"target db:  {db_path}")

    if db_path.exists() and not force:
        raise SystemExit(
            f"目标已存在：{db_path}\n若确认覆盖请加 --force（会删除后重建）。"
        )
    if db_path.exists():
        db_path.unlink()
        for suffix in ("-wal", "-shm"):
            p = Path(str(db_path) + suffix)
            if p.exists():
                p.unlink()

    # Force excel reads for source snapshot
    clear_data_cache()
    old_backend = config.DB_BACKEND
    config.DB_BACKEND = "excel"

    try:
        staff = load_staff_list()
        exp = load_project_experience()
        charge = load_charge_rate()
        sectors = load_sector_list()
        pl = load_project_list()
        cal = load_staff_calendar()
        users = _load_users_csv()
        oplog = _load_oplog_csv()
        holidays = _load_holidays()
    finally:
        config.DB_BACKEND = old_backend
        clear_data_cache()

    init_schema(db_path)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        # staff_list
        staff_cols = [
            "StaffNo", "Staff", "Chinese", "Grade", "Location", "Region",
            "Status", "CN_HK", "Plan_join_date", "Plan_leave_date",
        ]
        srows = []
        for _, r in staff.iterrows():
            srows.append((
                normalize_staff_no(r.get("StaffNo")),
                str(r.get("Staff") or "").strip(),
                str(r.get("Chinese") or "").strip(),
                str(r.get("Grade") or "").strip(),
                str(r.get("Location") or "").strip(),
                str(r.get("Region") or "").strip().replace("nan", ""),
                str(r.get("Status") or "active").strip().lower() or "active",
                derive_cn_hk(r.get("Location")),
                to_iso_date(r.get("Plan_join_date")),
                to_iso_date(r.get("Plan_leave_date")),
            ))
        n = _insert_df(conn, "staff_list", staff_cols, srows)
        report.append(f"staff_list: excel={len(staff)} inserted={n}")

        # project_list + row_version=1
        pl_cols = [
            "Opp_code", "Engagement_Name", "EP", "EM", "EP_StaffNo", "EM_StaffNo",
            "Project_direction", "Client_type", "Sector", "project_begin", "project_end",
            "actual_end_date", "budget", "FRR", "occupancy_type", "status",
            "material_path", "created_by", "updated_by", "row_version",
        ]
        prows = []
        for _, r in pl.iterrows():
            bud = r.get("budget")
            frr = r.get("FRR")
            opp = normalize_opp_code(r.get("Opp_code"))
            if opp is None or (isinstance(opp, float) and pd.isna(opp)) or pd.isna(opp):
                continue
            prows.append((
                str(opp),
                str(r.get("Engagement_Name") or "").strip(),
                str(r.get("EP") or "").strip(),
                str(r.get("EM") or "").strip(),
                normalize_staff_no(r.get("EP_StaffNo")),
                normalize_staff_no(r.get("EM_StaffNo")),
                str(r.get("Project_direction") or "").strip(),
                str(r.get("Client_type") or "").strip(),
                str(r.get("Sector") or "").strip(),
                to_iso_date(r.get("project_begin")),
                to_iso_date(r.get("project_end")),
                to_iso_date(r.get("actual_end_date")),
                None if _is_na(bud) else float(bud),
                None if _is_na(frr) else float(frr),
                str(r.get("occupancy_type") or "").strip(),
                str(r.get("status") or "").strip(),
                str(r.get("material_path") or "").strip().replace("nan", ""),
                str(r.get("created_by") or "").strip().replace("nan", ""),
                str(r.get("updated_by") or "").strip().replace("nan", ""),
                1,
            ))
        n = _insert_df(conn, "project_list", pl_cols, prows)
        report.append(f"project_list: excel={len(pl)} inserted={n}")

        # calendar
        cal_cols = [
            "staff_name", "StaffNo", "work_date", "day_type", "occupancy_type",
            "occupancy_ref", "Opp_code", "allocation_pct", "is_bookable",
            "last_updated", "office",
        ]
        crows = []
        bad_dates = 0
        for _, r in cal.iterrows():
            wd = to_iso_date(r.get("work_date"))
            if not wd:
                bad_dates += 1
                continue
            pct = r.get("allocation_pct")
            book = r.get("is_bookable")
            crows.append((
                str(r.get("staff_name") or "").strip(),
                normalize_staff_no(r.get("StaffNo")),
                wd,
                str(r.get("day_type") or "").strip(),
                _empty_to_none(r.get("occupancy_type")),
                _empty_to_none(r.get("occupancy_ref")),
                (lambda o: None if o is None or (isinstance(o, float) and pd.isna(o)) or pd.isna(o) else str(o))(
                    normalize_opp_code(r.get("Opp_code"))
                ),
                None if _is_na(pct) else float(pct),
                0 if (book is False or book == 0 or str(book).lower() == "false") else 1,
                str(r.get("last_updated") or "").strip(),
                str(r.get("office") or "").strip().replace("nan", ""),
            ))
        n = _insert_df(conn, "staff_calendar", cal_cols, crows)
        report.append(f"staff_calendar: excel={len(cal)} inserted={n} bad_dates={bad_dates}")

        # experience
        exp_cols = [
            "Staff", "StaffNo", "Project_Role", "Engagement name", "Opp_code",
            "EP", "EM", "Project_direction", "Client_type", "Sector",
        ]
        def _opp_str(v) -> str:
            o = normalize_opp_code(v)
            if o is None or (isinstance(o, float) and pd.isna(o)) or pd.isna(o):
                return ""
            return str(o)

        erows = []
        for _, r in exp.iterrows():
            erows.append((
                str(r.get("Staff") or "").strip(),
                normalize_staff_no(r.get("StaffNo")),
                str(r.get("Project_Role") or "").strip(),
                str(r.get("Engagement name") or "").strip(),
                _opp_str(r.get("Opp_code")),
                str(r.get("EP") or "").strip().replace("nan", ""),
                str(r.get("EM") or "").strip().replace("nan", ""),
                str(r.get("Project_direction") or "").strip().replace("nan", ""),
                str(r.get("Client_type") or "").strip().replace("nan", ""),
                str(r.get("Sector") or "").strip().replace("nan", ""),
            ))
        n = _insert_df(conn, "project_experience", exp_cols, erows)
        report.append(f"project_experience: excel={len(exp)} inserted={n}")

        # charge / sector
        ch_cols = ["Grade", "Hourly standard", "CN_HK", "Currency"]
        chrows = []
        for _, r in charge.iterrows():
            chrows.append((
                str(r.get("Grade") or "").strip(),
                float(r.get("Hourly standard") or 0),
                str(r.get("CN_HK") or "").strip(),
                str(r.get("Currency") or "").strip(),
            ))
        n = _insert_df(conn, "charge_rate", ch_cols, chrows)
        report.append(f"charge_rate: excel={len(charge)} inserted={n}")

        sec_cols = ["Sector", "Type"]
        secrows = [
            (str(r.get("Sector") or "").strip(), str(r.get("Type") or "").strip())
            for _, r in sectors.iterrows()
        ]
        n = _insert_df(conn, "sector_list", sec_cols, secrows)
        report.append(f"sector_list: excel={len(sectors)} inserted={n}")

        # users
        urows = [
            tuple(str(r.get(c) or "").strip() for c in ("account", "password", "role", "name", "staff_no"))
            for _, r in users.iterrows()
        ]
        n = _insert_df(conn, "app_user", ["account", "password", "role", "name", "staff_no"], urows)
        report.append(f"app_user: csv={len(users)} inserted={n}")

        # oplog
        orows = [tuple(str(r.get(c) or "") for c in config.OPERATION_LOG_COLUMNS) for _, r in oplog.iterrows()]
        n = _insert_df(conn, "operation_log", list(config.OPERATION_LOG_COLUMNS), orows)
        report.append(f"operation_log: csv={len(oplog)} inserted={n}")

        # holidays
        hrows = [tuple(r) for r in holidays.itertuples(index=False, name=None)]
        n = _insert_df(conn, "holiday_calendar", ["region", "kind", "date", "note"], hrows)
        report.append(f"holiday_calendar: template={len(holidays)} inserted={n}")

        # orphan calendar staff
        staff_nos = set(staff["StaffNo"].map(normalize_staff_no))
        cal_nos = set(cal["StaffNo"].map(normalize_staff_no))
        orphans = sorted(cal_nos - staff_nos - {""})
        report.append(f"orphan_calendar_staffnos: {len(orphans)}")
        if orphans[:20]:
            report.append("  sample: " + ", ".join(orphans[:20]))

        # duplicate free-ish check: same StaffNo+date count > 5 warn
        dup = (
            cal.assign(_sn=cal["StaffNo"].map(normalize_staff_no))
            .groupby(["_sn", "work_date"]).size().reset_index(name="n")
        )
        heavy = dup[dup["n"] > 5]
        report.append(f"calendar_days_with_gt5_rows: {len(heavy)}")

        conn.commit()
        chk = conn.execute("PRAGMA integrity_check").fetchone()[0]
        report.append(f"PRAGMA integrity_check: {chk}")
        ver = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
        report.append(f"schema_version: {ver}")
    finally:
        conn.close()

    report_path = db_path.parent / f"migrate_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    report_path.write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    print(f"\nReport: {report_path}")
    return report_path


def main() -> None:
    ap = argparse.ArgumentParser(description="Migrate Excel/CSV → staffing.db")
    ap.add_argument("--db", type=Path, default=config.DATABASE_PATH, help="output .db path")
    ap.add_argument("--force", action="store_true", help="overwrite existing db")
    args = ap.parse_args()
    migrate(args.db.resolve(), force=args.force)
    print("\nNext: restart Streamlit（默认已是 sqlite；逃生可用 STAFFING_DB_BACKEND=excel）。")


if __name__ == "__main__":
    main()
