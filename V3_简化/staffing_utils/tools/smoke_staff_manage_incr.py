"""冒烟：员工管理增量读/写（不整表 calendar / staff_list）。"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data_loader import (  # noqa: E402
    clear_data_cache,
    load_staff_calendar_for_staff,
    load_staff_list,
    normalize_staff_no,
    staff_calendar_date_bounds,
)
from src.sqlite_store import (  # noqa: E402
    staff_nos_present_in_calendar,
    upsert_staff_list_df,
)
from src.staff_roster import occupancy_on_or_after  # noqa: E402
from src.write_gateway import write_staff_list_rows  # noqa: E402


def main() -> None:
    clear_data_cache()
    staff = load_staff_list()
    assert not staff.empty
    print(f"OK staff list rows={len(staff)}")

    lo, hi = staff_calendar_date_bounds()
    assert lo and hi and lo <= hi
    print(f"OK cal bounds {lo}..{hi}")

    present = staff_nos_present_in_calendar()
    assert present
    print(f"OK distinct staff in cal={len(present)}")

    hit = staff[staff["Status"].astype(str).str.lower() == "active"].iloc[0]
    sn = normalize_staff_no(hit["StaffNo"])
    cal = load_staff_calendar_for_staff(sn)
    print(f"OK staff cal {sn} rows={len(cal)}")

    row = staff[staff["StaffNo"].map(normalize_staff_no) == sn].iloc[0]
    n = upsert_staff_list_df(pd.DataFrame([row]))
    assert n == 1
    print(f"OK upsert_staff_list_df n={n}")

    hits = occupancy_on_or_after(sn, date.today())
    print(f"OK occupancy_on_or_after hits={len(hits)}")

    before = str(row.get("Region") or "")
    tmp = before + ("_x" if not before.endswith("_x") else "")
    df = pd.DataFrame([row]).copy()
    df["Region"] = tmp
    write_staff_list_rows(
        df,
        action_type="staff_update",
        staff_no=sn,
        summary=f"smoke toggle Region {before}→{tmp}",
        level="P2",
    )
    mid = load_staff_list()
    mid_r = mid[mid["StaffNo"].map(normalize_staff_no) == sn].iloc[0]
    assert str(mid_r.get("Region") or "") == tmp, (mid_r.get("Region"), tmp)
    df2 = pd.DataFrame([mid_r]).copy()
    df2["Region"] = before
    write_staff_list_rows(
        df2,
        action_type="staff_update",
        staff_no=sn,
        summary=f"smoke restore Region →{before}",
        level="P2",
    )
    print("OK write_staff_list_rows roundtrip")
    print("ALL OK")


if __name__ == "__main__":
    main()
