"""日历按年延长 / 假日·调休修订（厚 src，供 Admin 页调用）。

- 延长：为 Status=active 员工补目标年**缺失**日骨架（周末 / CN·HK 假日 / CN 调休 + Plan_* 雇佣灰）。
- 完整年代理：日历中已有目标年 **12-31** 任一行 → 禁止再延长，应走修订
  （避免「仅 1 月有数据」却被当成整年已存在）。
- 修订：改 Excel 列出且与当前不一致的日期；另将「当前 holiday 但不在新 *_holiday」改回自然周末/工作日；香港无调休。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

import pandas as pd

from . import config
from .data_loader import (
    clear_data_cache,
    derive_cn_hk,
    load_staff_calendar_fresh,
    load_staff_calendar_range,
    load_staff_list,
    normalize_staff_no,
)
from .data_writer import now_stamp
from .write_gateway import write_staff_calendar, write_staff_calendar_append_rows

TEMPLATE_NAME = "calendar_year_holiday_template.xlsx"
REQUIRED_SHEETS = ("CN_holiday", "CN_workday", "HK_holiday")
# 香港无调休；若旧模板仍带此 sheet 则忽略
OPTIONAL_IGNORE_SHEETS = frozenset({"HK_workday", "_readme"})

_BLOCK_OCC = frozenset({"confirmed", "tentative", "leave", "training"})


def template_path() -> Path:
    return config.INPUT_DIR / TEMPLATE_NAME


def _to_date(v) -> date | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        ts = pd.Timestamp(v)
        if pd.isna(ts):
            return None
        return ts.date()
    except Exception:
        return None


def _norm_occ(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).strip().lower()
    return "" if s in ("nan", "none", "<na>") else s


def _row_calendar_kind(*, occupancy_type=None, day_type=None) -> str:
    """行当前骨架类型：holiday | weekend | workday。"""
    ot = _norm_occ(occupancy_type)
    dt = _norm_occ(day_type)
    if ot == "holiday" or dt == "holiday":
        return "holiday"
    if ot == "weekend" or dt == "weekend":
        return "weekend"
    return "workday"


def _norm_cn_hk(v) -> str:
    s = str(v or "").strip().upper()
    if s in ("HK", "CN"):
        return s
    return derive_cn_hk(v) if v else "CN"


def _iter_year_days(year: int):
    cur = date(year, 1, 1)
    end = date(year, 12, 31)
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


@dataclass
class HolidayPlan:
    year: int
    cn_holiday: set[date] = field(default_factory=set)
    cn_workday: set[date] = field(default_factory=set)
    hk_holiday: set[date] = field(default_factory=set)

    def holidays_for(self, cn_hk: str) -> set[date]:
        return self.hk_holiday if _norm_cn_hk(cn_hk) == "HK" else self.cn_holiday

    def workdays_for(self, cn_hk: str) -> set[date]:
        # 仅内地调休
        return self.cn_workday if _norm_cn_hk(cn_hk) == "CN" else set()


@dataclass
class ExtendPreview:
    year: int
    already_present: bool
    active_staff: int = 0
    cn_staff: int = 0
    hk_staff: int = 0
    days_in_year: int = 365
    new_rows: int = 0
    cn_holiday_n: int = 0
    cn_workday_n: int = 0
    hk_holiday_n: int = 0
    message: str = ""


@dataclass
class PatchHit:
    staff_no: str
    work_date: date
    occupancy_type: str
    opp_code: str = ""
    allocation_pct: str = ""
    occupancy_ref: str = ""


@dataclass
class PatchDateChange:
    """某一天的差异汇总（按人计数）。"""
    work_date: date
    from_kind: str
    to_kind: str
    reason: str  # template | unholiday
    staff_count: int = 0


@dataclass
class PatchPreview:
    year: int
    holiday_days: int = 0
    workday_days: int = 0
    staff_touched: int = 0
    rows_to_force: int = 0
    occupied_hits: list[PatchHit] = field(default_factory=list)
    date_changes: list[PatchDateChange] = field(default_factory=list)
    message: str = ""


def _parse_sheet_dates(wb, sheet: str, year: int) -> tuple[set[date], list[str]]:
    errs: list[str] = []
    if sheet not in wb.sheetnames:
        return set(), [f"缺少 sheet：{sheet}"]
    ws = wb[sheet]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return set(), []
    header = [str(c or "").strip().lower() for c in rows[0]]
    try:
        date_i = header.index("date")
    except ValueError:
        # 无表头则假定第一列
        date_i = 0
        data_rows = rows
    else:
        data_rows = rows[1:]
    out: set[date] = set()
    for ridx, row in enumerate(data_rows, start=2):
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        raw = row[date_i] if date_i < len(row) else None
        d = _to_date(raw)
        if d is None:
            errs.append(f"{sheet}!A{ridx}: 无法解析日期 {raw!r}")
            continue
        if d.year != year:
            errs.append(f"{sheet}!A{ridx}: {d.isoformat()} 不属于目标年 {year}")
            continue
        out.add(d)
    return out, errs


def parse_holiday_workbook(
    source: str | Path | bytes | BinaryIO,
    *,
    year: int,
) -> tuple[HolidayPlan | None, list[str]]:
    """解析模板；失败返回 (None, errors)。香港无调休。"""
    from openpyxl import load_workbook

    errs: list[str] = []
    if year < 2000 or year > 2100:
        return None, [f"目标年无效：{year}"]

    if isinstance(source, (bytes, bytearray)):
        bio = BytesIO(source)
        wb = load_workbook(bio, data_only=True)
    elif hasattr(source, "read"):
        wb = load_workbook(source, data_only=True)
    else:
        path = Path(source)
        if not path.is_file():
            return None, [f"找不到文件：{path}"]
        wb = load_workbook(path, data_only=True)

    missing = [s for s in REQUIRED_SHEETS if s not in wb.sheetnames]
    if missing:
        return None, [f"缺少 sheet：{', '.join(missing)}"]

    cn_h, e1 = _parse_sheet_dates(wb, "CN_holiday", year)
    cn_w, e2 = _parse_sheet_dates(wb, "CN_workday", year)
    hk_h, e3 = _parse_sheet_dates(wb, "HK_holiday", year)
    errs.extend(e1 + e2 + e3)

    both = cn_h & cn_w
    if both:
        sample = ", ".join(sorted(d.isoformat() for d in both)[:5])
        errs.append(f"CN 同一天不可同时在 holiday 与 workday：{sample}")

    if errs:
        return None, errs
    return HolidayPlan(year=year, cn_holiday=cn_h, cn_workday=cn_w, hk_holiday=hk_h), []


def year_end_present(year: int, *, cal: pd.DataFrame | None = None) -> bool:
    """目标年骨架是否视为已完成：是否存在该年 12-31 的任一日历行。"""
    if cal is None and config.DB_BACKEND == "sqlite":
        from .sqlite_store import staff_calendar_year_end_present

        return staff_calendar_year_end_present(int(year))
    frame = cal if cal is not None else _year_calendar_frame(int(year))
    if frame is None or frame.empty or "work_date" not in frame.columns:
        return False
    wd = pd.to_datetime(frame["work_date"], errors="coerce")
    end = pd.Timestamp(date(int(year), 12, 31))
    return bool((wd == end).any())


def year_already_present(year: int, *, cal: pd.DataFrame | None = None) -> bool:
    """兼容旧名：等同 year_end_present（以 12-31 判定，非「任意一天」）。"""
    return year_end_present(year, cal=cal)


def _year_calendar_frame(year: int) -> pd.DataFrame:
    """目标年日历切片（sqlite 直查；excel 走 fresh 再滤）。"""
    y = int(year)
    return load_staff_calendar_range(date(y, 1, 1), date(y, 12, 31))


def _existing_staff_day_keys(
    cal: pd.DataFrame | None,
    year: int,
) -> set[tuple[str, date]]:
    """目标年内已有的 (StaffNo, work_date) 键，供延长时跳过。"""
    if cal is None or cal.empty or "work_date" not in cal.columns:
        return set()
    wd = pd.to_datetime(cal["work_date"], errors="coerce")
    mask = wd.dt.year == int(year)
    if not mask.any():
        return set()
    sub = cal.loc[mask]
    sno = sub["StaffNo"].map(normalize_staff_no)
    days = pd.to_datetime(sub["work_date"], errors="coerce").dt.date
    out: set[tuple[str, date]] = set()
    for sn, d in zip(sno.tolist(), days.tolist()):
        if sn and d is not None and not (isinstance(d, float) and pd.isna(d)):
            out.add((str(sn), d if isinstance(d, date) else pd.Timestamp(d).date()))
    return out


def _active_staff_frame(staff: pd.DataFrame | None = None) -> pd.DataFrame:
    pl = staff if staff is not None else load_staff_list()
    if pl is None or pl.empty:
        return pd.DataFrame()
    out = pl[pl["Status"].astype(str).str.strip().str.lower() == "active"].copy()
    if out.empty:
        return out
    out["_sn"] = out["StaffNo"].map(normalize_staff_no)
    out = out[out["_sn"].astype(bool)]
    if "CN_HK" not in out.columns:
        out["CN_HK"] = out.get("Location", pd.Series(dtype=str)).map(derive_cn_hk)
    else:
        out["CN_HK"] = out["CN_HK"].map(_norm_cn_hk)
        miss = out["CN_HK"].isin(["", "NAN", "NONE"])
        if miss.any():
            out.loc[miss, "CN_HK"] = out.loc[miss, "Location"].map(derive_cn_hk)
    return out


def _day_kind(d: date, plan: HolidayPlan, cn_hk: str) -> str:
    """返回 holiday | weekend | workday。"""
    hol = plan.holidays_for(cn_hk)
    wkd = plan.workdays_for(cn_hk)
    if d in hol:
        return "holiday"
    if d in wkd:
        return "workday"
    if d.weekday() >= 5:
        return "weekend"
    return "workday"


def _row_skeleton(
    *,
    staff_name: str,
    staff_no: str,
    day: date,
    stamp: str,
    office: str,
    kind: str,
    emp_ref: str = "",
) -> dict:
    if emp_ref:
        return {
            "staff_name": staff_name,
            "StaffNo": staff_no,
            "work_date": pd.Timestamp(day),
            "day_type": "weekend",
            "occupancy_type": "weekend",
            "occupancy_ref": emp_ref,
            "Opp_code": None,
            "allocation_pct": None,
            "is_bookable": False,
            "last_updated": stamp,
            "office": office or None,
        }
    if kind == "holiday":
        return {
            "staff_name": staff_name,
            "StaffNo": staff_no,
            "work_date": pd.Timestamp(day),
            "day_type": "holiday",
            "occupancy_type": "holiday",
            "occupancy_ref": None,
            "Opp_code": None,
            "allocation_pct": None,
            "is_bookable": False,
            "last_updated": stamp,
            "office": office or None,
        }
    if kind == "weekend":
        return {
            "staff_name": staff_name,
            "StaffNo": staff_no,
            "work_date": pd.Timestamp(day),
            "day_type": "weekend",
            "occupancy_type": "weekend",
            "occupancy_ref": None,
            "Opp_code": None,
            "allocation_pct": None,
            "is_bookable": False,
            "last_updated": stamp,
            "office": office or None,
        }
    return {
        "staff_name": staff_name,
        "StaffNo": staff_no,
        "work_date": pd.Timestamp(day),
        "day_type": "workday",
        "occupancy_type": None,
        "occupancy_ref": None,
        "Opp_code": None,
        "allocation_pct": None,
        "is_bookable": True,
        "last_updated": stamp,
        "office": office or None,
    }


def _build_extend_rows(
    plan: HolidayPlan,
    active: pd.DataFrame,
    stamp: str,
    *,
    existing: set[tuple[str, date]] | None = None,
) -> list[dict]:
    """生成延长行；跳过已有 (StaffNo, work_date)，避免半截年重复写入。"""
    skip = existing or set()
    rows: list[dict] = []
    for _, r in active.iterrows():
        sn = str(r["_sn"])
        name = str(r.get("Staff") or sn).strip()
        office = str(r.get("Location") or "").strip()
        cn_hk = _norm_cn_hk(r.get("CN_HK"))
        join_d = _to_date(r.get("Plan_join_date"))
        leave_d = _to_date(r.get("Plan_leave_date"))
        for d in _iter_year_days(plan.year):
            if (sn, d) in skip:
                continue
            kind = _day_kind(d, plan, cn_hk)
            emp = ""
            if join_d is not None and d < join_d:
                if kind in ("holiday", "weekend"):
                    emp = ""
                else:
                    emp = "pre_join"
                    kind = "weekend"
            elif leave_d is not None and d >= leave_d:
                if kind in ("holiday", "weekend"):
                    emp = ""
                else:
                    emp = "post_leave"
                    kind = "weekend"
            rows.append(
                _row_skeleton(
                    staff_name=name,
                    staff_no=sn,
                    day=d,
                    stamp=stamp,
                    office=office,
                    kind=kind,
                    emp_ref=emp,
                )
            )
    return rows


def preview_extend(plan: HolidayPlan, *, cal: pd.DataFrame | None = None) -> ExtendPreview:
    # 以 12-31 判定「年骨架已完成」；仅有年初数据仍可延长补齐
    present = year_end_present(plan.year, cal=cal)
    frame = cal if cal is not None else (
        pd.DataFrame() if present else _year_calendar_frame(plan.year)
    )
    active = _active_staff_frame()
    days = 366 if (plan.year % 4 == 0 and (plan.year % 100 != 0 or plan.year % 400 == 0)) else 365
    existing = set() if present else _existing_staff_day_keys(frame, plan.year)
    if present or active.empty:
        new_n = 0
    else:
        new_n = len(_build_extend_rows(plan, active, stamp="preview", existing=existing))
    prev = ExtendPreview(
        year=plan.year,
        already_present=present,
        active_staff=len(active),
        cn_staff=int((active["CN_HK"] == "CN").sum()) if not active.empty else 0,
        hk_staff=int((active["CN_HK"] == "HK").sum()) if not active.empty else 0,
        days_in_year=days,
        new_rows=new_n,
        cn_holiday_n=len(plan.cn_holiday),
        cn_workday_n=len(plan.cn_workday),
        hk_holiday_n=len(plan.hk_holiday),
    )
    if present:
        prev.message = (
            f"{plan.year}-12-31 已在日历中，视为该年骨架已完成，禁止再次延长。"
            "请使用「修订假日/调休」。"
        )
    elif active.empty:
        prev.message = "无 active 员工，无需延长。"
        prev.new_rows = 0
    elif new_n <= 0:
        prev.message = (
            f"{plan.year} 年 active 员工日期已齐全（无缺失行），无需延长。"
            "若只需改假日/调休，请确认 12-31 已存在后走修订。"
        )
    else:
        skipped = len(existing)
        skip_bit = f"（跳过已有 {skipped} 人日）" if skipped else ""
        prev.message = (
            f"将为 {prev.active_staff} 名 active（CN {prev.cn_staff} / HK {prev.hk_staff}）"
            f"补齐 {plan.year} 缺失约 {prev.new_rows} 行{skip_bit}。"
        )
    return prev


def extend_calendar_year(
    plan: HolidayPlan,
    *,
    commit: bool = True,
    operator: str = "",
    role: str = "admin",
) -> tuple[bool, str, ExtendPreview]:
    """延长目标年（仅追加缺失人日）。commit=False 时只预览不写库。

    写库走 append（事务内重读后再 INSERT），不整表覆盖，避免覆盖并发预订。
    """
    clear_data_cache()
    cal = load_staff_calendar_fresh()
    prev = preview_extend(plan, cal=cal)
    if prev.already_present:
        return False, prev.message, prev
    if prev.active_staff <= 0:
        return False, prev.message, prev
    if prev.new_rows <= 0:
        return False, prev.message, prev

    active = _active_staff_frame()
    existing = _existing_staff_day_keys(cal, plan.year)
    stamp = now_stamp()
    new_rows = _build_extend_rows(plan, active, stamp, existing=existing)
    if not new_rows:
        return False, f"{plan.year} 无缺失行可写。", prev
    if not commit:
        return True, f"[dry-run] {prev.message}", prev

    add = pd.DataFrame(new_rows)
    n_written = write_staff_calendar_append_rows(
        add,
        action_type="calendar_year_extend",
        source="ui",
        operator=operator or "",
        role=role or "admin",
        summary=(
            f"延长日历 {plan.year}：active={prev.active_staff} "
            f"CN假={prev.cn_holiday_n} CN调休={prev.cn_workday_n} HK假={prev.hk_holiday_n} "
            f"候选新行={len(new_rows)}（事务内去重后实写）"
            + (f" · op={operator}/{role}" if operator else "")
        ),
        level="P1",
        flags=f"year={plan.year};missing_only=1;append=1",
    )
    clear_data_cache()
    if n_written <= 0:
        return True, f"{plan.year} 年缺失行在写入前已被补齐，未覆盖其它占用。", prev
    return True, f"已延长 {plan.year} 年日历（追加 {n_written} 行）。", prev


def _force_row_values(kind: str, stamp: str) -> dict:
    if kind == "holiday":
        return {
            "day_type": "holiday",
            "occupancy_type": "holiday",
            "occupancy_ref": None,
            "Opp_code": None,
            "allocation_pct": None,
            "is_bookable": False,
            "last_updated": stamp,
        }
    if kind == "weekend":
        return {
            "day_type": "weekend",
            "occupancy_type": "weekend",
            "occupancy_ref": None,
            "Opp_code": None,
            "allocation_pct": None,
            "is_bookable": False,
            "last_updated": stamp,
        }
    # 调休 / 普通工作日 → 可订
    return {
        "day_type": "workday",
        "occupancy_type": None,
        "occupancy_ref": None,
        "Opp_code": None,
        "allocation_pct": None,
        "is_bookable": True,
        "last_updated": stamp,
    }


def _want_kind(d: date, region: str, plan: HolidayPlan) -> str | None:
    """模板对该日的目标类型；不在表中则 None。"""
    if region == "CN":
        if d in plan.cn_holiday:
            return "holiday"
        if d in plan.cn_workday:
            return "workday"
    elif region == "HK":
        if d in plan.hk_holiday:
            return "holiday"
    return None


def _region_holiday_set(plan: HolidayPlan, region: str) -> set[date]:
    return plan.hk_holiday if region == "HK" else plan.cn_holiday


def _resolve_patch_target(
    d: date, region: str, plan: HolidayPlan, cur_kind: str,
) -> str | None:
    """应写成的类型；None=不动。

    1) 模板列出的假日/调休 → 目标类型
    2) 当前是 holiday 但不在该区域新 *_holiday → 周末或普通 workday
    """
    listed = _want_kind(d, region, plan)
    if listed is not None:
        return listed
    if cur_kind == "holiday" and d not in _region_holiday_set(plan, region):
        return "weekend" if d.weekday() >= 5 else "workday"
    return None


def preview_patch(plan: HolidayPlan, *, cal: pd.DataFrame | None = None) -> PatchPreview:
    """统计需改行：模板不一致 + 撤销已不在新假日表中的 holiday。"""
    frame = cal if cal is not None else _year_calendar_frame(plan.year)
    active = _active_staff_frame()
    prev = PatchPreview(
        year=plan.year,
        holiday_days=len(plan.cn_holiday) + len(plan.hk_holiday),
        workday_days=len(plan.cn_workday),
    )
    if active.empty:
        prev.message = "无 active 员工。"
        return prev
    if frame is None or frame.empty:
        prev.message = "Staff Calendar 为空，请先延长该年。"
        return prev

    sn_to_region = {str(r["_sn"]): _norm_cn_hk(r.get("CN_HK")) for _, r in active.iterrows()}
    active_nos = set(sn_to_region)
    wd = pd.to_datetime(frame["work_date"], errors="coerce")
    in_year = wd.dt.year == plan.year
    sub = frame.loc[in_year].copy()
    if sub.empty:
        prev.message = f"{plan.year} 年尚无日历行，请先「延长」再修订。"
        return prev

    sub["sn"] = sub["StaffNo"].map(normalize_staff_no)
    sub = sub[sub["sn"].isin(active_nos)]
    sub["d"] = pd.to_datetime(sub["work_date"], errors="coerce").dt.date

    hits: list[PatchHit] = []
    touch_staff: set[str] = set()
    force_n = 0
    listed_n = 0
    unholiday_n = 0
    has_opp = "Opp_code" in sub.columns
    # (date, from, to, reason) → staff count
    date_agg: dict[tuple[date, str, str, str], int] = {}

    for r in sub.itertuples(index=False):
        sn = str(r.sn or "")
        d = r.d
        if not sn or d is None:
            continue
        region = sn_to_region.get(sn, "CN")
        cur = _row_calendar_kind(
            occupancy_type=getattr(r, "occupancy_type", None),
            day_type=getattr(r, "day_type", None),
        )
        listed = _want_kind(d, region, plan)
        if listed is not None:
            listed_n += 1
        want = _resolve_patch_target(d, region, plan, cur)
        if not want or cur == want:
            continue
        reason = "unholiday" if listed is None and cur == "holiday" else "template"
        if reason == "unholiday":
            unholiday_n += 1
        touch_staff.add(sn)
        force_n += 1
        key = (d, cur, want, reason)
        date_agg[key] = date_agg.get(key, 0) + 1
        ot = _norm_occ(getattr(r, "occupancy_type", None))
        if ot in _BLOCK_OCC:
            opp = getattr(r, "Opp_code", None) if has_opp else None
            opp_s = "" if opp is None or (isinstance(opp, float) and pd.isna(opp)) else str(opp).strip()
            pct_raw = getattr(r, "allocation_pct", None)
            if pct_raw is None or (isinstance(pct_raw, float) and pd.isna(pct_raw)):
                pct_s = ""
            else:
                pct_s = str(pct_raw).strip()
            ref_raw = getattr(r, "occupancy_ref", None) if "occupancy_ref" in sub.columns else None
            if ref_raw is None or (isinstance(ref_raw, float) and pd.isna(ref_raw)):
                ref_s = ""
            else:
                ref_s = str(ref_raw).strip()
            hits.append(
                PatchHit(
                    staff_no=sn,
                    work_date=d,
                    occupancy_type=ot,
                    opp_code=opp_s,
                    allocation_pct=pct_s,
                    occupancy_ref=ref_s,
                )
            )

    prev.staff_touched = len(touch_staff)
    prev.rows_to_force = force_n
    prev.occupied_hits = hits
    prev.date_changes = [
        PatchDateChange(
            work_date=d,
            from_kind=fk,
            to_kind=tk,
            reason=reason,
            staff_count=n,
        )
        for (d, fk, tk, reason), n in sorted(date_agg.items(), key=lambda x: x[0][0])
    ]
    if force_n <= 0:
        prev.message = (
            f"模板命中 {listed_n} 行且无待撤销假日，与当前日历一致，无需修订。"
            if listed_n
            else "无需修订（无模板差异，也无待撤销的假日）。"
        )
    else:
        prev.message = (
            f"将修改 {force_n} 行（{len(touch_staff)} 人 · {len(prev.date_changes)} 个日期；"
            f"其中撤销假日 {unholiday_n} 行；"
            f"原有项目/NPT 占用 {len(hits)} 行将被清空）。"
        )
    return prev


# 单笔占用指纹：(StaffNo, 日, occ, Opp, 占用%, ref) — 同人同日多笔须可区分
OccupiedHitKey = tuple[str, str, str, str, str, str]


def occupied_hit_keys(hits: list[PatchHit] | None) -> frozenset[OccupiedHitKey]:
    """占用指纹：区分同一人日上的每笔项目/NPT 占用。"""
    out: set[OccupiedHitKey] = set()
    for h in hits or []:
        sn = normalize_staff_no(getattr(h, "staff_no", None))
        d = getattr(h, "work_date", None)
        if not sn or d is None:
            continue
        iso = d.isoformat() if hasattr(d, "isoformat") else str(d).strip()[:10]
        if not iso:
            continue
        ot = str(getattr(h, "occupancy_type", None) or "").strip().lower()
        opp = str(getattr(h, "opp_code", None) or "").strip()
        pct = str(getattr(h, "allocation_pct", None) or "").strip()
        ref = str(getattr(h, "occupancy_ref", None) or "").strip()
        out.add((str(sn), iso, ot, opp, pct, ref))
    return frozenset(out)


class _PatchOccupiedChanged(Exception):
    """事务内发现未确认的新增占用，中止修订。"""

    def __init__(self, message: str, prev: PatchPreview):
        super().__init__(message)
        self.message = message
        self.prev = prev


def patch_holidays_force(
    plan: HolidayPlan,
    *,
    commit: bool = True,
    operator: str = "",
    role: str = "admin",
    expected_occupied_keys: frozenset[OccupiedHitKey] | None = None,
) -> tuple[bool, str, PatchPreview]:
    """修订假日/调休：模板差异 + 撤销已不在新假日表中的 holiday。

    sqlite：事务内重读后只增量写变更人日，不整表覆盖（避免盖掉并发预订）。
    若写前发现「将被清空的占用」超出管理员已确认集合，则中止并要求重新预览确认。
    """
    clear_data_cache()
    cal = load_staff_calendar_fresh()
    prev = preview_patch(plan, cal=cal)
    if prev.rows_to_force <= 0 and "尚无日历行" in (prev.message or ""):
        return False, prev.message, prev
    if prev.rows_to_force <= 0:
        return False, prev.message or "没有需要修订的日期行。", prev

    if not commit:
        return True, f"[dry-run] {prev.message}", prev

    # 已确认集合：UI 传入优先；否则以本次函数入口预览为准
    confirmed_occ = (
        frozenset(expected_occupied_keys)
        if expected_occupied_keys is not None
        else occupied_hit_keys(prev.occupied_hits)
    )

    if config.DB_BACKEND == "sqlite":
        from .db import write_transaction
        from .sqlite_store import (
            load_staff_calendar_df,
            replace_staff_calendar_day_keys,
            to_iso_date,
        )
        from .write_gateway import append_operation_log

        try:
            with write_transaction() as conn:
                cal = load_staff_calendar_df(conn=conn)
                live_prev = preview_patch(plan, cal=cal)
                live_occ = occupied_hit_keys(live_prev.occupied_hits)
                extra = live_occ - confirmed_occ
                if extra:
                    raise _PatchOccupiedChanged(
                        (
                            f"修订中止：确认后出现 {len(extra)} 条新的项目/NPT 占用"
                            f"（示例 {sorted(extra)[:3]}）。"
                            "请重新解析/预览并确认后再执行，以免清空并发预订。"
                        ),
                        live_prev,
                    )
                active = _active_staff_frame()
                sn_to_region = {
                    str(r["_sn"]): _norm_cn_hk(r.get("CN_HK")) for _, r in active.iterrows()
                }
                stamp = now_stamp()
                wd = pd.to_datetime(cal["work_date"], errors="coerce")
                idxs = cal.index[wd.dt.year == plan.year]
                keys: list[tuple[str, str]] = []
                changed = 0
                for i in idxs:
                    sn = normalize_staff_no(cal.at[i, "StaffNo"])
                    if not sn or sn not in sn_to_region:
                        continue
                    d = _to_date(cal.at[i, "work_date"])
                    if d is None:
                        continue
                    region = sn_to_region[sn]
                    cur = _row_calendar_kind(
                        occupancy_type=cal.at[i, "occupancy_type"] if "occupancy_type" in cal.columns else None,
                        day_type=cal.at[i, "day_type"] if "day_type" in cal.columns else None,
                    )
                    want = _resolve_patch_target(d, region, plan, cur)
                    if not want or cur == want:
                        continue
                    vals = _force_row_values(want, stamp)
                    for k, v in vals.items():
                        cal.at[i, k] = v
                    iso = to_iso_date(d)
                    if iso:
                        keys.append((sn, iso))
                    changed += 1
                summary = (
                    f"修订 {plan.year} 假日/调休："
                    f"清空占用 {len(live_occ)} 行"
                    + (f" · op={operator}/{role}" if operator else "")
                )
                if keys:
                    seen: set[tuple[str, str]] = set()
                    uniq: list[tuple[str, str]] = []
                    for k in keys:
                        if k not in seen:
                            seen.add(k)
                            uniq.append(k)
                    replace_staff_calendar_day_keys(cal, uniq, conn=conn)
                append_operation_log(
                    operator=operator or "",
                    role=role or "admin",
                    source="ui",
                    action_type="calendar_holiday_patch",
                    target_table="staff_calendar",
                    summary=f"{summary} · 改 {changed} 行（增量）",
                    level="P1",
                    flags=f"year={plan.year};diff_only=1;unholiday=1;incr=1",
                    before_snapshot={"occupied_hits": len(live_occ)},
                    after_snapshot={"rows_changed": changed},
                    conn=conn,
                )
        except _PatchOccupiedChanged as e:
            clear_data_cache()
            return False, e.message, e.prev
        clear_data_cache()
        return True, f"已修订 {plan.year}：修改 {changed} 行。", live_prev

    # excel：写前再预览一次占用集合
    live_prev = preview_patch(plan, cal=cal)
    live_occ = occupied_hit_keys(live_prev.occupied_hits)
    extra = live_occ - confirmed_occ
    if extra:
        return False, (
            f"修订中止：确认后出现 {len(extra)} 条新的项目/NPT 占用。"
            "请重新解析/预览并确认后再执行。"
        ), live_prev

    active = _active_staff_frame()
    sn_to_region = {str(r["_sn"]): _norm_cn_hk(r.get("CN_HK")) for _, r in active.iterrows()}
    stamp = now_stamp()
    wd = pd.to_datetime(cal["work_date"], errors="coerce")
    idxs = cal.index[wd.dt.year == plan.year]
    changed = 0
    for i in idxs:
        sn = normalize_staff_no(cal.at[i, "StaffNo"])
        if not sn or sn not in sn_to_region:
            continue
        d = _to_date(cal.at[i, "work_date"])
        if d is None:
            continue
        region = sn_to_region[sn]
        cur = _row_calendar_kind(
            occupancy_type=cal.at[i, "occupancy_type"] if "occupancy_type" in cal.columns else None,
            day_type=cal.at[i, "day_type"] if "day_type" in cal.columns else None,
        )
        want = _resolve_patch_target(d, region, plan, cur)
        if not want or cur == want:
            continue
        vals = _force_row_values(want, stamp)
        for k, v in vals.items():
            cal.at[i, k] = v
        changed += 1

    summary = (
        f"修订 {plan.year} 假日/调休："
        f"清空占用 {len(live_occ)} 行"
        + (f" · op={operator}/{role}" if operator else "")
    )
    write_staff_calendar(
        cal,
        action_type="calendar_holiday_patch",
        source="ui",
        staff_no="",
        summary=f"{summary} · 改 {changed} 行",
        level="P1",
        flags=f"year={plan.year};diff_only=1;unholiday=1",
        before_snapshot={"occupied_hits": len(live_occ)},
        after_snapshot={"rows_changed": changed},
        operator=operator or "",
        role=role or "admin",
    )
    clear_data_cache()
    return True, f"已修订 {plan.year}：修改 {changed} 行。", live_prev
