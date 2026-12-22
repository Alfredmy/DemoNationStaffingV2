"""National Staffing · 路径与全局常量�?""
from pathlib import Path

# 04 Coding/ �?Project/
PROJECT_ROOT = Path(__file__).resolve().parents[2]
INPUT_DIR = PROJECT_ROOT / "0 Input"
UI_DIR = PROJECT_ROOT / "02 UI"
LOGO_PATH = PROJECT_ROOT / "03 src" / "logo.gif"
QUESTION_MD = PROJECT_ROOT / "question.md"

# 待确认：question.md Q5 �?暂定 0.92
HKD_TO_CNY = 0.92

# 待确认：question.md Q6 �?暂按小时费率
HOURS_PER_WORKDAY = 8

DATE_FMT_DISPLAY = "%d/%m/%Y"
DATETIME_FMT = "%d/%m/%Y %H:%M"
