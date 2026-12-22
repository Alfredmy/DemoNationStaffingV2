"""枚举值。原型内置默认；可被数据管理模块覆盖。"""

GRADES = ["P", "E", "D", "C", "B1", "B2", "A1", "A2", "S"]

LOCATIONS = ["BJ", "CD", "CQ", "GZ", "HK", "HZ", "NJ", "SH", "SZ"]

REGIONS = ["ECN - SH & HZ TS", "ECN - BJ TS", "SCN - GZ & SZ TS", "HK"]

CN_HK = ["CN", "HK"]

PROJECT_DIRECTIONS = ["Domestic", "Outbound"]

CLIENT_TYPES = ["MNC", "PEVC", "SOE", "Other"]

SECTORS = [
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

PROJECT_ROLES = ["EP", "EM", "Member"]

DAY_TYPES = ["workday", "weekend", "holiday"]

OCCUPANCY_TYPES_PROJECT = ["engagement", "opportunity", "opportunity_tentative"]

LEAVE_REFS = ["AL", "S", "E", "ML", "PL"]
TRAINING_REFS = ["T", "OT"]

# 枚举类别 -> (取值列表, 说明映射)
ENUM_CATEGORIES = {
    "Location": LOCATIONS,
    "Grade": GRADES,
    "Region": REGIONS,
    "CN_HK": CN_HK,
    "Project_direction": PROJECT_DIRECTIONS,
    "Client_type": CLIENT_TYPES,
    "Sector": SECTORS,
    "Project_Role": PROJECT_ROLES,
    "day_type": DAY_TYPES,
    "occupancy_type": OCCUPANCY_TYPES_PROJECT,
    "leave_ref": LEAVE_REFS,
    "Currency": ["CNY", "HKD"],
}
