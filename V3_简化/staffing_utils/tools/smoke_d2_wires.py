"""D2 写路径接线冒烟：lifecycle cancel/early_finish/restore + row_version 语义。

用法（在 staffing_utils 下）:
  set PYTHONPATH=.
  python tools/smoke_d2_wires.py   （默认已是 sqlite）

用一次性 Opp WIRE9001，不碰真实数据；结束后清理 PL/日历行。
"""
from __future__ import annotations

import sys
import time
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src import config  # noqa: E402
from src.capacity import check_capacity  # noqa: E402
from src.data_loader import clear_data_cache, load_project_list, load_staff_calendar, load_staff_list  # noqa: E402
from src.db import write_transaction  # noqa: E402
from src.lifecycle import cancel_project, early_finish_project, restore_project  # noqa: E402
from src.sqlite_store import load_project_list_df, load_staff_calendar_df, save_project_list_df, save_staff_calendar_df  # noqa: E402
from src.write_errors import WriteConflictError  # noqa: E402
from src.write_gateway import write_project_list, write_staffing_bundle  # noqa: E402
from src.write_txn import _opp_str, read_row_version  # noqa: E402

OPP = "WIRE9001"
RESULTS: list[tuple[str, bool, str]] = []


def _ok(case: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((case, bool(cond), detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {case}" + (f" — {detail}" if detail and not cond else ""))


def _pick_free_staff_days(n: int = 5):
    clear_data_cache()
    staff = load_staff_list()
    cal = load_staff_calendar()
    active = staff[staff["Status"].astype(str).str.lower() == "active"] if "Status" in staff.columns else staff
    today = date.today()
    days = [today + timedelta(days=i) for i in range(10, 40) if (today + timedelta(days=i)).weekday() < 5]
    for _, row in active.head(60).iterrows():
        no = str(row.get("StaffNo") or "").strip()
        if not no:
            continue
        picked = []
        for d in days:
            cap = check_capacity(no, d, d, "confirmed", 100, cal=cal, holidays=None)
            if cap.ok:
                picked.append(d)
                if len(picked) >= n:
                    return no, row.get("Staff") or no, picked
    raise RuntimeError("找不到连续可订员工")


def _cleanup():
    with write_transaction() as conn:
        pl = load_project_list_df(conn=conn)
        pl = pl.loc[pl["Opp_code"].map(_opp_str) != OPP].copy()
        save_project_list_df(pl, conn=conn)
        cal = load_staff_calendar_df(conn=conn)
        cal = cal.loc[cal["Opp_code"].map(_opp_str) != OPP].copy()
        save_staff_calendar_df(cal, conn=conn)
    clear_data_cache()


def main() -> int:
    from src.db import connect

    connect(check_schema=True).close()
    _cleanup()  # 预清理

    staff_no, staff_name, days = _pick_free_staff_days(5)
    b, e = days[0], days[-1]
    print(f"staff={staff_no} {staff_name} · {b}..{e}")

    # --- 1. 创建（bundle，None=新建） ---
    pl_row = pd.DataFrame([{
        "Opp_code": OPP, "Engagement_Name": "wire-smoke", "EP": "", "EM": "",
        "EP_StaffNo": "", "EM_StaffNo": "", "Project_direction": "", "Client_type": "",
        "Sector": "", "project_begin": b.strftime("%Y-%m-%d"), "project_end": e.strftime("%Y-%m-%d"),
        "actual_end_date": "", "budget": 1.0, "FRR": 0.2,
        "occupancy_type": "confirmed", "status": "in_progress", "material_path": "",
        "created_by": "smoke", "updated_by": "smoke", "row_version": 1,
    }])
    cal_rows = pd.DataFrame([{
        "staff_name": staff_name, "StaffNo": staff_no, "work_date": pd.Timestamp(d),
        "day_type": "workday", "occupancy_type": "confirmed", "occupancy_ref": "wire-smoke",
        "Opp_code": OPP, "allocation_pct": 100.0, "is_bookable": False,
        "last_updated": "", "office": "",
    } for d in days])
    t0 = time.time()
    write_staffing_bundle(
        project_list=pl_row, staff_calendar=cal_rows,
        touched_opps=[OPP], expected_versions=None, capacity_check=True,
        log={"operator": "smoke", "role": "tool", "source": "tool",
             "action_type": "smoke-create", "opp_code": OPP,
             "target_table": "project_list", "summary": "wire create", "level": "P2"},
    )
    dt_create = time.time() - t0
    clear_data_cache()
    pl = load_project_list()
    row = pl.loc[pl["Opp_code"].map(_opp_str) == OPP].iloc[0]
    _ok("create: PL 行存在", _opp_str(row["Opp_code"]) == OPP)
    _ok("create: row_version=1", read_row_version(row) == 1, str(read_row_version(row)))
    cal = load_staff_calendar()
    n_rows = len(cal.loc[(cal["Opp_code"].map(_opp_str) == OPP)])
    _ok(f"create: 日历 {len(days)} 行", n_rows == len(days), f"got {n_rows}")
    _ok(f"create: 事务耗时 {dt_create:.1f}s < 10s", dt_create < 10, f"{dt_create:.1f}s")

    # --- 2. 重复 create（None=新建，已存在 → stale） ---
    try:
        write_staffing_bundle(
            project_list=pl_row, touched_opps=[OPP], expected_versions=None,
            log={"operator": "smoke", "role": "tool", "source": "tool",
                 "action_type": "smoke-dup", "opp_code": OPP,
                 "target_table": "project_list", "summary": "dup", "level": "P2"},
        )
        _ok("dup-create: 应抛 stale", False)
    except WriteConflictError as ex:
        _ok("dup-create: stale", ex.kind == WriteConflictError.STALE, ex.kind)

    # --- 3. 乐观锁错误版本 → stale ---
    try:
        write_project_list(
            pl_row, action_type="smoke", source="tool", opp_code=OPP, skip_log=True,
            touched_opps=[OPP], expected_versions={OPP: 999},
        )
        _ok("optimistic: 应抛 stale", False)
    except WriteConflictError as ex:
        _ok("optimistic: stale", ex.kind == WriteConflictError.STALE, ex.kind)

    # --- 4. cancel（mock 登录人） ---
    with patch("src.lifecycle.current_account", return_value="smoke"), \
         patch("src.lifecycle.current_role", return_value="admin"):
        ok, msg = cancel_project(OPP)
    _ok("cancel: 返回成功", ok, msg)
    clear_data_cache()
    pl = load_project_list()
    row = pl.loc[pl["Opp_code"].map(_opp_str) == OPP].iloc[0]
    _ok("cancel: status=cancelled", str(row.get("status")).lower() == "cancelled", str(row.get("status")))
    _ok("cancel: row_version=2", read_row_version(row) == 2, str(read_row_version(row)))
    cal = load_staff_calendar()
    n_after = len(cal.loc[(cal["Opp_code"].map(_opp_str) == OPP)])
    _ok("cancel: 日历占用清零", n_after == 0, f"got {n_after}")

    # --- 5. restore ---
    with patch("src.lifecycle.current_account", return_value="smoke"), \
         patch("src.lifecycle.current_role", return_value="admin"):
        ok, msg = restore_project(OPP)
    _ok("restore: 返回成功", ok, msg)
    clear_data_cache()
    pl = load_project_list()
    row = pl.loc[pl["Opp_code"].map(_opp_str) == OPP].iloc[0]
    _ok("restore: status=in_progress", str(row.get("status")).lower() == "in_progress")
    _ok("restore: row_version=3", read_row_version(row) == 3, str(read_row_version(row)))

    # --- 6. 重新补日历 + early_finish（中途截断） ---
    write_staffing_bundle(
        staff_calendar=cal_rows, touched_opps=[OPP], expected_versions={},
        capacity_check=True,
    )
    clear_data_cache()
    cal = load_staff_calendar()
    n_mid = len(cal.loc[(cal["Opp_code"].map(_opp_str) == OPP)])
    _ok("rebook: 日历行恢复", n_mid == len(days), f"got {n_mid}")

    cut = days[2]  # 保留前 3 天，释放后 2 天
    with patch("src.lifecycle.current_account", return_value="smoke"), \
         patch("src.lifecycle.current_role", return_value="admin"):
        ok, msg = early_finish_project(OPP, cut)
    _ok("early_finish: 返回成功", ok, msg)
    clear_data_cache()
    pl = load_project_list()
    row = pl.loc[pl["Opp_code"].map(_opp_str) == OPP].iloc[0]
    _ok("early_finish: status=finished", str(row.get("status")).lower() == "finished")
    cal = load_staff_calendar()
    opp_cal = cal.loc[(cal["Opp_code"].map(_opp_str) == OPP)]
    kept = opp_cal[pd.to_datetime(opp_cal["work_date"]) <= pd.Timestamp(cut)]
    gone = opp_cal[pd.to_datetime(opp_cal["work_date"]) > pd.Timestamp(cut)]
    _ok("early_finish: 截断日前保留 3 行", len(kept) == 3, f"got {len(kept)}")
    _ok("early_finish: 截断日后清零", len(gone) == 0, f"got {len(gone)}")

    _cleanup()
    clear_data_cache()
    pl = load_project_list()
    _ok("cleanup: PL 无残留", (pl["Opp_code"].map(_opp_str) == OPP).sum() == 0)

    fails = [r for r in RESULTS if not r[1]]
    print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL'} ({len(RESULTS)} cases)")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())