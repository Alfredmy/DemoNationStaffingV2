"""冒烟：tentative EM 写库后应挤出其它项目重叠 Member tentative 并补位。

用法（staffing_utils）:
  set PYTHONPATH=.
  python tools/smoke_tentative_em_backfill.py
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.auth import authenticate, login_session, logout_session
from src.convert import release_tentatives_for_confirmed_staff
from src.data_loader import clear_data_cache, load_all, load_project_list, normalize_opp_code
from src.data_writer import now_stamp
from src.lifecycle import cancel_project
from src.write_gateway import write_project_list, write_staff_calendar

RESULTS: list[tuple[str, bool, str]] = []


def _ok(case: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((case, bool(cond), detail if not cond else (detail or "ok")))
    mark = "PASS" if cond else "FAIL"
    print(f"  [{mark}] {case}" + (f" — {detail}" if detail and not cond else ""))


def _login() -> None:
    u = authenticate("admin01", "Admin123456")
    assert u is not None
    login_session(u)


def _ensure_pl(opp: str, *, em_no: str = "", em_name: str = "", status: str = "in_progress") -> None:
    clear_data_cache()
    pl = load_project_list()
    for c in ("status", "EM_StaffNo", "EP_StaffNo", "actual_end_date", "material_path", "created_by", "updated_by"):
        if c not in pl.columns:
            pl[c] = ""
        else:
            pl[c] = pl[c].astype(object)
    key = str(normalize_opp_code(opp) or opp)
    mask = pl["Opp_code"].map(normalize_opp_code).astype(str) == key
    begin, end = date(2026, 11, 2), date(2026, 11, 20)
    row = {
        "Opp_code": key,
        "FRR": 0.2,
        "Engagement_Name": f"Smoke {key}",
        "EP": "Smoke EP",
        "EM": em_name or "",
        "EP_StaffNo": "",
        "EM_StaffNo": em_no or "",
        "Project_direction": "Outbound",
        "Client_type": "Other",
        "Sector": "Other",
        "project_begin": begin.strftime("%d/%m/%Y"),
        "project_end": end.strftime("%d/%m/%Y"),
        "budget": 200000,
        "occupancy_type": "tentative",
        "status": status,
        "material_path": "",
        "actual_end_date": "",
        "created_by": "smoke",
        "updated_by": "smoke",
    }
    if mask.any():
        for k, v in row.items():
            if k not in pl.columns:
                pl[k] = ""
                pl[k] = pl[k].astype(object)
            pl.loc[mask, k] = v
    else:
        for k in row:
            if k not in pl.columns:
                pl[k] = ""
        pl = pd.concat([pl, pd.DataFrame([row])], ignore_index=True)
    write_project_list(pl, action_type="smoke", source="tool", opp_code=key, summary="smoke", skip_log=True)
    clear_data_cache()


def _clear_opp_cal(opp: str) -> None:
    clear_data_cache()
    cal = load_all()["calendar"].copy()
    if not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])
    key = str(normalize_opp_code(opp) or opp)
    mask = (
        (cal["Opp_code"].map(normalize_opp_code).astype(str) == key)
        & (cal["occupancy_type"].astype(str).str.lower().isin(["tentative", "confirmed"]))
    )
    cal = cal.loc[~mask].copy()
    write_staff_calendar(cal, action_type="smoke", source="tool", opp_code=key, summary="", skip_log=True)
    clear_data_cache()


def _book(opp: str, staff_no: str, name: str, b: date, e: date, pct: int = 100) -> None:
    clear_data_cache()
    cal = load_all()["calendar"].copy()
    if not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])
    stamp = now_stamp()
    key = str(normalize_opp_code(opp) or opp)
    rows = []
    cur = b
    while cur <= e:
        if cur.weekday() < 5:
            rows.append({
                "staff_name": name, "StaffNo": staff_no,
                "work_date": pd.Timestamp(cur),
                "day_type": "workday", "occupancy_type": "tentative",
                "occupancy_ref": f"Smoke {key}", "Opp_code": key,
                "allocation_pct": pct, "is_bookable": False, "last_updated": stamp,
            })
        cur += timedelta(days=1)
    if rows:
        cal = pd.concat([cal, pd.DataFrame(rows)], ignore_index=True)
        write_staff_calendar(cal, action_type="smoke", source="tool", opp_code=key, summary="", skip_log=True)
        clear_data_cache()


def _has_booking(opp: str, staff_no: str, day: date) -> bool:
    clear_data_cache()
    cal = load_all()["calendar"]
    cal = cal.copy()
    cal["work_date"] = pd.to_datetime(cal["work_date"])
    key = str(normalize_opp_code(opp) or opp)
    sub = cal[
        (cal["StaffNo"].astype(str) == str(staff_no))
        & (cal["Opp_code"].map(normalize_opp_code).astype(str) == key)
        & (cal["work_date"] == pd.Timestamp(day))
        & (cal["occupancy_type"].astype(str).str.lower() == "tentative")
    ]
    return not sub.empty


def main() -> int:
    print("smoke_tentative_em_backfill · begin")
    _login()
    staff = load_all()["staff"]
    # 选职级在 EM 池内的人
    from src.em_rules import is_em_grade
    hit = staff[staff["Grade"].astype(str).str.strip().str.upper().map(is_em_grade)]
    assert not hit.empty
    no = str(hit.iloc[0]["StaffNo"]).replace(".0", "")
    name = str(hit.iloc[0].get("Staff") or no)
    print(f"  using staff {name}({no})")

    opp_mem = "TESTRND_BF_M"
    opp_em = "TESTRND_BF_E"
    b, e = date(2026, 12, 1), date(2026, 12, 5)

    _clear_opp_cal(opp_mem)
    _clear_opp_cal(opp_em)
    _ensure_pl(opp_mem)
    _ensure_pl(opp_em, em_no=no, em_name=name)
    _book(opp_mem, no, name, b, e, 100)
    _book(opp_em, no, name, b, e, 100)

    _ok("setup: member tent 有人", _has_booking(opp_mem, no, b))
    _ok("setup: em tent 有人", _has_booking(opp_em, no, b))

    notes = release_tentatives_for_confirmed_staff(
        [no], exclude_opp=opp_em, trigger="tentative_em",
    )
    print(f"  backfill notes: {notes or '(empty)'}")
    _ok("release 有变更摘要", bool(notes), notes)
    _ok("EM 项目仍保留", _has_booking(opp_em, no, b))
    _ok("Member 项目已挤出该人", not _has_booking(opp_mem, no, b))

    # 清理
    cancel_project(opp_mem)
    cancel_project(opp_em)
    _clear_opp_cal(opp_mem)
    _clear_opp_cal(opp_em)
    logout_session()

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n=== Summary: {len(RESULTS) - len(failed)}/{len(RESULTS)} passed ===")
    for c, ok, d in failed:
        print(f"  FAIL {c}: {d}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
