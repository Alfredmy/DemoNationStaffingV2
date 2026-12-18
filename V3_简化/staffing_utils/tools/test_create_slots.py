"""AppTest：验证新建项目员工 添加/删除/Location 是否可改。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from streamlit.testing.v1 import AppTest


SCRIPT = r'''
import sys
from pathlib import Path
ROOT = Path(r"%s")
sys.path.insert(0, str(ROOT))
from pages import create_project
create_project.render()
''' % ROOT.as_posix()


def _slots(at: AppTest) -> list:
    try:
        return list(at.session_state["tsns_cp_slots"])
    except Exception:
        return []


def main() -> int:
    at = AppTest.from_string(SCRIPT)
    at.run(timeout=30)
    if at.exception:
        print("INITIAL EXCEPTION:", at.exception)
        return 1

    n0 = len(_slots(at))
    print("initial slots", n0, "buttons", [b.label for b in at.button])
    assert n0 >= 1, "expected default slots"

    add_btns = [b for b in at.button if "增加员工" in (b.label or "") or "添加员工" in (b.label or "")]
    assert add_btns, f"add button missing; labels={[b.label for b in at.button]}"
    add_btns[0].click().run(timeout=30)
    if at.exception:
        print("AFTER ADD EXCEPTION:", at.exception)
        return 1
    n1 = len(_slots(at))
    print("after add", n1)
    assert n1 == n0 + 1, f"add failed: {n0} -> {n1}"

    mss = list(at.multiselect)
    office_ms = [m for m in mss if m.key and str(m.key).startswith("tsns_cp_slot_o_")]
    assert office_ms, f"no office multiselect; keys={[getattr(m,'key',None) for m in mss]}"
    m0 = office_ms[0]
    print("office before", m0.value, "key", m0.key)
    m0.set_value(["BJ", "GZ"]).run(timeout=30)
    if at.exception:
        print("AFTER OFFICE EXCEPTION:", at.exception)
        return 1
    m0b = next(m for m in at.multiselect if m.key == m0.key)
    print("office after", m0b.value)
    assert set(m0b.value) == {"BJ", "GZ"}, f"office reverted: {m0b.value}"

    slots_before = _slots(at)
    sid = slots_before[0]["id"]
    del_btns = [b for b in at.button if b.key == f"tsns_cp_del_{sid}"]
    assert del_btns, "delete button missing"
    del_btns[0].click().run(timeout=30)
    if at.exception:
        print("AFTER DEL EXCEPTION:", at.exception)
        return 1
    n2 = len(_slots(at))
    print("after del", n2)
    assert n2 == n1 - 1, f"del failed: {n1} -> {n2}"
    assert sid not in {s["id"] for s in _slots(at)}

    print("ALL SLOT TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
