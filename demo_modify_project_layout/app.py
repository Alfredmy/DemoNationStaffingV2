"""Admin 修改项目 · 排版 Demo。

独立预览，不导入 V3_简化，不连接数据库，不写任何业务数据。
布局借鉴 app2 的身份区、分页和底栏；业务规则按当前修改项目实现，不采用 app2 的简化流程。
"""
from __future__ import annotations

from datetime import date, timedelta
from html import escape

import streamlit as st

PRIMARY = "#364add"
TEXT = "#11233b"
MUTED = "#5c6b80"
LINE = "#d9e0ea"
SURFACE = "#f4f6fa"

# 样例只服务预览。状态、占用、人员与正式页同一套判断。
PROJECTS = [
    {
        "opp": "10001234",
        "name": "Galaxy Valuation",
        "ep": "Michael Johnson",
        "em": "Zachary Morales",
        "em_no": "56568952596",
        "em_grade": "D",
        "occ": "confirmed",
        "status": "in_progress",
        "locked": False,
        "lock_why": "",
        "begin": date(2026, 12, 22),
        "end": date(2027, 1, 16),
        "budget": 280000,
        "frr": 0.28,
        "sector": "FIG",
        "client": "Listed",
        "direction": "Valuation",
        "members": [
            {
                "name": "Lin Daisay",
                "no": "56560020001",
                "grade": "C",
                "office": "Shanghai",
                "spans": [
                    (date(2026, 12, 22), date(2026, 12, 31), 100),
                    (date(2027, 1, 4), date(2027, 1, 8), 100),
                ],
            },
        ],
        "em_spans": [
            (date(2026, 12, 22), date(2026, 12, 31), 100),
            (date(2027, 1, 4), date(2027, 1, 8), 100),
        ],
        "files": ["engagement-letter.pdf"],
    },
    {
        "opp": "10005678",
        "name": "Northwind Advisory",
        "ep": "Samuel Bailey",
        "em": "Zachary Morales",
        "em_no": "56568952596",
        "em_grade": "D",
        "occ": "tentative",
        "status": "in_progress",
        "locked": False,
        "lock_why": "",
        "begin": date(2027, 1, 5),
        "end": date(2027, 1, 23),
        "budget": 160000,
        "frr": 0.24,
        "sector": "Consumer",
        "client": "Private",
        "direction": "Advisory",
        "members": [
            {
                "name": "Ava Chen",
                "no": "56560010001",
                "grade": "B2",
                "office": "Beijing",
                "spans": [(date(2027, 1, 5), date(2027, 1, 16), 100)],
            },
        ],
        "em_spans": [(date(2027, 1, 5), date(2027, 1, 16), 100)],
        "files": [],
    },
    {
        "opp": "10009001",
        "name": "Harbor Locked Deal",
        "ep": "Michael Johnson",
        "em": "Lin Daisay",
        "em_no": "56560020001",
        "em_grade": "C",
        "occ": "confirmed",
        "status": "inactive",
        "locked": True,
        "lock_why": "拒绝锁死 / inactive",
        "begin": date(2026, 12, 1),
        "end": date(2026, 12, 31),
        "budget": 90000,
        "frr": 0.22,
        "sector": "FIG",
        "client": "Listed",
        "direction": "Valuation",
        "members": [
            {
                "name": "Ava Chen",
                "no": "56560010001",
                "grade": "B2",
                "office": "Beijing",
                "spans": [(date(2026, 12, 1), date(2026, 12, 18), 100)],
            },
        ],
        "em_spans": [(date(2026, 12, 1), date(2026, 12, 18), 100)],
        "files": ["scope.pdf"],
    },
    {
        "opp": "10004444",
        "name": "Overdue Matter",
        "ep": "Samuel Bailey",
        "em": "Zachary Morales",
        "em_no": "56568952596",
        "em_grade": "D",
        "occ": "confirmed",
        "status": "in_progress",
        "locked": False,
        "lock_why": "",
        "begin": date(2026, 11, 2),
        "end": date(2026, 12, 12),
        "budget": 120000,
        "frr": 0.18,
        "sector": "Industrial",
        "client": "Private",
        "direction": "Advisory",
        "members": [
            {
                "name": "Ava Chen",
                "no": "56560010001",
                "grade": "B2",
                "office": "Beijing",
                "spans": [(date(2026, 11, 2), date(2026, 12, 12), 100)],
            },
        ],
        "em_spans": [(date(2026, 11, 2), date(2026, 12, 12), 100)],
        "files": ["overdue-note.pdf"],
    },
    {
        "opp": "10003333",
        "name": "Finished Case",
        "ep": "Michael Johnson",
        "em": "Lin Daisay",
        "em_no": "56560020001",
        "em_grade": "C",
        "occ": "confirmed",
        "status": "finished",
        "locked": False,
        "lock_why": "",
        "begin": date(2026, 9, 1),
        "end": date(2026, 10, 30),
        "actual_end": date(2026, 10, 30),
        "budget": 75000,
        "frr": 0.31,
        "sector": "FIG",
        "client": "Listed",
        "direction": "Valuation",
        "members": [],
        "em_spans": [],
        "files": ["closing.pdf"],
    },
]

LIFE_FILTERS = ["进行中", "已到期", "finished", "cancelled", "expired", "inactive", "全部"]
TERMINAL = {"finished", "cancelled", "expired"}
EP_OPTIONS = ["Michael Johnson", "Samuel Bailey"]
SECTORS = ["FIG", "Consumer", "Industrial"]
CLIENTS = ["Listed", "Private"]
DIRECTIONS = ["Valuation", "Advisory"]
EM_GRADES = ["D", "C", "B1", "B2", "B3"]
OFFICES = ["Shanghai", "Beijing", "Chengdu"]
ADD_GRADES = ["D", "C", "B1", "B2", "B3", "A1"]


def _css() -> None:
    st.markdown(
        f"""
        <style>
        [data-testid="stMain"], [data-testid="stAppViewContainer"], [data-testid="stBottom"] {{ background: #ffffff; }}
        .block-container {{ padding-top: 1.1rem; padding-bottom: 5.5rem; max-width: 1180px; }}
        [data-testid="stVerticalBlockBorderWrapper"] {{
          background: #fff; border-color: {LINE} !important; border-radius: 12px !important;
        }}
        [data-testid="stHorizontalBlock"]:has(.st-key-period_card) {{ align-items: stretch; }}
        [data-testid="stHorizontalBlock"]:has(.st-key-period_card) > [data-testid="stColumn"],
        [data-testid="stHorizontalBlock"]:has(.st-key-period_card) > [data-testid="stColumn"] > [data-testid="stVerticalBlock"],
        [data-testid="stColumn"]:has(.st-key-period_card) > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"],
        [data-testid="stColumn"]:has(.st-key-budget_card) > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"],
        .st-key-period_card, .st-key-budget_card,
        .st-key-period_card [data-testid="stVerticalBlockBorderWrapper"],
        .st-key-budget_card [data-testid="stVerticalBlockBorderWrapper"] {{
          height: 100%;
        }}
        [data-testid="stHorizontalBlock"]:has(.st-key-confirm_info),
        [data-testid="stHorizontalBlock"]:has(.st-key-period_card) {{ align-items: stretch; }}
        [data-testid="stHorizontalBlock"]:has(.st-key-confirm_info) > div,
        [data-testid="stHorizontalBlock"]:has(.st-key-confirm_info) > div > [data-testid="stVerticalBlock"],
        [data-testid="stHorizontalBlock"]:has(.st-key-confirm_info) [data-testid="stLayoutWrapper"],
        .st-key-confirm_info, .st-key-confirm_people,
        .st-key-confirm_info > [data-testid="stVerticalBlock"],
        .st-key-confirm_people > [data-testid="stVerticalBlock"],
        .st-key-confirm_info [data-testid="stVerticalBlockBorderWrapper"],
        .st-key-confirm_people [data-testid="stVerticalBlockBorderWrapper"] {{
          height: 100%;
          box-sizing: border-box;
        }}
        [data-testid="stWidgetLabel"] p {{ font-size: 0.86rem !important; color: {TEXT}; font-weight: 600; }}
        [data-testid="stTabs"] [role="tab"] p {{ font-size: 0.86rem !important; font-weight: 650; }}
        [data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {{ font-size: 0.78rem !important; }}
        .st-key-budget_card [data-testid="stCheckbox"] label,
        .st-key-budget_card [data-testid="stCheckbox"] label p {{
          white-space: nowrap;
        }}
        .module-title {{
          font-size: 0.86rem; font-weight: 650; color: {TEXT}; line-height: 1.3; margin: 0 0 0.35rem;
        }}
        .step-heading {{ font-size: 1.15rem; font-weight: 700; color: {TEXT}; margin: 4px 0 8px; line-height: 1.35; }}
        .metric-row {{ display: flex; gap: 12px; margin: 12px 0; flex-wrap: wrap; }}
        .metric-card {{
          flex: 1 1 180px; border: 1px solid {LINE}; border-radius: 12px;
          padding: 14px 16px; background: #fff;
        }}
        .metric-card .label {{ font-size: 0.72rem; color: {MUTED}; text-transform: uppercase; letter-spacing: 0.04em; }}
        .metric-card .value {{ font-size: 1.5rem; font-weight: 800; color: {TEXT}; margin: 4px 0; }}
        .metric-card .sub {{ font-size: 0.7rem; color: {MUTED}; }}
        .metric-card.ok {{ border-left: 4px solid #1f8a4c; }}
        .metric-card.over {{ border-left: 4px solid #c62828; }}
        .metric-card.over .value {{ color: #c62828; }}
        .alert {{
          display: flex; gap: 10px; align-items: flex-start; padding: 12px 14px;
          border-radius: 10px; margin: 10px 0; font-size: 0.85rem; color: {TEXT};
        }}
        .alert .icon {{
          width: 22px; height: 22px; border-radius: 50%; color: #fff; font-weight: 700;
          display: flex; align-items: center; justify-content: center; flex: 0 0 22px;
        }}
        .alert.success {{ background: #e9f9ef; border: 1px solid #b7e8c8; }}
        .alert.success .icon {{ background: #1f8a4c; }}
        .alert.warning {{ background: #fff4e5; border: 1px solid #ffd9a8; }}
        .alert.warning .icon {{ background: #c77700; }}
        .confirm-body {{ font-size: 0.8rem; color: {TEXT}; line-height: 1.55; }}
        .confirm-body ul {{ margin: 0; padding-left: 1.1rem; }}
        .confirm-body li {{ margin: 0.15rem 0; }}
        .budget-table {{ width: 100%; border-collapse: collapse; font-size: 0.8rem; color: {TEXT}; margin: 0.4rem 0; }}
        .budget-table th, .budget-table td {{
          text-align: left; padding: 0.42rem 0.55rem; border-bottom: 1px solid #edf0f5; white-space: nowrap;
        }}
        .budget-table th {{ color: {MUTED}; font-weight: 650; background: #fafbfc; }}
        .budget-table td.num, .budget-table th.num {{ text-align: right; }}
        h1 {{ font-size: 1.55rem !important; letter-spacing: -0.02em; margin-bottom: 0.15rem !important; }}
        .demo-kicker {{ color: {MUTED}; font-size: 0.82rem; margin: 0 0 0.7rem; }}
        .step-row {{ display: flex; gap: 0.4rem; flex-wrap: wrap; margin: 0.2rem 0 0.85rem; }}
        .step-pill {{
          border: 1px solid {LINE}; border-radius: 999px; padding: 0.22rem 0.7rem;
          font-size: 0.78rem; color: {MUTED}; background: #fff;
        }}
        .step-pill.on {{ background: #eef0ff; border-color: #c9cff8; color: {PRIMARY}; font-weight: 700; }}
        .identity {{
          border: 1px solid {LINE}; border-radius: 12px; padding: 0.85rem 1rem 0.75rem;
          background: #fff; margin: 0.35rem 0 0.7rem;
        }}
        .identity-name {{ font-size: 1.28rem; font-weight: 750; color: {TEXT}; line-height: 1.2; }}
        .identity-meta {{
          display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
          gap: 0.45rem 0.8rem; margin-top: 0.65rem; padding-top: 0.6rem; border-top: 1px solid {LINE};
        }}
        .identity-meta span {{ display: block; color: {MUTED}; font-size: 0.72rem; }}
        .identity-meta b {{ color: {TEXT}; font-size: 0.86rem; font-weight: 650; }}
        .tags {{ display: flex; gap: 0.35rem; flex-wrap: wrap; margin-top: 0.4rem; }}
        .tag {{
          font-size: 0.72rem; font-weight: 700; border-radius: 999px; padding: 0.12rem 0.48rem;
        }}
        .tag.confirmed {{ background: #e7f6ee; color: #17643a; }}
        .tag.tentative {{ background: #fff4df; color: #8a4b08; }}
        .tag.live {{ background: #eef0ff; color: #2c3ea8; }}
        .tag.warn {{ background: #fff1e4; color: #9a4d00; }}
        .tag.bad {{ background: #fdecec; color: #a12622; }}
        .tag.neutral {{ background: #eef1f5; color: #445066; }}
        .note {{
          border-radius: 8px; padding: 0.55rem 0.75rem; font-size: 0.84rem; margin: 0.35rem 0 0.7rem;
          border: 1px solid {LINE};
        }}
        .note.warn {{ background: #fff8ef; border-color: #f0d2ad; color: #6d3d08; }}
        .note.info {{ background: #f3f6ff; border-color: #d5ddf8; color: #24356e; }}
        .note.live {{ background: #fff8f1; border-color: #efd2b0; color: #6d3d08; }}
        .gantt {{ overflow-x: auto; border: 1px solid {LINE}; border-radius: 8px; }}
        .gantt table {{ border-collapse: collapse; font-size: 0.72rem; width: max-content; min-width: 100%; }}
        .gantt th, .gantt td {{ border-bottom: 1px solid #edf0f5; padding: 0.22rem 0.28rem; text-align: center; min-width: 2.1rem; }}
        .gantt .who {{ text-align: left; min-width: 132px; padding-left: 0.5rem; background: #fff; position: sticky; left: 0; }}
        .gantt th {{ background: #f7f8fb; color: {MUTED}; font-weight: 650; }}
        .cell-on {{ background: #1f8a70; color: #fff; }}
        .cell-em {{ background: #3d5bd9; color: #fff; }}
        .cell-off {{ background: #f7f8fb; color: #c5cad6; }}
        .legend {{ color: {MUTED}; font-size: 0.75rem; margin: 0.35rem 0 0.2rem; }}
        div[data-testid="stBottom"] {{ border-top: 1px solid {LINE}; }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def _note(kind: str, text: str) -> None:
    st.markdown(f'<div class="note {kind}">{text}</div>', unsafe_allow_html=True)


def _preview(label: str) -> None:
    st.caption(f"Demo 预览：「{label}」。正式页会按现有规则处理，这里不写库。")


def _overdue(p: dict) -> bool:
    if p["status"] in TERMINAL or p["status"] == "inactive" or p["locked"]:
        return False
    return date.today() > p["end"]


def _life_label(p: dict) -> str:
    if p["status"] in TERMINAL:
        return p["status"]
    if p["locked"] or p["status"] == "inactive":
        return "inactive"
    if _overdue(p):
        return "已到期"
    return "进行中"


def _tags(p: dict) -> str:
    bits = [f'<span class="tag {p["occ"]}">{p["occ"]}</span>']
    life = _life_label(p)
    cls = {"进行中": "live", "已到期": "warn", "inactive": "bad"}.get(life, "neutral")
    bits.append(f'<span class="tag {cls}">{life}</span>')
    if p.get("lock_why"):
        bits.append(f'<span class="tag bad">{escape(p["lock_why"])}</span>')
    return "".join(bits)


def _pick_label(p: dict) -> str:
    return f"{p['name']} · {p['opp']} · {p['ep']} · {_life_label(p)} · {p['occ']}"


def _filters() -> list[dict]:
    st.session_state.setdefault("demo_life", "进行中")
    with st.container(border=True):
        c1, c2, c3, c4 = st.columns([1.3, 1.1, 1.2, 1.1], gap="small")
        name = c1.text_input("项目名称", placeholder="关键词", key="demo_name")
        opp = c2.text_input("Opp. code", placeholder="包含即可", key="demo_opp")
        ep = c3.text_input("EP", placeholder="姓名", key="demo_ep")
        life = c4.selectbox("项目状态", LIFE_FILTERS, key="demo_life")
        d1, d2, d3, d4 = st.columns(4, gap="small")
        sector = d1.selectbox("Sector", ["全部", *SECTORS], key="demo_sector")
        direction = d2.selectbox("Project Direction", ["全部", *DIRECTIONS], key="demo_dir")
        client = d3.selectbox("Client Type", ["全部", *CLIENTS], key="demo_client")
        occ = d4.selectbox("Engagement Status", ["全部", "confirmed", "tentative"], key="demo_occ")

    name_q = (name or "").strip().lower()
    opp_q = (opp or "").strip()
    ep_q = (ep or "").strip().lower()
    rows = []
    for p in PROJECTS:
        if name_q and name_q not in p["name"].lower():
            continue
        if opp_q and opp_q not in p["opp"]:
            continue
        if ep_q and ep_q not in p["ep"].lower():
            continue
        if life != "全部" and _life_label(p) != life:
            continue
        if sector != "全部" and p["sector"] != sector:
            continue
        if direction != "全部" and p["direction"] != direction:
            continue
        if client != "全部" and p["client"] != client:
            continue
        if occ != "全部" and p["occ"] != occ:
            continue
        rows.append(p)
    return rows


def _identity(p: dict) -> None:
    st.markdown(
        f"""
        <div class="identity">
          <div class="identity-name">{escape(p["name"])}</div>
          <div class="tags">{_tags(p)}</div>
          <div class="identity-meta">
            <div><span>Opp. code</span><b>{escape(p["opp"])}</b></div>
            <div><span>EP</span><b>{escape(p["ep"])}</b></div>
            <div><span>EM</span><b>{escape(p["em"] or "（空）")}</b></div>
            <div><span>项目周期</span><b>{p["begin"]:%Y/%m/%d} – {p["end"]:%Y/%m/%d}</b></div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _status_banners(p: dict) -> None:
    if p["locked"]:
        _note(
            "warn",
            f"锁定中 · {escape(p['lock_why'] or 'inactive')}。管理员可直接编辑；"
            "Partner 仍被拦截。解锁只恢复对方编辑，不会代替保存草稿。",
        )
    if p["status"] in TERMINAL:
        _note(
            "info",
            f"项目已终局（{p['status']}）。须先「恢复项目」为进行中，才能编辑并下一步。"
            "恢复不自动补回日历占用。",
        )
    elif _overdue(p):
        _note(
            "warn",
            "已到期：当前日期已超过结束日，status 仍为进行中。可改结束日延期，或正常/提前结束、取消。",
        )
    if p["occ"] == "tentative" and p["status"] not in TERMINAL:
        _note(
            "info",
            "意向项目可改人员草稿。Engagement Status 不能直接改成 confirmed，须走「变为 confirmed」并立刻写库。"
            "意向项目只能取消，没有正常/提前结束。",
        )


def _ex_tax(raw: float, tax: bool) -> float:
    if tax:
        return round(float(raw) / 1.06, 2)
    return float(raw)


def _info_tab(p: dict) -> None:
    key = p["opp"]
    st.caption("这些字段只进入 Step 1 草稿。Opp. code 锁定。Engagement Status 只读，confirmed 不能改回 tentative。")
    with st.container(border=True):
        st.markdown('<div class="module-title">基本资料</div>', unsafe_allow_html=True)
        c1, c2 = st.columns([2, 1])
        c1.text_input("项目名称 *", value=p["name"], key=f"name_{key}")
        c2.text_input("Opp. code *", value=p["opp"], disabled=True, key=f"opp_{key}")
        e1, e2, e3 = st.columns([1.4, 1, 1])
        e1.selectbox("EP *", EP_OPTIONS, index=EP_OPTIONS.index(p["ep"]), key=f"ep_{key}", help="仅 Grade P / E")
        e2.text_input("Engagement Status", value=p["occ"], disabled=True, key=f"occ_ro_{key}")
        frr = e3.number_input("FRR *", min_value=0.0, max_value=1.0, value=float(p["frr"]), step=0.01, key=f"frr_{key}")
        if frr < 0.2:
            st.caption(":red[FRR过低，已记录，需通过Elaine审批]")
        s1, s2, s3 = st.columns(3)
        s1.selectbox("Sector *", SECTORS, index=SECTORS.index(p["sector"]), key=f"sector_{key}")
        s2.selectbox("Client Type *", CLIENTS, index=CLIENTS.index(p["client"]), key=f"client_{key}")
        s3.selectbox("Project Direction *", DIRECTIONS, index=DIRECTIONS.index(p["direction"]), key=f"dir_{key}")

    period, budget = st.columns([1, 1.25], gap="medium")
    with period.container(border=True, key="period_card"):
        st.markdown('<div class="module-title">项目周期</div>', unsafe_allow_html=True)
        d1, d2 = st.columns(2)
        d1.date_input("项目开始日期 *", value=p["begin"], key=f"begin_{key}")
        d2.date_input("项目结束日期 *", value=p["end"], key=f"end_{key}")
    with budget.container(border=True, key="budget_card"):
        st.markdown('<div class="module-title">预算</div>', unsafe_allow_html=True)
        tax = st.session_state.get(f"tax_{key}", False)
        # 与正式页同一行：录入金额 | 含税 | 入库不含税，两个金额框等宽。
        b1, b2, b3 = st.columns([1.4, 0.9, 1.4], vertical_alignment="bottom")
        raw = b1.number_input(
            "含税预算（CNY）*" if tax else "非含税预算（CNY）*",
            min_value=0.0,
            value=float(p["budget"]),
            step=1000.0,
            key=f"budget_{key}",
        )
        b2.markdown("<div style='height:1.55rem'></div>", unsafe_allow_html=True)
        tax = b2.checkbox("含税", key=f"tax_{key}", help="勾选后按录入额 ÷ 1.06 得到入库不含税预算。库内只存不含税。")
        b3.text_input(
            "入库不含税预算（CNY）",
            value=f"{_ex_tax(raw, tax):,.2f}",
            disabled=True,
            key=f"ex_{key}_{int(tax)}_{raw}",
            help="自动计算：含税则÷1.06，否则等于左侧录入；写库用此值。",
        )


def _span_days(spans: list[tuple]) -> dict[date, int]:
    out: dict[date, int] = {}
    for begin, end, pct in spans:
        cur = begin
        while cur <= end:
            out[cur] = pct
            cur += timedelta(days=1)
    return out


def _gantt(p: dict) -> None:
    start = p["begin"] - timedelta(days=7)
    end = p["end"] + timedelta(days=14)
    days = []
    cur = start
    while cur <= end and len(days) < 80:
        days.append(cur)
        cur += timedelta(days=1)
    header = "".join(f"<th>{d:%m/%d}</th>" for d in days)

    def cells(spans: list[tuple], kind: str) -> str:
        booked = _span_days(spans)
        html = []
        for d in days:
            if d.weekday() >= 5:
                html.append('<td class="cell-off">·</td>')
            elif d in booked:
                cls = "cell-em" if kind == "em" else "cell-on"
                html.append(f'<td class="{cls}">{booked[d]}</td>')
            else:
                html.append('<td class="cell-off"></td>')
        return "".join(html)

    rows = [f'<tr><td class="who">EM · {escape(p["em"] or "（空）")}</td>{cells(p["em_spans"], "em")}</tr>']
    for m in p["members"]:
        rows.append(f'<tr><td class="who">{escape(m["name"])}</td>{cells(m["spans"], "member")}</tr>')
    st.caption("甘特窗口：项目开始前 1 周到结束后 2 周。格子里的数字是占用%。周末不计工时。")
    st.markdown(
        f'<div class="gantt"><table><tr><th class="who">人员</th>{header}</tr>{"".join(rows)}</table></div>',
        unsafe_allow_html=True,
    )
    st.markdown('<div class="legend">蓝 = EM　绿 = Member　灰点 = 周末</div>', unsafe_allow_html=True)


def _em_block(p: dict) -> None:
    key = p["opp"]
    with st.container(border=True):
        st.markdown('<div class="module-title">还原 / 刷新</div>', unsafe_allow_html=True)
        left, right = st.columns([3.2, 1.2], vertical_alignment="center")
        left.caption("丢弃本项目未保存修改，表单与人员按数据库重载。须二次确认。")
        if right.button("还原/刷新", key=f"reset_{key}"):
            st.session_state[f"reset_pending_{key}"] = True
            st.rerun()
        if st.session_state.get(f"reset_pending_{key}"):
            _note("warn", "将丢弃未保存修改。")
            y, n = st.columns(2)
            if y.button("确认还原", type="primary", key=f"reset_yes_{key}"):
                st.session_state.pop(f"reset_pending_{key}", None)
                _preview("确认还原")
            if n.button("取消", key=f"reset_no_{key}"):
                st.session_state.pop(f"reset_pending_{key}", None)
                st.rerun()

    with st.container(border=True):
        st.markdown('<div class="module-title">EM 指定</div>', unsafe_allow_html=True)
        st.caption(
            "职级限 D / C / B1 / B2 / B3。下拉只是预选；点「确认修改」才写入草稿并刷新甘特。"
            "可清空，清空后须至少保留 1 名 Member。EM 档期在下方多段里调整，不在 Member 区改。"
        )
        g1, g2 = st.columns(2)
        g1.multiselect("EM 级别（多选，空=不限）", EM_GRADES, key=f"em_g_{key}", placeholder="空=不限")
        g2.multiselect("EM 办公室（多选，空=不限）", OFFICES, key=f"em_o_{key}", placeholder="空=不限")
        st.selectbox(
            "EM指定",
            [f"{p['em']} · {p['em_no']} · Grade {p['em_grade']} · 当前草稿", "（空）"],
            key=f"em_sel_{key}",
        )
        if not st.session_state.get(f"em_pool_{key}"):
            st.caption("请先点击「刷新可用 EM」加载名单。Demo 刷新后仍显示当前样例 EM。")
        b1, b2, _ = st.columns([1.1, 1.1, 2.4])
        if b1.button("刷新可用 EM", type="primary", key=f"em_refresh_{key}"):
            st.session_state[f"em_pool_{key}"] = True
            st.rerun()
        if b2.button("确认修改", type="primary", key=f"em_commit_{key}"):
            _preview("确认 EM 写入草稿")
        with st.expander(f"EM · 多段档期（共 {max(len(p['em_spans']), 1)} 段 · 每段可设占用%）", expanded=False):
            if p["em_spans"]:
                for i, (b, e, pct) in enumerate(p["em_spans"], start=1):
                    st.write(f"第 {i} 段 · {b:%Y/%m/%d} – {e:%Y/%m/%d} · {pct}%")
            else:
                st.caption("当前没有 EM 档期。")
            st.caption("正式页在此「应用」后同步到已确认的 EM，保存时才写库。")


def _member_block(p: dict) -> None:
    key = p["opp"]
    with st.container(border=True):
        st.markdown('<div class="module-title">人员 Booking 调整</div>', unsafe_allow_html=True)
        st.caption("下方只处理 Member。不可在这里删除或退订当前 EM。")
        _member_actions(p)


def _schedule_gantt(p: dict) -> None:
    with st.container(border=True):
        st.markdown('<div class="module-title">项目排期</div>', unsafe_allow_html=True)
        st.caption("甘特同时展示 EM 和 Member，供两边的档期调整对照。")
        _gantt(p)


def _member_actions(p: dict) -> None:
    key = p["opp"]
    pane = st.segmented_control(
        "人员操作",
        ["既有员工", "新增员工"],
        default="既有员工",
        key=f"pane_{key}",
        label_visibility="collapsed",
    )
    if pane == "新增员工":
        st.caption("管理员新增不走抽签：先定 Grade、Office、档期，刷新可用名单，再加入草稿。Office 筛选可多选，空=不限。")
        a1, a2 = st.columns(2)
        a1.selectbox("需求 Grade *", ADD_GRADES, key=f"add_g_{key}")
        a2.multiselect("Office（可多选）", OFFICES, key=f"add_o_{key}", placeholder="不限")
        s1, s2, s3 = st.columns(3)
        s1.date_input("段开始", value=p["begin"], key=f"add_b_{key}")
        s2.date_input("段结束", value=p["end"], key=f"add_e_{key}")
        s3.selectbox("占用%", [100, 50], key=f"add_p_{key}")
        if st.button("刷新可用名单", type="primary", key=f"add_refresh_{key}"):
            st.session_state[f"add_pool_{key}"] = True
            st.rerun()
        if st.session_state.get(f"add_pool_{key}"):
            st.dataframe(
                [
                    {"Staff": "Ava Chen", "StaffNo": "56560010001", "Grade": "B2", "Location": "Beijing", "得分": 2, "备注": "新增"},
                    {"Staff": "Lin Daisay", "StaffNo": "56560020001", "Grade": "C", "Location": "Shanghai", "得分": 1, "备注": "已在项·追加档期"},
                ],
                hide_index=True,
                use_container_width=True,
            )
            st.caption("加入后只进草稿，甘特先变，保存前不写 Calendar。已在项的人再次加入是追加档期。")
            if st.button("加入草稿", key=f"add_commit_{key}"):
                _preview("加入草稿")
        else:
            st.caption("尚未加载名单，请先点「刷新可用名单」。")
        return

    if not p["members"]:
        st.caption("当前没有 Member。可切到「新增员工」补人。")
        return
    labels = [f"{m['name']} · {m['no']}" for m in p["members"]]
    picked = st.selectbox("调整已订员工", labels, key=f"member_{key}")
    member = p["members"][labels.index(picked)]
    u, r = st.columns(2)
    if u.button("退订员工", type="primary", key=f"unsub_{key}"):
        _preview("退订员工")
    if r.button("移除员工", key=f"remove_{key}"):
        _preview("移除员工")
    st.caption("退订：保留今天之前的占用，清空今天及以后。档期已结束不可退订；尚未开始则等同移除。移除：该 Member 全部档期进删除草稿，保存后才释放日历。")
    with st.container(border=True):
        c1, c2 = st.columns(2)
        c1.text_input("当前员工", value=f"{member['name']} ({member['no']})", disabled=True, key=f"who_{key}")
        c2.text_input("Office（随员工，不可改）", value=member["office"], disabled=True, key=f"office_{key}")
        for i, (b, e, pct) in enumerate(member["spans"], start=1):
            st.write(f"第 {i} 段 · {b:%Y/%m/%d} – {e:%Y/%m/%d} · {pct}%")
        st.caption("Admin 使用多段档期：改期、拆段、追加都在这里应用。应用只更新草稿和甘特。")
        if st.button("应用多段档期", key=f"seg_apply_{key}"):
            _preview("应用多段档期")


def _materials(p: dict, *, terminal: bool = False) -> None:
    key = p["opp"]
    can_upload = p["occ"] == "confirmed" and not terminal
    with st.container(border=True):
        st.markdown('<div class="module-title">项目资料</div>', unsafe_allow_html=True)
        if terminal:
            st.caption("终局项目只提供下载。恢复为进行中之后，confirmed 项目才可追加上传。")
        else:
            st.caption("下载随时可做。confirmed 才允许追加上传；上传会立刻写 material_path，不走三步保存。tentative 只能下载。")
        tabs = st.tabs(["下载", "上传"] if can_upload else ["下载"])
        with tabs[0]:
            if not p["files"]:
                st.caption("暂无资料。")
            for name in p["files"]:
                st.write(f"{name} · Demo 不提供真实下载")
        if can_upload:
            with tabs[1]:
                st.file_uploader("选择要追加的文件", accept_multiple_files=True, key=f"up_{key}", disabled=True)
                if st.button("上传并保存", type="primary", key=f"up_btn_{key}"):
                    _preview("上传并保存")


def _live_actions(p: dict) -> None:
    key = p["opp"]
    _note("live", "这一页的操作确认后立刻写库，不进入草稿，也不等「确认修改并保存」。")
    if p["locked"] or p["status"] == "inactive":
        with st.container(border=True):
            st.markdown('<div class="module-title">解锁本项目</div>', unsafe_allow_html=True)
            st.caption("status 改回可编辑，并清除拒绝锁死 / 疑似换人窗口。")
            if st.button("解锁本项目（unlock）", key=f"unlock_{key}"):
                _preview("解锁本项目")

    if p["status"] not in TERMINAL:
        with st.container(border=True):
            st.markdown('<div class="module-title">结束或取消</div>', unsafe_allow_html=True)
            pending = st.session_state.get(f"life_{key}")
            if p["occ"] == "tentative":
                st.caption("意向项目仅支持取消。确认后立刻释放全部占用。")
                if st.button("取消项目（cancelled）", key=f"cancel_{key}", disabled=pending is not None):
                    st.session_state[f"life_{key}"] = "cancel"
                    st.rerun()
            else:
                ae = st.date_input("结束日期", value=date.today(), key=f"ae_{key}", disabled=pending is not None)
                effective = min(ae, p["end"])
                st.caption(f"实际结束日 = min(结束日期, 项目结束日期) = {effective:%Y/%m/%d}。该日之后的占用立刻释放。")
                f1, f2 = st.columns(2)
                if f1.button("正常/提前结束（finished）", key=f"finish_{key}", disabled=pending is not None):
                    st.session_state[f"life_{key}"] = "finish"
                    st.rerun()
                if f2.button("取消项目（cancelled）", key=f"cancel_{key}", disabled=pending is not None):
                    st.session_state[f"life_{key}"] = "cancel"
                    st.rerun()
            if pending == "finish":
                _note("warn", "确认后该日之后占用立刻释放，且不会自动恢复。未保存的草稿不会带入这次结束。")
                y, n = st.columns(2)
                if y.button("确认结束并释放占用", type="primary", key=f"finish_yes_{key}"):
                    st.session_state.pop(f"life_{key}", None)
                    _preview("确认结束")
                if n.button("返回", key=f"finish_no_{key}"):
                    st.session_state.pop(f"life_{key}", None)
                    st.rerun()
            elif pending == "cancel":
                _note("warn", "确认后本项目全部人员占用立刻释放，且不会自动恢复。")
                y, n = st.columns(2)
                if y.button("确认取消并释放占用", type="primary", key=f"cancel_yes_{key}"):
                    st.session_state.pop(f"life_{key}", None)
                    _preview("确认取消")
                if n.button("返回", key=f"cancel_no_{key}"):
                    st.session_state.pop(f"life_{key}", None)
                    st.rerun()

    if p["occ"] == "tentative" and p["status"] not in TERMINAL:
        with st.container(border=True):
            st.markdown('<div class="module-title">转化为 confirmed</div>', unsafe_allow_html=True)
            st.caption("必须已有 EM。转化使用当前草稿里已确认的 EM，可只有 EM、没有 Member。成功后清掉本 Opp 草稿。")
            if not p["em_no"]:
                st.error("转化为 confirmed 必须有 EM。")
            elif st.button("变为 confirmed", type="primary", key=f"to_conf_{key}"):
                st.session_state[f"converting_{key}"] = True
                st.rerun()

    with st.container(border=True):
        with st.expander("按 Opp. code 解锁（含尚未创建的项目）", expanded=False):
            st.caption("这是管理员的独立入口。即使当前筛选结果为空，也可以按 Opp 解锁抽签占用和拒绝锁死。")
            opp_in = st.text_input("Opp. code", key="unlock_any_opp")
            if st.button("解锁该 Opp", type="primary", key="unlock_any_btn", disabled=not str(opp_in or "").strip()):
                _preview("按 Opp 解锁")


def _convert_panel(p: dict) -> None:
    key = p["opp"]
    _note("info", "转化确认期间不展示甘特。先确认 EM，再写库。")
    _em_block(p)
    with st.container(border=True):
        st.markdown('<div class="module-title">转化为 confirmed</div>', unsafe_allow_html=True)
        st.write(f"将使用已确认的 EM：**{p['em']} · {p['em_no']}**")
        st.file_uploader("项目资料（可选）", accept_multiple_files=True, key=f"conv_files_{key}", disabled=True)
        st.caption("转化写库：项目改为 confirmed，并从其它意向项目移除同一人。失败位置会留下补位待处理。")
        c1, c2 = st.columns(2)
        if c1.button("确认转化并写库", type="primary", key=f"conv_go_{key}"):
            _preview("确认转化并写库")
        if c2.button("取消转化", key=f"conv_cancel_{key}"):
            st.session_state[f"converting_{key}"] = False
            st.rerun()


def _terminal_panel(p: dict) -> None:
    key = p["opp"]
    with st.container(border=True):
        st.markdown('<div class="module-title">终局信息</div>', unsafe_allow_html=True)
        st.write(
            f"Engagement：{p['name']}  \n"
            f"Opp. code：{p['opp']}  \n"
            f"Occupancy：{p['occ']}  \n"
            f"status：{p['status']}  \n"
            f"actual_end_date：{p.get('actual_end') or '—'}"
        )
    _materials(p, terminal=True)
    with st.container(border=True):
        st.markdown('<div class="module-title">恢复项目</div>', unsafe_allow_html=True)
        st.caption("恢复只把 status 改回进行中，并清空 actual_end_date。日历占用不自动回来。")
        if not st.session_state.get(f"restore_{key}"):
            if st.button("恢复项目", type="primary", key=f"restore_btn_{key}"):
                st.session_state[f"restore_{key}"] = True
                st.rerun()
            return
        _note("warn", "确认后可重新编辑。若恢复后没有人员，不能进入下一步。")
        y, n = st.columns(2)
        if y.button("确认恢复", type="primary", key=f"restore_yes_{key}"):
            st.session_state.pop(f"restore_{key}", None)
            _preview("确认恢复")
        if n.button("返回", key=f"restore_no_{key}"):
            st.session_state.pop(f"restore_{key}", None)
            st.rerun()


def _has_person(p: dict) -> bool:
    return bool(p["em_no"] or p["members"])


def _alert(kind: str, title: str, body: str) -> None:
    icon = "✓" if kind == "success" else "!"
    st.markdown(
        f'<div class="alert {kind}"><span class="icon">{icon}</span>'
        f"<div><strong>{escape(title)}</strong> — {escape(body)}</div></div>",
        unsafe_allow_html=True,
    )


def _span_text(spans: list[tuple]) -> str:
    if not spans:
        return "—"
    return "；".join(f"{b:%Y/%m/%d} – {e:%Y/%m/%d} · {pct}%" for b, e, pct in spans)


def _budget_rows(p: dict, total: float) -> list[dict]:
    people = []
    if p["em"]:
        people.append({
            "类别": "在项（草稿）",
            "员工": p["em"],
            "StaffNo": p["em_no"],
            "Grade": p["em_grade"],
            "OFS": "Shanghai",
            "占用%": "/".join(str(pct) for _, _, pct in p["em_spans"]) or "100",
            "说明": _span_text(p["em_spans"]),
            "role": "EM",
        })
    for m in p["members"]:
        people.append({
            "类别": "在项（草稿）",
            "员工": m["name"],
            "StaffNo": m["no"],
            "Grade": m["grade"],
            "OFS": m["office"],
            "占用%": "/".join(str(pct) for _, _, pct in m["spans"]) or "100",
            "说明": _span_text(m["spans"]),
            "role": "Member",
        })
    if not people:
        return []
    # 样例成本按人数均分，只用于还原正式页的明细表，不是费率计算。
    share = round(total / len(people))
    costs = [share] * len(people)
    costs[-1] = round(total - share * (len(people) - 1))
    days = 15 if p["occ"] == "confirmed" else 9
    rows = []
    for person, cost in zip(people, costs):
        rows.append({
            **{k: v for k, v in person.items() if k != "role"},
            "工作日": f"{days:.2f}",
            "工时": f"{days * 8:.1f}",
            "成本": f"{cost:,.0f}",
        })
    return rows


def _step2(p: dict) -> None:
    st.markdown('<div class="step-heading">Step 2 · 预算校验</div>', unsafe_allow_html=True)
    st.caption("基于 Step 1 session 草稿计算；Partner / Admin 同一套规则，须预算通过才能保存写库。")
    budget = float(st.session_state.get(f"budget_{p['opp']}", p["budget"]))
    tax = bool(st.session_state.get(f"tax_{p['opp']}", False))
    budget = _ex_tax(budget, tax)
    frr = float(st.session_state.get(f"frr_{p['opp']}", p["frr"]))
    # 样例成本，只用于展示正式页的结构，不是正式费率计算。
    sample_cost = 96000 if p["occ"] == "confirmed" else 42000
    remain = budget - sample_cost
    ok = sample_cost <= budget
    st.session_state["demo_budget_ok"] = ok
    if ok:
        _alert("success", "预算校验通过", "精确总成本未超过修改后预算，可进入确认修改并保存。")
    else:
        _alert(
            "warning",
            "预算不足",
            f"精确总成本超出预算 ¥ {-remain:,.0f}。请返回调整；未通过时 Step 3 不会写入 Calendar。",
        )
    cards = [
        ("不含税预算", f"¥ {budget:,.0f}", f"FRR = {frr:g}"),
        ("精确总成本（草稿）", f"¥ {sample_cost:,.0f}", "含已发生 + 在项/新增"),
        ("剩余 / 超出", f"¥ {remain:,.0f}", ""),
    ]
    html = []
    for i, (label, value, sub) in enumerate(cards):
        cls = "over" if (not ok and i in (1, 2)) else "ok"
        html.append(
            f'<div class="metric-card {cls}"><div class="label">{label}</div>'
            f'<div class="value">{value}</div><div class="sub">{sub}</div></div>'
        )
    st.markdown(f'<div class="metric-row">{"".join(html)}</div>', unsafe_allow_html=True)
    rows = _budget_rows(p, sample_cost)
    if rows:
        cols = ["类别", "员工", "StaffNo", "Grade", "OFS", "占用%", "说明", "工作日", "工时", "成本"]
        numeric = {"工作日", "工时", "成本"}
        head = "".join(
            f'<th class="{"num" if c in numeric else ""}">{c}</th>' for c in cols
        )
        body = "".join(
            "<tr>"
            + "".join(
                f'<td class="{"num" if c in numeric else ""}">{escape(str(row[c]))}</td>'
                for c in cols
            )
            + "</tr>"
            for row in rows
        )
        st.markdown(
            f'<div style="overflow-x:auto"><table class="budget-table"><thead><tr>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></div>",
            unsafe_allow_html=True,
        )
    st.caption(
        "工作日/工时按占用%折合（多段分别计，不计中间空洞）；"
        "成本 = 费率 × 折合工时 × FRR。表中成本为 Demo 示意。"
    )


def _step3(p: dict) -> None:
    st.markdown('<div class="step-heading">Step 3 · 确认修改</div>', unsafe_allow_html=True)
    st.caption("确认后：预算已通过 → 更新 Project List / Staff Calendar / Project Experience。")
    budget = float(st.session_state.get(f"budget_{p['opp']}", p["budget"]))
    tax = bool(st.session_state.get(f"tax_{p['opp']}", False))
    budget = _ex_tax(budget, tax)
    frr = float(st.session_state.get(f"frr_{p['opp']}", p["frr"]))
    name = st.session_state.get(f"name_{p['opp']}", p["name"])
    left, right = st.columns(2)
    with left.container(border=True, key="confirm_info"):
        st.markdown('<div class="step-heading">项目信息变更</div>', unsafe_allow_html=True)
        st.markdown(
            "<div class='confirm-body'>"
            f"<div><b>Engagement</b>：{escape(str(name))}</div>"
            f"<div><b>Opp. code</b>：{escape(p['opp'])}</div>"
            f"<div><b>EP / EM</b>：{escape(p['ep'])} / {escape(p['em'] or '（空）')}</div>"
            f"<div><b>日期</b>：{p['begin']:%d/%m/%Y} – {p['end']:%d/%m/%Y}</div>"
            f"<div><b>预算 / FRR</b>：¥ {budget:,.0f} · {frr:g}</div>"
            f"<div><b>占用类型</b>：{escape(p['occ'])}</div>"
            "</div>",
            unsafe_allow_html=True,
        )
    with right.container(border=True, key="confirm_people"):
        st.markdown('<div class="step-heading">人员变更摘要（草稿）</div>', unsafe_allow_html=True)
        lines = []
        seq = 1
        if p["em"]:
            lines.append(
                f"<li><b>改期/保留</b> {seq}. {escape(p['em'])}（{escape(p['em_no'])}） · EM"
                f" · {escape(p['em_grade'])} · {escape(_span_text(p['em_spans']))}</li>"
            )
            seq += 1
        for m in p["members"]:
            lines.append(
                f"<li><b>改期/保留</b> {seq}. {escape(m['name'])}（{escape(m['no'])}）"
                f" · {escape(m['office'])} · {escape(m['grade'])} · {escape(_span_text(m['spans']))}</li>"
            )
            seq += 1
        body = "<ul>" + "".join(lines) + "</ul>" if lines else "<div>无人员变更</div>"
        st.markdown(f'<div class="confirm-body">{body}</div>', unsafe_allow_html=True)
        if st.session_state.get("demo_budget_ok", True):
            _alert("success", "预算已通过", "点击下方「确认修改并保存」将写入 Calendar。")
        else:
            _alert("warning", "预算未通过", "请返回 Step 2 / Step 1 调整后再保存。")


def _footer(p: dict | None) -> None:
    step = int(st.session_state.get("demo_step", 1))
    terminal = bool(p and p["status"] in TERMINAL)
    no_person = bool(p and not _has_person(p))
    with st.bottom:
        left, right = st.columns([1.4, 1.6], vertical_alignment="center")
        with left:
            if step == 1:
                st.caption("Step 1 只改草稿。至少保留 1 人，才能下一步。")
            elif step == 2:
                st.caption("预算在保存时拦截，不在进入 Step 3 时拦截。")
            else:
                st.caption("保存前会再检查预算、终局和至少一人。")
        b1, b2 = right.columns(2)
        if b1.button("上一步", disabled=step == 1, use_container_width=True, key="demo_prev"):
            st.session_state.demo_step = step - 1
            st.rerun()
        if step < 3:
            disabled = p is None or terminal or (step == 1 and no_person)
            if b2.button("下一步", type="primary", disabled=disabled, use_container_width=True, key="demo_next"):
                if step == 1 and p and not _has_person(p):
                    st.session_state.demo_flash = "须至少保留 1 名成员或 EM。"
                else:
                    st.session_state.demo_step = step + 1
                st.rerun()
        else:
            can_save = bool(p) and not terminal and st.session_state.get("demo_budget_ok", False)
            if b2.button("确认修改并保存", type="primary", disabled=not can_save, use_container_width=True, key="demo_save"):
                _preview("确认修改并保存")


def render() -> None:
    _css()
    st.session_state.setdefault("demo_step", 1)
    step = int(st.session_state.demo_step)
    st.title("修改项目")
    st.markdown(
        '<p class="demo-kicker">Admin 预览 · 三步流程不变 · Partner 仍是只读概览和转正确认，不在本 Demo 里改版</p>',
        unsafe_allow_html=True,
    )
    labels = ["1 筛选与修改", "2 预算校验", "3 确认修改"]
    pills = "".join(
        f'<span class="step-pill{" on" if i == step else ""}">{label}</span>'
        for i, label in enumerate(labels, start=1)
    )
    st.markdown(f'<div class="step-row">{pills}</div>', unsafe_allow_html=True)
    if flash := st.session_state.pop("demo_flash", None):
        st.error(flash)

    selected = None
    if step == 1:
        matches = _filters()
        st.caption(f"默认只看进行中。当前匹配 {len(matches)} 个。已到期、锁定、终局请改「项目状态」。")
        if not matches:
            st.info("无匹配项目。")
            with st.expander("按 Opp. code 解锁（含尚未创建的项目）", expanded=False):
                st.text_input("Opp. code", key="unlock_empty_opp")
                if st.button("解锁该 Opp", key="unlock_empty_btn"):
                    _preview("按 Opp 解锁")
            _footer(None)
            return
        labels = {_pick_label(p): p for p in matches}
        pick_key = "demo_pick"
        if st.session_state.get(pick_key) not in labels:
            st.session_state[pick_key] = next(iter(labels))
        chosen = st.selectbox("选择项目", list(labels), key=pick_key)
        selected = labels[chosen]
        st.session_state.demo_review_opp = selected["opp"]
        _identity(selected)
        _status_banners(selected)

        if selected["status"] in TERMINAL:
            _terminal_panel(selected)
        elif st.session_state.get(f"converting_{selected['opp']}"):
            _convert_panel(selected)
        else:
            with st.container(border=True):
                info, booking, files, live = st.tabs(["项目信息", "人员排期", "项目资料", "项目状态"])
                with info:
                    _info_tab(selected)
                with booking:
                    _schedule_gantt(selected)
                    _em_block(selected)
                    _member_block(selected)
                with files:
                    _materials(selected)
                with live:
                    _live_actions(selected)
    else:
        opp = st.session_state.get("demo_review_opp")
        selected = next((p for p in PROJECTS if p["opp"] == opp), None)
        if selected is None:
            st.info("请先在 Step 1 选择项目。")
        else:
            _identity(selected)
            if step == 2:
                _step2(selected)
            else:
                _step3(selected)
    _footer(selected)


if __name__ == "__main__":
    st.set_page_config(page_title="修改项目 · Admin Demo", layout="wide")
    render()
