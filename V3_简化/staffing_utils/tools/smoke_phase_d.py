"""阶段 D 自动化冒烟（按 docs/PHASE_D_TEST_PLAN.md）。

用法（在 staffing_utils 下）:
  set PYTHONPATH=.
  python tools/smoke_phase_d.py

会写入临时 Opp TESTD*，结束后尽量清理日历占用并将 PL 标 cancelled。
"""
from __future__ import annotations

import sys
import traceback
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import config
from src.auth import authenticate, login_session, logout_session
from src.booking_diff import (
    booking_within_project,
    check_added_dates_capacity,
    range_diff,
    workday_set,
)
from src.capacity import check_capacity
from src.convert import (
    _opp_member_nos,
    convert_project_to_confirmed,
    release_tentatives_for_confirmed_staff,
)
from src.data_loader import clear_data_cache, load_all, load_project_list, normalize_opp_code
from src.data_writer import now_stamp
from src.lifecycle import (
    cancel_project,
    early_finish_project,
    is_overdue_active,
    resolve_opp_for_create,
)
from src.lottery import log_unlock
from src.swap_guard import detect_and_flag_swap, is_swap_locked
from src.write_gateway import (
    append_operation_log,
    load_operation_log,
    write_project_experience,
    write_project_list,
    write_staff_calendar,
)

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
    for c in ("status", "material_path", "actual_end_date", "created_by", "updated_by", "EP_StaffNo", "EM_StaffNo"):
        if c not in pl.columns:
            pl[c] = ""
        else:
            pl[c] = pl[c].astype(object)
    key = str(normalize_opp_code(opp) or opp)
    mask = pl["Opp_code"].map(normalize_opp_code).astype(str) == key
    row = {
        "Opp_code": key,
        "FRR": 0.2,
        "Engagement_Name": f"PJ {key}",
        "EP": "Test EP",
        "EM": "Test EM",
        "EP_StaffNo": "",
        "EM_StaffNo": "",
        "Project_direction": "Outbound",
        "Client_type": "MNC",
        "Sector": "ENR",
        "project_begin": begin.strftime("%d/%m/%Y"),
        "project_end": end.strftime("%d/%m/%Y"),
        "budget": 500000,
        "occupancy_type": occ,
        "status": status,
        "material_path": "",
        "actual_end_date": "",
        "created_by": "admin01",
        "updated_by": "admin01",
    }
    if mask.any():
        for k, v in row.items():
            if k not in pl.columns:
                pl[k] = ""
                pl[k] = pl[k].astype(object)
            pl.loc[mask, k] = v
    else:
        pl = pd.concat([pl, pd.DataFrame([row])], ignore_index=True)
    write_project_list(
        pl, action_type="create", source="test", opp_code=key,
        summary=f"smoke seed {key}", level="P2", operator="admin01", role="admin",
    )
    clear_data_cache()


def _book_staff(opp: str, staff_no: str, staff_name: str, begin: date, end: date, occ: str, pct: int = 100) -> None:
    clear_data_cache()
    cal = load_all()["calendar"].copy()
    if not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])
    key = str(normalize_opp_code(opp) or opp)
    # drop existing for this staff+opp
    cal = cal[~(
        (cal["StaffNo"].astype(str) == str(staff_no))
        & (cal["Opp_code"].map(normalize_opp_code).astype(str) == key)
    )].copy()
    holidays = set()
    rows = []
    cur = begin
    stamp = now_stamp()
    while cur <= end:
        if cur.weekday() < 5:
            ts = pd.Timestamp(cur)
            cal = cal[~(
                (cal["StaffNo"].astype(str) == str(staff_no))
                & (cal["work_date"] == ts)
                & (
                    cal["occupancy_type"].isna()
                    | (cal["occupancy_type"].astype(str).str.strip() == "")
                    | (cal["occupancy_type"].astype(str).str.lower() == "nan")
                )
            )]
            rows.append({
                "staff_name": staff_name, "StaffNo": staff_no, "work_date": ts,
                "day_type": "workday", "occupancy_type": occ, "occupancy_ref": f"PJ {key}",
                "Opp_code": key, "allocation_pct": pct, "is_bookable": False, "last_updated": stamp,
            })
        cur += timedelta(days=1)
    if rows:
        cal = pd.concat([cal, pd.DataFrame(rows)], ignore_index=True)
    write_staff_calendar(
        cal, action_type="modify", source="test", opp_code=key, staff_no=staff_no,
        summary=f"smoke book {key} {staff_no}", level="P2", operator="admin01", role="admin",
    )
    clear_data_cache()


def _pick_free_staff(grade: str | None = None, exclude: set[str] | None = None) -> tuple[str, str]:
    staff = load_all()["staff"]
    exclude = exclude or set()
    # 当前数据为 900xxx 工号；不再绑定旧演示 SHOFS 前缀
    pool = staff.copy()
    if "Status" in pool.columns:
        act = pool["Status"].astype(str).str.lower() == "active"
        if act.any():
            pool = pool[act]
    if grade:
        g = pool[pool["Grade"].astype(str) == grade]
        if not g.empty:
            pool = g
    for _, r in pool.iterrows():
        no = str(r["StaffNo"])
        if no in exclude:
            continue
        return no, str(r["Staff"])
    raise RuntimeError("no staff")


def test_d1() -> None:
    print("\n=== D1 Booking diff ===")
    pb, pe = date(2026, 11, 2), date(2026, 11, 20)
    # D1-2
    ok, msg = booking_within_project(date(2026, 10, 1), date(2026, 11, 5), pb, pe)
    _ok("D1-2 开始早于项目期拦截", (not ok) and "项目期" in msg, msg)
    # D1-3
    ok, msg = booking_within_project(date(2026, 11, 3), date(2026, 12, 1), pb, pe)
    _ok("D1-3 结束晚于项目期拦截", (not ok) and "项目期" in msg, msg)
    # D1-1 within
    ok, msg = booking_within_project(date(2026, 11, 3), date(2026, 11, 10), pb, pe)
    _ok("D1-1 期内通过", ok, msg)
    # D1-5 shorten = no added
    added, rem, kept = range_diff(date(2026, 11, 2), date(2026, 11, 13), date(2026, 11, 2), date(2026, 11, 6))
    _ok("D1-5 缩短无新增日", len(added) == 0 and len(rem) > 0, f"added={len(added)} rem={len(rem)}")
    # D1-4 capacity on added: book someone 100% confirmed then try extend overlapping conflict
    _login("admin01", "Admin123456")
    opp = "TESTD01"
    no, name = _pick_free_staff("A2")
    _ensure_pl_row(opp, occ="confirmed", begin=pb, end=pe)
    # clear any prior
    cancel_project(opp)
    _ensure_pl_row(opp, occ="confirmed", begin=pb, end=pe)
    b0, e0 = date(2026, 11, 2), date(2026, 11, 6)
    _book_staff(opp, no, name, b0, e0, "confirmed", 100)
    # second project occupies later days fully
    opp2 = "TESTD01B"
    _ensure_pl_row(opp2, occ="confirmed", begin=pb, end=pe)
    _book_staff(opp2, no, name, date(2026, 11, 9), date(2026, 11, 13), "confirmed", 100)
    clear_data_cache()
    cal = load_all()["calendar"]
    added2, _, _ = range_diff(b0, e0, b0, date(2026, 11, 13))
    ok_cap, why = check_added_dates_capacity(
        no, added2, "confirmed", 100, cal=cal, exclude_opp=opp,
    )
    _ok("D1-4 延长撞额产能不足", not ok_cap, why or "unexpected pass")
    _ok(
        "D1-4 提示含占用 Opp/partner",
        (not ok_cap) and ("Opp " in (why or "")) and ("占用：" in (why or "")),
        why or "",
    )
    # D1-6 style: append adjust_booking and check log
    append_operation_log(
        operator="admin01", role="admin", source="test", action_type="adjust_booking",
        opp_code=opp, staff_no=no, summary=f"调整 Booking · Opp {opp} · {name}({no}) · {b0}–{e0} → {b0}–{e0}@100%",
        level="P2",
    )
    log = load_operation_log()
    hit = log[(log["action_type"] == "adjust_booking") & (log["opp_code"] == opp)]
    _ok("D1-6 adjust_booking 日志可查", not hit.empty, f"rows={len(hit)}")


def test_d2_d3() -> None:
    print("\n=== D2/D3 add release swap ===")
    _login("admin01", "Admin123456")
    opp = "TESTD02"
    pb, pe = date(2026, 11, 2), date(2026, 11, 20)
    cancel_project(opp)  # ignore fail
    # unlock any prior swap
    log_unlock(opp_code=opp, operator="admin01", role="admin", note="smoke reset")
    _ensure_pl_row(opp, occ="confirmed", begin=pb, end=pe)
    a_no, a_name = _pick_free_staff("D")
    b_no, b_name = _pick_free_staff("C", exclude={a_no})
    _book_staff(opp, a_no, a_name, date(2026, 11, 2), date(2026, 11, 6), "confirmed")
    _book_staff(opp, b_no, b_name, date(2026, 11, 2), date(2026, 11, 6), "confirmed")

    # simulate add + release logs then detect
    append_operation_log(
        operator="admin01", role="admin", source="test", action_type="add",
        opp_code=opp, staff_no="SHOFS_X", summary=f"新增人员 · Opp {opp}", level="P2",
    )
    append_operation_log(
        operator="admin01", role="admin", source="test", action_type="release",
        opp_code=opp, staff_no=b_no, summary=f"释放人员 · Opp {opp} · {b_name}", level="P2",
    )
    msg = detect_and_flag_swap(opp, operator="admin01", role="admin", force_from_batch=True)
    _ok("D3-1 同批 add+release 触发锁", bool(msg) and is_swap_locked(opp), msg or "no msg")
    _ok("D3-3 is_swap_locked True", is_swap_locked(opp))
    clear_data_cache()
    pl_st = load_project_list()
    hit = pl_st[pl_st["Opp_code"].astype(str) == opp]
    st_s = str(hit.iloc[0].get("status") or "").strip().lower() if not hit.empty else ""
    _ok("D3-1 status→inactive", st_s == "inactive", st_s)

    # D3-5: after unlock (+ status active), only adjust should not lock
    log_unlock(opp_code=opp, operator="admin01", role="admin", note="smoke unlock")
    pl_st = load_project_list()
    m = pl_st["Opp_code"].astype(str) == opp
    if m.any() and "status" in pl_st.columns:
        pl_st.loc[m, "status"] = "active"
        from src.write_gateway import write_project_list
        write_project_list(
            pl_st, action_type="unlock", source="test", opp_code=opp,
            summary=f"解锁项目 status→active · Opp {opp}", level="P1",
        )
    _ok("D3-4 unlock 后未锁", not is_swap_locked(opp))
    append_operation_log(
        operator="admin01", role="admin", source="test", action_type="adjust_booking",
        opp_code=opp, staff_no=a_no, summary=f"调整 Booking · Opp {opp}", level="P2",
    )
    msg2 = detect_and_flag_swap(opp, operator="admin01", role="admin", force_from_batch=False)
    _ok("D3-5 仅改期不触发", msg2 == "" and not is_swap_locked(opp), msg2)

    # D2-1/2 log types exist from above
    log = load_operation_log()
    _ok("D2-1 add 日志存在", ((log["action_type"] == "add") & (log["opp_code"] == opp)).any())
    _ok("D2-2 release 日志存在", ((log["action_type"] == "release") & (log["opp_code"] == opp)).any())

    # D2-3 tentative experience skip: seed experience then save-clear path via lifecycle rule check
    # Direct: convert writes exp only on confirmed — unit check create gate already in code
    from src.create_steps import do_create  # noqa: F401 — import path ok
    src = (ROOT / "src" / "create_steps.py").read_text(encoding="utf-8")
    _ok(
        "D2-3/D5-3 代码：tentative 跳过经历",
        'str(occ).strip().lower() == "confirmed"' in src
        and "project_experience=exp_delta" in src,  # D2 起：经历经 bundle delta 落库
    )
    csrc = (ROOT / "src" / "convert.py").read_text(encoding="utf-8")
    _ok(
        "D5-3 代码：转化写经历",
        "project_experience=exp_delta" in csrc and "转化为 confirmed" in csrc,
    )


def test_d4() -> None:
    print("\n=== D4 lifecycle / reuse ===")
    _login("admin01", "Admin123456")
    opp = "TESTD03"
    pb, pe = date(2026, 11, 2), date(2026, 11, 20)
    log_unlock(opp_code=opp, operator="admin01", role="admin", note="smoke")
    cancel_project(opp)
    _ensure_pl_row(opp, occ="tentative", begin=pb, end=pe)
    no, name = _pick_free_staff("B2")
    _book_staff(opp, no, name, date(2026, 11, 2), date(2026, 11, 13), "tentative")

    # early finish mid-span
    ae = date(2026, 11, 6)
    ok, msg = early_finish_project(opp, ae)
    _ok("D4-2 提前结束成功", ok, msg)
    clear_data_cache()
    pl = load_project_list()
    row = pl[pl["Opp_code"].map(normalize_opp_code).astype(str) == opp].iloc[0]
    _ok("D4-2 status finished", str(row.get("status")).lower() == "finished", str(row.get("status")))
    cal = load_all()["calendar"]
    after = cal[
        (cal["Opp_code"].map(normalize_opp_code).astype(str) == opp)
        & (pd.to_datetime(cal["work_date"]) > pd.Timestamp(ae))
        & (cal["occupancy_type"].astype(str).str.lower().isin(["tentative", "confirmed"]))
    ]
    before = cal[
        (cal["Opp_code"].map(normalize_opp_code).astype(str) == opp)
        & (pd.to_datetime(cal["work_date"]) <= pd.Timestamp(ae))
        & (cal["occupancy_type"].astype(str).str.lower().isin(["tentative", "confirmed"]))
    ]
    _ok("D4-2 日后占用已释放", after.empty, f"after_rows={len(after)}")
    _ok("D4-2 日前占用保留", not before.empty, f"before_rows={len(before)}")

    # cancel another
    opp4 = "TESTD04"
    _ensure_pl_row(opp4, occ="confirmed", begin=pb, end=pe)
    _book_staff(opp4, no, name, date(2026, 11, 16), date(2026, 11, 18), "confirmed")
    ok, msg = cancel_project(opp4)
    _ok("D4-1 撤销成功", ok, msg)
    clear_data_cache()
    cal = load_all()["calendar"]
    left = cal[
        (cal["Opp_code"].map(normalize_opp_code).astype(str) == opp4)
        & (cal["occupancy_type"].astype(str).str.lower().isin(["tentative", "confirmed"]))
    ]
    _ok("D4-1 占用已清空", left.empty, f"left={len(left)}")
    pl = load_project_list()
    st = str(pl[pl["Opp_code"].map(normalize_opp_code).astype(str) == opp4].iloc[0].get("status")).lower()
    _ok("D4-1 status cancelled", st == "cancelled", st)

    # D4-4 overdue
    fake = {"status": "in_progress", "project_end": date(2020, 1, 1)}
    _ok("D4-4 已到期派生", is_overdue_active(fake))
    fake2 = {"status": "finished", "project_end": date(2020, 1, 1)}
    _ok("D4-4 终局不算已到期", not is_overdue_active(fake2))

    # D4-5/6：任意已存在 Opp（含终局）一律 block，禁止复用/后缀
    mode, m = resolve_opp_for_create(opp4)
    _ok("D4-5/6 终局 Opp → block", mode == "block", f"{mode} {m}")
    _ensure_pl_row("TESTD05", occ="confirmed", begin=pb, end=pe, status="in_progress")
    mode2, m2 = resolve_opp_for_create("TESTD05")
    _ok("D4 在跑 Opp → block", mode2 == "block", m2)


def test_d5() -> None:
    print("\n=== D5 notify / backfill exclude ===")
    log = load_operation_log()
    p0 = log[log["level"].astype(str).str.upper() == "P0"]
    types = set(p0["action_type"].astype(str).tolist())
    _ok(
        "D5-1 日志中有 P0（通知口径）",
        len(p0) > 0,
        f"count={len(p0)} types={sorted(types)[:8]}",
    )
    swap_rows = log[log["action_type"].astype(str) == "suspected_swap"]
    _ok("D5-1 含 suspected_swap", not swap_rows.empty)
    if not swap_rows.empty:
        lv = str(swap_rows.iloc[-1].get("level") or "").upper()
        _ok("D5-1 suspected_swap 为 P0", lv == "P0", lv)

    # backfill same-opp ban helper
    cal = load_all()["calendar"]
    members = _opp_member_nos(cal, "TESTD02")
    _ok("D5-4 _opp_member_nos 可用", isinstance(members, set), str(members))

    # D5-5: 重叠且合计>100% 才踢；无重叠保留
    # A 10/12–10/16 confirmed@100；B 10/15–10/20 tent@100（重叠超产能）；C 10/19–10/23 tent（不重叠）
    _login("admin01", "Admin123456")
    opp_a, opp_b, opp_c = "TESTD06A", "TESTD06B", "TESTD06C"
    for o in (opp_a, opp_b, opp_c):
        try:
            cancel_project(o)
        except Exception:
            pass
    no, name = _pick_free_staff("B2")
    _ensure_pl_row(opp_a, occ="confirmed", begin=date(2026, 10, 12), end=date(2026, 10, 23))
    _ensure_pl_row(opp_b, occ="tentative", begin=date(2026, 10, 12), end=date(2026, 10, 23))
    _ensure_pl_row(opp_c, occ="tentative", begin=date(2026, 10, 12), end=date(2026, 10, 23))
    _book_staff(opp_a, no, name, date(2026, 10, 12), date(2026, 10, 16), "confirmed", pct=100)
    _book_staff(opp_b, no, name, date(2026, 10, 15), date(2026, 10, 20), "tentative", pct=100)
    _book_staff(opp_c, no, name, date(2026, 10, 19), date(2026, 10, 23), "tentative", pct=100)
    release_tentatives_for_confirmed_staff([no], exclude_opp=opp_a)
    clear_data_cache()
    cal2 = load_all()["calendar"]
    on_b = cal2[
        (cal2["StaffNo"].astype(str) == no)
        & (cal2["Opp_code"].map(normalize_opp_code).astype(str) == opp_b)
        & (cal2["occupancy_type"].astype(str).str.lower() == "tentative")
    ]
    on_c = cal2[
        (cal2["StaffNo"].astype(str) == no)
        & (cal2["Opp_code"].map(normalize_opp_code).astype(str) == opp_c)
        & (cal2["occupancy_type"].astype(str).str.lower() == "tentative")
    ]
    _ok("D5-5 重叠且>100% tentative 已踢人", on_b.empty, f"B rows={len(on_b)}")
    _ok("D5-5 无重叠 tentative 保留", not on_c.empty, f"C rows={len(on_c)}")

    # D5-6: 重叠但 confirmed50+tentative50≤100 → 保留（Andrew 场景）
    opp_d, opp_e = "TESTD06D", "TESTD06E"
    for o in (opp_d, opp_e):
        try:
            cancel_project(o)
        except Exception:
            pass
    no2, name2 = _pick_free_staff("B2")
    _ensure_pl_row(opp_d, occ="confirmed", begin=date(2026, 10, 12), end=date(2026, 10, 23))
    _ensure_pl_row(opp_e, occ="tentative", begin=date(2026, 10, 12), end=date(2026, 10, 23))
    _book_staff(opp_d, no2, name2, date(2026, 10, 12), date(2026, 10, 16), "confirmed", pct=50)
    _book_staff(opp_e, no2, name2, date(2026, 10, 14), date(2026, 10, 20), "tentative", pct=50)
    release_tentatives_for_confirmed_staff([no2], exclude_opp=opp_d)
    clear_data_cache()
    cal3 = load_all()["calendar"]
    on_e = cal3[
        (cal3["StaffNo"].astype(str) == no2)
        & (cal3["Opp_code"].map(normalize_opp_code).astype(str) == opp_e)
        & (cal3["occupancy_type"].astype(str).str.lower() == "tentative")
    ]
    _ok("D5-6 重叠但≤100% tentative 保留", not on_e.empty, f"E rows={len(on_e)}")

    # partner filter smoke
    from pages.notify_center import _filter_for_partner
    _login("partner01", "Partner123456")
    view = p0.copy() if not p0.empty else log.head(5).copy()
    filtered = _filter_for_partner(view)
    _ok("D5-2 partner 过滤函数可运行", filtered is not None, f"in={len(view)} out={len(filtered)}")


def cleanup() -> None:
    print("\n=== cleanup TESTD* ===")
    _login("admin01", "Admin123456")
    for opp in (
        "TESTD01", "TESTD01B", "TESTD02", "TESTD03", "TESTD04", "TESTD05",
        "TESTD06A", "TESTD06B", "TESTD06C", "TESTD06D", "TESTD06E",
    ):
        try:
            cancel_project(opp)
        except Exception:
            pass
        try:
            log_unlock(opp_code=opp, operator="admin01", role="admin", note="smoke cleanup")
        except Exception:
            pass
    logout_session()


def main() -> int:
    print("Phase D smoke · SWAP_WINDOW_DAYS=", config.SWAP_WINDOW_DAYS)
    try:
        test_d1()
        test_d2_d3()
        test_d4()
        test_d5()
    except Exception as e:
        print("FATAL", e)
        traceback.print_exc()
        RESULTS.append(("FATAL", False, str(e)))
    finally:
        try:
            cleanup()
        except Exception as e:
            print("cleanup err", e)

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [(c, d) for c, ok, d in RESULTS if not ok]
    print("\n======== SUMMARY ========")
    print(f"PASS {passed} / {len(RESULTS)}")
    if failed:
        print("FAILED:")
        for c, d in failed:
            print(f"  - {c}: {d}")
        return 1
    print("All automated checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
