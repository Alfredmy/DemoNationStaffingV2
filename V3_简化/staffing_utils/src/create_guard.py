"""写库 / 慢查询防重复点击：新建 / 申请 / 修改 / 转化 / EM 检索 / NPT 共用。

流程：按钮 → request_write(kind) + rerun（按钮立即 disabled）
→ 下一帧 pending_write_kind() 匹配时 spinner 执行 → finish_write。
"""
from __future__ import annotations

import streamlit as st

_LOCK = "tsns_cp_write_lock"
_PENDING = "tsns_cp_write_pending"

# 兼容旧调用（新建默认文案）
BUSY_MSG = "正在创建中，请勿重复点击…"

_BUSY_BY_KIND = {
    "create": "正在创建中，请勿重复点击…",
    "apply": "正在提交申请，请勿重复点击…",
    "modify": "正在保存修改，请勿重复点击…",
    "convert": "正在转化并写库，请勿重复点击…",
    "em_query": "正在检索可用 EM，请稍候…",
    "em_refresh": "正在刷新可用 EM，请稍候…",
    "npt_add": "正在新增非项目时间，请勿重复点击…",
    "staff_add": "正在登记入职并更新日历，请勿重复点击…",
    "staff_leave": "正在登记离职并更新日历，请勿重复点击…",
    "staff_edit": "正在保存员工资料并更新系统，请勿重复点击…",
    "staff_plan": "正在更新入离职日期并重画日历，请勿重复点击…",
    "staff_sync_leave": "正在清理已离职员工，请勿重复点击…",
    "expire_stale_tentatives": "正在清理过期意向项目，请勿重复点击…",
    "calendar_extend": "正在延长日历并写库，请勿重复点击…",
    "calendar_patch": "正在修订假日/调休并写库，请勿重复点击…",
    "db_backup": "正在备份数据库，请勿重复点击…",
    "export_staff_list": "正在生成员工花名册，请稍候…",
    "export_calendar": "正在生成排班日历，请稍候…",
    "export_project_list": "正在生成项目列表，请稍候…",
    "export_zip": "正在打包整库 ZIP，请稍候…",
}


def is_write_busy() -> bool:
    return bool(st.session_state.get(_LOCK))


def pending_write_kind() -> str | None:
    k = st.session_state.get(_PENDING)
    return str(k) if k else None


def busy_message(kind: str | None = None) -> str:
    k = str(kind or pending_write_kind() or "").strip()
    return _BUSY_BY_KIND.get(k, BUSY_MSG)


def request_write(kind: str) -> None:
    """记下待执行写库；下一次 rerun 再真正执行（按钮立即禁用）。"""
    st.session_state[_LOCK] = True
    st.session_state[_PENDING] = str(kind)


def finish_write() -> None:
    st.session_state.pop(_PENDING, None)
    st.session_state.pop(_LOCK, None)


def show_busy_banner(kind: str | None = None) -> None:
    if is_write_busy():
        st.info(f"⏳ {busy_message(kind)}")
