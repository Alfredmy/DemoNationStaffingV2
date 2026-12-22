"""路径与全局常量（app_v2 · staffing_utils）。"""
from pathlib import Path

# staffing_utils/src/config.py -> staffing_utils
UTILS_ROOT = Path(__file__).resolve().parents[1]
# app_v2 根（pages/ 与 staffing_utils/ 的父目录）
APP_V2_ROOT = UTILS_ROOT.parent

# 独立数据库目录（原 0 Input）
INPUT_DIR = UTILS_ROOT / "0 Database"
LOGO_PATH = UTILS_ROOT / "assets" / "logo.gif"

# 兼容旧变量名（若外部仍引用）
PROJECT_ROOT = APP_V2_ROOT
UI_DIR = APP_V2_ROOT  # v2 不再依赖外部 02 UI
QUESTION_MD = APP_V2_ROOT / "README.md"

HKD_TO_CNY = 0.92
HOURS_PER_WORKDAY = 8

# Streamlit session_state / widget key 统一前缀（与 Series 其他 App 隔离）
SESSION_KEY_PREFIX = "tsns_"


DATE_FMT = "%d/%m/%Y"          # Project List 等仍用 DD/MM/YYYY
CALENDAR_DATE_FMT = "%Y/%m/%d"  # Staff Calendar work_date：YYYY/MM/DD
DATETIME_FMT = "%d/%m/%Y %H:%M"

# Staff List 固定文件名（原 Staff List updated*.xlsx）
STAFF_LIST_FILE = "Staff List.xlsx"

# 枚举值可选持久化文件
ENUMS_JSON = INPUT_DIR / "enums.json"
