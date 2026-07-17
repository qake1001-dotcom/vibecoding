# SIMS - 全局配置文件

"""
学生信息管理系统 - 集中管理所有配置项。
所有路径、默认值、主题色等都在这里定义，避免硬编码。
"""

# 加载 .env 环境变量
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    # 如果没有 python-dotenv，使用 os.environ.get
    pass

import os
from pathlib import Path

# 项目根目录（自动获取，不要手动修改）
PROJECT_ROOT = Path(__file__).parent
APP_HOME = Path(os.getenv("SIMS_HOME", str(PROJECT_ROOT))).resolve()
DATA_DIR = APP_HOME / "data"
BACKUP_DIR = DATA_DIR / "backups"
IMPORT_DIR = DATA_DIR / "imports"

# 数据库配置
DB_NAME: str = "sims.db"
DB_PATH: str = os.getenv("DB_PATH", str(DATA_DIR / DB_NAME))

# 默认管理员账号
DEFAULT_ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
DEFAULT_ADMIN_PASSWORD: str | None = os.getenv("ADMIN_PASSWORD") or None

# Streamlit 页面配置
PAGE_TITLE = "学生信息管理系统"
PAGE_ICON = "🎓"
PAGE_LAYOUT = "centered"

# 页面路由（必须与 pages/ 下的实际文件名完全一致）
LOGIN_PAGE = "pages/00_登录.py"
PAGE_ROUTES = {
    "home": "pages/01_🏠_首页.py",
    "students": "pages/02_👨‍🎓_学生管理.py",
    "scores": "pages/03_📝_成绩管理.py",
    "statistics": "pages/04_📊_统计分析.py",
    "data": "pages/05_数据导入导出.py",
    "settings": "pages/06_⚙️_系统设置.py",
    "cards": "pages/07_💳_校园卡管理.py",
    "access": "pages/08_🚪_门禁管理.py",
    "finance": "pages/09_💰_资金账务.py",
    "offline": "pages/10_离线消费终端.py",
}

# 主题色
THEME_PRIMARY_COLOR = os.getenv("THEME_PRIMARY_COLOR", "#1E88E5")
THEME_SECONDARY_COLOR = os.getenv("THEME_SECONDARY_COLOR", "#43A047")
THEME_BACKGROUND_COLOR = "#FAFAFA"
THEME_TEXT_COLOR = "#212121"

# 分页与表格配置
DEFAULT_PAGE_SIZE: int = 20
MAX_PAGE_SIZE: int = 100
TABLE_ROW_HEIGHT = 50

# 成绩配置
DEFAULT_FULL_SCORE: int = 100
PASSING_SCORE_RATIO: float = 0.6

# 导入导出配置
ALLOWED_IMPORT_EXTENSIONS = [".xlsx", ".xls", ".csv"]
MAX_IMPORT_FILE_SIZE = 10 * 1024 * 1024

# 备份配置
BACKUP_AUTO_ENABLED: bool = True
BACKUP_MAX_COUNT: int = 10
BACKUP_ENCRYPTION_KEY: str | None = os.getenv("BACKUP_ENCRYPTION_KEY") or None

# 虚拟安全卡配置
CARD_MASTER_KEY: str | None = os.getenv("CARD_MASTER_KEY") or None

# 门禁设备身份与离线授权配置
DEVICE_MASTER_KEY: str | None = os.getenv("DEVICE_MASTER_KEY") or None
PAYMENT_SANDBOX_MASTER_KEY: str | None = os.getenv("PAYMENT_SANDBOX_MASTER_KEY") or None
DEVICE_REQUEST_WINDOW_SECONDS: int = int(os.getenv("DEVICE_REQUEST_WINDOW_SECONDS", "300"))
OFFLINE_UPLOAD_BATCH_MAX_COUNT: int = int(os.getenv("OFFLINE_UPLOAD_BATCH_MAX_COUNT", "50"))
SQLITE_BUSY_TIMEOUT_MS: int = int(os.getenv("SQLITE_BUSY_TIMEOUT_MS", "5000"))
PAYMENT_PENDING_ALERT_MINUTES: int = int(os.getenv("PAYMENT_PENDING_ALERT_MINUTES", "15"))
DEVICE_OFFLINE_ALERT_MINUTES: int = int(os.getenv("DEVICE_OFFLINE_ALERT_MINUTES", "5"))
OFFLINE_ALLOWANCE_EXPIRY_ALERT_MINUTES: int = int(
    os.getenv("OFFLINE_ALLOWANCE_EXPIRY_ALERT_MINUTES", "30")
)
if DEVICE_REQUEST_WINDOW_SECONDS <= 0:
    raise ValueError("DEVICE_REQUEST_WINDOW_SECONDS 必须大于 0")
if not 1 <= OFFLINE_UPLOAD_BATCH_MAX_COUNT <= 50:
    raise ValueError("OFFLINE_UPLOAD_BATCH_MAX_COUNT 必须在 1 到 50 之间")
if not 1 <= SQLITE_BUSY_TIMEOUT_MS <= 60_000:
    raise ValueError("SQLITE_BUSY_TIMEOUT_MS 必须在 1 到 60000 之间")
if not 1 <= PAYMENT_PENDING_ALERT_MINUTES <= 1440:
    raise ValueError("PAYMENT_PENDING_ALERT_MINUTES 必须在 1 到 1440 之间")
if not 1 <= DEVICE_OFFLINE_ALERT_MINUTES <= 1440:
    raise ValueError("DEVICE_OFFLINE_ALERT_MINUTES 必须在 1 到 1440 之间")
if not 1 <= OFFLINE_ALLOWANCE_EXPIRY_ALERT_MINUTES <= 1440:
    raise ValueError("OFFLINE_ALLOWANCE_EXPIRY_ALERT_MINUTES 必须在 1 到 1440 之间")
ACCESS_SNAPSHOT_VALID_HOURS: int = 24
ACCESS_OUTBOX_MAX_ATTEMPTS: int = 5
ACCESS_OUTBOX_RETRY_SECONDS: int = 30

# 离线消费安全限额
OFFLINE_SINGLE_LIMIT_CENTS: int = 3_000
OFFLINE_DAILY_LIMIT_CENTS: int = 10_000

# 日志配置
LOG_DIR = APP_HOME / "logs"
LOG_LEVEL: str = "INFO"
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
