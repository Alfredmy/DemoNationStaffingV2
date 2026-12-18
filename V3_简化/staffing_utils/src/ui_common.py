"""共享 UI：全局样式注入、stepper、metric 卡片、alert 等。对齐 02 UI 视觉。"""
from __future__ import annotations

import base64
from functools import lru_cache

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


@lru_cache(maxsize=1)
def _logo_b64() -> str | None:
    try:
        with open(config.LOGO_PATH, "rb") as f:
            return base64.b64encode(f.read()).decode()
    except OSError:
        return None


def inject_global_css() -> None:
    logo = _logo_b64()
    # 内联样式：避免被 Streamlit Markdown 父级字号覆盖
    logo_html = (
        f'<img src="data:image/gif;base64,{logo}" class="brand-logo" alt="logo" '
        f'style="height:80px!important;width:auto!important;display:block;" />'
        if logo
        else ""
    )
    st.markdown(
        f"""
    <style>
    /* 业务页主区随浏览器拉宽（覆盖 centered 默认 ~730px） */
    section.main .block-container {{
      max-width: min(1600px, 96vw) !important;
      padding-left: 2rem;
      padding-right: 2rem;
    }}

    /* ===== 品牌标题（对齐 st.subheader / h3 量级）===== */
    [data-testid="stMarkdownContainer"] .app-brand,
    .app-brand {{
      display:flex !important; align-items:center !important; gap:14px !important;
      padding:6px 0 14px !important;
    }}
    [data-testid="stMarkdownContainer"] .app-brand .brand-logo,
    .app-brand .brand-logo {{
      height:80px !important; width:auto !important; max-height:none !important;
    }}
    [data-testid="stMarkdownContainer"] .app-brand .brand-name,
    .app-brand .brand-name {{
      font-size:1.75rem !important; font-weight:700 !important; color:{PRIMARY} !important;
      line-height:1.3 !important; margin:0 !important;
    }}
    [data-testid="stMarkdownContainer"] .app-brand .brand-module,
    .app-brand .brand-module {{
      font-size:1rem !important; color:{MUTED} !important; margin-top:4px !important;
      line-height:1.3 !important;
    }}

    /* ===== Stepper ===== */
    .stepper {{ display:flex; gap:8px; margin:6px 0 18px; width:100%; }}
    .stepper-item {{ flex:1 1 0; min-width:0; display:flex; align-items:center; gap:8px;
        padding:8px 12px; border:1px solid {BORDER}; border-radius:10px; background:#fff;
        font-size:0.8rem; }}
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
    .tag.confirmed {{ background:#e9f9ef; color:#1b7a3d; }}
    .tag.tentative {{ background:#e0f7fa; color:#006064; }}

    .legend {{ display:flex; gap:16px; flex-wrap:wrap; font-size:0.74rem; color:{MUTED}; margin:8px 0; }}
    .legend i {{ display:inline-block; width:12px; height:12px; border-radius:3px; margin-right:5px;
        vertical-align:middle; border:1px solid {BORDER}; }}

    .note-banner {{ background:{SURFACE}; border-left:3px solid {PRIMARY}; padding:10px 12px;
        border-radius:6px; font-size:0.8rem; color:{TEXT}; margin:10px 0; }}

    .section-title {{ font-size:0.95rem; font-weight:700; color:{TEXT}; margin:0 0 4px; }}
    .section-title-sm {{ font-size:0.82rem; font-weight:700; color:{TEXT}; margin:0 0 4px; }}
    .section-hint {{ font-size:0.72rem; color:{MUTED}; font-weight:400; }}
    /* 项目资料：紧凑单行卡片（与右侧下载按钮同行对齐） */
    .mat-file-row {{
      display:flex; align-items:center; gap:10px;
      border:1px solid {BORDER}; border-radius:6px; background:#fff;
      padding:5px 10px; margin:0 0 4px; min-height:36px; box-sizing:border-box;
    }}
    .mat-file-main {{ flex:1; min-width:0; }}
    .mat-file-name {{
      font-size:0.7rem !important; font-weight:600; color:{TEXT};
      line-height:1.25; margin:0; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;
    }}
    .mat-file-meta {{
      font-size:0.58rem !important; color:{MUTED}; line-height:1.25; margin:1px 0 0;
      white-space:nowrap; overflow:hidden; text-overflow:ellipsis;
    }}
    .mat-file-size {{
      flex:0 0 auto; font-size:0.58rem !important; color:{MUTED}; white-space:nowrap;
    }}
    /* 下载按钮与行高对齐、略缩小（Streamlit 会改写 key 中的字符） */
    div[class*="_mp_dl_"] button {{
      min-height:36px !important; height:36px !important;
      padding-top:0 !important; padding-bottom:0 !important;
      font-size:0.75rem !important;
    }}
    .step-heading {{ font-size:1.15rem; font-weight:700; color:{TEXT}; margin:4px 0 8px;
        line-height:1.35; }}
    .confirm-body {{ font-size:0.8rem; color:{TEXT}; line-height:1.55; }}
    .confirm-body ul {{ margin:0; padding-left:1.1rem; }}
    .confirm-body li {{ margin:0.15rem 0; }}

    /* 表格紧凑 */
    .stDataFrame, .stTable {{ font-size:0.8rem; }}
    /* 按钮 */
    div.stButton > button {{ border-radius:8px; font-weight:600; }}
    </style>
    <div class="app-brand">{logo_html}
      <div>
        <div class="brand-name" style="font-size:1.75rem!important;font-weight:700!important;color:{PRIMARY}!important;line-height:1.3!important;margin:0!important;">National Staffing</div>
        <div class="brand-module" style="font-size:1rem!important;color:{MUTED}!important;margin-top:4px!important;line-height:1.3!important;">员工项目管理系统 · 原型</div>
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


def section_title_sm(title: str, hint: str = "") -> None:
    """比 section_title 小一号的分区小标题。"""
    h = f' <span class="section-hint">{hint}</span>' if hint else ""
    st.markdown(f'<div class="section-title-sm">{title}{h}</div>', unsafe_allow_html=True)


_OPP_DUP_FLAG = "tsns_cp_show_opp_dup"
_OPP_DUP_CODE = "tsns_cp_opp_dup_code"
_OPP_DUP_PARTNER = "tsns_cp_opp_dup_partner"


def flag_opp_duplicate_dialog(code: str = "", *, partner: bool | None = None) -> None:
    """标记本轮需弹出 Opp 重复提示（下一帧 / 同帧 maybe_show 会打开）。"""
    st.session_state[_OPP_DUP_FLAG] = True
    st.session_state[_OPP_DUP_CODE] = str(code or "").strip()
    if partner is None:
        from src.auth import require_admin
        partner = not require_admin()
    st.session_state[_OPP_DUP_PARTNER] = bool(partner)


@st.dialog("提示")
def _opp_code_exists_dialog() -> None:
    from src.lifecycle import opp_exists_msg

    code = str(st.session_state.get(_OPP_DUP_CODE) or "").strip()
    partner = bool(st.session_state.get(_OPP_DUP_PARTNER))
    st.markdown(opp_exists_msg(code, partner=partner))
    if st.button("关闭", type="primary", use_container_width=True, key="tsns_cp_opp_dup_close"):
        st.session_state.pop(_OPP_DUP_FLAG, None)
        st.session_state.pop(_OPP_DUP_CODE, None)
        st.session_state.pop(_OPP_DUP_PARTNER, None)
        st.rerun()


def maybe_show_opp_duplicate_dialog() -> None:
    """若已标记 Opp 重复，打开 modal（无跳转）。"""
    if st.session_state.get(_OPP_DUP_FLAG):
        _opp_code_exists_dialog()


def step_heading(text: str) -> None:
    """比 st.subheader 小一号的步骤标题。"""
    st.markdown(f'<div class="step-heading">{text}</div>', unsafe_allow_html=True)


def note_banner(html: str) -> None:
    st.markdown(f'<div class="note-banner">{html}</div>', unsafe_allow_html=True)


def legend(items: list[tuple[str, str]]) -> None:
    """items: [(color, label)]"""
    spans = "".join(f"<span><i style='background:{c};'></i>{l}</span>" for c, l in items)
    st.markdown(f"<div class='legend'>{spans}</div>", unsafe_allow_html=True)


def parse_money(v) -> float | None:
    """解析金额：支持 200000 / 200,000 / ¥ 200,000.00。失败返回 None。"""
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        try:
            if v != v:  # NaN
                return None
        except Exception:
            return None
        return float(v)
    s = str(v).strip()
    if not s:
        return None
    for tok in ("¥", "￥", "CNY", "cny", ","):
        s = s.replace(tok, "")
    s = s.replace(" ", "")
    try:
        return float(s)
    except ValueError:
        return None


def fmt_money(v, *, with_yuan: bool = False, digits: int = 0) -> str:
    """格式化为千分位；默认整数。无效值返回 —。"""
    n = parse_money(v)
    if n is None:
        return "—"
    if digits <= 0:
        body = f"{n:,.0f}"
    else:
        body = f"{n:,.{int(digits)}f}"
    return f"¥ {body}" if with_yuan else body


def money_input(
    label: str,
    *,
    key: str,
    value: float | int | None = None,
    help: str | None = None,
    container=None,
) -> float:
    """带千分位逗号的金额输入（text）；返回 float。

    value 仅在 key 首次出现（或旧 number_input 残留为数字）时用于初始化。
    value=None → 初始为空串（新建表单「未填」）；空输入返回 0.0 供必填校验拦截。
    """
    target = container if container is not None else st
    help_txt = help or "可用逗号千分位，如 200,000 或 2,000,000"
    cur = st.session_state.get(key)
    if key not in st.session_state:
        st.session_state[key] = "" if value is None else fmt_money(value)
    elif isinstance(cur, (int, float)):
        # 兼容旧 number_input session
        st.session_state[key] = fmt_money(cur)
    text = target.text_input(label, key=key, help=help_txt)
    parsed = parse_money(text)
    if parsed is None:
        if str(text or "").strip():
            target.caption("请输入有效金额（可用逗号作千分位）")
        fallback = parse_money(value)
        return float(fallback if fallback is not None else 0.0)
    return float(parsed)


def dataframe_money(df, money_cols: list[str], **kwargs) -> None:
    """展示 DataFrame，将金额列格式化为千分位字符串。"""
    import pandas as pd

    show = df.copy()
    for c in money_cols:
        if c not in show.columns:
            continue
        show[c] = [
            fmt_money(x) if x is not None and not (isinstance(x, float) and pd.isna(x)) else ""
            for x in show[c].tolist()
        ]
    st.dataframe(show, **kwargs)
