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
DATA_DIR = PROJECT_ROOT / "data"
BACKUP_DIR = DATA_DIR / "backups"
IMPORT_DIR = DATA_DIR / "imports"

# 数据库配置
DB_NAME: str = "sims.db"
DB_PATH: str = str(DATA_DIR / DB_NAME)

# 默认管理员账号
DEFAULT_ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
DEFAULT_ADMIN_PASSWORD: str = os.getenv("ADMIN_PASSWORD", "admin123")

# Streamlit 页面配置
PAGE_TITLE = "学生信息管理系统"
PAGE_ICON = "🎓"
PAGE_LAYOUT = "centered"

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

# 日志配置
LOG_DIR = PROJECT_ROOT / "logs"
LOG_LEVEL: str = "INFO"
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
