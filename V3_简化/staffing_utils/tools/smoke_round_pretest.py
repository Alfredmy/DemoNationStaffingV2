"""本轮上线前冒烟：Opp 拦截 / EM 职级 / 档期摘要 / 恢复项目 / 列表去「已到期」标签。

用法（在 staffing_utils 下）:
  set PYTHONPATH=.
  python tools/smoke_round_pretest.py

会写入临时 Opp TESTRND*，结束后标 cancelled 并尽量清日历。
"""
from __future__ import annotations

import sys
import traceback
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.auth import authenticate, login_session, logout_session
from src.booking_segments import apply_segments, fmt_seg_range, fmt_segments_span
from src.data_loader import clear_data_cache, load_all, load_project_list, normalize_opp_code
from src.data_writer import now_stamp
from src.em_rules import EM_GRADES, EP_GRADES, em_staff_pool, is_em_grade
from src.lifecycle import (
    allocate_opp_for_create,
    cancel_project,
    early_finish_project,
    is_overdue_active,
    opp_exists_msg,
    resolve_opp_for_create,
    restore_project,
)
from src.write_gateway import write_project_list, write_staff_calendar

RESULTS: list[tuple[str, bool, str]] = []


def _ok(case: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((case, bool(cond), detail if not cond else (detail or "ok")))
    mark = "PASS" if cond else "FAIL"
    print(f"  [{mark}] {case}" + (f" — {detail}" if detail and not cond else ""))


def _login(account: str, password: str) -> None:
    u = authenticate(account, password)
    assert u is not None, f"login failed {account}"
    login_session(u)


def _ensure_pl_row(opp: str, *, occ: str, begin: date, end: date, status: str = "in_progress") -> None:
    clear_data_cache()
    pl = load_project_list()
    for c in (
        "status", "material_path", "actual_end_date", "created_by", "updated_by",
        "EP_StaffNo", "EM_StaffNo",
    ):
        if c not in pl.columns:
            pl[c] = ""
        else:
            pl[c] = pl[c].astype(object)
    key = str(normalize_opp_code(opp) or opp)
    mask = pl["Opp_code"].map(normalize_opp_code).astype(str) == key
    row = {
        "Opp_code": key,
        "FRR": 0.2,
        "Engagement_Name": f"Smoke {key}",
        "EP": "Smoke EP",
        "EM": "Smoke EM",
        "EP_StaffNo": "",
        "EM_StaffNo": "",
        "Project_direction": "Outbound",
        "Client_type": "Other",
        "Sector": "Other",
        "project_begin": begin.strftime("%d/%m/%Y"),
        "project_end": end.strftime("%d/%m/%Y"),
        "budget": 200000,
        "occupancy_type": occ,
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
    write_project_list(pl, action_type="smoke", source="tool", opp_code=key, summary="smoke ensure", skip_log=True)
    clear_data_cache()


def _book_one(opp: str, staff_no: str, name: str, b: date, e: date) -> None:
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
                "day_type": "workday", "occupancy_type": "confirmed",
                "occupancy_ref": f"Smoke {key}", "Opp_code": key,
                "allocation_pct": 100, "is_bookable": False, "last_updated": stamp,
            })
        cur += timedelta(days=1)
    if rows:
        cal = pd.concat([cal, pd.DataFrame(rows)], ignore_index=True)
        write_staff_calendar(cal, action_type="smoke", source="tool", opp_code=key, summary="", skip_log=True)
        clear_data_cache()


def _pl_status(opp: str) -> str:
    clear_data_cache()
    pl = load_project_list()
    key = str(normalize_opp_code(opp) or opp)
    hit = pl[pl["Opp_code"].map(normalize_opp_code).astype(str) == key]
    if hit.empty:
        return ""
    return str(hit.iloc[0].get("status") or "").strip().lower()


def test_em_grades() -> None:
    print("\n=== EM grades ===")
    _ok("EM_GRADES 仅 D/C/B1–B3", EM_GRADES == ("D", "C", "B1", "B2", "B3"), str(EM_GRADES))
    _ok("P/E 不在 EM", "P" not in EM_GRADES and "E" not in EM_GRADES)
    _ok("EP 仍为 P/E", EP_GRADES == ("P", "E"), str(EP_GRADES))
    _ok("is_em_grade(D)", is_em_grade("D"))
    _ok("not is_em_grade(P)", not is_em_grade("P"))
    pool = em_staff_pool()
    if pool is not None and not pool.empty:
        g = set(pool["Grade"].astype(str).str.strip().str.upper().unique())
        _ok("EM pool 无 P/E", not (g & {"P", "E"}), str(sorted(g)))
        _ok("EM pool ⊆ EM_GRADES", g <= set(EM_GRADES), str(sorted(g)))
    else:
        _ok("EM pool 非空", False, "empty")


def test_opp_dup_msgs() -> None:
    print("\n=== Opp duplicate block ===")
    _ok(
        "Admin 文案",
        "【修改项目】" in opp_exists_msg("PRJX", partner=False)
        and "PRJX" in opp_exists_msg("PRJX", partner=False),
        opp_exists_msg("PRJX", partner=False),
    )
    _ok(
        "Partner 文案",
        "联系管理员" in opp_exists_msg("PRJX", partner=True),
        opp_exists_msg("PRJX", partner=True),
    )
    pl = load_project_list()
    assert not pl.empty
    exist = str(normalize_opp_code(pl.iloc[0]["Opp_code"]))
    mode, msg = resolve_opp_for_create(exist, partner=False)
    _ok("已存在 → block", mode == "block", f"{mode} {msg}")
    _ok("block 文案含 code", exist in msg, msg)
    a, e = allocate_opp_for_create(exist, partner=True)
    _ok("allocate 空+err", a == "" and "联系管理员" in e, f"{a!r} {e}")
    mode2, _ = resolve_opp_for_create("__TESTRND_NEVER__", partner=False)
    _ok("不存在 → ok", mode2 == "ok")


def test_schedule_fmt() -> None:
    print("\n=== Schedule summary fmt ===")
    _ok(
        "同月缩短",
        fmt_seg_range(date(2026, 11, 2), date(2026, 11, 12)) == "2026/11/02–12",
    )
    b = apply_segments(
        {},
        [
            (date(2026, 11, 2), date(2026, 11, 12), 50),
            (date(2026, 11, 13), date(2026, 11, 27), 100),
        ],
    )
    s = fmt_segments_span(b)
    _ok("紧凑串用 · 不用 @", "·" in s and "@" not in s, s)
    # render_schedule_adjust_summary 需 streamlit；仅校验可导入
    from src.segments_ui import render_schedule_adjust_summary
    _ok("render_schedule_adjust_summary 可导入", callable(render_schedule_adjust_summary))


def test_proj_label_no_overdue_tag() -> None:
    print("\n=== List label: no 已到期 tag ===")
    src = (ROOT / "pages" / "modify_project.py").read_text(encoding="utf-8")
    # 确认已删除 tags.append("已到期")
    _ok(
        "源码不再 append 已到期",
        'tags.append("已到期")' not in src and "已到期不再打标签" in src,
    )
    # is_overdue_active 逻辑仍存在（筛选用），标签不用
    fake = {"status": "in_progress", "project_end": date(2020, 1, 1)}
    _ok("is_overdue_active 仍可用", is_overdue_active(fake))


def test_restore_flow() -> None:
    print("\n=== Restore finished/cancelled ===")
    _login("admin01", "Admin123456")
    opp_f = "TESTRND01"
    opp_c = "TESTRND02"
    pb, pe = date(2026, 11, 3), date(2026, 11, 14)
    # 找一个可订员工
    staff = load_all()["staff"]
    no = str(staff.iloc[0]["StaffNo"])
    name = str(staff.iloc[0].get("Staff") or no)

    _ensure_pl_row(opp_f, occ="confirmed", begin=pb, end=pe, status="in_progress")
    _book_one(opp_f, no, name, pb, pb + timedelta(days=2))
    ok, msg = early_finish_project(opp_f, date(2026, 11, 5))
    _ok("early_finish 成功", ok, msg)
    _ok("→ finished", _pl_status(opp_f) == "finished", _pl_status(opp_f))
    # 终局不可「当作 ok 新建」
    mode, _ = resolve_opp_for_create(opp_f, partner=False)
    _ok("finished Opp 新建仍 block", mode == "block")
    ok2, msg2 = restore_project(opp_f)
    _ok("restore finished", ok2, msg2)
    _ok("→ in_progress", _pl_status(opp_f) == "in_progress", _pl_status(opp_f))
    clear_data_cache()
    pl = load_project_list()
    hit = pl[pl["Opp_code"].map(normalize_opp_code).astype(str) == opp_f]
    ae = str(hit.iloc[0].get("actual_end_date") or "").strip()
    _ok("actual_end 已清空", ae in ("", "nan", "None", "<NA>"), ae)

    _ensure_pl_row(opp_c, occ="confirmed", begin=pb, end=pe, status="in_progress")
    _book_one(opp_c, no, name, pb + timedelta(days=3), pb + timedelta(days=4))
    ok3, msg3 = cancel_project(opp_c)
    _ok("cancel 成功", ok3, msg3)
    _ok("→ cancelled", _pl_status(opp_c) == "cancelled", _pl_status(opp_c))
    cal = load_all()["calendar"]
    left = cal[
        (cal["Opp_code"].map(normalize_opp_code).astype(str) == opp_c)
        & (cal["occupancy_type"].astype(str).str.lower().isin(["tentative", "confirmed"]))
    ]
    _ok("cancel 后无项目占用", left.empty, f"left={len(left)}")
    ok4, msg4 = restore_project(opp_c)
    _ok("restore cancelled", ok4, msg4)
    _ok("cancelled→in_progress", _pl_status(opp_c) == "in_progress", _pl_status(opp_c))
    # 恢复不自动补日历
    cal2 = load_all()["calendar"]
    left2 = cal2[
        (cal2["Opp_code"].map(normalize_opp_code).astype(str) == opp_c)
        & (cal2["occupancy_type"].astype(str).str.lower().isin(["tentative", "confirmed"]))
    ]
    _ok("restore 不自动补 booking", left2.empty, f"left={len(left2)}")

    # 非终局 restore 应失败
    ok5, msg5 = restore_project(opp_c)  # 已是 in_progress
    _ok("对 in_progress restore 失败", not ok5, msg5)

    # 清理：标 cancelled
    cancel_project(opp_f)
    cancel_project(opp_c)
    logout_session()


def main() -> int:
    print("smoke_round_pretest · begin")
    try:
        test_em_grades()
        test_opp_dup_msgs()
        test_schedule_fmt()
        test_proj_label_no_overdue_tag()
        test_restore_flow()
    except Exception:
        traceback.print_exc()
        _ok("uncaught", False, traceback.format_exc()[-200:])
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n=== Summary: {len(RESULTS) - len(failed)}/{len(RESULTS)} passed ===")
    for case, ok, detail in failed:
        print(f"  FAIL {case}: {detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
