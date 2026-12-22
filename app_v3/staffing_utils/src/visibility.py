"""按角色过滤可见数据。

- admin：不过滤
- partner · Staff Calendar：隐藏 Member 的 tentative；**保留 EM 的 tentative**
  （按 Project List.EM_StaffNo 判定，便于选 EM 时看见产能占用）
- partner · Project List：仅本人项目（EP/EM StaffNo，或 created_by=本人账号）；
  confirmed / tentative 一视同仁
"""
from __future__ import annotations

import pandas as pd

from .data_loader import normalize_opp_code


def _norm_occ_series(s: pd.Series) -> pd.Series:
    return s.astype(str).str.strip().str.lower()


def _split_staff_nos(raw) -> set[str]:
    """EP_StaffNo / EM_StaffNo：支持 / 、 , 分隔。"""
    if raw is None:
        return set()
    try:
        if pd.isna(raw):
            return set()
    except (TypeError, ValueError):
        pass
    s = str(raw).strip()
    if not s or s.lower() in ("nan", "none", "<na>"):
        return set()
    for sep in ("、", ",", ";", "|"):
        s = s.replace(sep, "/")
    return {p.strip() for p in s.split("/") if p.strip()}


def _series_has_staff_no(series: pd.Series, staff_no: str) -> pd.Series:
    """向量化：列值（可含 / 、 , 分隔多工号）是否包含 staff_no。"""
    no = (staff_no or "").strip()
    if not no or series is None:
        return pd.Series([False] * (0 if series is None else len(series)), index=getattr(series, "index", None))
    s = series.fillna("").astype(str).str.strip()
    s = s.mask(s.str.lower().isin(["nan", "none", "<na>"]), "")
    for sep in ("、", ",", ";", "|"):
        s = s.str.replace(sep, "/", regex=False)
    # 两侧加 /，避免部分匹配（如 SHOFS1 命中 SHOFS17）
    padded = "/" + s + "/"
    needle = f"/{no}/"
    return padded.str.contains(needle, regex=False, na=False)


def _is_self_ep_em_by_staff_no(df: pd.DataFrame, viewer_staff_no: str) -> pd.Series:
    no = (viewer_staff_no or "").strip()
    if not no or df.empty:
        return pd.Series([False] * len(df), index=df.index)
    hit = pd.Series(False, index=df.index)
    if "EP_StaffNo" in df.columns:
        hit = hit | _series_has_staff_no(df["EP_StaffNo"], no)
    if "EM_StaffNo" in df.columns:
        hit = hit | _series_has_staff_no(df["EM_StaffNo"], no)
    return hit


def _is_own_project(
    df: pd.DataFrame,
    *,
    viewer_staff_no: str | None = None,
    viewer_account: str | None = None,
) -> pd.Series:
    """本人项目：EP/EM 工号命中，或 created_by 为本人账号。"""
    own = _is_self_ep_em_by_staff_no(df, viewer_staff_no or "")
    acct = (viewer_account or "").strip()
    if acct and "created_by" in df.columns:
        own = own | (df["created_by"].astype(str).str.strip() == acct)
    return own


def em_staff_by_opp(pl: pd.DataFrame | None = None) -> dict[str, set[str]]:
    """Opp_code(规范化) → EM_StaffNo 集合。"""
    if pl is None:
        from .data_loader import load_project_list
        pl = load_project_list()
    out: dict[str, set[str]] = {}
    if pl is None or pl.empty or "Opp_code" not in pl.columns:
        return out
    em_col = "EM_StaffNo" if "EM_StaffNo" in pl.columns else None
    if not em_col:
        return out
    for _, row in pl.iterrows():
        opp = normalize_opp_code(row.get("Opp_code"))
        if opp is None or (isinstance(opp, float) and pd.isna(opp)):
            continue
        opp_s = str(opp).strip()
        if not opp_s or opp_s.lower() in ("nan", "none", "<na>"):
            continue
        nos = _split_staff_nos(row.get(em_col))
        if nos:
            out.setdefault(opp_s, set()).update(nos)
    return out


def is_staff_em_of_opp(staff_no: str, opp_code, *, em_map: dict[str, set[str]] | None = None) -> bool:
    """该工号是否为该 Opp 的 EM。"""
    no = str(staff_no or "").strip()
    if not no:
        return False
    opp = normalize_opp_code(opp_code)
    if opp is None or (isinstance(opp, float) and pd.isna(opp)):
        return False
    opp_s = str(opp).strip()
    m = em_map if em_map is not None else em_staff_by_opp()
    return no in m.get(opp_s, set())


def _is_em_tentative_row(df: pd.DataFrame, occ: pd.Series) -> pd.Series:
    """日历行：tentative 且 StaffNo 为该 Opp 的 EM。"""
    if df.empty or "Opp_code" not in df.columns or "StaffNo" not in df.columns:
        return pd.Series(False, index=df.index)
    em_map = em_staff_by_opp()
    if not em_map:
        return pd.Series(False, index=df.index)
    opp_s = df["Opp_code"].map(normalize_opp_code).astype(str)
    staff_s = df["StaffNo"].astype(str).str.strip()
    pairs = [
        {"_opp": opp, "_em": no}
        for opp, nos in em_map.items()
        for no in nos
    ]
    if not pairs:
        return pd.Series(False, index=df.index)
    em_df = pd.DataFrame(pairs)
    tagged = pd.DataFrame({"_opp": opp_s, "_em": staff_s}, index=df.index)
    hit = tagged.merge(em_df, on=["_opp", "_em"], how="left", indicator=True)
    return (occ == "tentative") & (hit["_merge"].values == "both")


def filter_by_visibility(
    df: pd.DataFrame,
    role: str | None,
    table: str | None = None,
    *,
    viewer_staff_no: str | None = None,
    viewer_name: str | None = None,  # 兼容旧调用；已忽略，请用工号
    viewer_account: str | None = None,
) -> pd.DataFrame:
    if df is None or df.empty:
        return df if df is not None else pd.DataFrame()
    r = (role or "").strip().lower()
    if r in ("", "admin"):
        return df
    if "occupancy_type" not in df.columns:
        return df

    occ = _norm_occ_series(df["occupancy_type"])
    non_tent = occ != "tentative"

    # 日历：隐藏 Member tentative；保留「该 Opp 的 EM」之 tentative
    if (table or "").lower() in ("staff_calendar", "calendar"):
        em_tent = _is_em_tentative_row(df, occ)
        return df.loc[non_tent | em_tent].copy()

    # Project List：partner 只看自己的项目（confirmed + tentative）
    if (table or "").lower() in ("project_list", "project", ""):
        own = _is_own_project(
            df, viewer_staff_no=viewer_staff_no, viewer_account=viewer_account,
        )
        if own.any() or viewer_staff_no or viewer_account:
            return df.loc[own].copy()
        # 无身份信息时保守：不展示任何项目
        return df.iloc[0:0].copy()

    return df.loc[non_tent].copy()
