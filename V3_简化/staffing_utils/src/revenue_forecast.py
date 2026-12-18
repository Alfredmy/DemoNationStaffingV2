"""收入预测引擎（todo/T05）。

口径（已确认，2026-11-10）：
- L1 净可用 hours = 8h − leave/training（按 allocation_pct 折算，50% → 扣 4h）
- L2 = confirmed + tentative；L3 = 仅 confirmed；未订出 = L1 − L2（可负：超订与空闲在汇总层相抵，不作 clip）
- 收入 = hours × FRR × hourly rate（Grade×CN_HK 费率表；HKD × 0.92 → CNY）
- 已订出 hours 按对应 Opp 的 FRR；未订出 hours 按用户 FRR（默认 0.22）
- L1 收入 = 已订出×Opp FRR + 未订出×用户 FRR；空闲损失 = L1−L2；tentative 增量 = L2−L3
- 仅 A/B/C/D（A1/A2/B1/B2/B3/C/D）参与收入分析；P/E/M/Intern/S 等一律剔除
- cancelled：以日历为准（取消时 hours 已归 0）；不按 Project List status 剔除，
  以便同一 Opp_code 再启用后仍按日历正常计收入
- weekend / 非工作日不计 hours
- 「分析口径」L1/L2/L3 作用于：Office 利用率 · Grade 结构 ·
  项目收入 · FRR 分布 · 明细表利用率列
- 起止跨度上限半年（SPAN_LIMIT_DAYS），页面负责截断

纯 pandas 计算，不依赖 Streamlit；页面只做展示与筛选。
"""
from __future__ import annotations

import pandas as pd

from .budget import lookup_hourly_rate_cny
from .data_loader import (
    load_project_list_fresh,
    load_staff_calendar_range,
    load_staff_list,
    normalize_opp_code,
    staff_calendar_date_bounds,
)

HOURS_PER_DAY = 8.0
# 收入分析仅计 A/B/C/D 职级（含细分）；P/E/M/Intern/S 等不计入
INCLUDED_GRADES = frozenset({"A1", "A2", "B1", "B2", "B3", "C", "D"})
EXCLUDED_GRADES = frozenset({"P", "E", "M"})  # 历史别名；筛选请用 INCLUDED_GRADES
DEFAULT_UNBOOKED_FRR = 0.22
DEFAULT_FRR = 0.2
NPT_TYPES = {"leave", "training"}
BOOKED_TYPES = {"confirmed", "tentative"}
SPAN_LIMIT_DAYS = 183

_DAILY_COLS = [
    "StaffNo", "staff", "chinese", "office", "grade", "cn_hk", "work_date",
    "npt_h", "l1h", "l2h", "l3h", "idle_h", "l1r", "l2r", "l3r", "idle_r", "tent_r",
]


def calendar_range() -> tuple:
    """日历覆盖范围（date, date）；无数据返回 (None, None）。"""
    return staff_calendar_date_bounds()


def _prep_staff() -> pd.DataFrame:
    s = load_staff_list()
    keep = ["StaffNo", "Staff", "Chinese", "Location", "Grade", "CN_HK", "Status"]
    s = s[[c for c in keep if c in s.columns]].copy()
    if "Status" in s.columns:
        s = s[s["Status"].astype(str).str.strip().str.lower() != "inactive"]
    s = s[s["Grade"].astype(str).str.strip().isin(INCLUDED_GRADES)]
    return s.drop_duplicates("StaffNo")


def _pl_frr_map() -> dict[str, float]:
    """Opp → FRR；缺失按 DEFAULT_FRR。不按 cancelled status 过滤。"""
    pl = load_project_list_fresh()
    frr: dict[str, float] = {}
    for opp, f in zip(pl.get("Opp_code"), pl.get("FRR")):
        opp = str(opp or "").strip()
        if not opp or opp == "nan":
            continue
        num = pd.to_numeric(pd.Series([f]), errors="coerce").iloc[0]
        frr[opp] = float(num) if pd.notna(num) else DEFAULT_FRR
    return frr


def _rate_table(pairs) -> dict[tuple[str, str], float]:
    rates: dict[tuple[str, str], float] = {}
    for g, c in pairs:
        key = (str(g), str(c))
        if key not in rates:
            rates[key] = lookup_hourly_rate_cny(str(g), str(c))
    return rates


_BOOKED_COLS = [
    "StaffNo", "work_date", "Opp_code", "occupancy_type", "office",
    "grade", "hours", "frr", "rate", "rev_conf", "rev_tent",
]

_AUDIT_COLS = [
    "StaffNo", "staff", "chinese", "office", "grade", "cn_hk",
    "work_date", "occupancy_type", "Opp_code", "allocation_pct", "hours",
    "npt_h", "conf_h", "tent_h",  # 仅本行贡献，求和即当日；勿再挂 day_* 以免重复
    "frr", "rate", "rev_conf", "rev_tent", "rev_row",
]


def _enriched_workday_calendar(
    start, end, *, with_rates: bool = True,
) -> tuple[pd.DataFrame, dict[str, float]]:
    """工作日日历行 × 在职 A/B/C/D 员工。返回 (m, frr_map)。

    不以 Project List cancelled 剔行：取消时日历 hours 已归 0；Opp 再启用后按日历计收入。
    with_rates=False：跳过费率/FRR（日历 L2 预订率只用小时）。
    """
    staff = _prep_staff()
    empty = pd.DataFrame()
    if staff.empty:
        return empty, {}
    nos = [str(x) for x in staff["StaffNo"].tolist() if x is not None and str(x).strip()]
    # 按分析窗 + 在职 A/B/C/D 切片打库（不依赖全表 lru_cache / 侧栏刷新）
    cal = load_staff_calendar_range(start, end, staff_nos=nos)
    if not cal.empty:
        cal = cal[cal["day_type"].astype(str).str.strip().str.lower() == "workday"]
    if cal.empty:
        return empty, {}
    frr_map = _pl_frr_map() if with_rates else {}
    # 保留 Staff Calendar 原始行序，供核对表按原顺序输出
    cal = cal.copy()
    cal["_cal_ord"] = range(len(cal))
    # 防御：切片已按 nos，再与花名册求交
    cal = cal[cal["StaffNo"].isin(set(nos))]
    if cal.empty:
        return empty, frr_map
    m = cal.drop(columns=["office"], errors="ignore").merge(
        staff.rename(columns={"Staff": "staff", "Chinese": "chinese", "Location": "office"})[
            ["StaffNo", "staff", "chinese", "office", "Grade", "CN_HK"]],
        on="StaffNo", how="inner",
    )
    if m.empty:
        return empty, frr_map
    m = m.sort_values("_cal_ord", kind="mergesort").reset_index(drop=True)
    m["hours"] = HOURS_PER_DAY * (m["allocation_pct"].fillna(100.0) / 100.0)
    if with_rates:
        rates = _rate_table(m[["Grade", "CN_HK"]].drop_duplicates().itertuples(index=False))
        m["rate"] = [rates[(str(g), str(c))] for g, c in zip(m["Grade"], m["CN_HK"])]
        m["rate"] = m["rate"].astype(float)
    else:
        m["rate"] = 0.0
    return m, frr_map


def daily_detail(start, end, unbooked_frr: float = DEFAULT_UNBOOKED_FRR):
    """核心计算：返回 (daily, booked)。

    daily：员工 × 工作日一行（hours 三层 + 收入三层；仅 A/B/C/D、非工作日已排除）
    booked：行级已订收入（含 office/grade，便于同口径筛选）
    """
    empty_booked = pd.DataFrame(columns=_BOOKED_COLS)
    m, frr_map = _enriched_workday_calendar(start, end)
    if m.empty:
        return pd.DataFrame(columns=_DAILY_COLS), empty_booked

    # --- 行级已订收入 ---
    bk = m[m["occupancy_type"].isin(BOOKED_TYPES)].copy()
    if not bk.empty:
        bk["frr"] = bk["Opp_code"].map(lambda o: frr_map.get(str(o or "").strip(), DEFAULT_FRR))
        bk["rev"] = bk["hours"] * bk["frr"] * bk["rate"]
        bk["rev_conf"] = bk["rev"].where(bk["occupancy_type"] == "confirmed", 0.0)
        bk["rev_tent"] = bk["rev"].where(bk["occupancy_type"] == "tentative", 0.0)
        booked = bk[["StaffNo", "work_date", "Opp_code", "occupancy_type", "office", "Grade",
                     "hours", "frr", "rate", "rev_conf", "rev_tent"]].rename(columns={"Grade": "grade"})
    else:
        booked = empty_booked.copy()

    # --- 员工 × 日汇总 ---
    m = m.copy()
    m["npt_h"] = m["occupancy_type"].isin(NPT_TYPES) * m["hours"]
    m["conf_h"] = (m["occupancy_type"] == "confirmed") * m["hours"]
    m["tent_h"] = (m["occupancy_type"] == "tentative") * m["hours"]

    daily = m.groupby(["StaffNo", "work_date"], as_index=False).agg(
        staff=("staff", "first"), chinese=("chinese", "first"), office=("office", "first"),
        grade=("Grade", "first"), cn_hk=("CN_HK", "first"), rate=("rate", "first"),
        npt_h=("npt_h", "sum"), conf_h=("conf_h", "sum"), tent_h=("tent_h", "sum"),
    )
    if not booked.empty:
        rev = booked.groupby(["StaffNo", "work_date"], as_index=False).agg(
            conf_rev=("rev_conf", "sum"), tent_rev=("rev_tent", "sum"))
        daily = daily.merge(rev, on=["StaffNo", "work_date"], how="left")
    else:
        daily["conf_rev"] = 0.0
        daily["tent_rev"] = 0.0
    daily[["conf_rev", "tent_rev"]] = daily[["conf_rev", "tent_rev"]].fillna(0.0)

    daily["l1h"] = (HOURS_PER_DAY - daily["npt_h"]).clip(lower=0)
    daily["l2h"] = daily["conf_h"] + daily["tent_h"]
    daily["l3h"] = daily["conf_h"]
    daily["idle_h"] = daily["l1h"] - daily["l2h"]  # 可负：人日超订，汇总时与他人空闲相抵
    daily["idle_r"] = daily["idle_h"] * float(unbooked_frr) * daily["rate"]
    daily["l3r"] = daily["conf_rev"]
    daily["tent_r"] = daily["tent_rev"]
    daily["l2r"] = daily["l3r"] + daily["tent_r"]
    daily["l1r"] = daily["l2r"] + daily["idle_r"]

    return daily[_DAILY_COLS], booked


def calendar_audit(start, end, unbooked_frr: float = DEFAULT_UNBOOKED_FRR,
                   daily: pd.DataFrame | None = None) -> pd.DataFrame:
    """日历行级核对表（最小颗粒度）。

    每行 = Staff Calendar 一条记录 + 本行 hours/收入。
    npt_h / conf_h / tent_h 仅计本行贡献（同人同日多行相加 = 当日，不会重复）。
    不在行上重复挂 day_*（避免两行各写 4h NPT、求和变 8h）。
    """
    del daily  # 兼容旧调用；行级表不再依赖 daily
    m, frr_map = _enriched_workday_calendar(start, end)
    if m.empty:
        return pd.DataFrame(columns=_AUDIT_COLS)

    out = m.copy()
    out["grade"] = out["Grade"].astype(str)
    out["cn_hk"] = out["CN_HK"].astype(str)
    out["npt_h"] = out["occupancy_type"].isin(NPT_TYPES) * out["hours"]
    out["conf_h"] = (out["occupancy_type"] == "confirmed") * out["hours"]
    out["tent_h"] = (out["occupancy_type"] == "tentative") * out["hours"]
    is_booked = out["occupancy_type"].isin(BOOKED_TYPES)
    out["frr"] = pd.NA
    if is_booked.any():
        out.loc[is_booked, "frr"] = out.loc[is_booked, "Opp_code"].map(
            lambda o: frr_map.get(str(o or "").strip(), DEFAULT_FRR))
    out["rev_row"] = 0.0
    out.loc[is_booked, "rev_row"] = (
        out.loc[is_booked, "hours"] * out.loc[is_booked, "frr"].astype(float)
        * out.loc[is_booked, "rate"])
    out["rev_conf"] = out["rev_row"].where(out["occupancy_type"] == "confirmed", 0.0)
    out["rev_tent"] = out["rev_row"].where(out["occupancy_type"] == "tentative", 0.0)
    if "_cal_ord" in out.columns:
        out = out.sort_values("_cal_ord", kind="mergesort").reset_index(drop=True)
    return out[[c for c in _AUDIT_COLS if c in out.columns]]


def filter_frame(df: pd.DataFrame, office=None, grade=None, query=None) -> pd.DataFrame:
    """同口径筛选：Office / Grade 支持多选（空=全部）；员工中英名或工号模糊。"""
    if df is None or df.empty:
        return df
    out = df

    def _as_list(v):
        if v is None or v == "" or v == "全部":
            return []
        if isinstance(v, (list, tuple, set)):
            return [x for x in v if x and x != "全部"]
        return [v]

    offs, grds = _as_list(office), _as_list(grade)
    if offs:
        out = out[out["office"].isin(offs)]
    if grds:
        out = out[out["grade"].isin(grds)]
    q = (query or "").strip().lower()
    if q:
        mask = (
            out["staff"].astype(str).str.lower().str.contains(q, na=False)
            | out["chinese"].astype(str).str.lower().str.contains(q, na=False)
            | out["StaffNo"].astype(str).str.lower().str.contains(q, na=False)
        )
        out = out[mask]
    return out


def add_period(daily: pd.DataFrame, dim: str) -> pd.DataFrame:
    """加 period / period_start 列。dim: 'week' | 'month'。"""
    d = daily.copy()
    if d.empty:
        d["period"] = pd.Series(dtype=object)
        d["period_start"] = pd.Series(dtype="datetime64[ns]")
        return d
    if dim == "month":
        d["period"] = d["work_date"].dt.strftime("%Y/%m")
        d["period_start"] = d["work_date"].values.astype("datetime64[M]").astype("datetime64[ns]")
    else:
        ws = d["work_date"] - pd.to_timedelta(d["work_date"].dt.weekday, unit="D")
        d["period"] = ws.dt.strftime("%m/%d") + "周"
        d["period_start"] = ws
    return d


def period_summary(daily_p: pd.DataFrame) -> pd.DataFrame:
    """按 period 汇总（daily 需已 add_period）。按 period_start 排序。"""
    if daily_p.empty:
        return pd.DataFrame(columns=["period", "period_start", "staff_n", "l1h", "l2h",
                                     "l3h", "npt_h", "l3r", "tent_r", "idle_r", "l1r", "l2r"])
    g = daily_p.groupby(["period", "period_start"], as_index=False).agg(
        staff_n=("StaffNo", "nunique"),
        l1h=("l1h", "sum"), l2h=("l2h", "sum"), l3h=("l3h", "sum"), npt_h=("npt_h", "sum"),
        l3r=("l3r", "sum"), tent_r=("tent_r", "sum"), idle_r=("idle_r", "sum"),
    ).sort_values("period_start").reset_index(drop=True)
    g["l2r"] = g["l3r"] + g["tent_r"]
    g["l1r"] = g["l2r"] + g["idle_r"]
    return g


def staff_summary(daily: pd.DataFrame) -> pd.DataFrame:
    """按员工汇总。"""
    if daily.empty:
        return pd.DataFrame(columns=["StaffNo", "staff", "chinese", "office", "grade", "cn_hk",
                                     "npt_h", "l1h", "l2h", "l3h", "l1r", "l2r", "l3r",
                                     "idle_r", "tent_r"])
    g = daily.groupby("StaffNo", as_index=False).agg(
        staff=("staff", "first"), chinese=("chinese", "first"), office=("office", "first"),
        grade=("grade", "first"), cn_hk=("cn_hk", "first"),
        npt_h=("npt_h", "sum"), l1h=("l1h", "sum"), l2h=("l2h", "sum"), l3h=("l3h", "sum"),
        l1r=("l1r", "sum"), l2r=("l2r", "sum"), l3r=("l3r", "sum"),
        idle_r=("idle_r", "sum"), tent_r=("tent_r", "sum"),
    ).sort_values("l2r", ascending=False).reset_index(drop=True)
    return g


def util_rate(df: pd.DataFrame, lvl: str) -> pd.Series:
    """利用率 / 预定率 = 分子 hours ÷ L1h。

    分母统一为 L1 hours；分子：L1 → L1h（恒 100%）、L2 → L2h、L3 → L3h。
    """
    if df.empty:
        return pd.Series(dtype=float)
    if lvl == "L1":
        h = df["l1h"]
    elif lvl == "L3":
        h = df["l3h"]
    else:
        h = df["l2h"]
    return h / df["l1h"].replace(0, pd.NA)


def l2_booking_rate_parts(df: pd.DataFrame) -> pd.DataFrame:
    """L2 预定率拆分：confirmed / tentative 各占 L1 的比例（可合计 >100%）。

    需要列 ``l1h, l3h, l2h``（小时）。返回原列 + ``conf_pct, tent_pct``（0–100 百分数）。
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=list(getattr(df, "columns", [])) + ["conf_pct", "tent_pct"])
    out = df.copy()
    den = out["l1h"].replace(0, pd.NA)
    conf_h = out["l3h"]
    tent_h = (out["l2h"] - out["l3h"]).clip(lower=0)
    out["conf_pct"] = (conf_h / den * 100).astype(float)
    out["tent_pct"] = (tent_h / den * 100).astype(float)
    return out


def _l2_hours_by_staff(start, end) -> pd.DataFrame:
    """仅小时口径的员工汇总（日历预订率用；不算费率/收入）。"""
    m, _frr = _enriched_workday_calendar(start, end, with_rates=False)
    if m is None or m.empty:
        return pd.DataFrame(columns=["StaffNo", "office", "grade", "l1h", "l2h"])
    m = m.copy()
    m["npt_h"] = m["occupancy_type"].isin(NPT_TYPES) * m["hours"]
    m["conf_h"] = (m["occupancy_type"] == "confirmed") * m["hours"]
    m["tent_h"] = (m["occupancy_type"] == "tentative") * m["hours"]
    daily = m.groupby(["StaffNo", "work_date"], as_index=False).agg(
        office=("office", "first"),
        grade=("Grade", "first"),
        npt_h=("npt_h", "sum"),
        conf_h=("conf_h", "sum"),
        tent_h=("tent_h", "sum"),
    )
    daily["l1h"] = (HOURS_PER_DAY - daily["npt_h"]).clip(lower=0)
    daily["l2h"] = daily["conf_h"] + daily["tent_h"]
    return daily.groupby("StaffNo", as_index=False).agg(
        office=("office", "first"),
        grade=("grade", "first"),
        l1h=("l1h", "sum"),
        l2h=("l2h", "sum"),
    )


def office_grade_l2_booking_pivot(
    start,
    end,
    *,
    offices: list | None = None,
    grades: list | None = None,
    unbooked_frr: float = DEFAULT_UNBOOKED_FRR,
) -> pd.DataFrame:
    """Office × Grade L2 合计预定率 pivot（%）。

    行 = Grade，列 = Office，值 = l2h / l1h × 100（confirmed+tentative；可 >100）。
    ``offices`` / ``grades`` 空或 None = 不限（仍仅 INCLUDED_GRADES）。
    只汇总小时，不走收入/FRR（日历「确认」轻量路径）。
    """
    del unbooked_frr  # 小时口径不需要未订出 FRR
    ssum = _l2_hours_by_staff(start, end)
    ssum = filter_frame(ssum, office=offices, grade=grades)
    if ssum is None or ssum.empty:
        return pd.DataFrame()
    g = ssum.groupby(["grade", "office"], as_index=False).agg(
        l1h=("l1h", "sum"), l2h=("l2h", "sum"),
    )
    den = g["l1h"].replace(0, pd.NA)
    g["pct"] = (g["l2h"] / den * 100).astype(float)
    piv = g.pivot(index="grade", columns="office", values="pct")
    if piv.empty:
        return piv
    # Grade 行序；Office 列：若调用方指定了筛选则按其顺序，否则字母序
    row_ord = sorted(piv.index.tolist(), key=grade_sort_key)
    offs = _as_filter_list(offices)
    if offs:
        col_ord = [c for c in offs if c in piv.columns] + sorted(
            c for c in piv.columns if c not in offs
        )
    else:
        col_ord = sorted(str(c) for c in piv.columns)
    piv = piv.reindex(index=row_ord, columns=col_ord)
    piv.index.name = "Grade"
    piv.columns.name = "Office"
    return piv


def _as_filter_list(v) -> list:
    if v is None or v == "" or v == "全部":
        return []
    if isinstance(v, (list, tuple, set)):
        return [x for x in v if x and x != "全部"]
    return [v]


# Grade 展示顺序（利用率图用）；未列入的排在末尾
GRADE_ORDER = ["D", "C", "B3", "B2", "B1", "A2", "A1"]


def grade_sort_key(g: str) -> tuple:
    g = str(g or "").strip()
    try:
        return (0, GRADE_ORDER.index(g))
    except ValueError:
        return (1, g)


def _opp_eng_name_map() -> dict[str, str]:
    """Opp_code → Engagement_Name（缺名则空串）。"""
    pl = load_project_list_fresh()
    out: dict[str, str] = {}
    if pl is None or pl.empty or "Opp_code" not in pl.columns:
        return out
    name_col = "Engagement_Name" if "Engagement_Name" in pl.columns else None
    for _, r in pl.iterrows():
        key = normalize_opp_code(r.get("Opp_code"))
        if key is pd.NA or key is None:
            continue
        key_s = str(key)
        nm = ""
        if name_col:
            v = r.get(name_col)
            if v is not None and not (isinstance(v, float) and pd.isna(v)):
                nm = str(v).strip()
        if key_s not in out or (nm and not out[key_s]):
            out[key_s] = nm
    return out


def opp_summary(booked: pd.DataFrame, include_tent: bool, idle_total: float = 0.0,
                with_idle: bool = False) -> pd.DataFrame:
    """按 Opp 收入；name = 项目名（Engagement_Name），缺省回退 Opp_code。"""
    cols = ["name", "opp", "frr", "conf_rev", "tent_rev", "total"]
    if booked.empty:
        base = pd.DataFrame(columns=cols)
    else:
        g = booked.groupby(["Opp_code", "frr"], as_index=False).agg(
            conf_rev=("rev_conf", "sum"), tent_rev=("rev_tent", "sum"))
        if not include_tent:
            g["tent_rev"] = 0.0
        eng = _opp_eng_name_map()
        opps = g["Opp_code"].map(normalize_opp_code).map(
            lambda o: "" if o is pd.NA or o is None else str(o))
        g["opp"] = opps
        names = [eng.get(o, "") or o or "（未命名）" for o in opps]
        # 重名时加 Opp 后缀，保证图例/类别唯一
        seen: dict[str, int] = {}
        uniq: list[str] = []
        for nm, o in zip(names, opps):
            n = seen.get(nm, 0)
            seen[nm] = n + 1
            uniq.append(nm if n == 0 else f"{nm} ({o})")
        g["name"] = uniq
        g["total"] = g["conf_rev"] + g["tent_rev"]
        base = g[cols]
    if with_idle:
        base = pd.concat([base, pd.DataFrame([{
            "name": "未订出（不可归因）", "opp": "", "frr": None,
            "conf_rev": 0.0, "tent_rev": 0.0, "total": float(idle_total),
        }])], ignore_index=True)
    return base.sort_values("total", ascending=False).head(10).reset_index(drop=True)


def frr_summary(booked: pd.DataFrame, include_tent: bool, idle_total: float = 0.0,
                unbooked_frr: float = DEFAULT_UNBOOKED_FRR, with_idle: bool = False) -> pd.DataFrame:
    """FRR 档位收入分布；L1 口径追加「未订出 @ FRR」灰桶。"""
    cols = ["label", "total", "gray"]
    if booked.empty:
        base = pd.DataFrame(columns=cols)
    else:
        b = booked.copy()
        if not include_tent:
            b["tent_rev"] = 0.0
        g = b.groupby("frr", as_index=False).agg(total=("rev_conf", "sum"))
        # include_tent 时 tentative 并入
        if include_tent:
            gt = b.groupby("frr", as_index=False).agg(t=("rev_tent", "sum"))
            g["total"] = g["total"] + gt["t"]
        g["label"] = g["frr"].map(lambda f: f"FRR {f:g}")
        g["gray"] = False
        base = g[["label", "total", "gray"]]
    if with_idle:
        base = pd.concat([base, pd.DataFrame([{
            "label": f"未订出 @ {unbooked_frr:g}", "total": float(idle_total), "gray": True,
        }])], ignore_index=True)
    if base.empty:
        return base
    base["share"] = base["total"] / base["total"].sum()
    return base.sort_values("total", ascending=False).reset_index(drop=True)