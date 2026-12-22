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

# 阶段 A · 认证 / 审计
AUTH_KEY = "tsns_authenticated"
AUTH_ACCOUNT_KEY = "tsns_auth_account"
AUTH_NAME_KEY = "tsns_auth_name"
AUTH_STAFF_NO_KEY = "tsns_auth_staff_no"
AUTH_ROLE_KEY = "tsns_role"
PHASE_A_MIGRATED_KEY = "tsns_phase_a_migrated"
PHASE_B_MIGRATED_KEY = "tsns_phase_b_migrated"
NOTIFY_WINDOW_DAYS = 7

# 阶段 B · 多占用 / 产能
ALLOCATION_PCTS = [50, 100]
MAX_TENTATIVE_PER_DAY = 2
REAL_CAPACITY_TYPES = ("confirmed", "leave", "training")
PROJECT_OCCUPANCY_TYPES = ("confirmed", "tentative")

# 阶段 C · 抽签 / 拒绝 / 补位
MAX_REJECT = 1
UPLOADS_DIR = UTILS_ROOT / "uploads"

# 阶段 D · 调整 / 防绕过
SWAP_WINDOW_DAYS = 7
# 同轨职级有序表；expand = 自身 ±1 邻档（B2→B1/B2/B3，A2→A1/A2）
GRADE_TRACKS_ORDERED = [
    ["P"],
    ["E"],
    ["D"],
    ["C"],
    ["B1", "B2", "B3"],
    ["A1", "A2"],
    ["S"],
]

USER_CSV = INPUT_DIR / "user.csv"
OPERATION_LOG_CSV = INPUT_DIR / "operation_log.csv"

# 种子账号（原型明文）
SEED_USERS = [
    {"account": "admin01", "password": "Admin123456", "role": "admin", "name": "Alice", "staff_no": ""},
    {"account": "partner01", "password": "Partner123456", "role": "partner", "name": "Ryan Deng", "staff_no": "SHOFS17"},
]

OPERATION_LOG_COLUMNS = [
    "log_id", "created_at", "operator", "role", "source", "action_type",
    "opp_code", "staff_no", "target_table", "target_key", "summary",
    "before_snapshot", "after_snapshot", "flags", "level",
]

DATE_FMT = "%d/%m/%Y"          # Project List 等仍用 DD/MM/YYYY
CALENDAR_DATE_FMT = "%Y/%m/%d"  # Staff Calendar work_date：YYYY/MM/DD
DATETIME_FMT = "%d/%m/%Y %H:%M"

# Staff List 固定文件名（原 Staff List updated*.xlsx）
STAFF_LIST_FILE = "Staff List.xlsx"

# 枚举值可选持久化文件
ENUMS_JSON = INPUT_DIR / "enums.json"
