"""日历延长 src 冒烟（默认 dry-run，不写库）。

用法（在 staffing_utils 目录）:
  python tools/test_calendar_year.py
  python tools/test_calendar_year.py --year 2027
  python tools/test_calendar_year.py --commit   # 真写库，慎用
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.calendar_year import (  # noqa: E402
    extend_calendar_year,
    parse_holiday_workbook,
    patch_holidays_force,
    preview_extend,
    preview_patch,
    template_path,
    year_already_present,
)
from src.data_loader import clear_data_cache  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2027)
    ap.add_argument("--xlsx", type=str, default="", help="默认 0 Database 模板")
    ap.add_argument("--commit", action="store_true", help="真正写库（默认 dry-run）")
    ap.add_argument("--patch-only", action="store_true", help="只测修订预览")
    args = ap.parse_args()

    xlsx = Path(args.xlsx) if args.xlsx else template_path()
    print("template:", xlsx, "exists=", xlsx.is_file())
    plan, errs = parse_holiday_workbook(xlsx, year=args.year)
    if errs or plan is None:
        print("PARSE FAIL:")
        for e in errs:
            print(" -", e)
        return 1
    print(
        "PARSE OK:",
        f"CN_holiday={len(plan.cn_holiday)}",
        f"CN_workday={len(plan.cn_workday)}",
        f"HK_holiday={len(plan.hk_holiday)}",
    )
    print(" sample CN_holiday", sorted(plan.cn_holiday)[:5])
    print(" sample CN_workday", sorted(plan.cn_workday)[:5])
    print(" sample HK_holiday", sorted(plan.hk_holiday)[:5])

    clear_data_cache()
    present = year_already_present(args.year)
    print("year_already_present", args.year, present)

    if args.patch_only:
        prev = preview_patch(plan)
        print("PATCH PREVIEW:", prev.message)
        print(" occupied_hits", len(prev.occupied_hits), "rows_to_force", prev.rows_to_force)
        if args.commit:
            ok, msg, _ = patch_holidays_force(plan, commit=True, operator="smoke")
            print("PATCH COMMIT:", ok, msg)
        else:
            ok, msg, _ = patch_holidays_force(plan, commit=False)
            print("PATCH DRY-RUN:", ok, msg)
        return 0 if ok else 1

    prev = preview_extend(plan)
    print("EXTEND PREVIEW:", prev.message)
    print(
        " active", prev.active_staff,
        "CN/HK", prev.cn_staff, prev.hk_staff,
        "new_rows", prev.new_rows,
        "already", prev.already_present,
    )
    ok, msg, _ = extend_calendar_year(plan, commit=args.commit, operator="smoke")
    print(("EXTEND COMMIT:" if args.commit else "EXTEND DRY-RUN:"), ok, msg)
    if prev.already_present and not args.commit:
        # 同年已存在时 dry-run 修订路径也跑一下
        p2 = preview_patch(plan)
        print("PATCH PREVIEW (year exists):", p2.message)
    return 0 if (ok or prev.already_present) else 1


if __name__ == "__main__":
    raise SystemExit(main())
