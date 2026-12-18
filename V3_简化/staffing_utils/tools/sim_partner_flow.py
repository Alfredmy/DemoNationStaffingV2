"""Simulate Partner flow end-to-end (no UI).

1) Calendar pivot vs L2 hours
2) Create confirmed project
3) Create tentative + project-date sync for EM/team
4) Convert that tentative → confirmed
"""
from __future__ import annotations

import sys
import types
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent))

import streamlit as st  # noqa: E402


class _SS(dict):
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError as e:
            raise AttributeError(k) from e

    def __setattr__(self, k, v):
        self[k] = v


# Headless: replace session_state with a plain dict-like object
st.session_state = _SS()  # type: ignore[assignment]

from src.booking_segments import apply_segments, em_segs, norm_segments, set_em_segs  # noqa: E402
from src.convert import convert_project_to_confirmed  # noqa: E402
from src.create_apply import do_create_apply  # noqa: E402
from src.data_loader import (  # noqa: E402
    clear_data_cache,
    load_project_list,
    load_staff_calendar,
    load_staff_list,
    normalize_opp_code,
    normalize_staff_no,
)
from src.em_rules import EM_GRADES, list_ep_staff_nos  # noqa: E402
from src.lottery import draw_for_slot  # noqa: E402
from src.revenue_forecast import (  # noqa: E402
    daily_detail,
    filter_frame,
    office_grade_l2_booking_pivot,
    staff_summary,
)


def _ok(msg: str) -> None:
    print(f"  OK  {msg}")


def _fail(msg: str) -> None:
    raise AssertionError(msg)


def step1_pivot() -> None:
    print("\n=== 1) Calendar pivot vs L2 hours (SH, Dec 2026) ===")
    clear_data_cache()
    start, end = date(2026, 12, 1), date(2026, 12, 31)
    piv = office_grade_l2_booking_pivot(start, end, offices=["SH"])
    daily, _ = daily_detail(start, end)
    daily = filter_frame(daily, office=["SH"])
    ssum = staff_summary(daily)
    g = ssum.groupby(["grade", "office"], as_index=False).agg(
        l1h=("l1h", "sum"), l2h=("l2h", "sum"),
    )
    den = g["l1h"].replace(0, pd.NA)
    g["pct"] = (g["l2h"] / den * 100).astype(float)
    ref = g.pivot(index="grade", columns="office", values="pct")
    if piv.empty and ref.empty:
        _ok("both empty (no SH data)")
        return
    checked = 0
    for gr in piv.index:
        if "SH" not in piv.columns or gr not in ref.index or "SH" not in ref.columns:
            continue
        a, b = piv.loc[gr, "SH"], ref.loc[gr, "SH"]
        if pd.isna(a) and pd.isna(b):
            continue
        if abs(float(a) - float(b)) >= 0.05:
            _fail(f"pivot mismatch Grade {gr}: light={a} ref={b}")
        checked += 1
        print(f"    Grade {gr}: {float(a):.1f}%")
    _ok(f"pivot matches daily L2% ({checked} grades)")


def _pick_people() -> tuple[str, str, str, str]:
    """Return ep_no, em_no, member_no, member_grade with free-ish capacity."""
    clear_data_cache()
    staff = load_staff_list()
    ep_nos = list_ep_staff_nos(staff)
    if not ep_nos:
        _fail("no EP candidates")
    ep = ep_nos[0]
    em_pool = staff[
        staff["Grade"].astype(str).str.strip().isin(EM_GRADES)
        & (staff["Location"].astype(str) == "SH")
    ]
    if "Status" in em_pool.columns:
        em_pool = em_pool[em_pool["Status"].astype(str).str.strip().str.lower() != "inactive"]
    if em_pool.empty:
        _fail("no EM in SH")
    begin = date(2026, 12, 15)
    end = begin + timedelta(days=11)
    em_no = None
    for _, r in em_pool.iterrows():
        no = normalize_staff_no(r["StaffNo"])
        hit, pool = draw_for_slot(
            str(r["Grade"]), ["SH"], begin, end, [], [], [],
            occupancy_type="tentative", required_pct=100,
            exclude_staff={ep},
            segments=[(begin, end, 100)],
        )
        # use capacity via draw on EM grade as member first — better: check_capacity for EM
        from src.capacity import check_capacity
        cal = load_staff_calendar()
        if check_capacity(no, begin, end, "tentative", 100, cal=cal, for_em=True).ok:
            em_no = no
            break
    if not em_no:
        # fallback first EM
        em_no = normalize_staff_no(em_pool.iloc[0]["StaffNo"])

    mem_grade = "C"
    hit, pool = draw_for_slot(
        mem_grade, ["SH"], begin, end, [], [], [],
        occupancy_type="tentative", required_pct=100,
        exclude_staff={ep, em_no},
        segments=[(begin, end, 100)],
    )
    if hit is None or pool.empty:
        for g in ("B1", "B2", "B3", "D", "A1", "A2"):
            hit, pool = draw_for_slot(
                g, ["SH"], begin, end, [], [], [],
                occupancy_type="tentative", required_pct=100,
                exclude_staff={ep, em_no},
                segments=[(begin, end, 100)],
            )
            if hit is not None and not pool.empty:
                mem_grade = g
                break
    if hit is None or pool.empty:
        _fail("no member capacity for test window")
    mem = normalize_staff_no(hit["StaffNo"])
    return ep, em_no, mem, mem_grade


def _seed_session(
    *,
    opp: str,
    name: str,
    occ: str,
    ep: str,
    em: str,
    mem: str,
    mem_grade: str,
    begin: date,
    end: date,
) -> None:
    staff = load_staff_list()
    ep_name = str(staff.loc[staff["StaffNo"].map(normalize_staff_no) == ep, "Staff"].iloc[0])
    em_name = str(staff.loc[staff["StaffNo"].map(normalize_staff_no) == em, "Staff"].iloc[0])
    form = {
        "name": name,
        "opp_code": opp,
        "ep_staff_no": ep,
        "ep": ep_name,
        "em_staff_no": em,
        "em": em_name,
        "budget": 5_000_000.0,
        "frr": 0.22,
        "occupancy_type": occ,
        "begin": begin,
        "end": end,
        "sector": "TMT",
        "client_type": "MNC",
        "direction": "Domestic",
        "sectors": [],
        "client_types": [],
        "directions": [],
    }
    set_em_segs(form, [(begin, end, 100)])
    slot = {
        "id": "sim1",
        "grade": mem_grade,
        "office": ["SH"],
        "begin": begin,
        "end": end,
        "allocation_pct": 100,
    }
    slot.update(apply_segments(slot, [(begin, end, 100)]))
    st.session_state.clear()
    st.session_state.tsns_cp_form = form
    st.session_state.tsns_cp_slots = [slot]
    st.session_state.tsns_cp_picks = {0: mem}
    st.session_state.tsns_cp_pick_ranks = {0: "1/1"}
    st.session_state.tsns_cp_dates = {0: (begin, end)}
    st.session_state.tsns_cp_budget_ok = True
    st.session_state.tsns_cp_uploads = []
    st.session_state.tsns_cp_alloc_opp = opp


def _create(occ: str, tag: str) -> str:
    ep, em, mem, mem_grade = _pick_people()
    begin = date(2026, 12, 15)
    end = begin + timedelta(days=11)
    opp = f"9{date.today().strftime('%m%d')}{tag}"  # unique-ish
    # ensure unused
    clear_data_cache()
    pl = load_project_list()
    existing = set(pl["Opp_code"].map(lambda x: str(normalize_opp_code(x) or "")).tolist())
    n = 0
    while str(normalize_opp_code(opp) or opp) in existing:
        n += 1
        opp = f"9{date.today().strftime('%m%d')}{tag}{n}"
    name = f"PartnerSim {occ} {opp}"
    _seed_session(
        opp=opp, name=name, occ=occ, ep=ep, em=em, mem=mem, mem_grade=mem_grade,
        begin=begin, end=end,
    )
    with patch("src.create_apply.current_account", return_value="partner_sim"), \
         patch("src.create_apply.current_role", return_value="partner"), \
         patch("src.auth.current_account", return_value="partner_sim"), \
         patch("src.auth.current_role", return_value="partner"):
        ok, msg = do_create_apply()
    if not ok:
        _fail(f"create {occ} failed: {msg}")
    clear_data_cache()
    pl = load_project_list()
    key = str(normalize_opp_code(opp) or opp)
    hit = pl[pl["Opp_code"].map(normalize_opp_code).astype(str) == key]
    if hit.empty:
        # partner may rewrite opp
        hit = pl[pl["Engagement_Name"].astype(str) == name]
    if hit.empty:
        _fail(f"PL missing after create {occ} opp={opp}")
    written = str(normalize_opp_code(hit.iloc[0]["Opp_code"]) or hit.iloc[0]["Opp_code"])
    got_occ = str(hit.iloc[0].get("occupancy_type") or "").strip().lower()
    if got_occ != occ:
        _fail(f"occupancy mismatch: want {occ} got {got_occ}")
    cal = load_staff_calendar()
    rows = cal[
        (cal["Opp_code"].map(normalize_opp_code).astype(str) == written)
        & (cal["occupancy_type"].astype(str).str.lower() == occ)
    ]
    if rows.empty:
        _fail(f"calendar empty for {written}")
    _ok(f"created {occ} Opp={written} members/EM rows={len(rows)} ep={ep} em={em} mem={mem}")
    return written


def step2_confirmed() -> str:
    print("\n=== 2) Create confirmed project ===")
    return _create("confirmed", "C")


def step3_tentative_date_sync() -> str:
    print("\n=== 3) Create tentative + date sync EM/team ===")
    opp = _create("tentative", "T")

    # Date sync like Partner Step1 (same-run sync, no second rerun)
    print("  --- change project dates, expect EM + team follow ---")
    old_b, old_e = date(2026, 12, 15), date(2026, 12, 26)
    new_b, new_e = date(2026, 12, 22), date(2027, 1, 2)

    # Use real sync helper with mocked session
    from pages.create_project import _sync_slot_booking_with_project

    form = {
        "begin": old_b,
        "end": old_e,
        "em_begin": old_b,
        "em_end": old_e,
        "em_pct": 100,
    }
    set_em_segs(form, [(old_b, old_e, 100)])
    slot = {"id": "sim_sync", "begin": old_b, "end": old_e, "allocation_pct": 100}
    slot.update(apply_segments(slot, [(old_b, old_e, 100)]))
    st.session_state.clear()
    st.session_state.tsns_cp_form = form
    st.session_state.tsns_cp_slots = [slot]
    st.session_state.tsns_cp_proj_dates_ref = {"begin": old_b, "end": old_e}

    _sync_slot_booking_with_project(old_b, old_e, new_b, new_e)
    form2 = st.session_state.tsns_cp_form
    slot2 = st.session_state.tsns_cp_slots[0]
    em = em_segs(form2)
    segs = norm_segments(slot2)
    if not em or em[0][0] != new_b or em[-1][1] != new_e:
        _fail(f"EM dates not synced: {em}")
    if not segs or segs[0][0] != new_b or segs[-1][1] != new_e:
        _fail(f"team dates not synced: {segs}")
    if not st.session_state.get("tsns_cp_em_seg_skip_commit"):
        _fail("expected skip_commit flag after sync")
    _ok(f"EM {em[0][0]}→{em[-1][1]} | team {segs[0][0]}→{segs[-1][1]} (linked)")
    return opp


def step4_convert(opp: str) -> None:
    print(f"\n=== 4) Convert tentative {opp} → confirmed ===")
    clear_data_cache()
    pl = load_project_list()
    hit = pl[pl["Opp_code"].map(normalize_opp_code).astype(str) == str(normalize_opp_code(opp) or opp)]
    if hit.empty:
        _fail(f"project {opp} not found")
    em = normalize_staff_no(hit.iloc[0].get("EM_StaffNo"))
    if not em:
        _fail("no EM on tentative; cannot convert")
    with patch("src.convert.current_account", return_value="partner_sim"), \
         patch("src.convert.current_role", return_value="partner"), \
         patch("src.auth.current_account", return_value="partner_sim"), \
         patch("src.auth.current_role", return_value="partner"), \
         patch("src.auth.require_admin", return_value=False):
        ok, msg = convert_project_to_confirmed(opp, em_staff_no=em)
    if not ok:
        _fail(f"convert failed: {msg}")
    clear_data_cache()
    pl = load_project_list()
    hit = pl[pl["Opp_code"].map(normalize_opp_code).astype(str) == str(normalize_opp_code(opp) or opp)]
    occ = str(hit.iloc[0].get("occupancy_type") or "").strip().lower()
    if occ != "confirmed":
        _fail(f"after convert occupancy={occ}")
    cal = load_staff_calendar()
    conf = cal[
        (cal["Opp_code"].map(normalize_opp_code).astype(str) == str(normalize_opp_code(opp) or opp))
        & (cal["occupancy_type"].astype(str).str.lower() == "confirmed")
    ]
    tent = cal[
        (cal["Opp_code"].map(normalize_opp_code).astype(str) == str(normalize_opp_code(opp) or opp))
        & (cal["occupancy_type"].astype(str).str.lower() == "tentative")
    ]
    if conf.empty:
        _fail("no confirmed calendar rows after convert")
    if not tent.empty:
        _fail(f"still has {len(tent)} tentative rows for this Opp")
    _ok(f"converted Opp={opp} confirmed_rows={len(conf)} msg={msg[:80]}")


def main() -> None:
    print("Partner flow simulation (backend)")
    step1_pivot()
    conf_opp = step2_confirmed()
    tent_opp = step3_tentative_date_sync()
    step4_convert(tent_opp)
    print("\n=== ALL 4 STEPS PASSED ===")
    print(f"confirmed Opp={conf_opp}")
    print(f"converted Opp={tent_opp}")


if __name__ == "__main__":
    main()
