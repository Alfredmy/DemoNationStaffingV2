"""tentative → confirmed 转化 + Layer1/2 自动补位。"""
from __future__ import annotations

from datetime import timedelta
from typing import Iterable, Optional

import pandas as pd

from . import config
from .auth import current_account, current_role
from .budget import holidays_from_calendar
from .capacity import check_capacity
from .data_loader import clear_data_cache, load_all, load_project_list, normalize_opp_code
from .data_writer import now_stamp
from .lottery import draw_for_slot, expand_grades
from .write_gateway import (
    append_operation_log,
    write_project_experience,
    write_project_list,
    write_staff_calendar,
)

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
        return False, "项目已是 confirmed，无需转化。"
    if occ != "tentative":
        return False, f"仅 tentative 可转化（当前 {occ or '空'}）。"

    # 转化写库前拉最新日历再验产能
    clear_data_cache()
    cal = load_all()["calendar"].copy()
    if not pd.api.types.is_datetime64_any_dtype(cal["work_date"]):
        cal["work_date"] = pd.to_datetime(cal["work_date"])
    holidays = holidays_from_calendar()
    stamp = now_stamp()
    who = current_account() or ""
    role = current_role() or ""
    proj_name = str(row.get("Engagement_Name") or "")
    old_em_no = str(row.get("EM_StaffNo") or "").strip()
    new_em_no = str(em_staff_no or "").strip() or old_em_no
    em_changed = bool(old_em_no and new_em_no and old_em_no != new_em_no)

    # 本项目在项人员与区间
    mine = cal[
        (cal["Opp_code"].map(normalize_opp_code) == key)
        & (cal["occupancy_type"].astype(str).str.lower() == "tentative")
    ].copy()
    if mine.empty:
        return False, "本项目日历无 tentative 占用，无法转化。"

    staff_df = load_all()["staff"]
    from .auth import require_admin
    mask_id = not require_admin()
    nos_ordered = sorted({str(x) for x in mine["StaffNo"].astype(str).tolist()})

    # 验产能：排除本 Opp 旧 tentative 后，真实产能是否够各人 pct（按 confirmed）
    for no, sub in mine.groupby(mine["StaffNo"].astype(str)):
        pct = 100.0
        if "allocation_pct" in sub.columns and sub["allocation_pct"].notna().any():
            try:
                pct = float(sub["allocation_pct"].dropna().iloc[0])
            except (TypeError, ValueError):
                pct = 100.0
        if pct not in (50.0, 100.0):
            pct = 100.0
        b, e = _to_date(sub["work_date"].min()), _to_date(sub["work_date"].max())
        if not b or not e:
            continue
        cap = check_capacity(
            no, b, e, "confirmed", pct, cal=cal, holidays=holidays, exclude_opp=str(key),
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
                hit = staff_df[staff_df["StaffNo"].astype(str) == str(no)]
                nm = str(hit.iloc[0].get("Staff") or no) if not hit.empty else no
                label = f"{nm}({no})"
                tip = "请下调该人占用%，或先处理与其它 confirmed/leave/training/EM意向 的冲突后再转化。"
            detail = cap.reasons[0] if cap.reasons else "区间不可订"
            return False, (
                f"转化验产能失败：{label} 需 confirmed {pct:.0f}% · {detail}。"
                f"{tip}"
            )
    # 转化时更换 EM：释放旧人 tentative 占用，写入新人 confirmed 占用
    if em_changed:
        from .em_rules import is_em_grade
        em_hit = staff_df[staff_df["StaffNo"].astype(str) == str(new_em_no)]
        if em_hit.empty:
            return False, f"未找到新 EM 工号 {new_em_no}"
        em_grade = str(em_hit.iloc[0].get("Grade") or "")
        if not is_em_grade(em_grade):
            return False, f"新 EM 职级 {em_grade} 不在允许范围"
        # 旧 EM 区间
        old_sub = mine[mine["StaffNo"].astype(str) == str(old_em_no)]
        if old_sub.empty:
            b_em = _to_date(row.get("project_begin"))
            e_em = _to_date(row.get("project_end"))
            em_pct = 100
        else:
            b_em = _to_date(old_sub["work_date"].min())
            e_em = _to_date(old_sub["work_date"].max())
            em_pct = 100
            if "allocation_pct" in old_sub.columns and old_sub["allocation_pct"].notna().any():
                try:
                    em_pct = int(float(old_sub["allocation_pct"].dropna().iloc[0]))
                except (TypeError, ValueError):
                    em_pct = 100
            if em_pct not in (50, 100):
                em_pct = 100
        if b_em and e_em:
            cap_em = check_capacity(
                new_em_no, b_em, e_em, "confirmed", em_pct,
                cal=cal, holidays=holidays, exclude_opp=str(key),
            )
            if not cap_em.ok:
                return False, (
                    f"新 EM 产能不足：{new_em_no} · "
                    f"{cap_em.reasons[0] if cap_em.reasons else '区间不可订'}"
                )
        # 删旧 EM 本 Opp 行
        drop_old = (
            (cal["Opp_code"].map(normalize_opp_code) == key)
            & (cal["StaffNo"].astype(str) == str(old_em_no))
            & (cal["occupancy_type"].astype(str).str.lower() == "tentative")
        )
        cal = cal.loc[~drop_old].copy()
        # 写新 EM confirmed 行
        em_rec = em_hit.iloc[0]
        new_em_rows = []
        cur = b_em
        while cur and e_em and cur <= e_em:
            if cur.weekday() < 5 and cur not in holidays:
                new_em_rows.append({
                    "staff_name": em_rec.get("Staff"), "StaffNo": new_em_no,
                    "work_date": pd.Timestamp(cur), "day_type": "workday",
                    "occupancy_type": "confirmed", "occupancy_ref": proj_name,
                    "Opp_code": key, "allocation_pct": em_pct,
                    "is_bookable": False, "last_updated": stamp,
                })
            cur = cur + timedelta(days=1)
        if new_em_rows:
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
        em_hit2 = staff_df[staff_df["StaffNo"].astype(str) == str(new_em_no)]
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

    write_project_list(
        pl,
        action_type="convert",
        source="ui",
        opp_code=str(key),
        summary=f"转化为 confirmed · {proj_name} · {people_txt}",
        level="P1",
        operator=who,
        role=role,
    )
    write_staff_calendar(
        cal,
        action_type="convert",
        source="ui",
        opp_code=str(key),
        summary="",
        level="P1",
        operator=who,
        role=role,
        skip_log=True,
    )

    # 经历在转为 confirmed 时才落盘
    exp = load_all()["experience"].copy()
    if "Opp_code" in exp.columns and not exp.empty:
        exp_opp = exp["Opp_code"].map(normalize_opp_code)
        exp = exp[exp_opp != key].copy()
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
    if new_exp:
        exp = pd.concat([exp, pd.DataFrame(new_exp)], ignore_index=True)
    write_project_experience(
        exp,
        action_type="convert",
        source="ui",
        opp_code=str(key),
        staff_no=",".join(staff_taken),
        summary="",
        level="P1",
        operator=who,
        role=role,
        skip_log=True,
    )

    extra = release_tentatives_for_confirmed_staff(staff_taken, exclude_opp=str(key))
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
) -> str:
    """confirmed 占用优先：其它 tentative 仅在「日期重叠且重叠日产能合计 >100%」时
    移除并 Layer1→2 补位；无重叠、或重叠但 confirmed%+tentative%≤100 的意向保留。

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

    write_staff_calendar(
        cal,
        action_type="backfill",
        source="auto",
        operator="system",
        role="system",
        opp_code=",".join(opp_codes),
        staff_no=",".join(nos),
        summary=f"补位 · confirmed {exclude_opp} 带走 · {('；'.join(all_notes)) or '无变更'}",
        level="P1",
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
    holidays = holidays_from_calendar()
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
        # （同人同 Opp 写回会被 (StaffNo,date,Opp) 去重吞掉，导致坑位净减少）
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
                    f"补位失败 · {opp_s} · 原 {old_name or staff_no}({staff_no}) "
                    f"· {span}@{pct}% · 无候选人"
                ),
                flags="slot_pending",
                level="P0",
            )
            notes.append(f"Opp {opp_s} 补位失败(slot_pending)")
            continue

        new_no = str(hit["StaffNo"])
        new_name = str(hit.get("Staff") or new_no)
        new_rows = []
        cur = b
        while cur and e and cur <= e:
            if cur.weekday() < 5 and cur not in holidays:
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
