"""D2 竞态冒烟：双进程争写同一人同日 → 一成一败（CAPACITY / STALE / BUSY）。

用法（在 staffing_utils 下）:
  set STAFFING_DB_BACKEND=sqlite
  set PYTHONPATH=.
  python tools/smoke_d2_race.py

默认用 STAFFING_DATABASE_PATH / 0 Database/staffing.db。
会写入临时 Opp RACE*，结束后尽量删除相关行。
"""
from __future__ import annotations

import multiprocessing as mp
import os
import sys
import time
import traceback
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("STAFFING_DB_BACKEND", "sqlite")


def _worker(tag: str, opp: str, staff_no: str, day: str, barrier: mp.Barrier, q: mp.Queue) -> None:
    try:
        import pandas as pd
        from src import config
        from src.data_loader import clear_data_cache
        from src.write_errors import WriteConflictError
        from src.write_gateway import write_staffing_bundle

        config.DB_BACKEND = "sqlite"
        clear_data_cache()

        d = pd.Timestamp(day)
        pl = pd.DataFrame([{
            "Opp_code": opp,
            "Engagement_Name": f"race-{tag}",
            "EP": "", "EM": "", "EP_StaffNo": "", "EM_StaffNo": "",
            "Project_direction": "", "Client_type": "", "Sector": "",
            "project_begin": d.strftime("%Y-%m-%d"),
            "project_end": d.strftime("%Y-%m-%d"),
            "actual_end_date": "",
            "budget": 1.0, "FRR": 0.2,
            "occupancy_type": "confirmed",
            "status": "in_progress",
            "material_path": "", "created_by": "race", "updated_by": "race",
            "row_version": 1,
        }])
        cal = pd.DataFrame([{
            "staff_name": staff_no,
            "StaffNo": staff_no,
            "work_date": d,
            "day_type": "workday",
            "occupancy_type": "confirmed",
            "occupancy_ref": f"race-{tag}",
            "Opp_code": opp,
            "allocation_pct": 100.0,
            "is_bookable": False,
            "last_updated": "",
            "office": "",
        }])

        barrier.wait(timeout=30)
        time.sleep(0.01)  # 尽量贴近同时提交
        try:
            write_staffing_bundle(
                project_list=pl,
                staff_calendar=cal,
                touched_opps=[opp],
                expected_versions=None,
                capacity_check=True,
                log={
                    "operator": "race",
                    "role": "system",
                    "source": "smoke",
                    "action_type": "race",
                    "opp_code": opp,
                    "staff_no": staff_no,
                    "target_table": "project_list",
                    "summary": f"d2-race-{tag}",
                    "level": "P2",
                },
            )
            q.put((tag, "ok", ""))
        except WriteConflictError as e:
            q.put((tag, e.kind, e.ui_message()))
    except Exception as e:
        q.put((tag, "error", f"{e}\n{traceback.format_exc()}"))


def _pick_free_staff_day():
    import pandas as pd
    from src.capacity import check_capacity
    from src.data_loader import clear_data_cache, load_staff_calendar, load_staff_list

    clear_data_cache()
    staff = load_staff_list()
    cal = load_staff_calendar()
    active = staff[staff["Status"].astype(str).str.lower() == "active"] if "Status" in staff.columns else staff
    # 找近期工作日
    today = date.today()
    days = [today + timedelta(days=i) for i in range(1, 45)]
    days = [d for d in days if d.weekday() < 5]
    for _, row in active.head(40).iterrows():
        no = str(row.get("StaffNo") or "").strip()
        if not no:
            continue
        for d in days:
            cap = check_capacity(no, d, d, "confirmed", 100, cal=cal, holidays=None)
            if cap.ok:
                return no, d.isoformat()
    raise RuntimeError("找不到可订的员工/日期用于竞态测试")


def _cleanup(opps: list[str], staff_no: str, day: str) -> None:
    from src.data_loader import clear_data_cache
    from src.db import write_transaction
    from src.sqlite_store import (
        load_project_list_df,
        load_staff_calendar_df,
        save_project_list_df,
        save_staff_calendar_df,
    )
    from src.write_txn import _opp_str

    touched = {_opp_str(o) for o in opps}
    with write_transaction() as conn:
        pl = load_project_list_df(conn=conn)
        if not pl.empty:
            pl = pl.loc[~pl["Opp_code"].map(_opp_str).isin(touched)].copy()
            save_project_list_df(pl, conn=conn)
        cal = load_staff_calendar_df(conn=conn)
        if not cal.empty:
            mask = cal["Opp_code"].map(_opp_str).isin(touched)
            cal = cal.loc[~mask].copy()
            save_staff_calendar_df(cal, conn=conn)
    clear_data_cache()


def main() -> int:
    from src import config
    from src.db import connect

    config.DB_BACKEND = "sqlite"
    print(f"DB_BACKEND={config.DB_BACKEND}")
    print(f"DATABASE_PATH={config.DATABASE_PATH}")
    connect(check_schema=True).close()

    staff_no, day = _pick_free_staff_day()
    opp_a, opp_b = "RACE9001", "RACE9002"
    print(f"target staff={staff_no} day={day} opps={opp_a},{opp_b}")

    # 预清理
    try:
        _cleanup([opp_a, opp_b], staff_no, day)
    except Exception as e:
        print(f"pre-clean warn: {e}")

    ctx = mp.get_context("spawn")
    barrier = ctx.Barrier(2)
    q: mp.Queue = ctx.Queue()
    p1 = ctx.Process(target=_worker, args=("A", opp_a, staff_no, day, barrier, q))
    p2 = ctx.Process(target=_worker, args=("B", opp_b, staff_no, day, barrier, q))
    p1.start()
    p2.start()
    p1.join(timeout=120)
    p2.join(timeout=120)

    results = []
    while not q.empty():
        results.append(q.get_nowait())

    print("results:", results)
    oks = [r for r in results if r[1] == "ok"]
    fails = [r for r in results if r[1] in ("capacity", "stale", "busy")]
    errors = [r for r in results if r[1] == "error"]

    ok = len(oks) == 1 and len(fails) == 1 and not errors and len(results) == 2
    if ok:
        print("PASS: 一成一败（产能/忙/过期冲突）")
    else:
        print("FAIL: 期望恰好 1 ok + 1 conflict")
        for r in results:
            print(" ", r)

    try:
        _cleanup([opp_a, opp_b], staff_no, day)
    except Exception as e:
        print(f"post-clean warn: {e}")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
