# SIMS — 数据库管理器

"""
SQLite 数据库连接管理与表结构初始化。
所有数据库操作都通过此类进行，确保连接复用和事务安全。
"""

import logging
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import config

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format=config.LOG_FORMAT,
    handlers=[
        logging.FileHandler(config.LOG_DIR / "sims.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger("db_manager")


class DatabaseManager:
    """数据库管理器 — 负责连接、建表、事务管理。"""

    def __init__(self, db_path: str = None) -> None:
        """
        初始化数据库管理器。

        Args:
            db_path: 数据库文件路径，默认为 config.DB_PATH
        """
        self.db_path = db_path or config.DB_PATH
        self._ensure_data_dir()
        self._init_connection()
        self._create_tables()
        logger.info(f"数据库初始化完成: {self.db_path}")

    def _ensure_data_dir(self) -> None:
        """确保数据目录存在。"""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

    def _init_connection(self) -> sqlite3.Connection:
        """
        建立数据库连接。

        Returns:
            sqlite3.Connection 对象
        """
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row  # 支持字典式访问
        conn.execute("PRAGMA foreign_keys = ON")  # 启用外键约束
        conn.execute("PRAGMA journal_mode = WAL")  # 使用 WAL 模式提升并发性能
        conn.execute("PRAGMA synchronous = NORMAL")  # 平衡性能与安全
        logger.debug(f"数据库连接已建立: {self.db_path}")
        return conn

    @contextmanager
    def get_connection(self):
        """
        获取数据库连接的上下文管理器（支持事务自动提交/回滚）。

        Yields:
            sqlite3.Connection 对象

        Example:
            with db.get_connection() as conn:
                conn.execute("INSERT INTO students ...")
        """
        conn = self._init_connection()
        try:
            yield conn
            conn.commit()
            logger.debug("事务已提交")
        except Exception as e:
            conn.rollback()
            logger.error(f"事务已回滚: {e}")
            raise
        finally:
            conn.close()

    def _create_tables(self):
        """创建所有数据库表（如果不存在）。"""
        with self.get_connection() as conn:
            self._create_users_table(conn)
            self._create_classrooms_table(conn)
            self._create_subjects_table(conn)
            self._create_students_table(conn)
            self._create_scores_table(conn)
            self._create_default_admin(conn)
            logger.info("所有数据表创建完成")

    # ─────────────────────────────────────────────
    # 表结构定义
    # ─────────────────────────────────────────────

    def _create_users_table(self, conn: sqlite3.Connection):
        """创建用户表。"""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'teacher',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        logger.debug("用户表已创建/确认存在")

    def _create_classrooms_table(self, conn: sqlite3.Connection):
        """创建班级表。"""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS classrooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                description TEXT
            )
        """)
        logger.debug("班级表已创建/确认存在")

    def _create_subjects_table(self, conn: sqlite3.Connection):
        """创建科目表。"""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS subjects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                full_score INTEGER DEFAULT 100
            )
        """)
        logger.debug("科目表已创建/确认存在")

    def _create_students_table(self, conn: sqlite3.Connection):
        """创建学生表。"""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_no TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                gender TEXT CHECK(gender IN ('男', '女')),
                birthday DATE,
                class_id INTEGER,
                phone TEXT,
                address TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (class_id) REFERENCES classrooms(id) ON DELETE SET NULL
            )
        """)
        # 创建索引加速查询
        conn.execute("CREATE INDEX IF NOT EXISTS idx_students_name ON students(name)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_students_class ON students(class_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_students_no ON students(student_no)"
        )
        logger.debug("学生表已创建/确认存在")

    def _create_scores_table(self, conn: sqlite3.Connection):
        """创建成绩表。"""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS scores (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                subject_id INTEGER NOT NULL,
                score REAL CHECK(score >= 0),
                exam_date DATE,
                exam_name TEXT,
                teacher TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
                FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
            )
        """)
        # 创建索引加速查询
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_scores_student ON scores(student_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_scores_subject ON scores(subject_id)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_scores_exam ON scores(exam_date)")
        logger.debug("成绩表已创建/确认存在")

    def _create_default_admin(self, conn: sqlite3.Connection):
        """创建默认管理员账号（如果不存在）。"""
        import hashlib

        salt = "sims_default_salt_2026"
        password_hash = hashlib.sha256(
            (config.DEFAULT_ADMIN_PASSWORD + salt).encode("utf-8")
        ).hexdigest()

        try:
            conn.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                (config.DEFAULT_ADMIN_USERNAME, password_hash, "admin"),
            )
            logger.info(f"默认管理员账号已创建: {config.DEFAULT_ADMIN_USERNAME}")
        except sqlite3.IntegrityError:
            logger.debug("默认管理员账号已存在，跳过创建")

    # ─────────────────────────────────────────────
    # 便捷查询方法
    # ─────────────────────────────────────────────

    def execute_query(self, sql: str, params: tuple = ()) -> list[dict]:
        """
        执行查询 SQL 并返回所有结果。

        Args:
            sql: SQL 查询语句
            params: 参数元组

        Returns:
            结果列表（字典形式）
        """
        with self.get_connection() as conn:
            cursor = conn.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]

    def execute_write(self, sql: str, params: tuple = ()) -> int:
        """
        执行写入 SQL（INSERT/UPDATE/DELETE）并返回影响行数。

        Args:
            sql: SQL 语句
            params: 参数元组

        Returns:
            影响的行数
        """
        with self.get_connection() as conn:
            cursor = conn.execute(sql, params)
            return cursor.rowcount

    def execute_insert(self, sql: str, params: tuple = ()) -> int:
        """
        执行插入 SQL 并返回新记录的 ID。

        Args:
            sql: INSERT 语句
            params: 参数元组

        Returns:
            新插入记录的自增 ID
        """
        with self.get_connection() as conn:
            cursor = conn.execute(sql, params)
            return cursor.lastrowid

    def table_exists(self, table_name: str) -> bool:
        """
        检查表是否存在。

        Args:
            table_name: 表名

        Returns:
            是否存在
        """
        result = self.execute_query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        )
        return len(result) > 0

    def get_table_count(self, table_name: str) -> int:
        """
        获取表中记录总数。

        Args:
            table_name: 表名

        Returns:
            记录总数
        """
        result = self.execute_query(f"SELECT COUNT(*) as cnt FROM {table_name}")
        return result[0]["cnt"] if result else 0

    def backup_database(self, backup_dir: str = None) -> str:
        """
        备份数据库文件。

        Args:
            backup_dir: 备份目录，默认为 config.BACKUP_DIR

        Returns:
            备份文件路径
        """
        backup_dir = backup_dir or str(config.BACKUP_DIR)
        Path(backup_dir).mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = os.path.join(backup_dir, f"sims_backup_{timestamp}.db")

        with self.get_connection() as conn:
            backup_conn = sqlite3.connect(backup_path)
            conn.backup(backup_conn)
            backup_conn.close()

        logger.info(f"数据库已备份至: {backup_path}")
        return backup_path


# 全局单例
db = DatabaseManager()
