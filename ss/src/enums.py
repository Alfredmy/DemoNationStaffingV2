"""枚举默认值（文档第三章）；模块五可后续覆盖。"""
from __future__ import annotations

GRADES = ["P", "E", "D", "C", "B3", "B2", "B1", "A2", "A1", "S"]

LOCATIONS = ["BJ", "CD", "CQ", "GZ", "HK", "HZ", "NJ", "QD", "SH", "SZ", "ZZ"]

PROJECT_DIRECTIONS = ["Domestic", "Outbound"]

CLIENT_TYPES = ["MNC", "PEVC", "SOE", "Other"]

SECTORS = [
    "Agriculture",
    "AI",
    "Business service",
    "Consumer & Retail",
    "ENR",
    "Food and beverage",
    "Healthcare",
    "IDC",
    "IM",
    "IM - Auto",
    "IM - Chemicals",
    "Infrastructure & Utility",
    "Life Sciences",
    "Mining",
    "Real Estate & Building",
    "TMT",
    "Transport / Logistics",
]

OCCUPANCY_TYPES_PROJECT = ["engagement", "opportunity", "opportunity_tentative"]

LEAVE_REFS = [
    ("S", "病假 Sick Leave"),
    ("E", "考试假 Exam Leave"),
    ("S_STUDY", "学习假 Study Leave"),  # 展示用；写入时仍为 S — 见 question.md
    ("AL", "年假 Annual Leave"),
    ("LB", "Leave Bank"),
    ("F", "Flexible working"),
    ("NP", "无薪假 Non-paid Leave"),
    ("M", "产假 Maternity Leave"),
    ("P", "陪产假 Paternity Leave"),
    ("ML", "婚假 Marriage Leave"),
    ("CL", "丧假 Compassionate Leave"),
    ("VL", "疫苗假 Vaccine Leave"),
    ("-1", "年假（计划/已休）"),
]

TRAINING_REFS = [("T", "培训/研讨会 Training/Seminar")]
