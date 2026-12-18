"""冒烟：修改页新鲜读路径（切片 / fresh PL / for_opp）。"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data_loader import (  # noqa: E402
    clear_data_cache,
    load_project_list,
    load_project_list_fresh,
    load_staff_calendar_for_opp,
    load_staff_calendar_range,
    load_staff_list,
    normalize_opp_code,
    normalize_staff_no,
)
from src.modify_steps import _calendar_for_capacity, _project_bookings  # noqa: E402


def main() -> None:
    clear_data_cache()
    pl_c = load_project_list()
    pl_f = load_project_list_fresh()
    assert len(pl_c) == len(pl_f), (len(pl_c), len(pl_f))
    print(f"OK PL fresh == cached rows: {len(pl_f)}")

    staff = load_staff_list()
    assert not staff.empty
    print(f"OK staff list: {len(staff)}")

    hit = pl_f.dropna(subset=["Opp_code"]).head(1)
    assert not hit.empty, "no project"
    opp = normalize_opp_code(hit.iloc[0]["Opp_code"])
    book = load_staff_calendar_for_opp(opp)
    book2 = _project_bookings(opp)
    assert len(book) == len(book2)
    print(f"OK for_opp {opp}: {len(book)} rows")

    nos = []
    if not book.empty:
        nos = [normalize_staff_no(x) for x in book["StaffNo"].tolist() if normalize_staff_no(x)][:3]
    if not nos:
        nos = [normalize_staff_no(x) for x in staff["StaffNo"].head(3).tolist() if normalize_staff_no(x)]
    today = date.today()
    sl = load_staff_calendar_range(today - timedelta(days=14), today + timedelta(days=60), staff_nos=nos)
    print(f"OK range slice staff={nos} rows={len(sl)}")

    cap = _calendar_for_capacity(
        nos,
        [(today, today + timedelta(days=10), 100)],
    )
    print(f"OK capacity helper rows={len(cap)}")
    print("ALL OK")


if __name__ == "__main__":
    main()
