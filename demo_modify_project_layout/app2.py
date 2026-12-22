"""Standalone UI demo for editing projects in National Staffing."""
from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from html import escape

import streamlit as st


# Keep these sample records independent of the existing Streamlit entry point.
PROJECTS = [
    {
        "opp": "10001234",
        "name": "Galaxy Valuation",
        "ep": "Michael Johnson",
        "em": "Zachary Morales",
        "em_no": "56568952596",
        "occ": "confirmed",
        "status": "in_progress",
        "locked": False,
        "overdue": False,
        "begin": date(2026, 12, 22),
        "end": date(2027, 1, 16),
        "budget": 280000,
        "frr": 0.28,
        "sector": "FIG",
        "client": "Listed",
        "direction": "Valuation",
        "members": [
            ("Lin Daisay", "56568952596", [(date(2026, 12, 22), date(2026, 12, 31)), (date(2027, 1, 4), date(2027, 1, 8))]),
        ],
        "em_days": [date(2026, 12, 22) + timedelta(days=i) for i in (0, 1, 2, 3, 4, 7, 8, 9, 10, 11)],
    },
    {
        "opp": "10005678",
        "name": "Northwind Advisory",
        "ep": "Samuel Bailey",
        "em": "Zachary Morales",
        "em_no": "56568952596",
        "occ": "tentative",
        "status": "in_progress",
        "locked": False,
        "overdue": False,
        "begin": date(2027, 1, 5),
        "end": date(2027, 1, 23),
        "budget": 160000,
        "frr": 0.24,
        "sector": "Consumer",
        "client": "Private",
        "direction": "Advisory",
        "members": [
            ("Ava Chen", "56560010001", [(date(2027, 1, 5), date(2027, 1, 16))]),
        ],
        "em_days": [date(2027, 1, 5) + timedelta(days=i) for i in range(10)],
    },
    {
        "opp": "10009001",
        "name": "Harbor Locked Deal",
        "ep": "Michael Johnson",
        "em": "Lin Daisay",
        "em_no": "56568952596",
        "occ": "confirmed",
        "status": "inactive",
        "locked": True,
        "overdue": False,
        "begin": date(2026, 12, 1),
        "end": date(2026, 12, 31),
        "budget": 90000,
        "frr": 0.22,
        "sector": "FIG",
        "client": "Listed",
        "direction": "Valuation",
        "members": [
            ("Lin Daisay", "56568952596", [(date(2026, 12, 1), date(2026, 12, 18))]),
        ],
        "em_days": [date(2026, 12, 1) + timedelta(days=i) for i in range(8)],
    },
    {
        "opp": "10004444",
        "name": "Overdue Matter",
        "ep": "Samuel Bailey",
        "em": "Zachary Morales",
        "em_no": "56568952596",
        "occ": "confirmed",
        "status": "in_progress",
        "locked": False,
        "overdue": True,
        "begin": date(2026, 11, 2),
        "end": date(2026, 12, 12),
        "budget": 120000,
        "frr": 0.18,
        "sector": "Industrial",
        "client": "Private",
        "direction": "Advisory",
        "members": [
            ("Ava Chen", "56560010001", [(date(2026, 11, 2), date(2026, 12, 12))]),
        ],
        "em_days": [date(2026, 11, 2) + timedelta(days=i) for i in range(6)],
    },
    {
        "opp": "10003333",
        "name": "Finished Case",
        "ep": "Michael Johnson",
        "em": "Lin Daisay",
        "em_no": "56568952596",
        "occ": "confirmed",
        "status": "finished",
        "locked": False,
        "overdue": False,
        "begin": date(2026, 9, 1),
        "end": date(2026, 10, 30),
        "budget": 75000,
        "frr": 0.31,
        "sector": "FIG",
        "client": "Listed",
        "direction": "Valuation",
        "members": [],
        "em_days": [],
    },
]

TERMINAL = {"finished": "已结束", "cancelled": "已取消", "expired": "已失效"}
ENGAGEMENT = {"confirmed": "Confirmed", "tentative": "Tentative"}
STAFF = sorted({
    (name, employee_id)
    for project in PROJECTS
    for name, employee_id, _ in project["members"]
} | {(project["em"], project["em_no"]) for project in PROJECTS})

CSS = """
<style>
[data-testid="stMain"]:has(.st-key-mp_demo_root) { background: #f3f6fb; }
.st-key-mp_demo_root, .st-key-mp_demo_footer {
  --ink: #152942;
  --muted: #4c617a;
  --line: #dce5f0;
  --brand: #2849ad;
}
@scope (.st-key-mp_demo_root) {
.page-head { display: flex; justify-content: space-between; align-items: center; gap: .75rem; flex-wrap: wrap; }
[data-testid="stHtml"] .page-head h1 {
  margin: 0; padding: 0; color: var(--ink); font-size: clamp(1.55rem, 3vw, 2rem);
  line-height: 1.2; letter-spacing: -.03em; font-weight: 750;
}
.steps { display: flex; flex-wrap: wrap; align-items: center; gap: .3rem; padding: 0; margin: 0; list-style: none; }
.steps li { display: flex; align-items: center; gap: .3rem; color: var(--muted); font-size: .79rem; white-space: nowrap; }
.steps li span { padding: .38rem .55rem; }
.steps li + li::before { content: '›'; color: #647995; }
.steps li[aria-current] span { color: #234194; background: #e3ebff; font-weight: 700; border-radius: 6px; }
.st-key-mp_demo_search, .st-key-mp_demo_workspace, .st-key-mp_demo_review {
  border: 1px solid var(--line); border-radius: 12px; padding: 1.15rem;
  background: #fff; box-shadow: 0 2px 6px #19314f09;
}
.st-key-mp_demo_search { padding: .72rem .95rem .85rem; }
.st-key-mp_demo_summary {
  padding: clamp(1rem, 2vw, 1.35rem) clamp(1rem, 2.5vw, 1.65rem);
  border-radius: 12px;
  background: linear-gradient(110deg, #102743, #1d4170);
  box-shadow: 0 3px 9px #1027431a;
}
.st-key-mp_demo_workspace [data-testid="stVerticalBlock"] { gap: .72rem; }
[data-testid="stHtml"] .form-title {
  color: var(--ink); font-size: .96rem; font-weight: 700; margin: 0; padding: 0;
}
.project-heading { display: flex; align-items: center; flex-wrap: wrap; gap: .45rem .8rem; }
[data-testid="stHtml"] .project-heading h2 {
  color: var(--ink); font-size: clamp(1.35rem, 2.6vw, 1.85rem); font-weight: 750;
  line-height: 1.16; letter-spacing: -.03em; padding: 0; margin: 0; overflow-wrap: anywhere;
}
.st-key-mp_demo_summary [data-testid="stHtml"] .project-heading h2 { color: #fff; }
.project-tags { display: flex; flex-wrap: wrap; gap: .35rem; }
.status-tag { display: inline-flex; font-size: .72rem; font-weight: 700; line-height: 1.25; border-radius: 5px; padding: .24rem .47rem; }
.tag-active { background: #d7f0e5; color: #16523f; }
.tag-neutral { background: #e9eff9; color: #324c72; }
.tag-warning { background: #ffedc8; color: #77400d; }
.tag-danger { background: #fce8e6; color: #9d2a22; }
.project-meta {
  display: grid; grid-template-columns: .8fr 1.1fr 1.1fr 1.65fr;
  gap: .55rem 1rem; border-top: 1px solid var(--line); margin: .15rem 0 0; padding: .8rem 0 0;
}
.project-meta dt { color: var(--muted); font-size: .74rem; margin: 0 0 .18rem; }
.project-meta dd { color: var(--ink); font-size: .87rem; font-weight: 650; margin: 0; overflow-wrap: anywhere; }
.st-key-mp_demo_summary .project-meta { border-color: #ffffff33; }
.st-key-mp_demo_summary .project-meta dt { color: #c3d4eb; }
.st-key-mp_demo_summary .project-meta dd { color: #f4f8ff; }
.st-key-mp_demo_summary [data-testid="stPopoverButton"] {
  background: #ffffff14; border-color: #9cb4d584; color: #fff;
}
.st-key-mp_demo_summary [data-testid="stPopoverButton"]:hover { background: #ffffff29; }
[data-testid="stTabs"] [role="tablist"] { column-gap: .4rem; }
[data-testid="stTabs"] [role="tab"] { padding-inline: .85rem; border-radius: 6px 6px 0 0; }
[data-testid="stTabs"] [role="tab"] p { font-weight: 650; font-size: .88rem; }
[data-testid="stTabs"] [role="tabpanel"] { padding-top: .9rem; }
[data-testid="stTabs"] [role="tab"][aria-selected="true"] { color: var(--brand); background: #edf2ff; }
[data-testid="stTabs"] [data-baseweb="tab-highlight"] { background: var(--brand); }
[data-testid="stWidgetLabel"] p { font-weight: 560; font-size: .82rem; }
[data-testid="stButton"] button, [data-testid="stPopover"] button { border-radius: 7px; font-weight: 650; }
[data-testid="stButton"] button[kind="primary"], [data-testid="stPopover"] button[kind="primary"] { background: var(--brand); border-color: var(--brand); }
[data-testid="stButton"] button[kind="primary"]:disabled { background: #e7ecf4; border-color: #d8e1ed; color: #59697c; }
.st-key-mp_demo_budget {
  background: #f4f7fc; border: 1px solid #e4ecf7; border-radius: 8px; padding: .8rem;
}
.budget-total {
  display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: .35rem;
  padding-top: .5rem; border-top: 1px solid #dce5f0; color: var(--muted); font-size: .79rem;
}
.budget-total strong { color: #1c3e80; font-size: 1.08rem; font-variant-numeric: tabular-nums; }
.section-rule { border: 0; border-top: 1px solid #e5ebf4; margin: .35rem 0 .15rem; }
.schedule-key { display: flex; flex-wrap: wrap; gap: 1rem; font-size: .74rem; color: var(--muted); }
.schedule-key span { display: inline-flex; align-items: center; gap: .35rem; }
.schedule-key i { width: .65rem; height: .65rem; border-radius: 2px; background: #2862be; }
.schedule-key .member i { background: #20816d; }
.schedule-key .weekend i { background: #ecf0f5; border: 1px solid #d2dbe7; }
.timeline { overflow-x: auto; border: 1px solid var(--line); border-radius: 8px; }
.timeline:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.timeline table { border-collapse: separate; border-spacing: 0; min-width: 100%; color: var(--ink); font-size: .73rem; }
.timeline th, .timeline td { padding: 0; text-align: center; }
.timeline thead th { background: #f0f4fa; color: var(--muted); height: 1.75rem; border-bottom: 1px solid var(--line); }
.timeline .month { text-align: left; padding-left: .5rem; color: var(--ink); }
.timeline .day { min-width: 1.58rem; }
.timeline .weekend { background: #ecf0f5; }
.timeline .person {
  position: sticky; left: 0; z-index: 1; width: 9rem; min-width: 9rem;
  text-align: left; padding: .4rem .65rem; background: #fff;
  border-right: 1px solid var(--line); box-shadow: 2px 0 3px #172c4810;
}
.timeline thead .person, .timeline th.day.weekend { background: #e9eff7; }
.timeline tbody td, .timeline tbody th { height: 2.4rem; border-bottom: 1px solid #e9eef5; }
.timeline tbody tr:last-child > * { border-bottom: 0; }
.timeline .bar { height: 1.2rem; display: block; background: #20816d; color: #fff; font-weight: 650; line-height: 1.2rem; }
.timeline .em-bar { background: #2862be; }
.timeline .bar-start { border-radius: 4px 0 0 4px; }
.timeline .bar-end { border-radius: 0 4px 4px 0; }
.timeline .bar-start.bar-end { border-radius: 4px; }
.timeline .person small { font-size: .68rem; display: block; color: var(--muted); font-weight: 450; }
@media (max-width: 950px) {
  .project-meta { grid-template-columns: repeat(2, 1fr); }
}
@media (max-width: 640px) {
  .st-key-mp_demo_search, .st-key-mp_demo_workspace { padding: .8rem; }
  .project-meta { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .steps { gap: .15rem; }
  .steps li { font-size: .73rem; gap: .15rem; }
  .steps li span { padding-inline: .35rem; }
}
}
[data-testid="stBottom"]:has(.st-key-mp_demo_footer) { border-top: 1px solid #dce4ee; box-shadow: 0 -3px 14px #1529420a; }
[data-testid="stBottomBlockContainer"]:has(.st-key-mp_demo_footer) { padding-block: .65rem; }
.st-key-mp_demo_footer .footer-copy { font-size: .8rem; color: var(--muted); }
.st-key-mp_demo_footer .footer-copy strong { color: var(--ink); }
.st-key-mp_demo_footer button[kind="primary"] { background: var(--brand); border-color: var(--brand); }
@media (max-width: 640px) {
  .st-key-mp_demo_footer .footer-copy { display: none; }
}
</style>
"""


def status(project: dict) -> tuple[str, str]:
    if project["status"] in TERMINAL:
        return TERMINAL[project["status"]], "neutral"
    if project["locked"]:
        return "已锁定", "warning"
    if project["overdue"]:
        return "已到期", "danger"
    return "进行中", "active"


def booking_rows(project: dict) -> list[dict]:
    em_spans = []
    for day in sorted(set(project["em_days"])):
        if em_spans and day == em_spans[-1][1] + timedelta(days=1):
            start, _, percent = em_spans[-1]
            em_spans[-1] = (start, day, percent)
        else:
            em_spans.append((day, day, 100))
    rows = [{"name": project["em"], "id": project["em_no"], "role": "EM", "spans": em_spans}]
    rows.extend(
        {"name": name, "id": employee_id, "role": "成员", "spans": [(start, end, 100) for start, end in spans]}
        for name, employee_id, spans in project["members"]
    )
    return rows


def get_draft(project: dict) -> dict:
    drafts = st.session_state.setdefault("mp_demo_drafts", {})
    if project["opp"] not in drafts:
        drafts[project["opp"]] = {
            **{field: project[field] for field in ("name", "ep", "budget", "frr", "begin", "end", "sector", "client", "direction")},
            "tax": False,
            "booking": booking_rows(project),
        }
        st.session_state.setdefault("mp_demo_initial_drafts", {})[project["opp"]] = deepcopy(drafts[project["opp"]])
    return drafts[project["opp"]]


def save_field(opp: str, field: str, key: str) -> None:
    st.session_state.mp_demo_drafts[opp][field] = st.session_state[key]


def field(widget, label: str, project: dict, name: str, **kwargs):
    key = f"mp_demo_edit_{project['opp']}_{name}"
    if key not in st.session_state:
        st.session_state[key] = get_draft(project)[name]
    return widget(label, key=key, on_change=save_field, args=(project["opp"], name, key), **kwargs)


def header(step: int) -> None:
    labels = ["编辑项目", "预算校验", "确认修改"]
    steps = "".join(
        f'<li{" aria-current=step" if index == step else ""}><span>{label}</span></li>'
        for index, label in enumerate(labels, start=1)
    )
    st.html(f'''
        <div class="page-head"><h1>修改项目</h1><nav aria-label="修改步骤"><ol class="steps">{steps}</ol></nav></div>
    ''')


def browse_projects() -> dict | None:
    with st.container(key="mp_demo_search"):
        search, state, choices, more = st.columns([1.7, 1, 2.35, 0.85], vertical_alignment="bottom")
        query = search.text_input("搜索项目", placeholder="项目名称或 Opp. code", icon=":material/search:", key="mp_demo_query").strip().casefold()
        lifecycle = state.selectbox("项目状态", ["全部状态", "进行中", "已锁定", "已到期", *TERMINAL.values()], key="mp_demo_lifecycle")
        with more.popover("更多筛选", icon=":material/filter_list:", width="stretch"):
            ep = st.text_input("EP", placeholder="输入姓名", key="mp_demo_filter_ep").strip().casefold()
            filters = {
                name: st.selectbox(label, ["全部", *sorted({p[name] for p in PROJECTS})], key=f"mp_demo_filter_{name}")
                for name, label in (("sector", "Sector"), ("direction", "Project Direction"), ("client", "Client Type"), ("occ", "Engagement Status"))
            }
        matches = {
            p["opp"]: p for p in PROJECTS
            if (query in p["name"].casefold() or query in p["opp"])
            and (lifecycle == "全部状态" or status(p)[0] == lifecycle)
            and ep in p["ep"].casefold()
            and all(value == "全部" or p[name] == value for name, value in filters.items())
        }
        if not matches:
            choices.selectbox("选择项目（0）", [], placeholder="无匹配项目", disabled=True, key="mp_demo_no_matches")
            return None

        pick_key = "mp_demo_project_pick"
        if st.session_state.get(pick_key) not in matches:
            st.session_state[pick_key] = next(iter(matches))

        def project_label(opp: str) -> str:
            p = matches[opp]
            disposition = "意向 · " if p["occ"] == "tentative" else ""
            return f"{p['name']} · {opp} · {disposition}{status(p)[0]}"

        selected = choices.selectbox(f"选择项目（{len(matches)}）", list(matches), format_func=project_label, key=pick_key)
        return matches[selected]


def project_heading(project: dict, draft: dict) -> None:
    label, tone = status(project)
    st.html(f'''
        <div class="project-heading">
          <h2>{escape(draft['name'] or project['name'])}</h2>
          <div class="project-tags"><span class="status-tag tag-{tone}">{label}</span>
          <span class="status-tag tag-neutral">{ENGAGEMENT[project['occ']]}</span></div>
        </div>
    ''')


def project_meta(project: dict, draft: dict) -> None:
    values = (
        ("Opp. code", project["opp"]), ("EP", draft["ep"]), ("EM", draft["booking"][0]["name"]),
        ("项目周期", f"{draft['begin']:%Y/%m/%d} – {draft['end']:%Y/%m/%d}"),
    )
    items = "".join(f"<div><dt>{label}</dt><dd>{escape(value)}</dd></div>" for label, value in values)
    st.html(f'<dl class="project-meta">{items}</dl>')


def form_title(title: str) -> None:
    st.html(f'<h3 class="form-title">{title}</h3>')


def ex_tax(draft: dict) -> float:
    return round(draft["budget"] / 1.06 if draft["tax"] else draft["budget"], 2)


def project_fields(project: dict, draft: dict) -> None:
    form_title("基本资料")
    left, right = st.columns([1.55, 1])
    field(left.text_input, "项目名称", project, "name")
    field(right.selectbox, "EP", project, "ep", options=sorted({p["ep"] for p in PROJECTS}))
    for col, (key, label) in zip(st.columns(3), (("sector", "Sector"), ("client", "Client Type"), ("direction", "Project Direction"))):
        field(col.selectbox, label, project, key, options=sorted({p[key] for p in PROJECTS}))

    st.html('<hr class="section-rule">')
    period, budget = st.columns([1, 1.25], gap="medium")
    with period:
        form_title("项目周期")
        start, end = st.columns(2)
        field(start.date_input, "开始日期", project, "begin", format="YYYY/MM/DD")
        field(end.date_input, "结束日期", project, "end", format="YYYY/MM/DD")
    with budget.container(key="mp_demo_budget"):
        form_title("预算")
        amount, rate = st.columns([1.5, 1])
        field(amount.number_input, "项目预算（CNY）", project, "budget", min_value=0.0, step=1000.0, format="%.2f")
        field(rate.number_input, "FRR", project, "frr", min_value=0.0, max_value=1.0, step=0.01, format="%.2f")
        field(st.checkbox, "录入金额含税", project, "tax")
        st.html(f'<div class="budget-total"><span>不含税预算</span><strong>¥{ex_tax(draft):,.2f}</strong></div>')
        if draft["frr"] < 0.2:
            st.caption("FRR 低于 0.20，正式流程需审批。")


def timeline(draft: dict) -> None:
    first, last = draft["begin"], draft["end"]
    if last < first:
        st.warning("结束日期须晚于或等于开始日期。")
        return

    # Keep the complete period visible at a useful scale for longer projects.
    step_days = 7 if (last - first).days > 180 else 1
    days = [first + timedelta(days=offset) for offset in range(0, (last - first).days + 1, step_days)]
    month_headers = []
    for day in days:
        if month_headers and day.month == month_headers[-1][0].month and day.year == month_headers[-1][0].year:
            start, count = month_headers[-1]
            month_headers[-1] = (start, count + 1)
        else:
            month_headers.append((day, 1))
    months = "".join(f'<th class="month" scope="colgroup" colspan="{count}">{day:%Y/%m}</th>' for day, count in month_headers)
    weekends = step_days == 1
    dates = "".join(
        f'<th scope="col" title="{day:%Y/%m/%d}" class="day{" weekend" if weekends and day.weekday() >= 5 else ""}">{day:%d}</th>'
        for day in days
    )
    rows = []
    for person in draft["booking"]:
        cells = []
        loads = []
        for day in days:
            active_until = min(day + timedelta(days=step_days - 1), last)
            load = max((percent for start, end, percent in person["spans"] if start <= active_until and end >= day), default=0)
            loads.append(0 if weekends and day.weekday() >= 5 else load)
        for idx, (day, load) in enumerate(zip(days, loads)):
            if not load:
                cells.append('<td class="weekend"></td>' if weekends and day.weekday() >= 5 else '<td></td>')
                continue
            left_edge = idx == 0 or loads[idx - 1] != load
            right_edge = idx == len(loads) - 1 or loads[idx + 1] != load
            classes = ["bar"]
            if person["role"] == "EM":
                classes.append("em-bar")
            if left_edge:
                classes.append("bar-start")
            if right_edge:
                classes.append("bar-end")
            label = f"{load}%" if left_edge else ""
            cells.append(f'<td title="{day:%Y/%m/%d} · {load}%"><span class="{" ".join(classes)}" aria-label="{load}%">{label}</span></td>')
        rows.append(f'<tr><th scope="row" class="person">{escape(person["name"])}<small>{person["role"]}</small></th>{"".join(cells)}</tr>')

    legend = '<span class="weekend"><i></i>周末</span>' if weekends else '<span>按周显示，取每周最高占用</span>'
    st.html(f'''
        <div class="timeline" tabindex="0" role="region" aria-label="项目人员排期">
          <table><thead><tr><th scope="col" class="person" rowspan="2">人员</th>{months}</tr>
          <tr>{dates}</tr></thead><tbody>{"".join(rows)}</tbody></table>
        </div>
    ''')
    st.html(f'<div class="schedule-key"><span><i></i>EM</span><span class="member"><i></i>成员</span>{legend}</div>')


def choose_em(booking: list[dict], person: tuple[str, str]) -> None:
    booking[0]["name"], booking[0]["id"] = person


def add_member(booking: list[dict], person: tuple[str, str], opp: str) -> None:
    booking.append({"name": person[0], "id": person[1], "role": "成员", "spans": []})
    st.session_state[f"mp_demo_booking_mode_{opp}"] = "既有员工"
    st.session_state[f"mp_demo_book_person_{opp}"] = len(booking) - 1


def edit_spans(project: dict, draft: dict, selected: dict, index: int) -> None:
    spans = selected["spans"]
    key = f"mp_demo_spans_{project['opp']}_{index}_{selected['id']}"
    options = [*range(len(spans)), -1]

    def span_label(idx: int) -> str:
        if idx == -1:
            return "新增档期"
        start, end, percent = spans[idx]
        return f"{start:%m/%d} – {end:%m/%d} · {percent}%"

    span_index = st.selectbox("档期", options, format_func=span_label, key=f"{key}_pick")
    start, end, percent = (draft["begin"], draft["end"], 100) if span_index == -1 else spans[span_index]
    with st.form(key=f"{key}_{span_index}_{start:%Y%m%d}_{end:%Y%m%d}_{percent}", border=False):
        a, b, c = st.columns([1, 1, .7])
        begin = a.date_input("段开始", start, format="YYYY/MM/DD")
        finish = b.date_input("段结束", end, format="YYYY/MM/DD")
        allocation = c.number_input("占用比例（%）", min_value=1, max_value=100, value=percent)
        with st.container(horizontal=True, gap="small"):
            apply = st.form_submit_button("应用档期", type="primary")
            remove = st.form_submit_button("删除档期", disabled=span_index == -1)
        if apply:
            if not draft["begin"] <= begin <= finish <= draft["end"]:
                st.error("档期须在项目周期内，且结束日期不得早于开始日期。")
            elif any(other != span_index and begin <= e and finish >= s for other, (s, e, _) in enumerate(spans)):
                st.error("档期与该人员的其他档期重叠。")
            else:
                if span_index == -1:
                    spans.append((begin, finish, allocation))
                else:
                    spans[span_index] = (begin, finish, allocation)
                st.rerun()
        if remove:
            spans.pop(span_index)
            st.rerun()


def booking_panel(project: dict, draft: dict) -> None:
    key = project["opp"]
    booking = draft["booking"]
    form_title("项目排期")
    timeline(draft)
    st.html('<hr class="section-rule">')
    mode = st.segmented_control(
        "人员操作", ["既有员工", "新增员工"], default="既有员工", required=True,
        key=f"mp_demo_booking_mode_{key}", label_visibility="collapsed",
    )
    if mode == "新增员工":
        assigned = {person["name"] for person in booking}
        available = [person for person in STAFF if person[0] not in assigned]
        if not available:
            st.caption("样例员工均已加入本项目。")
            return
        chooser, add = st.columns([2, 1], vertical_alignment="bottom")
        member = chooser.selectbox("员工", available, format_func=lambda person: f"{person[0]} · {person[1]}", key=f"mp_demo_new_member_{key}")
        add.button("添加到草稿", key=f"mp_demo_add_member_{key}", type="primary", on_click=add_member, args=(booking, member, key))
        return
    left, right = st.columns(2, vertical_alignment="bottom")
    employee_index = left.selectbox("编辑人员", range(len(booking)), format_func=lambda i: f"{booking[i]['name']} · {booking[i]['role']}", key=f"mp_demo_book_person_{key}")
    selected = booking[employee_index]
    if employee_index == 0:
        with right.popover("更换 EM", width="stretch"):
            current = (selected["name"], selected["id"])
            member_names = {person["name"] for person in booking[1:]}
            candidates = [current, *(person for person in STAFF if person != current and person[0] not in member_names)]
            replacement = st.selectbox("EM", candidates, format_func=lambda person: f"{person[0]} · {person[1]}", key=f"mp_demo_candidate_em_{key}")
            st.button("应用到草稿", key=f"mp_demo_change_em_{key}", disabled=replacement == current, on_click=choose_em, args=(booking, replacement))
    else:
        if right.button("移除该成员", key=f"mp_demo_remove_member_{key}", width="stretch"):
            booking.pop(employee_index)
            st.rerun()
    edit_spans(project, draft, selected, employee_index)


def materials(project: dict) -> None:
    form_title("项目资料")
    st.caption("样例文件")
    st.markdown("**engagement-letter.pdf** · 240 KB")
    if project["occ"] == "confirmed":
        st.file_uploader("上传项目资料", key=f"mp_demo_upload_{project['opp']}", disabled=True)


@st.dialog("确认管理操作")
def confirm_management(project: dict, action: str) -> None:
    st.markdown(f"**{escape(project['name'])}** · Opp. {project['opp']}")
    effects = {
        "结束项目": "正式系统会结束项目，并释放结束日之后的人员占用。",
        "取消项目": "正式系统会取消项目，并释放人员占用。",
        "解锁项目": "正式系统会恢复 Partner 对此项目的操作权限。",
        "转为 Confirmed": "正式系统会使用库内人员占用和已确认的 EM 转化项目。",
        "恢复项目": "正式系统会把项目恢复为进行中。",
    }
    if action == "结束项目":
        chosen_date = st.date_input("结束日期", value=min(date.today(), project["end"]), format="YYYY/MM/DD", key="mp_demo_management_date")
        st.caption(f"实际结束日期 · {min(chosen_date, project['end']):%Y/%m/%d}")
    st.write(effects[action])
    st.caption("本地演示")
    with st.container(horizontal=True, gap="small"):
        if st.button(action, type="primary", key="mp_demo_confirm_management"):
            st.session_state.mp_demo_notice = f"已预览「{action}」"
            st.rerun()
        if st.button("返回编辑", key="mp_demo_cancel_management"):
            st.rerun()


def unlock_by_opp() -> None:
    opp = st.text_input("Opp. code", key="mp_demo_unlock_opp").strip()
    if st.button("预览解锁", disabled=not opp, key="mp_demo_unlock"):
        st.toast(f"已预览解锁 Opp. {opp}")


def management(project: dict) -> None:
    terminal = project["status"] in TERMINAL
    with st.popover("管理操作", icon=":material/more_horiz:"):
        actions = ["恢复项目"] if terminal else ["取消项目"]
        if not terminal:
            if project["locked"]:
                actions.insert(0, "解锁项目")
            if project["occ"] == "tentative":
                actions.insert(0, "转为 Confirmed")
            else:
                actions.insert(0, "结束项目")
        for action in actions:
            if st.button(action, key=f"mp_demo_manage_{project['opp']}_{action}", width="stretch"):
                confirm_management(project, action)
        with st.expander("按 Opp. code 解锁"):
            unlock_by_opp()


def workspace(project: dict, draft: dict) -> None:
    with st.container(key="mp_demo_summary"):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            project_heading(project, draft)
            management(project)
        project_meta(project, draft)
    with st.container(key="mp_demo_workspace"):
        if project["status"] in TERMINAL:
            st.info("恢复项目后可继续编辑。")
            materials(project)
            return
        if project["locked"]:
            st.warning("管理员可编辑。可在「管理操作」中解锁项目。")
        elif project["overdue"]:
            st.warning("项目已到期。可修改结束日期，或在「管理操作」中结束或取消。")

        info, booking, files = st.tabs(["项目信息", "人员排期", "项目资料"], key=f"mp_demo_tabs_{project['opp']}")
        with info:
            project_fields(project, draft)
        with booking:
            booking_panel(project, draft)
        with files:
            materials(project)


def validation_errors(draft: dict) -> list[str]:
    errors = []
    if not draft["name"].strip():
        errors.append("请填写项目名称。")
    if draft["begin"] > draft["end"]:
        errors.append("项目结束日期须晚于或等于开始日期。")
    if ex_tax(draft) <= 0:
        errors.append("项目预算须大于 0。")
    if any(start < draft["begin"] or end > draft["end"] for p in draft["booking"] for start, end, _ in p["spans"]):
        errors.append("有人员档期超出项目周期，请调整项目日期或人员档期。")
    return errors


def review(project: dict, draft: dict, step: int) -> None:
    with st.container(key="mp_demo_review"):
        project_heading(project, draft)
        project_meta(project, draft)
        if step == 2:
            st.subheader("预算校验")
            first, second = st.columns(2)
            first.metric("不含税预算", f"¥{ex_tax(draft):,.2f}")
            second.metric("FRR", f"{draft['frr']:.2f}")
            for error in validation_errors(draft):
                st.error(error)
            st.caption("本地样例仅检查草稿字段。正式预算校验需要人员工时和费率。")
        else:
            st.subheader("确认修改")
            st.write(f"不含税预算 **¥{ex_tax(draft):,.2f}** · FRR **{draft['frr']:.2f}**")
            timeline(draft)


def reset_draft(opp: str) -> None:
    st.session_state.mp_demo_drafts.pop(opp, None)
    prefixes = tuple(f"mp_demo_{prefix}_{opp}_" for prefix in ("edit", "spans"))
    for key in list(st.session_state):
        if key.startswith(prefixes) or key in {f"mp_demo_book_person_{opp}", f"mp_demo_booking_mode_{opp}"}:
            del st.session_state[key]
    st.session_state.mp_demo_notice = "已放弃草稿，恢复样例数据。"


@st.dialog("放弃修改？")
def confirm_reset(project: dict) -> None:
    st.write("本项目的表单和人员排期将恢复为样例数据。")
    with st.container(horizontal=True, gap="small"):
        if st.button("放弃修改", type="primary", key="mp_demo_confirm_discard", on_click=reset_draft, args=(project["opp"],)):
            st.rerun()
        if st.button("继续编辑", key="mp_demo_keep_editing"):
            st.rerun()


def set_step(step: int, opp: str | None = None) -> None:
    st.session_state.mp_demo_step = step
    if opp is not None:
        st.session_state.mp_demo_review_opp = opp


def confirm_preview() -> None:
    st.session_state.mp_demo_step = 1
    st.session_state.mp_demo_notice = "预览完成，草稿仍保存在当前会话。"


def footer(project: dict | None, draft: dict | None, step: int) -> None:
    editable = project is not None and project["status"] not in TERMINAL
    with st.bottom, st.container(key="mp_demo_footer"):
        text, buttons = st.columns([1, 2], vertical_alignment="center")
        with text:
            st.html('<div class="footer-copy"><strong>本地演示</strong> · 草稿仅保存在当前会话</div>')
        with buttons.container(horizontal=True, horizontal_alignment="right", gap="small"):
            if step == 1:
                if editable and draft != st.session_state.mp_demo_initial_drafts[project["opp"]]:
                    if st.button("放弃修改", key="mp_demo_discard"):
                        confirm_reset(project)
                st.button(
                    "下一步 · 预算校验", type="primary", disabled=not editable, key="mp_demo_start_review",
                    on_click=set_step, args=(2, project["opp"] if project else None),
                )
            else:
                st.button("返回编辑" if step == 2 else "返回预算校验", key="mp_demo_previous", on_click=set_step, args=(step - 1,))
                if step == 2:
                    st.button(
                        "下一步 · 确认修改", type="primary", disabled=bool(validation_errors(draft)), key="mp_demo_review_next",
                        on_click=set_step, args=(3,),
                    )
                else:
                    st.button("确认预览", type="primary", key="mp_demo_finish_review", on_click=confirm_preview)


def render() -> None:
    """Render the project editor inside the Staffing module's main content area."""
    st.html(CSS)
    with st.container(key="mp_demo_root"):
        step = st.session_state.get("mp_demo_step", 1)
        header(step)
        if notice := st.session_state.pop("mp_demo_notice", None):
            st.toast(notice, icon=":material/check_circle:")

        if step == 1:
            project = browse_projects()
            if project is None:
                draft = None
                with st.container(key="mp_demo_workspace"):
                    st.info("没有匹配的项目。试试清空搜索或调整筛选条件。")
                    with st.popover("按 Opp. code 解锁", icon=":material/lock_open:"):
                        unlock_by_opp()
            else:
                draft = get_draft(project)
                workspace(project, draft)
        else:
            # Keep the search widgets' values while the editor is hidden on review steps.
            for key in list(st.session_state):
                if key in {"mp_demo_query", "mp_demo_lifecycle", "mp_demo_project_pick"} or key.startswith("mp_demo_filter_"):
                    st.session_state[key] = st.session_state[key]
            project = next(p for p in PROJECTS if p["opp"] == st.session_state.mp_demo_review_opp)
            draft = get_draft(project)
            review(project, draft, step)
    footer(project, draft, step)


if __name__ == "__main__":
    st.set_page_config(page_title="修改项目 · National Staffing", layout="wide")
    render()
