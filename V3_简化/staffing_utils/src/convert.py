"""tentative → confirmed 转化 + Layer1/2 自动补位。"""
from __future__ import annotations

from datetime import timedelta
from typing import Iterable, Optional

import pandas as pd

from . import config
from .auth import current_account, current_role
from .booking_segments import segments_from_calendar_sub
from .capacity import check_capacity, is_hard_blocked
from .data_loader import clear_data_cache, load_all, load_project_list, normalize_opp_code
from .data_writer import now_stamp
from .lottery import draw_for_slot, expand_grades
from .write_errors import WriteConflictError
from .write_gateway import append_operation_log, write_staffing_bundle
from .write_txn import read_row_version

_PROJECT_OCC = set(config.PROJECT_OCCUPANCY_TYPES)


def _to_date(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if hasattr(v, "date") and not isinstance(v, type(pd.Timestamp(0).date())):
        try:
            return v.date() if hasattr(v, "hour") else v
        except Exception:
            pass
    if isinstance(v, pd.Timestamp):
        return v.date()
    return pd.Timestamp(v).date()


def convert_project_to_confirmed(
    opp_code: str,
    *,
    material_path: str = "",
    em_staff_no: str = "",
) -> tuple[bool, str]:
    """将 tentative 项目转为 confirmed，并对其它 tentative 做补位。

    em_staff_no：转化时可确认/更换 EM（空=沿用 PL）；若更换且非 admin → 硬锁。
    返回 (ok, message)。
    """
    key = normalize_opp_code(opp_code)
    pl = load_project_list()
    mask = pl["Opp_code"].map(normalize_opp_code) == key
    if not mask.any():
        return False, f"未找到项目 Opp {opp_code}"
    row = pl.loc[mask].iloc[0]
    occ = str(row.get("occupancy_type") or "").strip().lower()
    if occ == "confirmed":
        # 主单已转化但补位曾失败时：允许重跑补位（不改主单）
        clear_data_cache()
        cal0 = load_all()["calendar"].copy()
        if not pd.api.types.is_datetime64_any_dtype(cal0["work_date"]):
            cal0["work_date"] = pd.to_datetime(cal0["work_date"])
        mine0 = cal0[
            (cal0["Opp_code"].map(normalize_opp_code) == key)
            & (cal0["occupancy_type"].astype(str).str.lower().isin(_PROJECT_OCC))
        ]
        from .data_loader import normalize_staff_no as _nsn
        nos0 = sorted({_nsn(x) for x in mine0["StaffNo"].tolist() if _nsn(x)}) if not mine0.empty else []
        if not nos0:
            return False, "项目已是 confirmed，无需转化。"
        try:
            extra = release_tentatives_for_confirmed_staff(nos0, exclude_opp=str(key))
        except Exception as e:  # noqa: BLE001
            return False, f"项目已是 confirmed；补位重试失败：{e}"
        clear_data_cache()
        return True, f"项目已是 confirmed。{extra or '补位已重试，无其它意向需处理。'}"
    if occ != "tentative":
        return False, f"仅 tentative 可转化（当前 {occ or '空'}）。"

    # 转化写库前拉最新日历再验产能
    clear_data_cache()
    cal = load_all()["calendar"].copy()
    if not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])
    stamp = now_stamp()
    who = current_account() or ""
    role = current_role() or ""
    proj_name = str(row.get("Engagement_Name") or "")
    from .data_loader import normalize_staff_no
    old_em_no = normalize_staff_no(row.get("EM_StaffNo"))
    new_em_no = normalize_staff_no(em_staff_no) or old_em_no
    # 转化为 confirmed：强制 EM
    if not new_em_no:
        return False, "转化为 confirmed 必须指定 EM。"
    em_changed = bool(old_em_no and new_em_no and old_em_no != new_em_no)

    # 本项目在项人员与区间（可为空：仅 EM 空壳）
    mine = cal[
        (cal["Opp_code"].map(normalize_opp_code) == key)
        & (cal["occupancy_type"].astype(str).str.lower() == "tentative")
    ].copy()

    staff_df = load_all()["staff"]
    from .auth import require_admin
    mask_id = not require_admin()
    nos_ordered = sorted({normalize_staff_no(x) for x in mine["StaffNo"].tolist()}) if not mine.empty else []

    # 验产能：按日历实际占用段（与新建/修改一致），勿用 min–max 整跨度
    # —— 否则中间 leave/training 等缺口日会被误当成「本 Opp 需 confirmed」而误杀
    if not mine.empty:
        for no, sub in mine.groupby(mine["StaffNo"].map(normalize_staff_no)):
            segs = segments_from_calendar_sub(sub)
            if not segs:
                continue
            for b, e, pct in segs:
                # holidays=None：假日按每人日历 weekend/holiday（is_hard_blocked）
                cap = check_capacity(
                    no, b, e, "confirmed", pct,
                    cal=cal, holidays=None, exclude_opp=str(key),
                )
                if not cap.ok:
                    if mask_id:
                        seq = nos_ordered.index(str(no)) + 1 if str(no) in nos_ordered else 0
                        label = f"员工#{seq}" if seq else "某在项人员"
                        tip = (
                            f"请回到修改页，在甘特中找到 {label}，"
                            f"将其占用%调低至可用产能内（或先处理与其它 confirmed 的冲突）后再转化。"
                        )
                    else:
                        hit = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == str(no)]
                        nm = str(hit.iloc[0].get("Staff") or no) if not hit.empty else no
                        label = f"{nm}({no})"
                        tip = "请下调该人占用%，或先处理与其它 confirmed/leave/training/EM意向 的冲突后再转化。"
                    detail = cap.reasons[0] if cap.reasons else "区间不可订"
                    return False, (
                        f"转化验产能失败：{label} 需 confirmed {pct:.0f}% · {detail}。"
                        f"{tip}"
                    )

    # 转化时更换/补写 EM：释放旧人 tentative，写入新人 confirmed（仅 EM 空壳也走此路）
    need_em_cal = bool(new_em_no) and (
        em_changed or mine.empty or new_em_no not in set(nos_ordered)
    )
    if need_em_cal:
        from .em_rules import is_em_grade
        em_hit = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == new_em_no]
        if em_hit.empty:
            return False, f"未找到新 EM 工号 {new_em_no}"
        em_grade = str(em_hit.iloc[0].get("Grade") or "")
        if not is_em_grade(em_grade):
            return False, f"新 EM 职级 {em_grade} 不在允许范围"
        # 旧 EM 档期；无旧占用则用项目起止单段；有占用则按实际段（勿 min–max 跨缺口）
        old_sub = (
            mine[mine["StaffNo"].map(normalize_staff_no) == old_em_no]
            if (not mine.empty and old_em_no) else mine.iloc[0:0]
        )
        if old_sub.empty:
            b_em = _to_date(row.get("project_begin"))
            e_em = _to_date(row.get("project_end"))
            em_segs = [(b_em, e_em, 100)] if (b_em and e_em) else []
        else:
            em_segs = segments_from_calendar_sub(old_sub)
        if not em_segs:
            return False, "转化 EM 缺少有效 Booking / 项目起止日期。"
        for b_em, e_em, em_pct in em_segs:
            cap_em = check_capacity(
                new_em_no, b_em, e_em, "confirmed", em_pct,
                cal=cal, holidays=None, exclude_opp=str(key),
            )
            if not cap_em.ok:
                return False, (
                    f"新 EM 产能不足：{new_em_no} · "
                    f"{cap_em.reasons[0] if cap_em.reasons else '区间不可订'}"
                )
        # 删旧 EM 本 Opp 行
        if old_em_no:
            drop_old = (
                (cal["Opp_code"].map(normalize_opp_code) == key)
                & (cal["StaffNo"].map(normalize_staff_no) == old_em_no)
                & (cal["occupancy_type"].astype(str).str.lower() == "tentative")
            )
            cal = cal.loc[~drop_old].copy()
        # 按段写新 EM confirmed（缺口日不写；段内跳过 weekend/holiday）
        em_rec = em_hit.iloc[0]
        new_em_rows = []
        for b_em, e_em, em_pct in em_segs:
            cur = b_em
            while cur <= e_em:
                if not is_hard_blocked(cal, new_em_no, cur):
                    new_em_rows.append({
                        "staff_name": em_rec.get("Staff"), "StaffNo": new_em_no,
                        "work_date": pd.Timestamp(cur), "day_type": "workday",
                        "occupancy_type": "confirmed", "occupancy_ref": proj_name,
                        "Opp_code": key, "allocation_pct": em_pct,
                        "is_bookable": False, "last_updated": stamp,
                    })
                cur = cur + timedelta(days=1)
        if not new_em_rows:
            return False, "转化 EM 区间内无可用工作日可写（均为周末/该人假日）。"
        # 新 EM 若原为本项目 Member：其落在 EM 日期内的旧行删除，防同人同日同 Opp 双行（产能双计）
        em_dates = pd.DatetimeIndex([r["work_date"] for r in new_em_rows])
        drop_mem = (
            (cal["Opp_code"].map(normalize_opp_code).astype(str) == str(key))
            & (cal["StaffNo"].map(normalize_staff_no) == new_em_no)
            & cal["work_date"].isin(em_dates)
        )
        cal = cal.loc[~drop_mem].copy()
        cal = pd.concat([cal, pd.DataFrame(new_em_rows)], ignore_index=True)
        cal["work_date"] = pd.to_datetime(cal["work_date"])
        # 刷新 mine
        mine = cal[
            (cal["Opp_code"].map(normalize_opp_code) == key)
            & (cal["occupancy_type"].astype(str).str.lower().isin(["tentative", "confirmed"]))
        ].copy()

    # 本项目剩余 tentative → confirmed
    cal_mask = (
        (cal["Opp_code"].map(normalize_opp_code) == key)
        & (cal["occupancy_type"].astype(str).str.lower() == "tentative")
    )
    cal.loc[cal_mask, "occupancy_type"] = "confirmed"
    cal.loc[cal_mask, "last_updated"] = stamp

    pl.loc[mask, "occupancy_type"] = "confirmed"
    # 写 EM 字段
    em_name = str(row.get("EM") or "")
    if new_em_no:
        em_hit2 = staff_df[staff_df["StaffNo"].map(normalize_staff_no) == new_em_no]
        if not em_hit2.empty:
            em_name = str(em_hit2.iloc[0].get("Staff") or em_name)
        if "EM" in pl.columns:
            pl["EM"] = pl["EM"].astype(object)
            pl.loc[mask, "EM"] = em_name
        if "EM_StaffNo" not in pl.columns:
            pl["EM_StaffNo"] = ""
        pl["EM_StaffNo"] = pl["EM_StaffNo"].astype(object)
        pl.loc[mask, "EM_StaffNo"] = new_em_no
    if "updated_by" in pl.columns:
        pl["updated_by"] = pl["updated_by"].astype(object)
        pl.loc[mask, "updated_by"] = who
    if material_path and "material_path" in pl.columns:
        from .lottery import merge_material_paths

        pl["material_path"] = pl["material_path"].astype(object)
        old = ""
        try:
            old_v = pl.loc[mask, "material_path"].iloc[0]
            if old_v is not None and str(old_v).strip().lower() not in ("", "nan", "none"):
                old = str(old_v)
        except (IndexError, KeyError):
            old = ""
        pl.loc[mask, "material_path"] = merge_material_paths(old, material_path)

    staff_taken = sorted(
        cal.loc[
            (cal["Opp_code"].map(normalize_opp_code) == key)
            & (cal["occupancy_type"].astype(str).str.lower() == "confirmed"),
            "StaffNo",
        ].astype(str).unique().tolist()
    )
    # 显式标 EM，其余为 Member
    em_lbl = ""
    if new_em_no:
        rec_em = staff_df[staff_df["StaffNo"].astype(str) == str(new_em_no)]
        em_nm = str(rec_em.iloc[0].get("Staff") or em_name or new_em_no) if not rec_em.empty else (em_name or new_em_no)
        em_lbl = f"EM {em_nm}({new_em_no})"
    member_bits = []
    for no in staff_taken:
        if str(no) == str(new_em_no):
            continue
        rec = staff_df[staff_df["StaffNo"].astype(str) == str(no)]
        if not rec.empty:
            member_bits.append(f"{str(rec.iloc[0].get('Staff') or no)}({no})")
    people_txt = em_lbl
    if member_bits:
        people_txt = (people_txt + " · " if people_txt else "") + "、".join(member_bits)
    if not people_txt:
        people_txt = "（无成员）"

    # 经历在转为 confirmed 时才落盘
    new_exp = []
    for no in staff_taken:
        rec = staff_df[staff_df["StaffNo"].astype(str) == str(no)]
        if rec.empty:
            continue
        rec = rec.iloc[0]
        staff_name = str(rec.get("Staff") or no)
        role_pe = "EM" if str(no) == str(new_em_no) else "Member"
        new_exp.append({
            "Staff": staff_name,
            "StaffNo": no,
            "Project_Role": role_pe,
            "Engagement name": proj_name,
            "Opp_code": key,
            "EP": str(row.get("EP") or ""),
            "EM": em_name,
            "Project_direction": str(row.get("Project_direction") or ""),
            "Client_type": str(row.get("Client_type") or ""),
            "Sector": str(row.get("Sector") or ""),
        })
    exp_delta = pd.DataFrame(new_exp) if new_exp else pd.DataFrame()
    try:
        write_staffing_bundle(
            project_list=pl.loc[mask].copy(),
            staff_calendar=cal,
            project_experience=exp_delta,
            touched_opps=[str(key)],
            expected_versions={str(key): read_row_version(row)},
            capacity_check=True,
            log={
                "operator": who, "role": role, "source": "ui", "action_type": "convert",
                "opp_code": str(key), "staff_no": ",".join(staff_taken),
                "target_table": "project_list", "target_key": str(key),
                "summary": f"转化为 confirmed · {proj_name} · {people_txt}",
                "level": "P1",
            },
        )
    except WriteConflictError as e:
        return False, e.ui_message()

    try:
        extra = release_tentatives_for_confirmed_staff(staff_taken, exclude_opp=str(key))
    except Exception as e:  # noqa: BLE001
        clear_data_cache()
        return (
            True,
            f"已转化为 confirmed，但补位失败：{e}。"
            "请打开本项目后点击「重试补位」（主单不会回滚）。",
        )
    msg = f"已转化为 confirmed。{extra or '无其它意向受影响。'}"
    if em_changed:
        from .auth import require_admin
        from .em_rules import flag_em_change_lock
        old_nm = str(row.get("EM") or "")
        if not require_admin():
            lock_msg = flag_em_change_lock(
                str(key),
                old_em_no=old_em_no,
                new_em_no=new_em_no,
                old_em_name=old_nm,
                new_em_name=em_name,
                operator=who,
                role=role,
            )
            msg = f"{msg} {lock_msg}"
    # 写库后清缓存，避免 UI 仍读到转化前的 tentative
    clear_data_cache()
    return True, msg


def _staff_grade_office(staff_no: str) -> tuple[str, str, str]:
    staff = load_all()["staff"]
    hit = staff[staff["StaffNo"].astype(str) == str(staff_no)]
    if hit.empty:
        return "", "", ""
    r = hit.iloc[0]
    return str(r.get("Grade") or ""), str(r.get("Location") or ""), str(r.get("Staff") or "")


def _booking_span(sub: pd.DataFrame) -> tuple:
    b, e = _to_date(sub["work_date"].min()), _to_date(sub["work_date"].max())
    pct = 100
    if "allocation_pct" in sub.columns and sub["allocation_pct"].notna().any():
        try:
            pct = int(float(sub["allocation_pct"].dropna().iloc[0]))
        except (TypeError, ValueError):
            pct = 100
    if pct not in (50, 100):
        pct = 100
    ref = ""
    if "occupancy_ref" in sub.columns and sub["occupancy_ref"].notna().any():
        ref = str(sub["occupancy_ref"].dropna().iloc[0])
    return b, e, pct, ref


def _workday_dates(sub: pd.DataFrame) -> set:
    """占用行上的工作日集合（用于判断 booking 是否冲突）。"""
    if sub is None or sub.empty or "work_date" not in sub.columns:
        return set()
    out = set()
    for v in sub["work_date"].tolist():
        d = _to_date(v)
        if d is not None:
            out.add(d)
    return out


def _norm_alloc_pct(v) -> int:
    try:
        pct = int(float(v))
    except (TypeError, ValueError):
        return 100
    return pct if pct in (50, 100) else 100


def _pct_by_day(sub: pd.DataFrame) -> dict:
    """工作日 → allocation_pct（同行多条取较大值）。"""
    out: dict = {}
    if sub is None or sub.empty or "work_date" not in sub.columns:
        return out
    for _, r in sub.iterrows():
        d = _to_date(r.get("work_date"))
        if d is None:
            continue
        raw = r.get("allocation_pct") if "allocation_pct" in sub.columns else None
        pct = _norm_alloc_pct(raw) if raw is not None and not (isinstance(raw, float) and pd.isna(raw)) else 100
        out[d] = max(int(out.get(d, 0)), pct)
    return out


def _overlap_exceeds_100(anchor: pd.DataFrame, tent: pd.DataFrame, overlap_days: set) -> bool:
    """重叠日上 confirmed% + tentative% 是否存在任一日 > 100。"""
    if not overlap_days:
        return False
    conf = _pct_by_day(anchor)
    tent_pct = _pct_by_day(tent)
    for d in overlap_days:
        if int(conf.get(d, 0)) + int(tent_pct.get(d, 0)) > 100:
            return True
    return False


def release_tentatives_for_confirmed_staff(
    staff_nos: Iterable[str],
    *,
    exclude_opp: str,
    trigger: str = "confirmed",
) -> str:
    """真实占用优先（confirmed 全员，或 tentative 的 EM）：其它项目 tentative
    仅在「日期重叠且重叠日产能合计 >100%」时移除并 Layer1→2 补位；
    无重叠、或重叠但合计≤100 的意向保留。

    锚定日取该人在 exclude_opp 上的项目占用（confirmed / tentative 均可），
    故 tentative EM 与 confirmed booking 同等触发。

    trigger：仅影响操作日志摘要文案（confirmed / tentative_em 等）。
    在同一份日历上处理全部员工后只写库一次，避免缓存整表覆盖。
    """
    nos = [str(n).strip() for n in staff_nos if str(n).strip()]
    if not nos:
        return ""

    cal = load_all()["calendar"].copy()
    if not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])

    all_notes: list[str] = []
    touched = False
    # opp_code：触发 confirmed 在前，其后为实际被补位/失败的意向 Opp（去重保序）
    opp_codes: list[str] = []
    for o in (str(exclude_opp).strip(),):
        if o and o not in opp_codes:
            opp_codes.append(o)
    # 同批已补入的人：后续抽签排除 + 内存日历互斥（防两人坑都抽到同一 SHOFS15）
    batch_placed: set[str] = set()
    for no in nos:
        cal, notes, changed, touched_opps = _backfill_one_staff_on_cal(
            cal, no, exclude_opp=str(exclude_opp), batch_placed=batch_placed,
        )
        if notes:
            all_notes.append(notes)
        touched = touched or changed
        for o in touched_opps:
            if o and o not in opp_codes:
                opp_codes.append(o)

    if not touched:
        return ""

    # 汇总本批补位失败：缺几个员工、哪些职级
    fail_notes = [n for n in all_notes if "补位失败" in n]
    grade_counts: dict[str, int] = {}
    for n in fail_notes:
        # notes 形如 "SHOFS15(Alice): Opp 510 补位失败(缺B3)；..."
        for part in str(n).replace("；", ";").split(";"):
            if "补位失败(缺" not in part:
                continue
            try:
                g = part.split("补位失败(缺", 1)[1].rstrip(")")
            except Exception:
                g = "?"
            g = (g or "?").strip() or "?"
            grade_counts[g] = grade_counts.get(g, 0) + 1
    fail_bit = ""
    if grade_counts:
        total_slots = sum(grade_counts.values())
        grade_bits = "、".join(f"{g}×{c}" for g, c in sorted(grade_counts.items()))
        fail_bit = f" · 待补 {total_slots} 坑（{grade_bits}）"

    trig = (trigger or "confirmed").strip() or "confirmed"
    # 只替换被补位影响的其它 Opp；exclude_opp 行本函数未改动，勿整体覆盖
    touched = [
        str(o) for o in opp_codes
        if str(o).strip() and str(o).strip() != str(exclude_opp).strip()
    ]
    if not touched:
        clear_data_cache()
        return "；".join(all_notes)

    write_staffing_bundle(
        staff_calendar=cal,
        touched_opps=touched,
        expected_versions={},
        capacity_check=True,
        log={
            "operator": "system", "role": "system", "source": "auto",
            "action_type": "backfill",
            "opp_code": ",".join(opp_codes),
            "staff_no": ",".join(nos),
            "target_table": "staff_calendar",
            "summary": (
                f"补位 · {trig} {exclude_opp} 带走 · "
                f"{('；'.join(all_notes)) or '无变更'}{fail_bit}"
            ),
            "level": "P1",
        },
    )
    clear_data_cache()
    return "；".join(all_notes)


def _backfill_after_remove(staff_no: str, *, exclude_opp: str) -> str:
    """兼容旧调用：单人释放 + 立即写库。优先用 release_tentatives_for_confirmed_staff。"""
    return release_tentatives_for_confirmed_staff([staff_no], exclude_opp=exclude_opp)


def _opp_member_nos(cal: pd.DataFrame, opp_s: str) -> set[str]:
    """该 Opp 上当前项目占用（tentative/confirmed）的 StaffNo，避免补位抽到同项目已有成员。"""
    if cal is None or cal.empty or "Opp_code" not in cal.columns:
        return set()
    occ = cal["occupancy_type"].map(
        lambda v: "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip().lower()
    )
    mask = (
        (cal["Opp_code"].map(normalize_opp_code).astype(str) == str(opp_s))
        & occ.isin(list(_PROJECT_OCC))
    )
    if not mask.any():
        return set()
    return {str(x) for x in cal.loc[mask, "StaffNo"].astype(str).tolist() if str(x).strip()}


def _backfill_one_staff_on_cal(
    cal: pd.DataFrame,
    staff_no: str,
    *,
    exclude_opp: str,
    batch_placed: set[str] | None = None,
) -> tuple[pd.DataFrame, str, bool, list[str]]:
    """在给定日历上：其它 tentative 仅在与本 confirmed Booking
    「日期重叠且重叠日 confirmed%+tentative%>100」时剔除并 Layer1→2 重抽；
    无重叠、或重叠但合计≤100 的意向保留。

    返回 (日历, 人员摘要, 是否变更, 实际触及的意向 Opp 列表)。
    """
    stamp = now_stamp()
    grade, office, old_name = _staff_grade_office(staff_no)
    excl = str(normalize_opp_code(exclude_opp) or exclude_opp)
    placed = batch_placed if batch_placed is not None else set()

    # 锚定：该人在「刚转/本 confirmed Opp」上的占用日（冲突判定基准）
    anchor = cal[
        (cal["StaffNo"].astype(str) == str(staff_no))
        & (cal["Opp_code"].map(normalize_opp_code).astype(str) == excl)
        & (cal["occupancy_type"].map(
            lambda v: "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip().lower()
        ).isin(list(_PROJECT_OCC)))
    ]
    anchor_days = _workday_dates(anchor)
    if not anchor_days:
        return cal, "", False, []

    affected = cal[
        (cal["StaffNo"].astype(str) == str(staff_no))
        & (cal["occupancy_type"].astype(str).str.lower() == "tentative")
        & (cal["Opp_code"].map(normalize_opp_code).astype(str) != excl)
    ].copy()
    if affected.empty:
        return cal, "", False, []

    notes: list[str] = []
    touched_opps: list[str] = []
    changed = False
    for opp, sub in affected.groupby(affected["Opp_code"].map(normalize_opp_code)):
        if opp is None or (isinstance(opp, float) and pd.isna(opp)):
            continue
        opp_s = str(opp)
        tent_days = _workday_dates(sub)
        overlap = anchor_days & tent_days
        # ① 无工作日重叠 → 保留
        if not overlap:
            continue
        # ② 重叠但每日 confirmed%+tentative%≤100 → 产能兼容，保留
        if not _overlap_exceeds_100(anchor, sub, overlap):
            continue

        if opp_s not in touched_opps:
            touched_opps.append(opp_s)
        b, e, pct, ref = _booking_span(sub)
        # 删占用（整段 Booking，再按原区间重抽）
        drop = (
            (cal["StaffNo"].astype(str) == str(staff_no))
            & (cal["Opp_code"].map(normalize_opp_code).astype(str) == opp_s)
            & (cal["occupancy_type"].astype(str).str.lower() == "tentative")
        )
        cleared = cal.loc[drop, ["StaffNo", "work_date", "staff_name"]].copy()
        cal = cal.loc[~drop].copy()
        changed = True
        # 补空闲模板
        free_rows = []
        for _, r in cleared.iterrows():
            wd = pd.Timestamp(r["work_date"])
            exists = ((cal["StaffNo"].astype(str) == str(r["StaffNo"])) & (cal["work_date"] == wd)).any()
            if not exists:
                free_rows.append({
                    "staff_name": r["staff_name"], "StaffNo": r["StaffNo"], "work_date": wd,
                    "day_type": "workday", "occupancy_type": None, "occupancy_ref": None,
                    "Opp_code": None, "allocation_pct": None, "is_bookable": True, "last_updated": stamp,
                })
        if free_rows:
            cal = pd.concat([cal, pd.DataFrame(free_rows)], ignore_index=True)
            cal["work_date"] = pd.to_datetime(cal["work_date"])

        # 被带走的人 + 本 Opp 已有成员 + 本批已补入的人，均不可再抽
        # （同人同 Opp 写回会被 (StaffNo,date,Opp) 去重吞掉，导致员工净减少）
        already_on_opp = _opp_member_nos(cal, opp_s)
        ban = {str(staff_no)} | already_on_opp | {str(x) for x in placed}

        # Layer1：原 Office 下先同级，空再邻档 ±1；仍空则 Layer2 放开 Office
        offices_l1 = [office] if office else []
        hit, _ = draw_for_slot(
            grade, offices_l1, b, e,
            [], [], [],
            occupancy_type="tentative", required_pct=pct,
            exclude_staff=ban,
            grades=[grade] if grade else None,
            ignore_office=False,
            cal=cal,
        )
        layer = "L1"
        if hit is None:
            expanded = expand_grades(grade)
            # 邻档去重掉已同级抽过的自身，避免空跑；无邻档则跳过
            neighbor = [g for g in expanded if g != grade]
            if neighbor:
                hit, _ = draw_for_slot(
                    grade, offices_l1, b, e,
                    [], [], [],
                    occupancy_type="tentative", required_pct=pct,
                    exclude_staff=ban,
                    grades=expanded,
                    ignore_office=False,
                    cal=cal,
                )
                if hit is not None:
                    layer = "L1e"  # L1 expand：同 Office 邻档
        if hit is None:
            # Layer2: 扩职级 + 放开 Office
            hit, _ = draw_for_slot(
                grade, [], b, e,
                [], [], [],
                occupancy_type="tentative", required_pct=pct,
                exclude_staff=ban,
                grades=expand_grades(grade) or ([grade] if grade else None),
                ignore_office=True,
                cal=cal,
            )
            layer = "L2"

        new_no = str(hit["StaffNo"]) if hit is not None else ""
        # 兜底：若仍抽到本 Opp 已有成员，视为失败（防止去重吞坑）
        if hit is not None and new_no in already_on_opp:
            hit = None

        if hit is None:
            span = f"{b.strftime('%Y/%m/%d')}–{e.strftime('%Y/%m/%d')}" if b and e else ""
            need_g = str(grade or "").strip() or "?"
            append_operation_log(
                operator="system",
                role="system",
                source="auto",
                action_type="slot_pending",
                opp_code=opp_s,
                staff_no=str(staff_no),
                target_table="staff_calendar",
                target_key=f"{opp_s}|pending|{staff_no}",
                summary=(
                    f"补位失败 · {opp_s} · 缺 Grade {need_g} · "
                    f"原 {old_name or staff_no}({staff_no}) "
                    f"· {span}@{pct}% · 无候选人"
                ),
                flags=f"slot_pending;grade={need_g};pct={pct}",
                level="P0",
            )
            notes.append(f"Opp {opp_s} 补位失败(缺{need_g})")
            continue

        new_no = str(hit["StaffNo"])
        new_name = str(hit.get("Staff") or new_no)
        new_rows = []
        cur = b
        while cur and e and cur <= e:
            if not is_hard_blocked(cal, new_no, cur):
                ts = pd.Timestamp(cur)
                cal = cal[~(
                    (cal["StaffNo"].astype(str) == new_no)
                    & (cal["work_date"] == ts)
                    & (
                        cal["occupancy_type"].isna()
                        | (cal["occupancy_type"].astype(str).str.strip() == "")
                        | (cal["occupancy_type"].astype(str).str.lower() == "nan")
                    )
                )]
                new_rows.append({
                    "staff_name": new_name, "StaffNo": new_no, "work_date": ts,
                    "day_type": "workday", "occupancy_type": "tentative",
                    "occupancy_ref": ref or f"Opp {opp_s}",
                    "Opp_code": opp_s, "allocation_pct": pct,
                    "is_bookable": False, "last_updated": stamp,
                })
            cur = cur + timedelta(days=1) if cur else None
        if new_rows:
            cal = pd.concat([cal, pd.DataFrame(new_rows)], ignore_index=True)
            cal["work_date"] = pd.to_datetime(cal["work_date"])
        placed.add(new_no)
        span = f"{b.strftime('%Y/%m/%d')}–{e.strftime('%Y/%m/%d')}" if b and e else ""
        append_operation_log(
            operator="system",
            role="system",
            source="auto",
            action_type="backfill",
            opp_code=opp_s,
            staff_no=new_no,
            target_table="staff_calendar",
            target_key=f"{opp_s}|backfill|{new_no}",
            summary=(
                f"补位 {layer} · {opp_s} · "
                f"{old_name or staff_no}({staff_no})→{new_name}({new_no}) · {span}@{pct}%"
            ),
            flags=f"backfill_{layer}",
            level="P1",
        )
        notes.append(f"Opp {opp_s} 补位成功({layer}:{new_name})")

    if not changed:
        return cal, "", False, []
    staff_note = f"{old_name or staff_no}({staff_no}): " + ("；".join(notes) if notes else "无变更")
    return cal, staff_note, True, touched_opps
