"""阶段 C：加权随机抽签 + 拒绝锁死计数 + 抽签 session 闸门（落盘于 operation_log）。"""
from __future__ import annotations

import re
import uuid
from datetime import date
from pathlib import Path
from typing import List, Optional, Sequence, Set

import numpy as np
import pandas as pd

from . import config
from .recommend import recommend_for_slot
from .write_gateway import append_operation_log, load_operation_log


def _norm_opp(opp_code: str) -> str:
    opp = str(opp_code or "").strip()
    if opp.isdigit():
        opp = str(int(opp))
    return opp


def current_session_id() -> str:
    """当前 Streamlit 会话 id；刷新/新标签会变。失败时回退到 session_state 内稳定值。"""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx()
        if ctx is not None and getattr(ctx, "session_id", None):
            return str(ctx.session_id)
    except Exception:
        pass
    try:
        import streamlit as st

        key = "_tsns_draw_session_id"
        if key not in st.session_state:
            st.session_state[key] = uuid.uuid4().hex
        return str(st.session_state[key])
    except Exception:
        return "unknown"


def _unlock_mask(df: pd.DataFrame, opp: str) -> pd.Series:
    return (df["action_type"].astype(str) == "unlock") & (
        (df["opp_code"].astype(str) == opp)
        | (df["target_key"].astype(str).str.contains(re.escape(opp), na=False))
    )


def _last_unlock_at(opp_code: str, df: pd.DataFrame | None = None) -> str:
    opp = _norm_opp(opp_code)
    if not opp:
        return ""
    if df is None:
        df = load_operation_log()
    if df is None or df.empty:
        return ""
    unlocks = df[_unlock_mask(df, opp)]
    if unlocks.empty:
        return ""
    return str(unlocks["created_at"].max() or "")


def _after_last_unlock(df: pd.DataFrame, rows: pd.DataFrame, opp: str) -> pd.DataFrame:
    """保留 last unlock 之后的行；同秒撞车时按 DataFrame 行序（后写的 unlock 之后）。"""
    if rows is None or rows.empty:
        return rows
    unlocks = df[_unlock_mask(df, opp)]
    if unlocks.empty:
        return rows
    last_unlock = str(unlocks["created_at"].max() or "")
    # 最后一次 unlock 的行位置（同秒多条取最后）
    same_ts = unlocks[unlocks["created_at"].astype(str) == last_unlock]
    last_u_pos = int(same_ts.index.max()) if not same_ts.empty else int(unlocks.index.max())
    later = rows[rows["created_at"].astype(str) > last_unlock]
    same = rows[
        (rows["created_at"].astype(str) == last_unlock) & (rows.index > last_u_pos)
    ]
    if later.empty and same.empty:
        return rows.iloc[0:0]
    return pd.concat([later, same], axis=0)


def _parse_session_from_row(row) -> str:
    """session_id 优先取 after_snapshot；兼容 flags 里 session_id=。"""
    snap = str(row.get("after_snapshot") or "").strip()
    if snap.startswith("{"):
        try:
            import json

            obj = json.loads(snap)
            if isinstance(obj, dict) and obj.get("session_id"):
                return str(obj["session_id"])
        except Exception:
            pass
    elif snap:
        return snap
    flags = str(row.get("flags") or "")
    for part in flags.replace(";", ",").split(","):
        p = part.strip()
        if p.startswith("session_id="):
            return p.split("=", 1)[-1].strip()
        if p.startswith("session="):
            return p.split("=", 1)[-1].strip()
    return ""


def expand_grades(grade: str) -> list[str]:
    """同轨邻档：自身 ±1。B2→{B1,B2,B3}；A2→{A1,A2}。"""
    g = (grade or "").strip()
    if not g:
        return []
    for track in config.GRADE_TRACKS_ORDERED:
        if g in track:
            i = track.index(g)
            lo = max(0, i - 1)
            hi = min(len(track), i + 2)
            return list(track[lo:hi])
    return [g]


def pool_rank_label(staff_no: str, pool: pd.DataFrame | None) -> str:
    """得分降序后的名次：`{rank}/{total}`；测试过渡用。"""
    if pool is None or pool.empty or not str(staff_no or "").strip():
        return ""
    if "score" not in pool.columns or "StaffNo" not in pool.columns:
        return ""
    df = pool.sort_values(
        by=["score", "StaffNo"], ascending=[False, True], kind="mergesort",
    ).reset_index(drop=True)
    nos = df["StaffNo"].astype(str).tolist()
    total = len(nos)
    no = str(staff_no).strip()
    try:
        rank = nos.index(no) + 1
    except ValueError:
        return f"?/{total}"
    return f"{rank}/{total}"


def weighted_draw(pool: pd.DataFrame, *, rng: np.random.Generator | None = None) -> pd.Series | None:
    """按 score 加权轮盘抽 1 人。空池返回 None。

    s' = max(score, 2)  （新人地板：无匹配经历也不至于权重归零）
    w  = sqrt(s')       （凹函数：高分仍更高，但边际优势递减）
    P  = w / sum(w)
    """
    if pool is None or pool.empty:
        return None
    df = pool.sort_values(
        by=["score", "StaffNo"], ascending=[False, True], kind="mergesort",
    ).reset_index(drop=True)
    scores = pd.to_numeric(df["score"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    s_prime = np.maximum(scores, 2.0)
    weights = np.sqrt(s_prime)
    probs = weights / weights.sum()
    gen = rng or np.random.default_rng()
    idx = int(gen.choice(len(df), p=probs))
    return df.iloc[idx]


def draw_for_slot(
    grade: str,
    office,
    start,
    end,
    sectors: List[str],
    directions: List[str],
    client_types: List[str],
    occupancy_type: str = "confirmed",
    required_pct: float | int = 100,
    *,
    exclude_staff: Optional[Set[str]] = None,
    grades: Optional[Sequence[str]] = None,
    ignore_office: bool = False,
    cal: Optional[pd.DataFrame] = None,
    segments: Optional[Sequence] = None,
) -> tuple[pd.Series | None, pd.DataFrame]:
    """返回 (抽中行, 候选池)。grades 非空时用多职级池；ignore_office 放开 Location。

    segments：多段档期时按**各段占用%**验产能（与 Step1 预检 / 写库一致）；
    未传时仍用 start–end + required_pct 单段口径（补位等旧调用）。
    cal：传入时用该日历做产能/tentative 校验（补位同批必须传，避免重复抽同一人）。
    """
    from .create_assign import build_slot_candidate_pool

    exclude_staff = exclude_staff or set()
    grade_list = list(grades) if grades else ([grade] if grade else [])
    frames = []
    offices = [] if ignore_office else office
    segs = list(segments) if segments else None
    for g in grade_list or [""]:
        if segs:
            cand = build_slot_candidate_pool(
                grade=g or "",
                offices=offices,
                segments=segs,
                occupancy_type=occupancy_type,
                sectors=sectors,
                directions=directions,
                clients=client_types,
                ban_staff_nos=exclude_staff,
                cal=cal,
            )
        else:
            cand = recommend_for_slot(
                g, offices, start, end, sectors, directions, client_types,
                occupancy_type=occupancy_type, required_pct=required_pct,
                cal=cal,
            )
            if exclude_staff and cand is not None and not cand.empty:
                ban = {str(x) for x in exclude_staff}
                cand = cand[~cand["StaffNo"].astype(str).isin(ban)]
        if cand is not None and not cand.empty:
            frames.append(cand)
    if not frames:
        return None, pd.DataFrame()
    pool = pd.concat(frames, ignore_index=True).drop_duplicates("StaffNo")
    if exclude_staff and segs is None:
        # segments 路径已在 build_slot_candidate_pool 里 ban；单段路径上面已筛
        pool = pool[~pool["StaffNo"].astype(str).isin({str(x) for x in exclude_staff})]
    pool = pool.reset_index(drop=True)
    if pool.empty:
        return None, pool
    hit = weighted_draw(pool)
    return hit, pool


def slot_id(opp_code: str, slot_idx: int) -> str:
    return f"{opp_code}|slot{slot_idx}"


def slot_display(slot_idx: int) -> int:
    """slot_idx → 人类可读员工号（从 1 起，去除 1000 偏移）。"""
    i = int(slot_idx)
    return i - 999 if i >= 1000 else i + 1


def count_rejects(opp_code: str, slot_idx: int, *, df: pd.DataFrame | None = None) -> int:
    """未解锁的 reject 次数（同 opp+slot，且之后无 unlock）。"""
    if df is None:
        df = load_operation_log()
    if df is None or df.empty:
        return 0
    opp = _norm_opp(opp_code)
    key = slot_id(opp, int(slot_idx))
    rejects = df[
        (df["action_type"].astype(str) == "reject")
        & (df["opp_code"].astype(str) == opp)
        & (
            (df["target_key"].astype(str) == key)
            | (df["target_key"].astype(str).str.endswith(f"slot{slot_idx}"))
        )
    ]
    rejects = _after_last_unlock(df, rejects, opp)
    return len(rejects)


def is_slot_locked(opp_code: str, slot_idx: int, *, df: pd.DataFrame | None = None) -> bool:
    return count_rejects(opp_code, slot_idx, df=df) >= config.MAX_REJECT


def get_active_draw(opp_code: str, slot_idx: int, *, df: pd.DataFrame | None = None) -> dict | None:
    """unlock 窗口之后，该 Opp+员工最近一次 draw；无则 None。"""
    if df is None:
        df = load_operation_log()
    if df is None or df.empty:
        return None
    opp = _norm_opp(opp_code)
    key = slot_id(opp, int(slot_idx))
    draws = df[
        (df["action_type"].astype(str) == "draw")
        & (df["opp_code"].astype(str) == opp)
        & (
            (df["target_key"].astype(str) == key)
            | (df["target_key"].astype(str).str.endswith(f"slot{slot_idx}"))
        )
    ]
    draws = _after_last_unlock(df, draws, opp)
    if draws.empty:
        return None
    # 同窗口内取最后一次（行序 + 时间）
    row = draws.sort_values(["created_at"], kind="mergesort").iloc[-1]
    return {
        "opp_code": opp,
        "slot_idx": int(slot_idx),
        "session_id": _parse_session_from_row(row),
        "created_at": str(row.get("created_at") or ""),
        "staff_no": str(row.get("staff_no") or ""),
        "summary": str(row.get("summary") or ""),
    }


def draw_allowed(
    opp_code: str,
    slot_idx: int,
    *,
    session_id: str | None = None,
) -> tuple[bool, str]:
    """
    抽签闸门。
    2026-10-22：跨会话「已抽过签禁止重抽」暂关闭，一律允许（仍要求有 Opp）。
    原逻辑保留注释备查：无 draw→允许；同 session→允许；异 session→禁止。
    """
    opp = _norm_opp(opp_code)
    if not opp:
        return False, "请先填写 Opp. code（抽签占用按 Opp+员工落盘）。"
    _ = (slot_idx, session_id)  # 保留参数签名，便于日后恢复会话锁
    return True, ""


def log_draw(
    *,
    opp_code: str,
    slot_idx: int,
    staff_no: str = "",
    staff_name: str = "",
    operator: str = "",
    role: str = "",
    session_id: str | None = None,
    grade: str = "",
) -> str:
    """记录一次抽签占用。返回写入的 session_id。"""
    opp = _norm_opp(opp_code)
    sid = session_id or current_session_id()
    who = f"{staff_name}({staff_no})" if staff_name else (staff_no or "（待定）")
    g = str(grade or "").strip()
    grade_bit = f" · {g}" if g else ""
    append_operation_log(
        operator=operator or "unknown",
        role=role or "unknown",
        source="ui",
        action_type="draw",
        opp_code=opp,
        staff_no=str(staff_no or ""),
        target_table="staff_calendar",
        target_key=slot_id(opp, int(slot_idx)),
        summary=f"抽签 · Opp {opp} · 员工#{slot_display(slot_idx)}{grade_bit} · {who}",
        after_snapshot=sid,
        flags=f"draw;session_id={sid}" + (f";grade={g}" if g else ""),
        level="P1",
    )
    return sid


def opp_is_reject_locked(opp_code: str) -> bool:
    """该 Opp 是否仍有任一员工处于拒绝锁死（未 unlock）。"""
    opp = _norm_opp(opp_code)
    if not opp:
        return False
    return any(
        str(x.get("opp_code") or "") == opp and x.get("lock_type") == "reject"
        for x in list_locked_slot_keys()
    )


def mark_project_inactive(
    opp_code: str,
    *,
    operator: str = "",
    role: str = "",
    reason: str = "reject",
) -> bool:
    """项目已存在时：将 status 置 inactive。返回是否写库。

    reason: reject（抽签拒绝）| suspected_swap（疑似换人）等。
    """
    from src.data_loader import load_project_list
    from src.write_gateway import write_project_list

    opp = str(opp_code or "").strip()
    if opp.isdigit():
        opp = str(int(opp))
    if not opp:
        return False
    pl = load_project_list()
    if "status" not in pl.columns:
        pl["status"] = ""
    m = pl["Opp_code"].astype(str) == opp
    if not m.any():
        return False
    cur = str(pl.loc[m, "status"].iloc[0] or "").strip().lower()
    if cur == "inactive":
        return False
    pl.loc[m, "status"] = "inactive"
    reason_s = str(reason or "reject").strip().lower()
    if reason_s == "suspected_swap":
        action_type, level = "suspected_swap", "P0"
        summary = f"疑似换人 · status→inactive · {opp}"
    else:
        action_type, level = "reject", "P0"
        summary = f"拒绝锁死 · status→inactive · {opp}"
    write_project_list(
        pl.loc[m].copy(),
        action_type=action_type,
        source="ui",
        opp_code=opp,
        summary=summary,
        level=level,
        operator=operator or None,
        role=role or None,
        touched_opps=[opp],
        expected_versions={},
    )
    return True


def log_reject(
    *,
    opp_code: str,
    slot_idx: int,
    staff_no: str,
    staff_name: str = "",
    reason: str = "",
    operator: str = "",
    role: str = "",
) -> None:
    """普通拒绝 P1；达 MAX_REJECT 锁死本员工时写 P0（需管理员 unlock）。"""
    who = f"{staff_name}({staff_no})" if staff_name else staff_no
    prev = count_rejects(opp_code, int(slot_idx))
    will_lock = (prev + 1) >= int(config.MAX_REJECT)
    level = "P0" if will_lock else "P1"
    summary = (
        f"拒绝抽签 · Opp {opp_code} · 员工#{slot_display(slot_idx)} · {who}"
        + (f" · 原因:{reason}" if reason else "")
        + (" · 已锁死，待管理员解锁" if will_lock else "")
    )
    append_operation_log(
        operator=operator or "unknown",
        role=role or "unknown",
        source="ui",
        action_type="reject",
        opp_code=str(opp_code),
        staff_no=str(staff_no),
        target_table="staff_calendar",
        target_key=slot_id(str(opp_code), int(slot_idx)),
        summary=summary,
        flags="reject" + (";slot_locked" if will_lock else ""),
        level=level,
    )


def log_unlock(*, opp_code: str, operator: str = "", role: str = "", note: str = "") -> None:
    """追加 unlock：关闭该 Opp 下 reject 计数窗口与 draw session 占用（不删旧 log）。
    写 2 行日志：① status→active（PL 数据写盘）② admin unlock 清除锁死窗口。"""
    from src.data_loader import load_project_list
    from src.write_gateway import write_project_list

    opp = _norm_opp(opp_code)
    who = operator or "unknown"
    rl = role or "admin"

    # ① status→active（PL 数据写盘 + 日志）
    pl = load_project_list()
    if "status" not in pl.columns:
        pl["status"] = ""
    m = pl["Opp_code"].astype(str) == opp
    if m.any():
        pl.loc[m, "status"] = pl.loc[m, "status"].astype(object)
        pl.loc[m, "status"] = "active"
        if "updated_by" in pl.columns:
            pl["updated_by"] = pl["updated_by"].astype(object)
            pl.loc[m, "updated_by"] = who
        write_project_list(
            pl.loc[m].copy(),
            action_type="unlock",
            source="ui",
            opp_code=opp,
            summary=f"解锁 · status→active",
            level="P1",
            operator=who,
            role=rl,
            touched_opps=[opp],
            expected_versions={},
        )

    # ② admin unlock 清除锁死窗口
    append_operation_log(
        operator=who,
        role=rl,
        source="ui",
        action_type="unlock",
        opp_code=opp,
        target_table="project_list",
        target_key=opp,
        summary=(
            f"解锁 · admin unlock · 清除抽签占用与拒绝锁死窗口"
            + (f" · {note}" if note else "")
        ),
        flags="unlock",
        level="P1",
    )


def list_locked_slot_keys() -> list[dict]:
    """扫描 operation_log：当前仍有效的拒绝锁死 / 抽签占用（含尚未创建的 Opp）。"""
    df = load_operation_log()
    if df.empty:
        return []
    out: list[dict] = []
    seen: set[tuple] = set()

    def _slot_from_key(key: str) -> int | None:
        if "|slot" not in str(key):
            return None
        try:
            return int(str(key).rsplit("slot", 1)[-1])
        except ValueError:
            return None

    rejects = df[df["action_type"].astype(str) == "reject"]
    for _, r in rejects.iterrows():
        opp = _norm_opp(str(r.get("opp_code") or ""))
        slot_idx = _slot_from_key(str(r.get("target_key") or ""))
        if not opp or slot_idx is None:
            continue
        pair = ("reject", opp, slot_idx)
        if pair in seen:
            continue
        seen.add(pair)
        if is_slot_locked(opp, slot_idx, df=df):
            out.append({
                "lock_type": "reject",
                "opp_code": opp,
                "slot_idx": slot_idx,
                "slot_label": f"员工#{slot_display(slot_idx)}",
                "session_id": "",
                "staff_no": str(r.get("staff_no") or ""),
                "summary": str(r.get("summary") or ""),
            })

    draws = df[df["action_type"].astype(str) == "draw"]
    for _, r in draws.iterrows():
        opp = _norm_opp(str(r.get("opp_code") or ""))
        slot_idx = _slot_from_key(str(r.get("target_key") or ""))
        if not opp or slot_idx is None:
            continue
        pair = ("draw", opp, slot_idx)
        if pair in seen:
            continue
        active = get_active_draw(opp, slot_idx, df=df)
        if not active:
            continue
        seen.add(pair)
        out.append({
            "lock_type": "draw",
            "opp_code": opp,
            "slot_idx": slot_idx,
            "slot_label": f"员工#{slot_display(slot_idx)}",
            "session_id": str(active.get("session_id") or ""),
            "staff_no": str(active.get("staff_no") or ""),
            "summary": str(active.get("summary") or ""),
        })
    return out


def project_folder_name(opp_code: str, engagement_name: str, when: date | None = None) -> str:
    """uploads 子目录：YYYYMMDD_{Opp}_{Name清洗}。"""
    d = when or date.today()
    raw = f"{d.strftime('%Y%m%d')}_{opp_code}_{engagement_name or 'project'}"
    cleaned = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", raw, flags=re.UNICODE)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned[:120] or d.strftime("%Y%m%d")


def _opp_key_str(opp_code: str) -> str:
    return str(opp_code or "").strip()


def find_existing_upload_dirs(opp_code: str) -> list[Path]:
    """在 uploads/ 中查找该 Opp 已有文件夹（命名 YYYYMMDD_{Opp}_...）。"""
    key = _opp_key_str(opp_code)
    root = config.UPLOADS_DIR
    if not key or not root.is_dir():
        return []
    hits: list[Path] = []
    for p in root.iterdir():
        if not p.is_dir():
            continue
        # YYYYMMDD_Opp_Name… → 第二段为 Opp
        parts = p.name.split("_", 2)
        if len(parts) >= 2 and parts[1] == key:
            hits.append(p)
    # 日期前缀新 → 旧
    hits.sort(key=lambda x: x.name, reverse=True)
    return hits


def find_existing_upload_dir(opp_code: str) -> Path | None:
    """若已有同 Opp 文件夹则返回最新一个，否则 None。"""
    hits = find_existing_upload_dirs(opp_code)
    return hits[0] if hits else None


def ensure_project_upload_dir(opp_code: str, engagement_name: str) -> Path:
    """上传落盘：先检查 uploads 是否已有该 Opp 文件夹，有则复用，无则新建。"""
    config.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    existing = find_existing_upload_dir(opp_code)
    if existing is not None and existing.is_dir():
        return existing
    folder = config.UPLOADS_DIR / project_folder_name(opp_code, engagement_name)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _safe_under_uploads(path: Path) -> Path | None:
    """解析后必须落在 UPLOADS_DIR 内，否则拒绝。"""
    try:
        root = config.UPLOADS_DIR.resolve()
        resolved = path.resolve()
        resolved.relative_to(root)
        return resolved
    except (OSError, ValueError):
        return None


def resolve_upload_path(rel: str) -> Path | None:
    """相对 staffing_utils/ 的路径 → 绝对路径；不存在或不在 uploads 下返回 None。"""
    s = (rel or "").strip().replace("\\", "/")
    if not s or ".." in s.split("/"):
        return None
    candidate = (config.UTILS_ROOT / s).resolve()
    safe = _safe_under_uploads(candidate)
    if safe is None or not safe.is_file():
        return None
    return safe


def merge_material_paths(existing: str, new_rels: list[str] | str) -> str:
    """合并 material_path（; 分隔），去重保序。"""
    parts: list[str] = []
    seen: set[str] = set()
    for raw in (existing or "",):
        for p in str(raw).split(";"):
            t = p.strip().replace("\\", "/")
            if t and t.lower() not in ("nan", "none") and t not in seen:
                seen.add(t)
                parts.append(t)
    extra = new_rels if isinstance(new_rels, list) else str(new_rels or "").split(";")
    for p in extra:
        t = str(p or "").strip().replace("\\", "/")
        if t and t.lower() not in ("nan", "none") and t not in seen:
            seen.add(t)
            parts.append(t)
    return ";".join(parts)


def list_project_material_files(opp_code: str, material_path: str = "") -> list[dict]:
    """项目资料：PL material_path ∪ Opp 文件夹扫描；仅返回磁盘上真实存在的安全文件。"""
    found: dict[str, dict] = {}  # abs path str → meta

    def _add(path: Path) -> None:
        safe = _safe_under_uploads(path)
        if safe is None or not safe.is_file():
            return
        key = str(safe)
        if key in found:
            return
        try:
            rel = str(safe.relative_to(config.UTILS_ROOT.resolve())).replace("\\", "/")
        except ValueError:
            return
        found[key] = {
            "name": safe.name,
            "rel": rel,
            "path": safe,
            "size": safe.stat().st_size,
        }

    for part in str(material_path or "").split(";"):
        hit = resolve_upload_path(part)
        if hit is not None:
            _add(hit)

    for folder in find_existing_upload_dirs(opp_code):
        if not folder.is_dir():
            continue
        for f in sorted(folder.iterdir()):
            if f.is_file() and f.name != ".gitkeep":
                _add(f)

    return sorted(found.values(), key=lambda x: x["name"].lower())


def save_upload_files(opp_code: str, engagement_name: str, files: list[tuple[str, bytes]]) -> list[str]:
    """写入项目文件夹（自动复用已有 Opp 目录）；返回相对 UTILS_ROOT 的路径列表。"""
    if not files:
        return []
    folder = ensure_project_upload_dir(opp_code, engagement_name)
    rels: list[str] = []
    for raw_name, data in files:
        name = Path(str(raw_name or "file")).name or "file"
        dest = folder / name
        dest.write_bytes(data or b"")
        rels.append(str(dest.relative_to(config.UTILS_ROOT)).replace("\\", "/"))
    return rels
