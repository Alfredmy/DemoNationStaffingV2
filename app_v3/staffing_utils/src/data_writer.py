"""写回 0 Database 文件。原型：原地覆盖，无并发锁。"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd

from . import config


def _fmt_date(d) -> str:
    """Project List 等：DD/MM/YYYY。"""
    if d is None or (isinstance(d, float) and pd.isna(d)) or pd.isna(d):
        return ""
    if isinstance(d, datetime):
        return d.strftime(config.DATE_FMT)
    if isinstance(d, pd.Timestamp):
        return d.strftime(config.DATE_FMT)
    if isinstance(d, date):
        return d.strftime(config.DATE_FMT)
    return str(d)


def _fmt_calendar_date(d) -> str:
    """Staff Calendar work_date：YYYY/MM/DD。"""
    if d is None or (isinstance(d, float) and pd.isna(d)) or pd.isna(d):
        return ""
    if isinstance(d, datetime):
        return d.strftime(config.CALENDAR_DATE_FMT)
    if isinstance(d, pd.Timestamp):
        return d.strftime(config.CALENDAR_DATE_FMT)
    if isinstance(d, date):
        return d.strftime(config.CALENDAR_DATE_FMT)
    return str(d)


def now_stamp() -> str:
    return datetime.now().strftime(config.DATETIME_FMT)


def ensure_active_staff_in_calendar() -> list[str]:
    """初始化校验：Status=active 且完全不在 Staff Calendar 的员工，
    从今天补到日历现有 work_date 最大值（含周末/假日模板）。返回补全的 StaffNo 列表。"""
    from .data_loader import load_staff_calendar, load_staff_list, clear_data_cache

    staff = load_staff_list()
    active = staff[staff["Status"] == "active"].drop_duplicates("StaffNo")
    cal = load_staff_calendar()
    if cal.empty or cal["work_date"].isna().all():
        return []

    end = cal["work_date"].max()
    if pd.isna(end):
        return []
    end_d = end.date() if hasattr(end, "date") else end
    start_d = date.today()
    if start_d > end_d:
        return []

    present = set(cal["StaffNo"].dropna().astype(str).unique())
    missing = active[~active["StaffNo"].astype(str).isin(present)]
    if missing.empty:
        return []

    holiday_dates = set(
        cal.loc[cal["day_type"] == "holiday", "work_date"].dropna().dt.date.unique()
    )
    stamp = now_stamp()
    rows: list[dict] = []
    for _, rec in missing.iterrows():
        cur = start_d
        while cur <= end_d:
            if cur in holiday_dates:
                rows.append({
                    "staff_name": rec["Staff"], "StaffNo": rec["StaffNo"], "work_date": cur,
                    "day_type": "holiday", "occupancy_type": "holiday", "occupancy_ref": None,
                    "Opp_code": None, "allocation_pct": None, "is_bookable": False, "last_updated": stamp,
                })
            elif cur.weekday() >= 5:
                rows.append({
                    "staff_name": rec["Staff"], "StaffNo": rec["StaffNo"], "work_date": cur,
                    "day_type": "weekend", "occupancy_type": "weekend", "occupancy_ref": None,
                    "Opp_code": None, "allocation_pct": None, "is_bookable": False, "last_updated": stamp,
                })
            else:
                rows.append({
                    "staff_name": rec["Staff"], "StaffNo": rec["StaffNo"], "work_date": cur,
                    "day_type": "workday", "occupancy_type": None, "occupancy_ref": None,
                    "Opp_code": None, "allocation_pct": None, "is_bookable": True, "last_updated": stamp,
                })
            cur += timedelta(days=1)

    if not rows:
        return []

    added_nos = missing["StaffNo"].astype(str).tolist()
    cal = pd.concat([cal, pd.DataFrame(rows)], ignore_index=True)
    from .write_gateway import write_staff_calendar

    write_staff_calendar(
        cal,
        action_type="ensure_calendar",
        source="auto",
        operator="system",
        role="system",
        staff_no=",".join(added_nos[:20]),
        summary=f"补全 {len(added_nos)} 名 active 员工日历至期末",
        level="P2",
    )
    clear_data_cache()
    return added_nos


def _calendar_dedupe_key(row: pd.Series) -> tuple:
    """多占用主键：项目 StaffNo+date+Opp；NPT StaffNo+date+type；硬占用/空闲同日一条。"""
    staff = str(row.get("StaffNo") or "").strip()
    wd = row.get("work_date")
    ot = row.get("occupancy_type")
    if ot is None or (isinstance(ot, float) and pd.isna(ot)):
        ot_s = ""
    else:
        ot_s = str(ot).strip()
        if ot_s.lower() in ("nan", "none", "<na>"):
            ot_s = ""
    opp = row.get("Opp_code")
    if opp is None or (isinstance(opp, float) and pd.isna(opp)):
        opp_s = ""
    else:
        opp_s = str(opp).strip()
        if opp_s.lower() in ("nan", "none", "<na>"):
            opp_s = ""
    if ot_s in ("confirmed", "tentative"):
        return (staff, wd, "proj", opp_s or ot_s)
    if ot_s in ("leave", "training"):
        return (staff, wd, "npt", ot_s)
    if ot_s in ("weekend", "holiday"):
        return (staff, wd, "hard", ot_s)
    return (staff, wd, "free", "")


def save_staff_calendar(df: pd.DataFrame) -> None:
    """写回 Staff Calendar：支持一人一天多行；按 Grade → StaffNo → work_date 排序。"""
    from .data_loader import load_staff_list, normalize_staff_no, parse_calendar_date_series

    out = df.copy()
    if "allocation_pct" not in out.columns:
        out["allocation_pct"] = None
    if "work_date" in out.columns and not pd.api.types.is_datetime64_any_dtype(out["work_date"]):
        out["work_date"] = parse_calendar_date_series(out["work_date"])

    # 去掉无效日期行（历史错误追加）
    out = out[out["work_date"].notna()].copy()

    # 多占用去重（新主键）；同键优先保留有 allocation / 有占用的行
    out["_dedupe_key"] = out.apply(_calendar_dedupe_key, axis=1)
    out["_has_occ"] = out["occupancy_type"].notna() & (
        out["occupancy_type"].astype(str).str.strip() != ""
    ) & (out["occupancy_type"].astype(str).str.lower() != "nan")
    out = out.sort_values("_has_occ", ascending=False)
    out = out.drop_duplicates(subset=["_dedupe_key"], keep="first")
    out = out.drop(columns=["_dedupe_key", "_has_occ"])

    # 同人同日若已有真实/意向/硬占用，去掉空闲模板行
    def _is_free_row(r) -> bool:
        ot = r.get("occupancy_type")
        if ot is None or (isinstance(ot, float) and pd.isna(ot)):
            return True
        s = str(ot).strip().lower()
        return s in ("", "nan", "none", "<na>")

    out["_free"] = out.apply(_is_free_row, axis=1)
    occupied_days = set(
        zip(
            out.loc[~out["_free"], "StaffNo"].astype(str),
            out.loc[~out["_free"], "work_date"],
        )
    )
    if occupied_days:
        keep = []
        for i, r in out.iterrows():
            if r["_free"] and (str(r["StaffNo"]), r["work_date"]) in occupied_days:
                continue
            keep.append(i)
        out = out.loc[keep].copy()
    out = out.drop(columns=["_free"], errors="ignore")

    # 真实工号常为纯数字：CSV/Excel 会读成 int64；load_staff_list 为 str。
    # merge 前两侧必须同为 str，否则报 "merge on int64 and str columns"。
    out["StaffNo"] = out["StaffNo"].map(normalize_staff_no)
    staff = load_staff_list()[["StaffNo", "Grade"]].drop_duplicates("StaffNo").copy()
    staff["StaffNo"] = staff["StaffNo"].map(normalize_staff_no)
    out = out.merge(staff, on="StaffNo", how="left")
    out = out.sort_values(
        by=["Grade", "StaffNo", "work_date"],
        ascending=[True, True, True],
        kind="mergesort",
        na_position="last",
    ).reset_index(drop=True)
    out = out.drop(columns=["Grade"])

    out["work_date"] = out["work_date"].map(_fmt_calendar_date)
    if "last_updated" in out.columns:
        out["last_updated"] = out["last_updated"].map(
            lambda x: _fmt_date(x) if isinstance(x, (datetime, pd.Timestamp, date)) else x
        )
    # 列顺序：allocation_pct 紧挨 Opp_code
    preferred = [
        "staff_name", "StaffNo", "work_date", "day_type", "occupancy_type",
        "occupancy_ref", "Opp_code", "allocation_pct", "is_bookable", "last_updated",
    ]
    cols = [c for c in preferred if c in out.columns] + [c for c in out.columns if c not in preferred]
    out = out[cols]

    path = config.INPUT_DIR / "Staff Calendar.csv"
    try:
        out.to_csv(path, index=False, encoding="utf-8-sig")
    except PermissionError:
        alt = config.INPUT_DIR / f"Staff Calendar_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        out.to_csv(alt, index=False, encoding="utf-8-sig")
        raise PermissionError(
            f"无法写入 {path.name}（文件可能被 Excel 打开）。已另存为 {alt.name}，请关闭后替换。"
        ) from None
    # 写盘后必须清缓存，避免后续 load_all 整表写回覆盖补位结果
    from .data_loader import clear_data_cache
    clear_data_cache()


def save_project_list(df: pd.DataFrame) -> None:
    out = df.copy()
    for c in ["project_begin", "project_end"]:
        if c in out.columns:
            out[c] = out[c].map(_fmt_date)
    # 若残留旧列名则去掉，只保留 Opp_code
    if "Opp code" in out.columns:
        out = out.drop(columns=["Opp code"])
    path = config.INPUT_DIR / "Project List.xlsx"
    try:
        out.to_excel(path, index=False)
    except PermissionError:
        alt = config.INPUT_DIR / f"Project List_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        out.to_excel(alt, index=False)
        raise PermissionError(
            f"无法写入 {path.name}（文件可能被 Excel 打开）。已另存为 {alt.name}，请关闭后替换。"
        ) from None
    # 与 calendar / experience 对齐：写盘后清缓存，避免 load_all / load_project_list 读旧 PL
    from .data_loader import clear_data_cache
    clear_data_cache()


def save_project_experience(df: pd.DataFrame, path: str | None = None) -> None:
    """只替换 Staff List 工作簿的 Project sheet，保留其它 sheet 与格式。"""
    from .data_loader import _find_staff_list_xlsx, clear_data_cache

    xlsx_path = path or _find_staff_list_xlsx()
    try:
        with pd.ExcelWriter(
            xlsx_path,
            engine="openpyxl",
            mode="a",
            if_sheet_exists="replace",
        ) as w:
            df.to_excel(w, sheet_name="Project", index=False)
    except PermissionError:
        alt = config.INPUT_DIR / f"Staff List_Project_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        df.to_excel(alt, sheet_name="Project", index=False)
        raise PermissionError(
            f"无法写入 Staff List（文件可能被 Excel 打开）。已将 Project sheet 另存为 {alt.name}。"
        ) from None
    clear_data_cache()
