"""阶段 C 自动化冒烟：在「库副本」上跑，不碰你正在手测的 0 Database。

用法（在 staffing_utils 目录）:
  python tools/smoke_phase_c.py
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import traceback
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    print(f"  PASS  {msg}")


def _fail(msg: str, detail: str = "") -> None:
    print(f"  FAIL  {msg}")
    if detail:
        print(f"        {detail}")


def main() -> int:
    failures = 0
    live_db = ROOT / "0 Database"
    tmp = Path(tempfile.mkdtemp(prefix="tsns_phase_c_"))
    db = tmp / "0 Database"
    uploads = tmp / "uploads"
    shutil.copytree(live_db, db)
    uploads.mkdir(parents=True, exist_ok=True)
    print(f"Sandbox DB: {db}")
    print(f"Sandbox uploads: {uploads}")

    import src.config as config

    config.INPUT_DIR = db
    config.USER_CSV = db / "user.csv"
    config.OPERATION_LOG_CSV = db / "operation_log.csv"
    config.ENUMS_JSON = db / "enums.json"
    config.UPLOADS_DIR = uploads

    from src.data_loader import clear_data_cache, load_all, load_project_list
    from src.lottery import (
        count_rejects,
        draw_for_slot,
        ensure_project_upload_dir,
        expand_grades,
        is_slot_locked,
        log_reject,
        log_unlock,
        project_folder_name,
        weighted_draw,
    )
    from src.visibility import filter_by_visibility
    from src.convert import convert_project_to_confirmed
    from src.write_gateway import append_operation_log, load_operation_log

    clear_data_cache()

    # —— C0: pure unit ——
    print("\n[C0] lottery units")
    try:
        assert expand_grades("B2") == ["B1", "B2", "B3"]
        assert expand_grades("A2") == ["A1", "A2"]
        assert expand_grades("P") == ["P"]
        pool = pd.DataFrame({"StaffNo": ["a", "b", "c"], "score": [9, 5, 1]})
        hits = {weighted_draw(pool, rng=np.random.default_rng(i))["StaffNo"] for i in range(80)}
        assert hits == {"a", "b", "c"}
        folder = ensure_project_upload_dir("SMOKE01", "Test Proj")
        assert folder.exists() and folder.is_relative_to(uploads)
        name = project_folder_name("SMOKE01", "Test Proj", when=date(2026, 10, 13))
        assert name.startswith("20261013_SMOKE01_")
        _ok("expand_grades / weighted_draw / upload folder")
    except Exception as e:
        failures += 1
        _fail("lottery units", f"{e}\n{traceback.format_exc()}")

    # —— C1: visibility ——
    print("\n[C1] visibility")
    try:
        pl = load_project_list()
        admin_pl = filter_by_visibility(pl, "admin", table="project_list", viewer_name="系统管理员")
        assert len(admin_pl) == len(pl)
        partner_pl = filter_by_visibility(pl, "partner", table="project_list", viewer_name="Grace")
        tent = pl[pl["occupancy_type"].astype(str).str.lower() == "tentative"]
        partner_tent = partner_pl[partner_pl["occupancy_type"].astype(str).str.lower() == "tentative"]
        # Grace 不是现有 tentative 的 EP/EM → partner 不应看到任何 tentative
        assert len(partner_tent) == 0, partner_tent[["Opp_code", "EP", "EM"]].to_string()
        # 伪造 Grace 为 EP 应可见
        fake = pl.copy()
        if not tent.empty:
            idx = tent.index[0]
            fake.loc[idx, "EP"] = "Grace"
            seen = filter_by_visibility(fake, "partner", table="project_list", viewer_name="Grace")
            seen_t = seen[seen["occupancy_type"].astype(str).str.lower() == "tentative"]
            assert len(seen_t) >= 1
        cal = load_all()["calendar"]
        cal_p = filter_by_visibility(cal, "partner", table="staff_calendar")
        assert not (cal_p["occupancy_type"].astype(str).str.lower() == "tentative").any()
        _ok(f"admin sees all; partner Grace hides {len(tent)} foreign tentatives; calendar hides all tent")
    except Exception as e:
        failures += 1
        _fail("visibility", f"{e}\n{traceback.format_exc()}")

    # —— C2: reject lock ——
    print("\n[C2] reject / unlock")
    try:
        opp = "SMOKE_REJ"
        assert count_rejects(opp, 0) == 0
        assert not is_slot_locked(opp, 0)
        log_reject(opp_code=opp, slot_idx=0, staff_no="X1", staff_name="Tester", operator="smoke", role="admin")
        assert count_rejects(opp, 0) == 1
        assert is_slot_locked(opp, 0)  # MAX_REJECT=1
        log_unlock(opp_code=opp, operator="smoke", role="admin", note="smoke unlock")
        assert count_rejects(opp, 0) == 0
        assert not is_slot_locked(opp, 0)
        log = load_operation_log()
        assert (log["action_type"] == "reject").any()
        assert (log["action_type"] == "unlock").any()
        _ok("reject locks then unlock clears window")
    except Exception as e:
        failures += 1
        _fail("reject/unlock", f"{e}\n{traceback.format_exc()}")

    # —— C2b: draw_for_slot against live-ish calendar ——
    print("\n[C2b] draw_for_slot")
    try:
        begin = date(2026, 7, 6)
        end = begin + timedelta(days=4)
        hit, pool = None, pd.DataFrame()
        for grade, offices, occ, pct in [
            ("C", [], "tentative", 50),
            ("B1", [], "tentative", 50),
            ("A1", [], "tentative", 50),
            ("C", [], "confirmed", 50),
            ("B2", [], "confirmed", 50),
        ]:
            hit, pool = draw_for_slot(
                grade, offices, begin, end, [], [], [],
                occupancy_type=occ, required_pct=pct,
            )
            if hit is not None and not pool.empty:
                break
        assert hit is not None and not pool.empty, "empty candidate pool for smoke draw"
        _ok(f"drew {hit.get('StaffNo')} from pool n={len(pool)}")
    except Exception as e:
        failures += 1
        _fail("draw_for_slot", f"{e}\n{traceback.format_exc()}")

    # —— C3: convert on sandbox copy of a real tentative ——
    print("\n[C3] convert_project_to_confirmed")
    try:
        clear_data_cache()
        pl = load_project_list()
        tent = pl[pl["occupancy_type"].astype(str).str.lower() == "tentative"]
        if tent.empty:
            _fail("convert", "sandbox has no tentative project")
            failures += 1
        else:
            opp = str(tent.iloc[0]["Opp_code"])
            # 确保该 Opp 日历上有 tentative 占用，否则 convert 会拒
            cal = load_all()["calendar"]
            mine = cal[
                (cal["Opp_code"].astype(str) == str(opp))
                | (cal["Opp_code"].map(lambda x: str(x).strip()) == str(opp).strip())
            ]
            tent_rows = mine[mine["occupancy_type"].astype(str).str.lower() == "tentative"]
            if tent_rows.empty:
                # 尝试 normalize
                from src.data_loader import normalize_opp_code

                key = normalize_opp_code(opp)
                tent_rows = cal[
                    (cal["Opp_code"].map(normalize_opp_code) == key)
                    & (cal["occupancy_type"].astype(str).str.lower() == "tentative")
                ]
            if tent_rows.empty:
                print(f"  SKIP  Opp {opp} has no tentative calendar rows — convert path not exercised")
            else:
                ok, msg = convert_project_to_confirmed(opp, material_path="uploads/smoke.txt")
                clear_data_cache()
                pl2 = load_project_list()
                row = pl2[pl2["Opp_code"].astype(str) == str(opp)]
                if not ok:
                    # 产能失败也是合法行为；记为软失败信息
                    print(f"  INFO  convert returned ok=False: {msg}")
                    # 确认未误写成 confirmed
                    still = str(row.iloc[0]["occupancy_type"]).lower() if len(row) else ""
                    if still == "confirmed":
                        failures += 1
                        _fail("convert", "failed convert but PL became confirmed")
                    else:
                        _ok(f"convert correctly blocked: {msg[:120]}")
                else:
                    assert str(row.iloc[0]["occupancy_type"]).lower() == "confirmed"
                    log = load_operation_log()
                    assert (log["action_type"] == "convert").any()
                    _ok(f"Opp {opp} converted · {msg[:100]}")
    except Exception as e:
        failures += 1
        _fail("convert", f"{e}\n{traceback.format_exc()}")

    # —— C4: page imports ——
    print("\n[C4] page / module imports")
    try:
        import importlib

        for m in [
            "src.lottery",
            "src.convert",
            "src.create_steps",
            "src.modify_steps",
            "pages.create_project",
            "pages.modify_project",
            "pages.calendar_view",
        ]:
            importlib.import_module(m)
        _ok("core + page modules import")
    except Exception as e:
        failures += 1
        _fail("imports", f"{e}\n{traceback.format_exc()}")

    print("\n" + "=" * 50)
    if failures:
        print(f"RESULT: {failures} failure(s)  (sandbox left at {tmp})")
        return 1
    print(f"RESULT: all checks passed  (sandbox {tmp} — safe to delete)")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
