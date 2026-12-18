"""排班/甘特色板：本项目用老板钦定色；其他项目可切换方案。

当前试色：earth（大地褐）· slate（冷灰蓝，方案二预留）
旧 A/B 仍保留。切换：改 GANTT_OTHER_SCHEME。
"""
from __future__ import annotations

# 排班日历钦定色（本项目 / 日历共用）
CANON = {
    "confirmed100": "#00c853",
    "confirmed50": "#69f0ae",
    "tentative100": "#00bcd4",
    "tentative50": "#80deea",
    "leave100": "#ffc107",
    "leave50": "#ffe082",
    "training100": "#ff9800",
    "training50": "#ffcc80",
    "weekend": "#969696",
    "free": "#fff",
    "out": "#f0f1f5",
    "text_on_dark": "#fff",
    "text_on_light": "#11233b",
}

# 其他项目色；*_fg 可选（缺省：100% 白字、50% 深字）
OTHER_SCHEMES: dict[str, dict[str, str]] = {
    # 大地棕褐：confirmed 沉稳褐，tentative 更浅褐灰（不抢亮绿）
    "earth": {
        "confirmed100": "#8D6E63",
        "confirmed50": "#C6B7B3",  # ≈ #8D6E63 @ 50% 叠白
        "tentative100": "#607D8B",
        "tentative50": "#B0BEC5",  # 灰蓝浅档
        "confirmed100_fg": "#fff",
        "confirmed50_fg": "#11233b",
        "tentative100_fg": "#fff",
        "tentative50_fg": "#11233b",
    },
    # 冷灰蓝（方案二，可切回）
    "slate": {
        "confirmed100": "#607D8B",
        "confirmed50": "#90A4AE",
        "tentative100": "#CFD8DC",
        "tentative50": "#ECEFF1",
        "confirmed100_fg": "#fff",
        "confirmed50_fg": "#11233b",
        "tentative100_fg": "#11233b",
        "tentative50_fg": "#11233b",
    },
    "A": {
        "confirmed100": "#2E7D32",
        "confirmed50": "#A5D6A7",
        "tentative100": "#1565C0",
        "tentative50": "#90CAF9",
    },
    "B": {
        "confirmed100": "#7B1FA2",
        "confirmed50": "#CE93D8",
        "tentative100": "#5E35B1",
        "tentative50": "#B39DDB",
    },
}

# 切换其他项目色：earth | slate | A | B
GANTT_OTHER_SCHEME = "earth"


def other_colors(scheme: str | None = None) -> dict[str, str]:
    key = (scheme or GANTT_OTHER_SCHEME or "earth").strip()
    # 兼容大小写
    for k, v in OTHER_SCHEMES.items():
        if k.lower() == key.lower():
            return dict(v)
    return dict(OTHER_SCHEMES["earth"])


def gantt_css(scheme: str | None = None) -> str:
    """修改页甘特 CSS；本项目=CANON，其他项目=OTHER_SCHEMES[scheme]。"""
    o = other_colors(scheme)
    c = CANON
    oc100_fg = o.get("confirmed100_fg") or c["text_on_dark"]
    oc50_fg = o.get("confirmed50_fg") or c["text_on_light"]
    ot100_fg = o.get("tentative100_fg") or c["text_on_dark"]
    ot50_fg = o.get("tentative50_fg") or c["text_on_light"]
    return f"""
    .gantt{{border-collapse:collapse;font-size:0.62rem;width:max-content;min-width:100%;table-layout:fixed}}
    .gantt th,.gantt td{{border:1px solid #e2e5ee;padding:2px;text-align:center}}
    .gantt th{{background:#f0f1f5;color:#11233b}}
    .gantt th.sc,.gantt td.sc{{width:96px;max-width:96px;min-width:96px;text-align:left;background:#fff;
        white-space:normal;word-break:break-word;padding:3px 4px;vertical-align:middle}}
    .gantt tr.sel td.sc{{background:#eef0ff;outline:2px solid #364add}}
    .gantt th:not(.sc),.gantt td.gc{{width:32px;min-width:32px;max-width:32px}}
    .gantt th:not(.sc){{font-size:0.55rem;line-height:1.15;padding:2px 1px}}
    .gantt .ss{{color:#6b7280;font-size:0.55rem;line-height:1.2}}
    .gc{{height:20px;font-size:0.55rem;font-weight:700;position:relative}}
    .gc.self-conf-100{{background:{c["confirmed100"]};color:{c["text_on_dark"]}}}
    .gc.self-conf-50{{background:{c["confirmed50"]};color:{c["text_on_light"]}}}
    .gc.self-tent-100{{background:{c["tentative100"]};color:{c["text_on_dark"]}}}
    .gc.self-tent-50{{background:{c["tentative50"]};color:{c["text_on_light"]}}}
    .gc.other-conf-100{{background:{o["confirmed100"]};color:{oc100_fg}}}
    .gc.other-conf-50{{background:{o["confirmed50"]};color:{oc50_fg}}}
    .gc.other-tent-100{{background:{o["tentative100"]};color:{ot100_fg}}}
    .gc.other-tent-50{{background:{o["tentative50"]};color:{ot50_fg}}}
    .gc.leave100{{background:{c["leave100"]};color:{c["text_on_light"]}}}
    .gc.leave50{{background:{c["leave50"]};color:{c["text_on_light"]}}}
    .gc.training100{{background:{c["training100"]};color:{c["text_on_dark"]}}}
    .gc.training50{{background:{c["training50"]};color:{c["text_on_light"]}}}
    .gc.wknd{{background:{c["weekend"]}}}
    .gc.free{{background:{c["free"]}}}
    .gc.out{{background:{c["out"]}}}
    """


def gantt_legend_items(scheme: str | None = None) -> list[tuple[str, str]]:
    """图例不区分 50/100，色块取 100% 代表色。"""
    o = other_colors(scheme)
    c = CANON
    return [
        (c["confirmed100"], "本项目 confirmed"),
        (c["tentative100"], "本项目 tentative"),
        (o["confirmed100"], "其他项目 confirmed"),
        (o["tentative100"], "其他项目 tentative EM"),
        (c["leave100"], "leave"),
        (c["training100"], "training"),
        (c["weekend"], "周末 / 假日 / 入职前·离职后"),
        (c["free"], "空闲"),
        (c["out"], "项目期外"),
    ]


def self_cell_class(occ: str, pct: int) -> str:
    """本项目草稿格 class（无描边；靠钦定亮色与其他项目 earth/slate 区分）。"""
    ot = (occ or "").strip().lower()
    band = "100" if int(pct) >= 100 else "50"
    if ot == "tentative":
        return f"self-tent-{band}"
    return f"self-conf-{band}"


def other_cell_class(occ: str, pct: int) -> str:
    ot = (occ or "").strip().lower()
    band = "100" if int(pct) >= 100 else "50"
    if ot == "tentative":
        return f"other-tent-{band}"
    if ot == "confirmed":
        return f"other-conf-{band}"
    return f"other-tent-{band}"


def leave_train_class(kind: str, pct: int) -> str:
    band = "100" if int(pct) >= 100 else "50"
    k = "leave" if (kind or "").lower() == "leave" else "training"
    return f"{k}{band}"
