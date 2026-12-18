"""Partner 预定窗口：本周 + 往后 4 整周（周一为一周起点；下周 = W+1）。"""
from __future__ import annotations

from datetime import date, timedelta


def partner_begin_max(*, today: date | None = None) -> date:
    """项目开始日最远可选：当前周周一起算 W+4 的周日。

    例：今天为周一 12/14 → W+0=12/14–20 … W+4=1/11–17 → 返回 1/17。
    """
    today = today or date.today()
    week_monday = today - timedelta(days=today.weekday())  # Mon=0
    return week_monday + timedelta(weeks=4, days=6)


def partner_begin_ok(d: date | None, *, today: date | None = None) -> bool:
    """None 视为未填（由必填校验处理）；过去日期允许。"""
    if d is None:
        return True
    return d <= partner_begin_max(today=today)
