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
                    "Opp_code": None, "is_bookable": False, "last_updated": stamp,
                })
            elif cur.weekday() >= 5:
                rows.append({
                    "staff_name": rec["Staff"], "StaffNo": rec["StaffNo"], "work_date": cur,
                    "day_type": "weekend", "occupancy_type": "weekend", "occupancy_ref": None,
                    "Opp_code": None, "is_bookable": False, "last_updated": stamp,
                })
            else:
                rows.append({
                    "staff_name": rec["Staff"], "StaffNo": rec["StaffNo"], "work_date": cur,
                    "day_type": "workday", "occupancy_type": None, "occupancy_ref": None,
                    "Opp_code": None, "is_bookable": True, "last_updated": stamp,
                })
            cur += timedelta(days=1)

    if not rows:
        return []

    added_nos = missing["StaffNo"].astype(str).tolist()
    cal = pd.concat([cal, pd.DataFrame(rows)], ignore_index=True)
    save_staff_calendar(cal)
    clear_data_cache()
    return added_nos


def save_staff_calendar(df: pd.DataFrame) -> None:
    """写回 Staff Calendar：日期 YYYY/MM/DD；按 Grade → StaffNo → work_date 排序。"""
    from .data_loader import load_staff_list, parse_calendar_date_series

    out = df.copy()
    if "work_date" in out.columns and not pd.api.types.is_datetime64_any_dtype(out["work_date"]):
        out["work_date"] = parse_calendar_date_series(out["work_date"])

    # 去掉无效日期行（历史错误追加）
    out = out[out["work_date"].notna()].copy()

    # 同一 StaffNo + work_date 去重：优先保留有占用的行
    out["_has_occ"] = out["occupancy_type"].notna() & (out["occupancy_type"].astype(str).str.strip() != "") & (out["occupancy_type"].astype(str).str.lower() != "nan")
    out = out.sort_values("_has_occ", ascending=False)
    out = out.drop_duplicates(subset=["StaffNo", "work_date"], keep="first")
    out = out.drop(columns=["_has_occ"])

    staff = load_staff_list()[["StaffNo", "Grade"]].drop_duplicates("StaffNo")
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
    path = config.INPUT_DIR / "Staff Calendar.csv"
    try:
        out.to_csv(path, index=False, encoding="utf-8-sig")
    except PermissionError:
        alt = config.INPUT_DIR / f"Staff Calendar_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        out.to_csv(alt, index=False, encoding="utf-8-sig")
        raise PermissionError(
            f"无法写入 {path.name}（文件可能被 Excel 打开）。已另存为 {alt.name}，请关闭后替换。"
        ) from None


def save_project_list(df: pd.DataFrame) -> None:
    out = df.copy()
    for c in ["project_begin", "project_end"]:
        if c in out.columns:
            out[c] = out[c].map(_fmt_date)
    # 若残留旧列名则去掉，只保留 Opp_code
    if "Opp code" in out.columns:
        out = out.drop(columns=["Opp code"])
    out.to_excel(config.INPUT_DIR / "Project List.xlsx", index=False)


def save_project_experience(df: pd.DataFrame, path: str | None = None) -> None:
    # Project Experience 位于 Staff List 工作簿的 Project sheet
    from .data_loader import _find_staff_list_xlsx, _load_staff_workbook, clear_data_cache

    xlsx_path = path or _find_staff_list_xlsx()
    _, sheets = _load_staff_workbook()
    sheets["Project"] = df
    with pd.ExcelWriter(xlsx_path, engine="openpyxl", mode="w") as w:
        for name, frame in sheets.items():
            frame.to_excel(w, sheet_name=name, index=False)
    clear_data_cache()
