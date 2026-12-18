"""写库冲突 / 忙 / 产能失败（D2 三种文案）。"""
from __future__ import annotations


class WriteConflictError(Exception):
    BUSY = "busy"
    STALE = "stale"
    CAPACITY = "capacity"

    def __init__(self, kind: str, message: str):
        self.kind = str(kind or "")
        self.message = str(message or "")
        super().__init__(self.message)

    def ui_message(self) -> str:
        if self.kind == self.BUSY:
            return "系统忙，请稍后重试"
        if self.kind == self.STALE:
            return "该项目已被他人更新，请刷新后重试"
        if self.kind == self.CAPACITY:
            return self.message or "产能不足或档期冲突，请调整后重试"
        return self.message or "写库失败，请重试"
