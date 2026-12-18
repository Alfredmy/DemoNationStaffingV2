"""账号维度冒烟：admin01 / partner01 双角色认证 + Partner 端到端建单。

用法（在 staffing_utils 下）:
  set PYTHONPATH=.
  python tools/smoke_accounts.py

- 从 config.SEED_USERS 取口令（不另硬编码）验证 sqlite app_user 认证
- partner01 登录后走 create_apply.do_create_apply 全流程（一次性 Opp ACCT9001）
- partner 可见性过滤跑通；admin01 登录后走 unlock 写路径
- 结束清理 PL/日历/经历行
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from src import config  # noqa: E402
from src.auth import authenticate, current_account, current_role, login_session, logout_session  # noqa: E402
from src.capacity import check_capacity  # noqa: E402
from src.data_loader import clear_data_cache, load_project_list, load_staff_calendar, load_staff_list  # noqa: E402
from src.db import write_transaction  # noqa: E402
from src.sqlite_store import (  # noqa: E402
    load_project_experience_df,
    load_project_list_df,
    load_staff_calendar_df,
    save_project_experience_df,
    save_project_list_df,
    save_staff_calendar_df,
)
from src.write_txn import _opp_str  # noqa: E402

OPP = "ACCT9001"
RESULTS: list[tuple[str, bool, str]] = []


def _ok(case: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((case, bool(cond), detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {case}" + (f" — {detail}" if detail and not cond else ""))


def _seed_password(account: str) -> str:
    for u in config.SEED_USERS:
        if u["account"] == account:
            return u["password"]
    raise RuntimeError(f"SEED_USERS 无 {account}")


def _cleanup():
    clear_data_cache()
    with write_transaction() as conn:
        pl = load_project_list_df(conn=conn)
        pl = pl.loc[pl["Opp_code"].map(_opp_str) != OPP].copy()
        save_project_list_df(pl, conn=conn)
        cal = load_staff_calendar_df(conn=conn)
        cal = cal.loc[cal["Opp_code"].map(_opp_str) != OPP].copy()
        save_staff_calendar_df(cal, conn=conn)
        exp = load_project_experience_df(conn=conn)
        exp = exp.loc[exp["Opp_code"].map(_opp_str) != OPP].copy()
        save_project_experience_df(exp, conn=conn)
    clear_data_cache()


def _pick_free_staff_days(n: int = 3):
    staff = load_staff_list()
    cal = load_staff_calendar()
    active = staff[staff["Status"].astype(str).str.lower() == "active"] if "Status" in staff.columns else staff
    today = date.today()
    days = [today + timedelta(days=i) for i in range(10, 40) if (today + timedelta(days=i)).weekday() < 5]
    for _, row in active.head(80).iterrows():
        no = str(row.get("StaffNo") or "").strip()
        if not no:
            continue
        picked = []
        for d in days:
            cap = check_capacity(no, d, d, "confirmed", 100, cal=cal, holidays=None, for_em=True)
            if cap.ok:
                picked.append(d)
                if len(picked) >= n:
                    return no, str(row.get("Staff") or no), picked
    raise RuntimeError("找不到可订 EM")


def main() -> int:
    _cleanup()

    # --- 1. 认证：两账号（口令取自 SEED_USERS） ---
    print("\n=== 1. 认证（sqlite app_user） ===")
    for account, want_role in (("admin01", "admin"), ("partner01", "partner")):
        user = authenticate(account, _seed_password(account))
        _ok(f"authenticate {account}", user is not None)
        login_session(user)
        _ok(f"{account} current_role={want_role}", current_role() == want_role, str(current_role()))
        logout_session()

    # --- 2. Partner 端到端建单 ---
    print("\n=== 2. Partner 建单（do_create_apply） ===")
    login_session(authenticate("partner01", _seed_password("partner01")) or {"account": "partner01", "role": "partner", "name": "", "staff_no": ""})
    em_no, em_name, days = _pick_free_staff_days(3)
    b, e = days[0], days[-1]
    print(f"EM={em_no} {em_name} · {b}..{e}")

    st.session_state.tsns_cp_form = {
        "opp_code": OPP,
        "name": "acct-smoke",
        "ep": "EPA", "em": em_name,
        "ep_staff_no": "", "em_staff_no": em_no,
        "direction": "Outbound", "client_type": "Other", "sector": "Other",
        "begin": b, "end": e,
        "budget": 500000.0, "frr": 0.2,
        "occupancy_type": "confirmed",
        "em_segments": [{"begin": b, "end": e, "allocation_pct": 100}],
    }
    st.session_state.tsns_cp_slots = []
    st.session_state.tsns_cp_picks = {}
    st.session_state.tsns_cp_dates = {}
    st.session_state.tsns_cp_budget_ok = True
    st.session_state.tsns_cp_uploads = []

    from src.create_apply import do_create_apply
    ok, msg = do_create_apply()
    _ok("partner 建单成功", ok, msg)

    clear_data_cache()
    pl = load_project_list()
    hit = pl.loc[pl["Opp_code"].map(_opp_str) == OPP]
    _ok("PL 行存在", not hit.empty)
    if not hit.empty:
        row = hit.iloc[0]
        _ok("created_by=partner01", str(row.get("created_by")) == "partner01", str(row.get("created_by")))
        _ok("status=in_progress", str(row.get("status")).lower() == "in_progress")
    cal = load_staff_calendar()
    n_cal = len(cal.loc[(cal["Opp_code"].map(_opp_str) == OPP)])
    _ok(f"日历 {len(days)} 行（EM）", n_cal == len(days), f"got {n_cal}")
    from src.data_loader import load_project_experience
    exp = load_project_experience()
    n_exp = len(exp.loc[(exp["Opp_code"].map(_opp_str) == OPP)]) if not exp.empty else 0
    _ok("经历 1 行（confirmed EM）", n_exp == 1, f"got {n_exp}")

    # --- 3. 重复 Opp：应拦截（新建冲突） ---
    st.session_state.tsns_cp_budget_ok = True
    ok2, msg2 = do_create_apply()
    _ok("重复 Opp 被拦截", not ok2, f"ok={ok2} msg={msg2}")

    # --- 4. Partner 可见性过滤可运行 ---
    from src.visibility import filter_by_visibility
    from src.data_loader import load_all
    vis = filter_by_visibility(load_all()["project_list"], "partner", table="project_list")
    _ok("partner 可见性过滤可运行", vis is not None)

    logout_session()

    # --- 5. Admin 登录解锁写路径 ---
    print("\n=== 3. Admin unlock 写路径 ===")
    login_session(authenticate("admin01", _seed_password("admin01")) or {"account": "admin01", "role": "admin", "name": "", "staff_no": ""})
    from src.lottery import log_unlock, mark_project_inactive
    marked = mark_project_inactive(OPP, operator="admin01", role="admin", reason="reject")
    _ok("admin mark inactive 写库", marked)
    clear_data_cache()
    pl = load_project_list()
    row = pl.loc[pl["Opp_code"].map(_opp_str) == OPP].iloc[0]
    _ok("status=inactive", str(row.get("status")).lower() == "inactive")
    log_unlock(opp_code=OPP, operator="admin01", role="admin")
    clear_data_cache()
    pl = load_project_list()
    row = pl.loc[pl["Opp_code"].map(_opp_str) == OPP].iloc[0]
    _ok("unlock 后 status=active", str(row.get("status")).lower() == "active")
    logout_session()

    _cleanup()
    fails = [r for r in RESULTS if not r[1]]
    print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAIL'} ({len(RESULTS)} cases)")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())