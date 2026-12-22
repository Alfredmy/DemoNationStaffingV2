"""共享 UI：全局样式注入、stepper、metric 卡片、alert 等。对齐 02 UI 视觉。"""
from __future__ import annotations

import base64
import streamlit as st

from . import config

PRIMARY = "#364add"
PRIMARY_DARK = "#2830a8"
SUCCESS = "#00c853"
WARNING = "#ff9800"
DANGER = "#e53935"
INFO = "#2196f3"
TEXT = "#11233b"
MUTED = "#6b7280"
SURFACE = "#f0f1f5"
BORDER = "#e2e5ee"


def _logo_b64() -> str | None:
    try:
        with open(config.LOGO_PATH, "rb") as f:
            return base64.b64encode(f.read()).decode()
    except OSError:
        return None


def inject_global_css() -> None:
    logo = _logo_b64()
    logo_html = (
        f'<img src="data:image/png;base64,{logo}" class="brand-logo" alt="logo" />'
        if logo
        else ""
    )
    st.markdown(
        f"""
    <style>
    /* ===== 全局 ===== */
    .app-brand {{ display:flex; align-items:center; gap:10px; padding:6px 0 14px; }}
    .app-brand .brand-logo {{ height:38px; width:auto; }}
    .app-brand .brand-name {{ font-size:1.15rem; font-weight:800; color:{PRIMARY}; line-height:1; }}
    .app-brand .brand-module {{ font-size:0.72rem; color:{MUTED}; margin-top:2px; }}

    /* ===== Stepper ===== */
    .stepper {{ display:flex; gap:8px; margin:6px 0 18px; flex-wrap:wrap; }}
    .stepper-item {{ display:flex; align-items:center; gap:8px; padding:8px 12px;
        border:1px solid {BORDER}; border-radius:10px; background:#fff; font-size:0.8rem; }}
    .stepper-item .num {{ width:24px; height:24px; border-radius:50%; background:{SURFACE};
        color:{TEXT}; font-weight:700; display:flex; align-items:center; justify-content:center; }}
    .stepper-item.active {{ border-color:{PRIMARY}; background:#eef0ff; }}
    .stepper-item.active .num {{ background:{PRIMARY}; color:#fff; }}
    .stepper-item.done .num {{ background:{SUCCESS}; color:#fff; }}
    .stepper-item .lbl strong {{ display:block; color:{TEXT}; }}
    .stepper-item .lbl span {{ color:{MUTED}; font-size:0.7rem; }}

    /* ===== Metric 卡 ===== */
    .metric-row {{ display:flex; gap:12px; margin:12px 0; flex-wrap:wrap; }}
    .metric-card {{ flex:1 1 180px; border:1px solid {BORDER}; border-radius:12px;
        padding:14px 16px; background:#fff; }}
    .metric-card .label {{ font-size:0.72rem; color:{MUTED}; text-transform:uppercase; letter-spacing:0.04em; }}
    .metric-card .value {{ font-size:1.5rem; font-weight:800; color:{TEXT}; margin:4px 0; }}
    .metric-card .sub {{ font-size:0.7rem; color:{MUTED}; }}
    .metric-card.ok {{ border-left:4px solid {SUCCESS}; }}
    .metric-card.over {{ border-left:4px solid {DANGER}; }}
    .metric-card.over .value {{ color:{DANGER}; }}

    /* ===== Alert ===== */
    .alert {{ display:flex; gap:10px; align-items:flex-start; padding:12px 14px;
        border-radius:10px; margin:10px 0; font-size:0.85rem; }}
    .alert .icon {{ width:22px; height:22px; border-radius:50%; color:#fff; font-weight:700;
        display:flex; align-items:center; justify-content:center; flex:0 0 22px; }}
    .alert.success {{ background:#e9f9ef; border:1px solid #b7e8c8; }}
    .alert.success .icon {{ background:{SUCCESS}; }}
    .alert.danger {{ background:#fdecea; border:1px solid #f5c6c0; }}
    .alert.danger .icon {{ background:{DANGER}; }}
    .alert.warning {{ background:#fff4e5; border:1px solid #ffd9a8; }}
    .alert.warning .icon {{ background:{WARNING}; }}
    .alert.info {{ background:#e8f1fd; border:1px solid #b9d4f5; }}
    .alert.info .icon {{ background:{INFO}; }}

    /* ===== Tabs / chips / tags ===== */
    .tag {{ display:inline-block; padding:2px 8px; border-radius:6px; font-size:0.72rem;
        background:#eef0ff; color:{PRIMARY}; font-weight:600; }}
    .tag.engagement {{ background:#e9f9ef; color:#1b7a3d; }}
    .tag.opportunity {{ background:#fff4e5; color:#b35900; }}

    .legend {{ display:flex; gap:16px; flex-wrap:wrap; font-size:0.74rem; color:{MUTED}; margin:8px 0; }}
    .legend i {{ display:inline-block; width:12px; height:12px; border-radius:3px; margin-right:5px;
        vertical-align:middle; border:1px solid {BORDER}; }}

    .note-banner {{ background:{SURFACE}; border-left:3px solid {PRIMARY}; padding:10px 12px;
        border-radius:6px; font-size:0.8rem; color:{TEXT}; margin:10px 0; }}

    .section-title {{ font-size:0.95rem; font-weight:700; color:{TEXT}; margin:0 0 4px; }}
    .section-hint {{ font-size:0.72rem; color:{MUTED}; font-weight:400; }}

    /* 表格紧凑 */
    .stDataFrame, .stTable {{ font-size:0.8rem; }}
    /* 按钮 */
    div.stButton > button {{ border-radius:8px; font-weight:600; }}
    </style>
    <div class="app-brand">{logo_html}
      <div>
        <div class="brand-name">National Staffing</div>
        <div class="brand-module">员工项目管理系统 · 原型</div>
      </div>
    </div>
    """,
        unsafe_allow_html=True,
    )


def stepper(steps: list[tuple[str, str]], current: int) -> None:
    """steps: [(title, subtitle)]; current 1-based."""
    items = []
    for i, (title, sub) in enumerate(steps, start=1):
        cls = "active" if i == current else ("done" if i < current else "")
        items.append(
            f'<div class="stepper-item {cls}"><span class="num">{i}</span>'
            f'<span class="lbl"><strong>{title}</strong><span>{sub}</span></span></div>'
        )
    st.markdown(f'<div class="stepper">{"".join(items)}</div>', unsafe_allow_html=True)


def alert(kind: str, title: str, body: str = "") -> None:
    icon = {"success": "✓", "danger": "!", "warning": "!", "info": "i"}.get(kind, "i")
    st.markdown(
        f'<div class="alert {kind}"><span class="icon">{icon}</span>'
        f'<div><strong>{title}</strong>{(" — " + body) if body else ""}</div></div>',
        unsafe_allow_html=True,
    )


def metrics(items: list[dict], over_idx: set[int] | None = None) -> None:
    """items: [{'label','value','sub'}]"""
    over_idx = over_idx or set()
    cards = []
    for i, it in enumerate(items):
        cls = "metric-card " + ("over" if i in over_idx else "ok")
        sub = it.get("sub", "")
        cards.append(
            f'<div class="{cls}"><div class="label">{it["label"]}</div>'
            f'<div class="value">{it["value"]}</div>'
            f'<div class="sub">{sub}</div></div>'
        )
    st.markdown(f'<div class="metric-row">{"".join(cards)}</div>', unsafe_allow_html=True)


def section_title(title: str, hint: str = "") -> None:
    h = f' <span class="section-hint">{hint}</span>' if hint else ""
    st.markdown(f'<div class="section-title">{title}{h}</div>', unsafe_allow_html=True)


def note_banner(html: str) -> None:
    st.markdown(f'<div class="note-banner">{html}</div>', unsafe_allow_html=True)


def legend(items: list[tuple[str, str]]) -> None:
    """items: [(color, label)]"""
    spans = "".join(f"<span><i style='background:{c};'></i>{l}</span>" for c, l in items)
    st.markdown(f"<div class='legend'>{spans}</div>", unsafe_allow_html=True)
