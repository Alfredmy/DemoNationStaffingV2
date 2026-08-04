"""路径与全局常量。"""
from pathlib import Path

# 04 Coding/src/config.py -> 项目根在向上两级
PROJECT_ROOT = Path(__file__).resolve().parents[2]
INPUT_DIR = PROJECT_ROOT / "0 Input"
UI_DIR = PROJECT_ROOT / "02 UI"
LOGO_PATH = PROJECT_ROOT / "03 src" / "logo.gif"
QUESTION_MD = PROJECT_ROOT / "question.md"

HKD_TO_CNY = 0.92
HOURS_PER_WORKDAY = 8

DATE_FMT = "%d/%m/%Y"          # Project List 等仍用 DD/MM/YYYY
CALENDAR_DATE_FMT = "%Y/%m/%d"  # Staff Calendar work_date：YYYY/MM/DD
DATETIME_FMT = "%d/%m/%Y %H:%M"

# Staff List xlsx 匹配前缀
STAFF_LIST_PREFIX = "Staff List updated"

# 枚举值可选持久化文件
ENUMS_JSON = INPUT_DIR / "enums.json"
