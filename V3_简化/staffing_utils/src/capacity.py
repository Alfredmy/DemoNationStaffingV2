"""双轨产能：

- 真实占用：confirmed / leave / training，以及 **EM 的 tentative**（按 % 实扣）
- Member tentative：不扣真实产能，仅检查剩余门槛 + 同日条数上限
- EM 验产能（for_em=True）：只验真实剩余，不跑 Member tentative 条数
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Iterable, Optional

import pandas as pd

from . import config
from .budget import to_date
from .data_loader import load_staff_calendar, load_staff_list, normalize_staff_no
from .write_gateway import append_operation_log

# 与 staff_roster 同步日历时写入的雇佣灰标记；产能上要「失败」而非当周末跳过
_EMP_REFS = frozenset({"pre_join", "post_leave"})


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
    """自然周一–周五，再减 holidays（预算/全局假日集合用）。

    不含调休（自然周末变 workday）。按人日历含调休请用
    ``iter_staff_workdays`` / ``check_capacity(..., holidays=None)``。
    """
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


def iter_date_range(start, end) -> list[date]:
    """闭区间每一天（含周末），供按人日历再筛。"""
    s, e = _as_date(start), _as_date(end)
    if not s or not e or e < s:
        return []
    out: list[date] = []
    cur = s
    while cur <= e:
        out.append(cur)
        cur += timedelta(days=1)
    return out


def _staff_mask(cal: pd.DataFrame, staff_no: str) -> pd.Series:
    return cal["StaffNo"].astype(str) == str(staff_no)


def _staff_frame(
    cal: pd.DataFrame,
    staff_no: str,
    start=None,
    end=None,
) -> pd.DataFrame:
    """一次筛出该人（可选日期闭区间），避免按日全表扫描。"""
    m = _staff_mask(cal, staff_no)
    s, e = _as_date(start), _as_date(end)
    if s is not None:
        m = m & (cal["work_date"] >= pd.Timestamp(s))
    if e is not None:
        m = m & (cal["work_date"] <= pd.Timestamp(e))
    return cal.loc[m]


def _rows_by_date(sub: pd.DataFrame) -> dict[date, pd.DataFrame]:
    if sub is None or sub.empty:
        return {}
    wd = pd.to_datetime(sub["work_date"], errors="coerce")
    out: dict[date, pd.DataFrame] = {}
    for d, g in sub.groupby(wd.dt.date, sort=False):
        if d is None or (isinstance(d, float) and pd.isna(d)):
            continue
        out[d] = g
    return out


def _hard_blocked_from_rows(day: date, rows: pd.DataFrame | None) -> bool:
    if rows is None or rows.empty:
        return day.weekday() >= 5
    for _, r in rows.iterrows():
        if _norm_ref(r.get("occupancy_ref")) in _EMP_REFS:
            continue
        ot = _norm_occ(r.get("occupancy_type"))
        dt = _norm_occ(r.get("day_type"))
        if ot in ("weekend", "holiday") or dt in ("weekend", "holiday"):
            return True
    return False


def _emp_ref_from_rows(rows: pd.DataFrame | None) -> str:
    if rows is None or rows.empty:
        return ""
    for _, r in rows.iterrows():
        ref = _norm_ref(r.get("occupancy_ref"))
        if ref in _EMP_REFS:
            return ref
    return ""


def _used_real_pct_from_rows(
    rows: pd.DataFrame | None,
    staff_no: str,
    *,
    em_map: dict | None,
) -> float:
    if rows is None or rows.empty:
        return 0.0
    mmap = em_map if em_map is not None else _em_map()
    total = 0.0
    for _, r in rows.iterrows():
        ot = _norm_occ(r.get("occupancy_type"))
        if ot in config.REAL_CAPACITY_TYPES:
            total += _norm_pct(r.get("allocation_pct"), default=100.0)
        elif ot == "tentative" and _is_em_row(staff_no, r.get("Opp_code"), em_map=mmap):
            total += _norm_pct(r.get("allocation_pct"), default=100.0)
    return total


def iter_staff_workdays(
    cal: pd.DataFrame,
    staff_no: str,
    start,
    end,
) -> list[date]:
    """该人员可订工作日：含调休，排除真周末/假日。"""
    by_d = _rows_by_date(_staff_frame(cal, staff_no, start, end))
    return [
        d for d in iter_date_range(start, end)
        if not _hard_blocked_from_rows(d, by_d.get(d))
    ]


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


def _norm_ref(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "<na>") else s


def is_employment_blocked(cal: pd.DataFrame, staff_no: str, day: date) -> str:
    """入职前/离职后雇佣灰（occupancy_ref=pre_join|post_leave）。

    返回 ref 名；无则空串。与真周末不同：调用方应记入 failed，不能 continue 跳过。
    """
    sub = _day_slice(cal, staff_no, day)
    for _, r in sub.iterrows():
        ref = _norm_ref(r.get("occupancy_ref"))
        if ref in _EMP_REFS:
            return ref
    return ""


def is_hard_blocked(cal: pd.DataFrame, staff_no: str, day: date) -> bool:
    """真周末 / 假日整日不可订（跳过该日，不判整段失败）。

    以该人员日历为准：``day_type`` / ``occupancy_type`` 为 weekend|holiday → 锁。
    自然周末若已标 workday（调休）→ 不锁。
    无日历行时退回自然周末判定。
    雇佣灰（pre_join/post_leave）不在此列，由 is_employment_blocked 处理。
    """
    return _hard_blocked_from_rows(day, _day_slice(cal, staff_no, day))


@dataclass
class CapacityResult:
    ok: bool
    failed_dates: list[date] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def slice_calendar_for_capacity(
    cal: pd.DataFrame,
    staff_nos: Iterable[str],
    start=None,
    end=None,
) -> pd.DataFrame:
    """批量产能：先按人 + 可选日期窗切日历，避免每人扫全表。"""
    if cal is None or cal.empty:
        return cal if cal is not None else pd.DataFrame()
    nos = {str(normalize_staff_no(x) or x).strip() for x in staff_nos if x is not None}
    nos = {n for n in nos if n}
    if not nos:
        return cal.iloc[0:0].copy()
    sn = cal["StaffNo"].astype(str)
    m = sn.isin(nos)
    s, e = _as_date(start), _as_date(end)
    if s is not None:
        m = m & (cal["work_date"] >= pd.Timestamp(s))
    if e is not None:
        m = m & (cal["work_date"] <= pd.Timestamp(e))
    return cal.loc[m]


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
    for_em: bool = False,
    em_map: dict | None = None,
) -> CapacityResult:
    """区间内每个工作日可订性。

    exclude_opp: 修改本项目时，当日同 Opp 的旧占用不计入（即将被替换）。
    for_em: EM 占用按真实产能实扣（含 EM tentative）；只验 remain，
            不跑 Member tentative 条数上限（该上限仅 Member 意向需要）。
    em_map: 批量调用时外提，避免每次重建 Project List→EM 对照。
    """
    frame = cal if cal is not None else load_staff_calendar()
    occ = _norm_occ(occupancy_type)
    need = _norm_pct(required_pct)
    if need not in (50.0, 100.0):
        need = 100.0
    failed: list[date] = []
    reasons: list[str] = []
    if em_map is None:
        em_map = _em_map()
    sn = str(staff_no)

    # 先收窄到此人；exclude_opp 只在此人行上剔本 Opp 旧占用
    day_cal = _staff_frame(frame, sn)
    if exclude_opp is not None:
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

        day_cal = day_cal[
            ~(
                (day_cal["Opp_code"].map(_opp_str) == excl)
                & (day_cal["occupancy_type"].map(_norm_occ).isin(list(config.PROJECT_OCCUPANCY_TYPES)))
            )
        ]

    # holidays=None：区间逐日 + 按人日历认调休；holidays=set：自然工作日 − 全局假日
    if holidays is None:
        days = iter_date_range(start, end)
    else:
        days = iter_workdays(start, end, holidays)
    if not days:
        return CapacityResult(
            ok=False,
            failed_dates=[],
            reasons=["所选区间无工作日（均为周末/假日）"],
        )

    by_d = _rows_by_date(
        day_cal[
            (day_cal["work_date"] >= pd.Timestamp(days[0]))
            & (day_cal["work_date"] <= pd.Timestamp(days[-1]))
        ]
        if not day_cal.empty
        else day_cal
    )

    checked = 0
    # EM：与 confirmed 同走真实产能闸；tentative 条数只约束 Member
    real_gate = for_em or occ in ("confirmed", "leave", "training")
    for d in days:
        rows = by_d.get(d)
        # 雇佣灰：同步日历写入的 pre_join/post_leave → 失败（勿当周末跳过）
        emp_ref = _emp_ref_from_rows(rows)
        if emp_ref:
            failed.append(d)
            if emp_ref == "pre_join":
                reasons.append(f"{d.isoformat()}: 入职前（日历 pre_join），不可订")
            else:
                reasons.append(f"{d.isoformat()}: 离职后（日历 post_leave），不可订")
            continue
        # 真周末/假日：跳过（调休 workday 不跳过）
        if _hard_blocked_from_rows(d, rows):
            continue
        checked += 1

        used = _used_real_pct_from_rows(rows, sn, em_map=em_map)
        remain = 100.0 - used

        if real_gate:
            if remain < need:
                failed.append(d)
                hint = day_occupancy_hint(day_cal, sn, d, em_map=em_map)
                base = f"{d.isoformat()}: 真实产能不足 remain={remain} need={need}"
                reasons.append(f"{base}；{hint}" if hint else base)
        elif occ == "tentative":
            if remain < need:
                failed.append(d)
                hint = day_occupancy_hint(day_cal, sn, d, em_map=em_map)
                base = f"{d.isoformat()}: tentative 门槛不足 remain={remain} need={need}"
                reasons.append(f"{base}；{hint}" if hint else base)
            else:
                n_tent = 0
                if rows is not None and not rows.empty:
                    for _, r in rows.iterrows():
                        if _norm_occ(r.get("occupancy_type")) != "tentative":
                            continue
                        if _is_em_row(sn, r.get("Opp_code"), em_map=em_map):
                            continue
                        n_tent += 1
                if n_tent >= config.MAX_TENTATIVE_PER_DAY:
                    failed.append(d)
                    hint = day_occupancy_hint(
                        day_cal, sn, d, occupancy_filter=("tentative",),
                    )
                    base = f"{d.isoformat()}: tentative 条数已满"
                    reasons.append(f"{base}；{hint}" if hint else base)
        else:
            failed.append(d)
            reasons.append(f"{d.isoformat()}: 未知 occupancy_type={occ}")

    if checked == 0 and not failed:
        return CapacityResult(
            ok=False,
            failed_dates=[],
            reasons=["所选区间无可用工作日（该员工日历上均为周末/假日）"],
        )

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


def _opp_code_str(opp) -> str:
    if opp is None or (isinstance(opp, float) and pd.isna(opp)):
        return ""
    s = str(opp).strip()
    return "" if s.lower() in ("nan", "none", "<na>") else s


def _last_updated_ts(v) -> datetime:
    """先写入优先 → last_updated 升序；缺失排到最后。"""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return datetime.max
    if isinstance(v, datetime):
        return v.replace(tzinfo=None) if getattr(v, "tzinfo", None) else v
    if isinstance(v, pd.Timestamp):
        try:
            return v.to_pydatetime().replace(tzinfo=None)
        except Exception:
            return datetime.max
    s = str(v).strip()
    if not s or s.lower() in ("nan", "none", "<na>"):
        return datetime.max
    for fmt in (config.DATETIME_FMT, "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    try:
        return pd.Timestamp(v).to_pydatetime().replace(tzinfo=None)
    except Exception:
        return datetime.max


def _norm_npt_pct(v) -> int:
    try:
        p = int(float(v))
    except (TypeError, ValueError):
        return 100
    return p if p in (50, 100) else 100


def _day_set(days: Iterable) -> set[date]:
    out: set[date] = set()
    for x in days:
        d = _as_date(x)
        if d is not None:
            out.add(d)
    return out


def _project_priority_key(row, idx) -> tuple:
    """confirmed 优先，再先写入（last_updated 升序），再原行序。"""
    ot = _norm_occ(row.get("occupancy_type"))
    occ_rank = 0 if ot == "confirmed" else 1
    return (occ_rank, _last_updated_ts(row.get("last_updated")), idx)


def _other_npt_pct_from_rows(
    rows: pd.DataFrame | None,
    *,
    npt_occ: str,
) -> float:
    """同日另一类 leave/training 占用%（本笔将覆盖的同类型不计入）。"""
    if rows is None or rows.empty:
        return 0.0
    skip = _norm_occ(npt_occ)
    total = 0.0
    for _, r in rows.iterrows():
        ot = _norm_occ(r.get("occupancy_type"))
        if ot not in ("leave", "training") or ot == skip:
            continue
        total += _norm_pct(r.get("allocation_pct"), default=100.0)
    return total


def _collect_project_adjust_ops(
    cal: pd.DataFrame,
    staff_no: str,
    day_set: set[date],
    *,
    npt_pct: int,
    npt_occ: str,
) -> list[dict]:
    """计算 NPT 写入后对项目天的调整（不改表）。

    同日多项目：confirmed 优先 + 先写入优先，只留一条；其余 clear。
    留下的一条：remain = 100 - npt% - 同日另一类 NPT%；
      remain<=0 → clear；项目%<=remain → 保留；否则缩成 remain。
    """
    if not day_set:
        return []
    sn = str(staff_no)
    need = _norm_npt_pct(npt_pct)
    d_min, d_max = min(day_set), max(day_set)
    staff_sub = _staff_frame(cal, sn, d_min, d_max)
    by_rows = _rows_by_date(staff_sub)

    by_day: dict[date, list[tuple]] = {d: [] for d in day_set}
    for d, g in by_rows.items():
        if d not in by_day:
            continue
        for idx, r in g.iterrows():
            ot = _norm_occ(r.get("occupancy_type"))
            if ot not in ("tentative", "confirmed"):
                continue
            by_day[d].append((idx, r))

    ops: list[dict] = []
    for d in sorted(by_day.keys()):
        rows = by_day[d]
        if not rows:
            continue
        rows.sort(key=lambda it: _project_priority_key(it[1], it[0]))
        other_npt = _other_npt_pct_from_rows(by_rows.get(d), npt_occ=npt_occ)
        remain = 100.0 - float(need) - float(other_npt)
        if remain < 0:
            remain = 0.0
        if remain > 0 and remain < 50:
            remain = 0.0
        elif 50 < remain < 100:
            remain = 50.0
        elif remain >= 100:
            remain = 100.0

        for i, (idx, r) in enumerate(rows):
            before = _norm_pct(r.get("allocation_pct"), default=100.0)
            if before not in (50.0, 100.0):
                before = 100.0 if before > 50 else 50.0
            ot = _norm_occ(r.get("occupancy_type"))
            base = {
                "idx": idx,
                "staff_no": sn,
                "work_date": d,
                "opp_code": _opp_code_str(r.get("Opp_code")),
                "occupancy_type": ot,
                "occupancy_ref": _norm_occ(r.get("occupancy_ref")),
                "allocation_pct": before,
            }
            if i > 0:
                ops.append({**base, "action": "clear", "after_pct": 0.0, "reason": "drop_extra"})
                continue
            if remain <= 0:
                ops.append({**base, "action": "clear", "after_pct": 0.0, "reason": "no_remain"})
            elif before <= remain:
                continue
            else:
                ops.append({**base, "action": "shrink", "after_pct": float(remain), "reason": "shrink"})
    return ops


def plan_project_adjust_for_npt(
    cal: pd.DataFrame,
    staff_no: str,
    days: Iterable,
    *,
    npt_pct: float | int,
    npt_occ: str = "leave",
) -> list[dict]:
    """预览：NPT 写入将引起的项目天 clear/shrink（含 tentative/confirmed）。"""
    return [
        {k: v for k, v in op.items() if k != "idx"}
        for op in _collect_project_adjust_ops(
            cal,
            staff_no,
            _day_set(days),
            npt_pct=_norm_npt_pct(npt_pct),
            npt_occ=str(npt_occ or "leave"),
        )
    ]


def apply_project_adjust_for_npt(
    cal: pd.DataFrame,
    staff_no: str,
    days: Iterable,
    *,
    npt_pct: float | int,
    npt_occ: str = "leave",
) -> tuple[pd.DataFrame, list[dict]]:
    """应用项目天调整：清空或缩 %；返回 (新日历, 变更明细供 yield_day)。"""
    ops = _collect_project_adjust_ops(
        cal,
        staff_no,
        _day_set(days),
        npt_pct=_norm_npt_pct(npt_pct),
        npt_occ=str(npt_occ or "leave"),
    )
    if not ops:
        return cal, []
    out = cal.copy()
    drop_idx: list = []
    for op in ops:
        idx = op["idx"]
        if op["action"] == "clear":
            drop_idx.append(idx)
        elif op["action"] == "shrink":
            out.loc[idx, "allocation_pct"] = op["after_pct"]
            if "last_updated" in out.columns:
                from .data_writer import now_stamp

                out.loc[idx, "last_updated"] = now_stamp()
    if drop_idx:
        out = out.drop(index=list(drop_idx)).copy()
    yields = [{k: v for k, v in op.items() if k != "idx"} for op in ops]
    return out, yields


def list_confirmed_to_yield(
    cal: pd.DataFrame,
    staff_no: str,
    start,
    end,
    *,
    holidays: Optional[set] = None,
    npt_pct: float | int = 100,
    npt_occ: str = "leave",
) -> list[dict]:
    """兼容旧名：预览区间内将被 NPT 调整的项目天（tentative+confirmed）。"""
    if holidays is None:
        days = set(iter_staff_workdays(cal, staff_no, start, end))
    else:
        days = set(iter_workdays(start, end, holidays))
    return plan_project_adjust_for_npt(
        cal, staff_no, days, npt_pct=npt_pct, npt_occ=npt_occ,
    )


def drop_confirmed_for_npt(
    cal: pd.DataFrame,
    staff_no: str,
    days: Iterable,
    *,
    npt_pct: float | int = 100,
    npt_occ: str = "leave",
) -> tuple[pd.DataFrame, list[dict]]:
    """兼容旧名：按 remain 公式调整/清空项目天（含 tentative）。"""
    return apply_project_adjust_for_npt(
        cal, staff_no, days, npt_pct=npt_pct, npt_occ=npt_occ,
    )


def log_yield_days(
    yields: list[dict],
    *,
    npt_occ: str,
    npt_ref: str,
    staff_label: str,
    npt_pct: float | int | None = None,
) -> None:
    """为每条项目天 clear/shrink 写 P0 yield_day（通知中心可见）。"""
    pct_bit = ""
    if npt_pct is not None:
        pct_bit = f" {_norm_npt_pct(npt_pct)}%"
    for y in yields:
        d = y["work_date"]
        d_s = d.isoformat() if isinstance(d, date) else str(d)
        opp_s = y.get("opp_code") or ""
        ref_bit = f" · {npt_ref}" if npt_ref else ""
        ot = y.get("occupancy_type") or "project"
        before = float(y.get("allocation_pct") or 0)
        after = float(y.get("after_pct") or 0)
        action = str(y.get("action") or "clear")
        if action == "shrink":
            summary = (
                f"项目天缩减 · {staff_label} · "
                f"{d.strftime('%Y/%m/%d') if isinstance(d, date) else d_s} "
                f"· Opp {opp_s or '—'} · {ot} {before:.0f}%→{after:.0f}% "
                f"· 因 {npt_occ}{ref_bit}{pct_bit}"
            )
        else:
            reason = str(y.get("reason") or "")
            extra = "（同日多项目仅留优先项）" if reason == "drop_extra" else ""
            summary = (
                f"项目天让出 · {staff_label} · "
                f"{d.strftime('%Y/%m/%d') if isinstance(d, date) else d_s} "
                f"· Opp {opp_s or '—'} · {ot} {before:.0f}% "
                f"让位于 {npt_occ}{ref_bit}{pct_bit}{extra}"
            )
        append_operation_log(
            operator="system",
            role="system",
            source="auto",
            action_type="yield_day",
            opp_code=opp_s,
            staff_no=str(y.get("staff_no") or ""),
            target_table="staff_calendar",
            target_key=f"{y.get('staff_no')}|{d_s}|{opp_s}",
            summary=summary,
            flags=f"yield_day;{action}",
            level="P0",
            before_snapshot=y,
            after_snapshot={
                "occupancy_type": npt_occ,
                "occupancy_ref": npt_ref,
                "allocation_pct": npt_pct,
                "project_after_pct": after,
                "action": action,
            },
        )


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
    day_iter = (
        iter_date_range(start, end)
        if holidays is None
        else iter_workdays(start, end, holidays)
    )
    for d in day_iter:
        # 该人日历假日/周末：不告警（与 NPT 可写日、产能 hard-block 一致；含调休）
        if is_hard_blocked(frame, staff_no, d):
            continue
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
