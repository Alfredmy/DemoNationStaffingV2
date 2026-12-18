"""冒烟：撤销后恢复（日历空、PL 仍有 EM）→ 确认同 EM 须进草稿。"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from src.data_loader import (  # noqa: E402
    clear_data_cache,
    load_project_list_fresh,
    load_staff_calendar_for_opp,
    load_staff_list,
    normalize_opp_code,
    normalize_staff_no,
)
from src.modify_steps import (  # noqa: E402
    _active_members,
    _ensure_drafts,
    _sync_em_draft_for_gantt,
    commit_em_to_draft,
)


def _fake_session():
    st.session_state.clear()
    st.session_state["tsns_mp_drafts"] = {}
    st.session_state["tsns_mp_removed"] = {}
    st.session_state["tsns_mp_form"] = {}


def main() -> None:
    clear_data_cache()
    pl = load_project_list_fresh()
    hit = pl[pl["Opp_code"].astype(str) == "91217T"]
    assert not hit.empty, "need Opp 91217T"
    r = hit.iloc[0]
    opp = normalize_opp_code(r["Opp_code"])
    em = normalize_staff_no(r.get("EM_StaffNo"))
    assert em, "PL should still have EM"
    book = load_staff_calendar_for_opp(opp)
    assert book.empty, f"expected empty calendar after cancel/restore, got {len(book)}"

    _fake_session()
    begin = r.get("project_begin")
    end = r.get("project_end")
    if hasattr(begin, "date"):
        begin = begin.date() if begin is not None else date(2026, 12, 15)
    if hasattr(end, "date"):
        end = end.date() if end is not None else date(2026, 12, 26)
    form = {
        "name": str(r.get("Engagement_Name") or ""),
        "begin": begin,
        "end": end,
        "occ": str(r.get("occupancy_type") or "confirmed"),
        "em_staff_no": em,
        "em": str(r.get("EM") or ""),
        "_db_em_staff_no": em,
        "em_segments": [],
        "budget": float(r.get("budget") or 0),
        "frr": float(r.get("FRR") or 0.2),
        "sector": str(r.get("Sector") or ""),
        "client": str(r.get("Client_type") or ""),
        "direction": str(r.get("Project_direction") or ""),
    }
    st.session_state["tsns_mp_form"][str(opp)] = form

    # 1) 仅 ensure_drafts（打开页）应 seed EM
    drafts = _ensure_drafts(opp, form)
    assert normalize_staff_no(em) in {
        normalize_staff_no(k) for k in drafts
    }, f"ensure_drafts missing EM: {list(drafts)}"
    print(f"OK ensure_drafts seeded EM {em} segs={drafts[em].get('segments') or drafts[em].get('begin')}")

    # 2) 清空后再走「确认同库 EM」同步路径
    _fake_session()
    st.session_state["tsns_mp_form"][str(opp)] = form
    form["em_staff_no"] = em
    # sync_key 缺失时 prev=db_em；强制走 new_em==db_em 分支需 prev!=new 一次，再确认
    st.session_state[f"tsns_mp_em_synced_{opp}"] = ""
    form["em_staff_no"] = em
    _sync_em_draft_for_gantt(opp, form)
    members = _active_members(opp, form)
    assert em in {normalize_staff_no(x) for x in members}, members
    print(f"OK sync same-db EM → active={members}")

    # 3) commit_em_to_draft 全路径
    _fake_session()
    st.session_state["tsns_mp_form"][str(opp)] = dict(form)
    commit_em_to_draft(opp, form)
    members = _active_members(opp, form)
    assert em in {normalize_staff_no(x) for x in members}, members
    print(f"OK commit_em_to_draft → active={members}")
    print("ALL OK")


if __name__ == "__main__":
    main()
