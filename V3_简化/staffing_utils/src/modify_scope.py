"""修改项目 · 角色能力边界。

Partner 当前仅开放：本人项目筛选 + tentative→confirmed。
Admin 保持全功能。业务开关集中在此，页面只读标志位。
"""
from __future__ import annotations

from .auth import require_admin


def partner_confirm_only() -> bool:
    """True = Partner 修改页仅开放「变为 confirmed」，隐藏信息/甘特/保存等。"""
    return not require_admin()
