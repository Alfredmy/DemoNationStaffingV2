"""枚举值。

内置默认在本文件；运行时优先读 `0 Database/enums.json`（数据管理页维护）。
业务代码请用 `enums.GRADES` / `enums.get("Grade")` —— 二者都会走统一加载。
"""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from . import config

# ----- 内置默认（enums.json 缺失或某类缺失时回退）-----
_DEFAULT_GRADES = ["P", "E", "D", "C", "B1", "B2", "B3", "A1", "A2", "S", "Intern", "Other"]
_DEFAULT_LOCATIONS = ["BJ", "CD", "CQ", "GZ", "HK", "HZ", "NJ", "SH", "SZ"]
_DEFAULT_REGIONS = [
    "NCN TS",
    "ECN - SH & HZ TS",
    "ECN - Nanjing TS",
    "CD TS",
    "SCN",
    "HK",
    "FS - HK",
    "FS - Mainland",
    "Editor",
    "Other",
]
_DEFAULT_CN_HK = ["CN", "HK"]
_DEFAULT_PROJECT_DIRECTIONS = ["Domestic", "Outbound"]
_DEFAULT_CLIENT_TYPES = ["MNC", "PEVC", "SOE", "Other"]
_DEFAULT_SECTORS = [
    "IM - Auto",
    "TMT",
    "Life Sciences",
    "Real Estate & Building",
    "Mining",
    "Consumer & Retail",
    "Business service",
    "ENR",
    "Infrastructure",
    "Agriculture",
    "AI",
]
_DEFAULT_PROJECT_ROLES = ["EP", "EM", "Member"]
_DEFAULT_DAY_TYPES = ["workday", "weekend", "holiday"]
_DEFAULT_OCCUPANCY_TYPES_PROJECT = ["tentative", "confirmed"]
_DEFAULT_LEAVE_REFS = ["AL", "S", "E", "ML", "PL"]
_DEFAULT_TRAINING_REFS = ["T", "OT"]
_DEFAULT_CURRENCY = ["CNY", "HKD"]

DEFAULT_CATEGORIES: dict[str, list[str]] = {
    "Location": list(_DEFAULT_LOCATIONS),
    "Grade": list(_DEFAULT_GRADES),
    "Region": list(_DEFAULT_REGIONS),
    "CN_HK": list(_DEFAULT_CN_HK),
    "Project_direction": list(_DEFAULT_PROJECT_DIRECTIONS),
    "Client_type": list(_DEFAULT_CLIENT_TYPES),
    "Sector": list(_DEFAULT_SECTORS),
    "Project_Role": list(_DEFAULT_PROJECT_ROLES),
    "day_type": list(_DEFAULT_DAY_TYPES),
    "occupancy_type": list(_DEFAULT_OCCUPANCY_TYPES_PROJECT),
    "leave_ref": list(_DEFAULT_LEAVE_REFS),
    "training_ref": list(_DEFAULT_TRAINING_REFS),
    "Currency": list(_DEFAULT_CURRENCY),
}

# 展示序（高→低）。排班日历排除 P/E/M；修改页甘特另将 EM 角色置顶
GRADE_DISPLAY_ORDER = ("P", "E", "D", "C", "B3", "B2", "B1", "A2", "A1", "S", "Intern", "Other")
_GRADE_DISPLAY_RANK = {str(g).upper(): (i + 1) * 10 for i, g in enumerate(GRADE_DISPLAY_ORDER)}


def grade_display_rank(grade: str | None) -> int:
    """职级展示排序键；未知职级靠后。"""
    g = str(grade or "").strip().upper()
    return _GRADE_DISPLAY_RANK.get(g, 500)


# 兼容旧属性名 -> 类别键
_ATTR_TO_CAT = {
    "GRADES": "Grade",
    "LOCATIONS": "Location",
    "REGIONS": "Region",
    "CN_HK": "CN_HK",
    "PROJECT_DIRECTIONS": "Project_direction",
    "CLIENT_TYPES": "Client_type",
    "SECTORS": "Sector",
    "PROJECT_ROLES": "Project_Role",
    "DAY_TYPES": "day_type",
    "OCCUPANCY_TYPES_PROJECT": "occupancy_type",
    "LEAVE_REFS": "leave_ref",
    "TRAINING_REFS": "training_ref",
}


@lru_cache(maxsize=1)
def load_all() -> dict[str, list[str]]:
    """合并默认 + enums.json（文件覆盖同名类别）。"""
    data = {k: list(v) for k, v in DEFAULT_CATEGORIES.items()}
    path = config.ENUMS_JSON
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                raw: dict[str, Any] = json.load(f)
            for k, v in raw.items():
                if isinstance(v, list):
                    data[k] = [str(x) for x in v]
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    return data


def clear_cache() -> None:
    load_all.cache_clear()


def get(category: str) -> list[str]:
    """按类别取枚举列表（副本）。"""
    return list(load_all().get(category, []))


def categories() -> dict[str, list[str]]:
    """全部类别（副本）。同旧 ENUM_CATEGORIES。"""
    return {k: list(v) for k, v in load_all().items()}


def save_all(data: dict[str, list[str]]) -> None:
    """写回 enums.json 并清缓存。"""
    out = {k: list(v) for k, v in data.items()}
    path = config.ENUMS_JSON
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    clear_cache()


def __getattr__(name: str):
    """`enums.GRADES` / `enums.ENUM_CATEGORIES` 动态走 load_all。"""
    if name == "ENUM_CATEGORIES":
        return categories()
    cat = _ATTR_TO_CAT.get(name)
    if cat is not None:
        return get(cat)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
