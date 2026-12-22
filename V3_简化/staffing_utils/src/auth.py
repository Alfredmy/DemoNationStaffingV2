"""账号认证与 session 角色（阶段 A）。"""
from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from . import config

_USER_COLS = ("account", "password", "role", "name", "staff_no")


def load_users() -> pd.DataFrame:
    if config.DB_BACKEND == "sqlite":
        from .sqlite_store import load_users_df
        df = load_users_df()
    else:
        path = config.USER_CSV
        if not path.exists():
            from .migrate_phase_a import ensure_user_csv
            ensure_user_csv()
        df = pd.read_csv(path, dtype=str).fillna("")
        df.columns = [str(c).strip() for c in df.columns]
    for col in _USER_COLS:
        if col not in df.columns:
            df[col] = ""
        df[col] = df[col].astype(str).str.strip()
    # 兼容旧种子：partner01 无 staff_no 时补 Ryan Deng 工号
    mask = (df["account"] == "partner01") & (df["staff_no"] == "")
    if mask.any():
        df.loc[mask, "staff_no"] = "SHOFS17"
        if (df.loc[mask, "name"] == "").any() or (df.loc[mask, "name"] == "演示合伙人").any():
            df.loc[mask, "name"] = "Ryan Deng"
        save_users(df)
    return df.reset_index(drop=True)


def save_users(df: pd.DataFrame) -> None:
    out = df.copy()
    for col in _USER_COLS:
        if col not in out.columns:
            out[col] = ""
    out = out[list(_USER_COLS)]
    if config.DB_BACKEND == "sqlite":
        from .sqlite_store import save_users_df
        save_users_df(out)
        return
    config.USER_CSV.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(config.USER_CSV, index=False, encoding="utf-8-sig")


def authenticate(account: str, password: str) -> dict[str, str] | None:
    acc = (account or "").strip()
    pwd = password or ""
    if not acc:
        return None
    users = load_users()
    hit = users[users["account"] == acc]
    if hit.empty:
        return None
    row = hit.iloc[0]
    if str(row["password"]) != pwd:
        return None
    return {
        "account": str(row["account"]),
        "role": str(row["role"]).strip().lower() or "partner",
        "name": str(row["name"]),
        "staff_no": str(row.get("staff_no") or "").strip(),
    }


def _clear_user_workspace_state() -> None:
    """退出/换账号：清掉申请/修改等业务草稿，避免串号。"""
    prefixes = (
        "tsns_cp_",
        "tsns_mp_",
        "tsns_npt_",
        "tsns_da_",
        "tsns_ua_",
        "tsns_ol_",
        "tsns_nc_",
        "tsns_rf_",
        "tsns_sm_",
        "tsns_cv_",
        "tsns_dx_",
        "_tsns_",
    )
    exact = {
        "tsns_module",
        "tsns_page_title",
        "tsns_calendar_ensured",
        "tsns_auth_user",
        "tsns_reset_db_confirm",
        "tsns_reset_db_flash",
        "tsns_backup_db_flash",
        "tsns_expire_stale_confirm",
        "tsns_expire_stale_flash",
    }
    for k in list(st.session_state.keys()):
        if not isinstance(k, str):
            continue
        if k in exact or any(k.startswith(p) for p in prefixes):
            st.session_state.pop(k, None)


def record_login_success(user: dict[str, str]) -> None:
    """登录成功时写一条 operation_log。写日志失败不影响登录。"""
    account = str(user.get("account") or "").strip()
    role = str(user.get("role") or "").strip().lower()
    name = str(user.get("name") or "").strip()
    staff_no = str(user.get("staff_no") or "").strip()
    summary = f"账号登录 · {account}"
    if name:
        summary += f" · {name}"
    if role:
        summary += f" · {role}"
    try:
        from .write_gateway import append_operation_log

        append_operation_log(
            operator=account,
            role=role,
            source="ui",
            action_type="login",
            opp_code="",
            staff_no=staff_no,
            target_table="users",
            target_key=account,
            summary=summary,
            flags="login_success",
            level="P2",
        )
    except Exception:
        pass


def login_session(user: dict[str, str]) -> None:
    prev = str(st.session_state.get(config.AUTH_ACCOUNT_KEY) or "")
    new_acc = str(user.get("account") or "")
    if prev and new_acc and prev != new_acc:
        _clear_user_workspace_state()
    st.session_state[config.AUTH_KEY] = True
    st.session_state[config.AUTH_ACCOUNT_KEY] = user.get("account", "")
    st.session_state[config.AUTH_NAME_KEY] = user.get("name", "")
    st.session_state[config.AUTH_STAFF_NO_KEY] = user.get("staff_no", "")
    st.session_state[config.AUTH_ROLE_KEY] = (user.get("role") or "partner").strip().lower()


def logout_session() -> None:
    _clear_user_workspace_state()
    for k in (
        config.AUTH_KEY,
        config.AUTH_ACCOUNT_KEY,
        config.AUTH_NAME_KEY,
        config.AUTH_STAFF_NO_KEY,
        config.AUTH_ROLE_KEY,
        config.PHASE_A_MIGRATED_KEY,
        config.PHASE_B_MIGRATED_KEY,
        "tsns_calendar_ensured",
        "tsns_auth_user",  # legacy
    ):
        st.session_state.pop(k, None)


def is_authenticated() -> bool:
    return bool(st.session_state.get(config.AUTH_KEY))


def current_account() -> str:
    return str(st.session_state.get(config.AUTH_ACCOUNT_KEY) or "")


def current_name() -> str:
    return str(st.session_state.get(config.AUTH_NAME_KEY) or "")


def current_staff_no() -> str:
    return str(st.session_state.get(config.AUTH_STAFF_NO_KEY) or "").strip()


def current_role() -> str:
    return str(st.session_state.get(config.AUTH_ROLE_KEY) or "").strip().lower()


def require_admin() -> bool:
    """当前为 admin 返回 True；否则 False（调用方负责提示）。"""
    return current_role() == "admin"


def operator_context() -> dict[str, Any]:
    return {
        "operator": current_account() or "unknown",
        "role": current_role() or "unknown",
        "name": current_name() or "",
        "staff_no": current_staff_no() or "",
    }
