"""阶段 D · 疑似换人：窗口内「加人 + 放人」→ P0 + 整项目 inactive（unlock 后清除）。

检测信号（按优先级）：
1. 本次保存 force_from_batch（同一次既有 adding 又有 releasing）
2. flags 结构化：`add=工号,…;release=工号,…`（modify 合并行；与 flags 的 `;` 不冲突）
3. 历史 action_type = add / release（旧日志）
4. summary 文案兜底：含「新增」/「删除」或旧式 `+` / `−`
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Iterable

import pandas as pd

from . import config
from .auth import current_account, current_role
from .write_gateway import append_operation_log, load_operation_log


def _norm_opp(opp_code: str) -> str:
    s = str(opp_code or "").strip()
    if s.isdigit():
        return str(int(s))
    return s


def build_personnel_flag(
    added: Iterable[str] | None = None,
    released: Iterable[str] | None = None,
) -> str:
    """生成 `add=A,B;release=C`；无人事加减时返回空串。"""
    add_nos = [str(n).strip() for n in (added or []) if str(n).strip()]
    rel_nos = [str(n).strip() for n in (released or []) if str(n).strip()]
    parts: list[str] = []
    if add_nos:
        parts.append("add=" + ",".join(dict.fromkeys(add_nos)))
    if rel_nos:
        parts.append("release=" + ",".join(dict.fromkeys(rel_nos)))
    return ";".join(parts)


def merge_log_flags(*parts: str) -> str:
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        for bit in str(p or "").split(";"):
            b = bit.strip()
            if b and b not in seen:
                seen.add(b)
                out.append(b)
    return ";".join(out)


def parse_personnel_flag(flags) -> tuple[set[str], set[str]]:
    """从 flags 解析 add=/release=（及旧版 personnel=+A,-B）→ (added, released)。"""
    added: set[str] = set()
    released: set[str] = set()
    for part in str(flags or "").split(";"):
        part = part.strip()
        low = part.lower()
        if low.startswith("add="):
            for tok in part.split("=", 1)[1].split(","):
                t = tok.strip()
                if t:
                    added.add(t)
        elif low.startswith("release=") or low.startswith("delete="):
            for tok in part.split("=", 1)[1].split(","):
                t = tok.strip()
                if t:
                    released.add(t)
        elif low.startswith("personnel="):
            # 兼容曾用人员=+A,-B（若整段未被 ; 拆坏）
            body = part.split("=", 1)[1].strip()
            for tok in body.split(","):
                tok = tok.strip()
                if tok.startswith("+") and len(tok) > 1:
                    added.add(tok[1:].strip())
                elif tok.startswith("-") and len(tok) > 1:
                    released.add(tok[1:].strip())
    added.discard("")
    released.discard("")
    return added, released


def _legacy_summary_has_add_release(summary: str) -> tuple[bool, bool]:
    """旧/新 summary 文案兜底（无 personnel= 时）。"""
    s = str(summary or "")
    has_add = ("新增 " in s) or (" · +" in s) or bool(re.search(r"(?:^|[·\s])\+[A-Za-z0-9]", s))
    # 删除 / 全角减号 − / 旧 summary「 · −Name」
    has_rel = (
        ("删除 " in s)
        or (" · −" in s)
        or bool(re.search(r"(?:^|[·\s])−[A-Za-z0-9\u4e00-\u9fff]", s))
    )
    return has_add, has_rel


def row_has_personnel_add_release(row) -> tuple[bool, bool]:
    """单行日志是否含加人 / 放人信号。"""
    if hasattr(row, "get"):
        at = str(row.get("action_type") or "").strip().lower()
        flags = row.get("flags")
        summary = row.get("summary")
    else:
        at = str(getattr(row, "action_type", "") or "").strip().lower()
        flags = getattr(row, "flags", "")
        summary = getattr(row, "summary", "")

    has_add = at == "add"
    has_rel = at in ("release", "delete")
    a, r = parse_personnel_flag(flags)
    if a:
        has_add = True
    if r:
        has_rel = True
    sa, sr = _legacy_summary_has_add_release(str(summary or ""))
    return has_add or sa, has_rel or sr


def _after_last_unlock(df: pd.DataFrame, subset: pd.DataFrame, opp: str) -> pd.DataFrame:
    """只保留「最后一次 unlock 之后」追加的行。

    按 CSV 追加顺序（行号）切割，避免同秒 created_at 导致 unlock 清不掉同秒写入的锁。
    """
    if df.empty or subset.empty:
        return subset
    base = df.reset_index(drop=True)
    unlocks = base[
        (base["action_type"].astype(str) == "unlock")
        & (base["opp_code"].astype(str) == opp)
    ]
    if unlocks.empty:
        return subset
    last_i = int(unlocks.index.max())
    # subset 可能是视图：用 log_id 对齐到 base 行号
    if "log_id" in base.columns and "log_id" in subset.columns:
        after_ids = set(base.loc[base.index > last_i, "log_id"].astype(str).tolist())
        return subset[subset["log_id"].astype(str).isin(after_ids)].copy()
    # 回退：时间严格晚于 unlock（同秒不算之后）
    last_ts = pd.to_datetime(base.loc[last_i, "created_at"], errors="coerce")
    sub = subset.copy()
    sub["_ts"] = pd.to_datetime(sub["created_at"], errors="coerce")
    return sub[sub["_ts"].notna() & (sub["_ts"] > last_ts)].drop(columns=["_ts"], errors="ignore")


def is_swap_locked(opp_code: str, *, df: pd.DataFrame | None = None) -> bool:
    """unlock 之后是否存在未处理的 suspected_swap 告警。"""
    opp = _norm_opp(opp_code)
    if not opp:
        return False
    if df is None:
        df = load_operation_log()
    if df is None or df.empty:
        return False
    hits = df[
        (df["opp_code"].astype(str) == opp)
        & (
            (df["action_type"].astype(str) == "suspected_swap")
            | (df["flags"].astype(str).str.contains("suspected_swap", na=False))
        )
    ]
    hits = _after_last_unlock(df, hits, opp)
    return not hits.empty


def swap_locked_opp_set(opp_codes: list | set | None = None) -> set[str]:
    """一次读日志，返回当前仍被疑似换人锁定的 Opp 集合。

    opp_codes 非空时只检查这些 Opp（修改页筛选结果用）。
    """
    df = load_operation_log()
    if df.empty:
        return set()
    hits = df[
        (df["action_type"].astype(str) == "suspected_swap")
        | (df["flags"].astype(str).str.contains("suspected_swap", na=False))
    ]
    if hits.empty:
        return set()
    candidates = {_norm_opp(str(x)) for x in hits["opp_code"].tolist() if str(x).strip()}
    candidates.discard("")
    if opp_codes is not None:
        want = {_norm_opp(str(o)) for o in opp_codes if str(o).strip()}
        candidates &= want
    locked: set[str] = set()
    for opp in candidates:
        sub = hits[hits["opp_code"].astype(str).map(_norm_opp) == opp]
        if not _after_last_unlock(df, sub, opp).empty:
            locked.add(opp)
    return locked


def detect_and_flag_swap(
    opp_code: str,
    *,
    operator: str = "",
    role: str = "",
    force_from_batch: bool = False,
) -> str:
    """
    检测 SWAP_WINDOW_DAYS 内（且 unlock 之后）是否同时存在加人与放人。
    若是且尚未锁死 → 写 suspected_swap P0、status→inactive，返回提示文案；否则返回空串。
    force_from_batch：本次保存同时含新增与释放时强制触发。
    """
    opp = _norm_opp(opp_code)
    if not opp:
        return ""
    if is_swap_locked(opp):
        return ""

    df = load_operation_log()
    if df.empty and not force_from_batch:
        return ""

    window_ok = bool(force_from_batch)
    if not window_ok and not df.empty:
        scoped = df[df["opp_code"].astype(str) == opp].copy()
        scoped = _after_last_unlock(df, scoped, opp)
        if not scoped.empty:
            scoped["_ts"] = pd.to_datetime(scoped["created_at"], errors="coerce")
            cutoff = datetime.now() - timedelta(days=int(config.SWAP_WINDOW_DAYS))
            recent = scoped[scoped["_ts"].notna() & (scoped["_ts"] >= cutoff)]
            has_add = False
            has_rel = False
            for _, r in recent.iterrows():
                a, b = row_has_personnel_add_release(r)
                has_add = has_add or a
                has_rel = has_rel or b
                if has_add and has_rel:
                    break
            window_ok = has_add and has_rel

    if not window_ok:
        return ""

    who = operator or current_account() or "system"
    r = role or current_role() or "system"
    append_operation_log(
        operator=who,
        role=r,
        source="auto",
        action_type="suspected_swap",
        opp_code=opp,
        staff_no="",
        target_table="project_list",
        target_key=opp,
        summary=(
            f"疑似换人 · {opp} · {config.SWAP_WINDOW_DAYS} 日内 +人 −人 → inactive，待解锁"
        ),
        flags="suspected_swap",
        level="P0",
    )
    try:
        from .lottery import mark_project_inactive
        mark_project_inactive(opp, operator=who, role=r, reason="suspected_swap")
    except Exception:
        pass
    return (
        f"疑似换人已锁定（Opp {opp}）：{config.SWAP_WINDOW_DAYS} 日内同时有新增与释放，"
        "项目已置 inactive，任何修改均已拦截。请管理员在「修改项目」解锁。"
    )
