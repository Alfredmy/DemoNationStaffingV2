"""双轨产能：

- 真实占用：confirmed / leave / training，以及 **EM 的 tentative**（按 % 实扣）
- Member tentative：不扣真实产能，仅检查剩余门槛 + 同日条数上限
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Iterable, Optional

import pandas as pd

from . import config
from .budget import to_date
from .data_loader import load_staff_calendar
from .write_gateway import append_operation_log


def _em_map():
    from .visibility import em_staff_by_opp
    return em_staff_by_opp()


def _is_em_row(staff_no: str, opp_code, *, em_map: dict | None) -> bool:
    from .visibility import is_staff_em_of_opp
    return is_staff_em_of_opp(staff_no, opp_code, em_map=em_map)


def _as_date(d) -> date | None:
    return to_date(d)


def _norm_occ(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "<na>") else s


def _norm_pct(v, *, default: float = 100.0) -> float:
    """归一化占用比例；缺失时对真实产能行默认 100（保守，避免漏计）。"""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return float(default)
    try:
        if pd.isna(v):
            return float(default)
    except (TypeError, ValueError):
        pass
    try:
        p = float(v)
    except (TypeError, ValueError):
        return float(default)
    return p if p in (50.0, 100.0) else (100.0 if p > 50 else 50.0)


def iter_workdays(start, end, holidays: Optional[set] = None) -> list[date]:
    s, e = _as_date(start), _as_date(end)
    if not s or not e or e < s:
        return []
    holidays = holidays or set()
    out: list[date] = []
    cur = s
    while cur <= e:
        if cur.weekday() < 5 and cur not in holidays:
            out.append(cur)
        cur += timedelta(days=1)
    return out


def _day_slice(cal: pd.DataFrame, staff_no: str, day: date) -> pd.DataFrame:
    ts = pd.Timestamp(day)
    return cal[(cal["StaffNo"].astype(str) == str(staff_no)) & (cal["work_date"] == ts)]


def used_real_pct(
    cal: pd.DataFrame,
    staff_no: str,
    day: date,
    *,
    em_map: dict | None = None,
) -> float:
    """当日真实占用 %：confirmed+leave+training，外加该人作为 EM 的 tentative。"""
    sub = _day_slice(cal, staff_no, day)
    if sub.empty:
        return 0.0
    mmap = em_map if em_map is not None else _em_map()
    total = 0.0
    for _, r in sub.iterrows():
        ot = _norm_occ(r.get("occupancy_type"))
        if ot in config.REAL_CAPACITY_TYPES:
            total += _norm_pct(r.get("allocation_pct"), default=100.0)
        elif ot == "tentative" and _is_em_row(staff_no, r.get("Opp_code"), em_map=mmap):
            total += _norm_pct(r.get("allocation_pct"), default=100.0)
    return total


def count_tentative(
    cal: pd.DataFrame,
    staff_no: str,
    day: date,
    *,
    member_only: bool = False,
    em_map: dict | None = None,
) -> int:
    """当日 tentative 条数。member_only=True 时不计 EM 的 tentative（EM 已计入真实产能）。"""
    sub = _day_slice(cal, staff_no, day)
    if sub.empty:
        return 0
    mmap = em_map if em_map is not None else (_em_map() if member_only else None)
    n = 0
    for _, r in sub.iterrows():
        if _norm_occ(r.get("occupancy_type")) != "tentative":
            continue
        if member_only and _is_em_row(staff_no, r.get("Opp_code"), em_map=mmap):
            continue
        n += 1
    return n


def is_hard_blocked(cal: pd.DataFrame, staff_no: str, day: date) -> bool:
    """weekend / holiday 整日不可订。"""
    if day.weekday() >= 5:
        return True
    sub = _day_slice(cal, staff_no, day)
    for _, r in sub.iterrows():
        ot = _norm_occ(r.get("occupancy_type"))
        dt = _norm_occ(r.get("day_type"))
        if ot in ("weekend", "holiday") or dt in ("weekend", "holiday"):
            return True
    return False


@dataclass
class CapacityResult:
    ok: bool
    failed_dates: list[date] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def check_capacity(
    staff_no: str,
    start,
    end,
    occupancy_type: str,
    required_pct: float | int,
    *,
    cal: Optional[pd.DataFrame] = None,
    holidays: Optional[set] = None,
    exclude_opp: str | None = None,
) -> CapacityResult:
    """区间内每个工作日可订性。

    exclude_opp: 修改本项目时，当日同 Opp 的旧占用不计入（即将被替换）。
    """
    frame = cal if cal is not None else load_staff_calendar()
    occ = _norm_occ(occupancy_type)
    need = _norm_pct(required_pct)
    if need not in (50.0, 100.0):
        need = 100.0
    failed: list[date] = []
    reasons: list[str] = []
    em_map = _em_map()

    # 循环外一次性去掉本 Opp 旧项目占用（等价于按日 exclude，避免每天全表 .copy）
    day_cal = frame
    if exclude_opp is not None:
        sn = str(staff_no)
        excl = str(exclude_opp)

        def _opp_str(x) -> str:
            if x is None or (isinstance(x, float) and pd.isna(x)):
                return ""
            try:
                if pd.isna(x):
                    return ""
            except (TypeError, ValueError):
                pass
            return str(x)

        day_cal = frame[
            ~(
                (frame["StaffNo"].astype(str) == sn)
                & (frame["Opp_code"].map(_opp_str) == excl)
                & (frame["occupancy_type"].map(_norm_occ).isin(list(config.PROJECT_OCCUPANCY_TYPES)))
            )
        ]

    for d in iter_workdays(start, end, holidays):
        if is_hard_blocked(day_cal, staff_no, d):
            failed.append(d)
            reasons.append(f"{d.isoformat()}: weekend/holiday")
            continue

        used = used_real_pct(day_cal, staff_no, d, em_map=em_map)
        remain = 100.0 - used

        if occ in ("confirmed", "leave", "training"):
            if remain < need:
                failed.append(d)
                hint = day_occupancy_hint(day_cal, staff_no, d, em_map=em_map)
                base = f"{d.isoformat()}: 真实产能不足 remain={remain} need={need}"
                reasons.append(f"{base}；{hint}" if hint else base)
        elif occ == "tentative":
            if remain < need:
                failed.append(d)
                hint = day_occupancy_hint(day_cal, staff_no, d, em_map=em_map)
                base = f"{d.isoformat()}: tentative 门槛不足 remain={remain} need={need}"
                reasons.append(f"{base}；{hint}" if hint else base)
            elif count_tentative(
                day_cal, staff_no, d, member_only=True, em_map=em_map,
            ) >= config.MAX_TENTATIVE_PER_DAY:
                # 条数上限只计 Member tentative（EM tentative 已按 % 实扣）
                failed.append(d)
                hint = day_occupancy_hint(
                    day_cal, staff_no, d, occupancy_filter=("tentative",),
                )
                base = f"{d.isoformat()}: tentative 条数已满"
                reasons.append(f"{base}；{hint}" if hint else base)
        else:
            failed.append(d)
            reasons.append(f"{d.isoformat()}: 未知 occupancy_type={occ}")

    return CapacityResult(ok=not failed, failed_dates=failed, reasons=reasons)


def _staff_display(staff_no: str, cal: pd.DataFrame) -> str:
    """姓名(工号)；姓名优先取日历 staff_name，再退回 Staff List。"""
    no = str(staff_no)
    hit = cal[cal["StaffNo"].astype(str) == no]
    name = ""
    if not hit.empty and "staff_name" in hit.columns:
        raw = hit.iloc[0].get("staff_name")
        if raw is not None and not (isinstance(raw, float) and pd.isna(raw)):
            s = str(raw).strip()
            if s and s.lower() not in ("nan", "none"):
                name = s
    if not name:
        try:
            from .data_loader import load_staff_list
            staff = load_staff_list()
            row = staff[staff["StaffNo"].astype(str) == no]
            if not row.empty:
                name = str(row.iloc[0].get("Staff") or "").strip()
        except Exception:
            pass
    return f"{name}({no})" if name else no


def _opp_str(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "<na>") else s


def _project_partner_hint(opp: str) -> str:
    """从 Project List 取项目名 + EP/EM，便于沟通占用方。"""
    if not opp:
        return ""
    try:
        from .data_loader import load_project_list, normalize_opp_code
        pl = load_project_list()
        hit = pl[pl["Opp_code"].map(normalize_opp_code).astype(str) == str(opp)]
        if hit.empty:
            return ""
        r = hit.iloc[0]
        name = _opp_str(r.get("Engagement_Name"))
        ep = _opp_str(r.get("EP"))
        em = _opp_str(r.get("EM"))
        bits: list[str] = []
        if name:
            bits.append(f"「{name}」")
        who_parts = []
        if ep:
            who_parts.append(f"EP {ep}")
        if em:
            who_parts.append(f"EM {em}")
        if who_parts:
            bits.append(" / ".join(who_parts))
        return " · ".join(bits)
    except Exception:
        return ""


def day_occupancy_hint(
    cal: pd.DataFrame,
    staff_no: str,
    day: date,
    *,
    occupancy_filter: Optional[Iterable[str]] = None,
    em_map: dict | None = None,
) -> str:
    """当日占用摘要：Opp / 项目名 / EP·EM / 类型·%，供产能不足提示沟通用。

    默认过滤器下，另附带「该人作为 EM 的 tentative」（与 used_real_pct 一致）。
    """
    sub = _day_slice(cal, staff_no, day)
    if sub.empty:
        return ""
    use_default = occupancy_filter is None
    want = {str(x).lower() for x in (occupancy_filter or config.REAL_CAPACITY_TYPES)}
    mmap = em_map if em_map is not None else (_em_map() if use_default else None)
    parts: list[str] = []
    seen: set[str] = set()
    for _, r in sub.iterrows():
        ot = _norm_occ(r.get("occupancy_type"))
        if ot in want:
            pass
        elif use_default and ot == "tentative" and _is_em_row(staff_no, r.get("Opp_code"), em_map=mmap):
            pass
        else:
            continue
        pct = _norm_pct(r.get("allocation_pct"), default=100.0)
        opp = _opp_str(r.get("Opp_code"))
        ref = _opp_str(r.get("occupancy_ref"))
        key = f"{opp}|{ot}|{pct}|{ref}"
        if key in seen:
            continue
        seen.add(key)
        if opp:
            chunk = f"Opp {opp}"
            extra = _project_partner_hint(opp)
            if extra:
                chunk += f" {extra}"
            elif ref:
                chunk += f"「{ref}」"
            chunk += f" · {ot} {pct:.0f}%"
        else:
            label = ref or ot
            chunk = f"{label} · {ot} {pct:.0f}%"
        parts.append(chunk)
    if not parts:
        return ""
    return "占用：" + "；".join(parts)


def recheck_tentative_after_shrink(
    staff_no: str,
    start,
    end,
    *,
    cal: Optional[pd.DataFrame] = None,
    holidays: Optional[set] = None,
) -> list[dict]:
    """leave/training 写入后：复检受影响日上的 tentative。不通过只告警，不移除。

    返回告警明细列表；并 append P0 operation_log（flags=capacity_warning）。
    """
    frame = cal if cal is not None else load_staff_calendar()
    person = _staff_display(staff_no, frame)
    em_map = _em_map()
    warnings: list[dict] = []
    for d in iter_workdays(start, end, holidays):
        sub = _day_slice(frame, staff_no, d)
        used = used_real_pct(frame, staff_no, d, em_map=em_map)
        for _, r in sub.iterrows():
            if _norm_occ(r.get("occupancy_type")) != "tentative":
                continue
            need = _norm_pct(r.get("allocation_pct")) or 100.0
            # EM tentative 已计入 used：回加自身 % 再比门槛；Member tentative 不在 used 内
            is_em = _is_em_row(staff_no, r.get("Opp_code"), em_map=em_map)
            avail = (100.0 - used) + (need if is_em else 0.0)
            if avail < need:
                opp = r.get("Opp_code")
                opp_s = "" if opp is None or (isinstance(opp, float) and pd.isna(opp)) else str(opp)
                ref = _norm_occ(r.get("occupancy_ref"))
                remain_show = 100.0 - used
                item = {
                    "staff_no": str(staff_no),
                    "staff_name": person,
                    "work_date": d.isoformat(),
                    "opp_code": opp_s,
                    "required_pct": need,
                    "remain": remain_show,
                    "ref": ref,
                }
                warnings.append(item)
                ref_bit = f" · {ref}" if ref else ""
                append_operation_log(
                    operator="system",
                    role="system",
                    source="auto",
                    action_type="capacity_warning",
                    opp_code=opp_s,
                    staff_no=str(staff_no),
                    target_table="staff_calendar",
                    target_key=f"{staff_no}|{d.isoformat()}|{opp_s}",
                    summary=(
                        f"产能告警 · {person} · {d.strftime('%Y/%m/%d')} · {opp_s}{ref_bit} "
                        f"· remain={remain_show:.0f} < need={need:.0f}"
                    ),
                    flags="capacity_warning",
                    level="P0",
                )
    return warnings
