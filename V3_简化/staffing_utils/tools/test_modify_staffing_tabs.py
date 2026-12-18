"""冒烟：修改项目人员 · tabs_v2（甘特外 + 既有/新增）— 新增草稿 & 调整既有档期。"""
from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from streamlit.testing.v1 import AppTest

from src import config
from src.data_loader import (
    load_project_list,
    load_staff_list,
    normalize_opp_code,
    normalize_staff_no,
)


def _pick_project():
    pl = load_project_list()
    from src.data_loader import load_staff_calendar

    cal = load_staff_calendar()
    g = (
        cal[cal["occupancy_type"].astype(str).str.lower() == "confirmed"]
        .groupby(cal["Opp_code"].map(normalize_opp_code))["StaffNo"]
        .nunique()
        .sort_values(ascending=False)
    )
    for opp in g.index:
        row = pl[pl["Opp_code"].map(normalize_opp_code) == normalize_opp_code(opp)]
        if row.empty:
            continue
        r = row.iloc[0]
        if str(r.get("status") or "").lower() not in ("in_progress", "active", ""):
            continue
        return str(normalize_opp_code(opp) or opp), r
    raise RuntimeError("no suitable project")


def _pick_new_staff(exclude: set[str]) -> str:
    staff = load_staff_list()
    active = staff[staff["Status"].astype(str).str.strip().str.lower() != "inactive"]
    for _, r in active.iterrows():
        sn = normalize_staff_no(r.get("StaffNo")) or ""
        if sn and sn not in exclude:
            return sn
    raise RuntimeError("no free staff candidate")


SCRIPT = r'''
import sys
from pathlib import Path
ROOT = Path(r"%s")
sys.path.insert(0, str(ROOT))

import streamlit as st
from src import config
from src.modify_steps import (
    STAFFING_MEMBER_LAYOUT,
    _PANE_ADD,
    _PANE_EXISTING,
    _PANE_KEY,
    build_form_from_db_row,
    staffing,
)
from src.data_loader import load_project_list, normalize_opp_code

assert STAFFING_MEMBER_LAYOUT == "tabs_v2", STAFFING_MEMBER_LAYOUT

# admin 登录
st.session_state[config.AUTH_KEY] = True
st.session_state[config.AUTH_ACCOUNT_KEY] = "admin01"
st.session_state[config.AUTH_NAME_KEY] = "Admin"
st.session_state[config.AUTH_STAFF_NO_KEY] = ""
st.session_state[config.AUTH_ROLE_KEY] = "admin"

opp = st.session_state.get("_smoke_opp")
pl = load_project_list()
hit = pl[pl["Opp_code"].map(normalize_opp_code) == normalize_opp_code(opp)]
assert not hit.empty, opp
form = build_form_from_db_row(opp, hit.iloc[0])
st.session_state.setdefault("tsns_mp_form", {})
st.session_state["tsns_mp_form"][str(opp)] = form
st.session_state["tsns_mp_form"][opp] = form
st.session_state["tsns_mp_selected_opp"] = opp
st.session_state.setdefault("tsns_mp_drafts", {})
st.session_state.setdefault("tsns_mp_removed", {})
st.session_state.setdefault(_PANE_KEY, _PANE_EXISTING)
staffing(opp, form)
''' % ROOT.as_posix()


def main() -> int:
    opp, row = _pick_project()
    print("project", opp, row.get("Engagement_Name"), row.get("project_begin"), "->", row.get("project_end"))

    at = AppTest.from_string(SCRIPT)
    at.session_state["_smoke_opp"] = opp
    at.run(timeout=120)
    if at.exception:
        print("RENDER EXCEPTION:", at.exception)
        return 1
    def _ss(key, default=None):
        try:
            return at.session_state[key]
        except Exception:
            return default

    print("layout tabs_v2 render OK; pane=", _ss("tsns_mp_staff_pane"))

    # —— 切换到「新增员工」——
    at.session_state["tsns_mp_staff_pane"] = "新增员工"
    at.run(timeout=120)
    if at.exception:
        print("ADD PANE EXCEPTION:", at.exception)
        return 1
    labels = [b.label for b in at.button]
    print("add-pane buttons sample", [x for x in labels if x][:12])
    assert any(
        "刷新可用名单" in (b.label or "") or "返回既有" in (b.label or "") for b in at.button
    ), f"add pane controls missing; buttons={labels[:30]}"
    print("ADD PANE OK")

    # —— 切回既有：应有退订员工 ——
    at.session_state["tsns_mp_staff_pane"] = "既有员工"
    at.run(timeout=120)
    if at.exception:
        print("EXISTING PANE EXCEPTION:", at.exception)
        return 1
    labels_ex = [(b.label or "") for b in at.button]
    assert any(x == "退订员工" for x in labels_ex), "退订员工 missing on existing pane"
    assert any(x == "移除员工" for x in labels_ex), "移除员工 missing on existing pane"
    print("EXISTING PANE OK")

    # —— 逻辑：新增草稿 + 调整既有档期（session 草稿，不写库）——
    logic = r'''
import sys
from pathlib import Path
from datetime import timedelta
ROOT = Path(r"%s")
sys.path.insert(0, str(ROOT))
import streamlit as st
from src import config
from src.data_loader import (
    load_project_list, load_staff_list, normalize_opp_code, normalize_staff_no,
)
from src.modify_steps import (
    _booking_try_set_segments, _commit_new_draft, _drafts, _ensure_drafts,
    _norm_segments, _PANE_EXISTING, _PANE_PENDING, build_form_from_db_row,
)

st.session_state[config.AUTH_KEY] = True
st.session_state[config.AUTH_ROLE_KEY] = "admin"
st.session_state[config.AUTH_ACCOUNT_KEY] = "admin01"
opp = st.session_state["_smoke_opp"]
pl = load_project_list()
row = pl[pl["Opp_code"].map(normalize_opp_code) == normalize_opp_code(opp)].iloc[0]
form = build_form_from_db_row(opp, row)
st.session_state["tsns_mp_drafts"] = {}
st.session_state["tsns_mp_removed"] = {}
drafts = _ensure_drafts(opp, form)
existing = [k for k,v in drafts.items() if not v.get("is_new")]
assert existing, "no existing members in drafts"
member = existing[0]
segs0 = _norm_segments(drafts[member])
assert segs0, "member has no segments"
print("existing member", member, "segs", [(str(a),str(b),c) for a,b,c in segs0])

b0, e0, p0 = segs0[-1]
if e0 > b0:
    trial = list(segs0[:-1]) + [(b0, e0 - timedelta(days=1), p0)]
else:
    trial = list(segs0)
office = drafts[member].get("office") or ""
why = _booking_try_set_segments(opp, member, form, trial, office=office, pct=p0)
print("adjust existing result", why)
assert why is None, why
d2 = _drafts(opp)[member]
assert d2.get("dirty") is True
print("ADJUST EXISTING OK", _norm_segments(d2)[-1])

in_proj = {normalize_staff_no(x) or str(x) for x in drafts}
staff = load_staff_list()
staff = staff[staff["Status"].astype(str).str.strip().str.lower() != "inactive"]
pb, pe = form["begin"], form["end"]
sb = pb
se = min(pb + timedelta(days=3), pe)
ok_add = False
last_err = None
tried = 0
for _, r in staff.iterrows():
    sn = normalize_staff_no(r.get("StaffNo")) or ""
    if not sn or sn in in_proj:
        continue
    tried += 1
    if tried > 40:
        break
    loc = str(r.get("Location") or "")
    err = _commit_new_draft(opp, sn, office=loc, segments=[(sb, se, 100)])
    if err:
        last_err = err
        continue
    dnew = _drafts(opp).get(sn)
    assert dnew and dnew.get("is_new"), dnew
    # 切回既有走 pending（避免改已实例化的 segmented_control）
    assert st.session_state.get(_PANE_PENDING) == _PANE_EXISTING
    print("ADD NEW OK", sn, "segs", _norm_segments(dnew))
    ok_add = True
    break
if not ok_add:
    raise AssertionError(f"add failed for all candidates; last={last_err}")
st.write("logic smoke done")
''' % ROOT.as_posix()

    at2 = AppTest.from_string(logic)
    at2.session_state["_smoke_opp"] = opp
    at2.run(timeout=180)
    if at2.exception:
        print("LOGIC EXCEPTION:", at2.exception)
        return 1

    print("ALL MODIFY STAFFING TAB SMOKES PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
