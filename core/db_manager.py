# SIMS — 数据库管理器

"""
SQLite 数据库连接管理与表结构初始化。
所有数据库操作都通过此类进行，确保连接复用和事务安全。
"""

import hashlib
import json
import logging
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

import config
from utils.security import create_password_record

# 配置日志
config.LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format=config.LOG_FORMAT,
    handlers=[
        logging.FileHandler(config.LOG_DIR / "sims.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger("db_manager")

BASELINE_MIGRATION_VERSION = 1
BASELINE_MIGRATION_NAME = "基础业务表结构"
BASELINE_MIGRATION_SIGNATURE = "users,classrooms,subjects,students,scores:indexes:v1"
PASSWORD_MIGRATION_VERSION = 2
PASSWORD_MIGRATION_NAME = "用户密码安全参数"
PASSWORD_MIGRATION_SIGNATURE = "users:add password_algorithm,password_salt,password_iterations,must_change_password:v2"
LIFECYCLE_MIGRATION_VERSION = 3
LIFECYCLE_MIGRATION_NAME = "学生与成绩生命周期"
LIFECYCLE_MIGRATION_SIGNATURE = (
    "students:add status,deactivated_at;scores:add status,updated_at,revoked_at,"
    "revoke_reason;unique_active_score:v3"
)
AUDIT_MIGRATION_VERSION = 4
AUDIT_MIGRATION_NAME = "事务审计日志"
AUDIT_MIGRATION_SIGNATURE = "audit_logs:actor,action,entity,details,hash_chain:v4"
CARD_MIGRATION_VERSION = 5
CARD_MIGRATION_NAME = "校园卡身份中心"
CARD_MIGRATION_SIGNATURE = (
    "cards:public_id,digest,masked,status,credential,counter;"
    "card_bindings:student,card,active;card_status_history:transitions;"
    "card_orders:initial_or_replacement,integer_cents:v5"
)
ACCESS_MIGRATION_VERSION = 6
ACCESS_MIGRATION_NAME = "门禁设备与离线授权"
ACCESS_MIGRATION_SIGNATURE = (
    "access_zones,schedules,devices,permissions,snapshots,events;"
    "device_requests:nonce,request_id;integration_outbox:priority,status:v6"
)
LEDGER_MIGRATION_VERSION = 7
LEDGER_MIGRATION_NAME = "钱包复式账务与支付订单"
LEDGER_MIGRATION_SIGNATURE = (
    "wallet_accounts,ledger_accounts,ledger_transactions,ledger_entries,balance_snapshots;"
    "payment_orders,payment_notifications,refund_orders,idempotency_fingerprint:"
    "integer_cents,refund_notifications,exception_queue,reconciliation,"
    "refund_reservation,financial_approval_tasks,immutable_completed:v7"
)
OFFLINE_MIGRATION_VERSION = 8
OFFLINE_MIGRATION_NAME = "离线钱包与消费终端"
OFFLINE_MIGRATION_SIGNATURE = (
    "offline_wallet_allocations,consumption_terminals,offline_transactions;"
    "signed_daily_limit,counter,terminal_idempotency:v8"
)
OFFLINE_REVOCATION_MIGRATION_VERSION = 9
OFFLINE_REVOCATION_MIGRATION_NAME = "离线额度撤销时间"
OFFLINE_REVOCATION_MIGRATION_SIGNATURE = (
    "offline_wallet_allocations:add revoked_at;pre_revocation_upload_only:v9"
)
TERMINAL_REQUEST_MIGRATION_VERSION = 10
TERMINAL_REQUEST_MIGRATION_NAME = "消费终端请求防重放"
TERMINAL_REQUEST_MIGRATION_SIGNATURE = (
    "consumption_terminal_requests:request_id,nonce,timestamp,payload:v10"
)
CURRENT_SCHEMA_VERSION = TERMINAL_REQUEST_MIGRATION_VERSION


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
        conn = sqlite3.connect(self.db_path, timeout=config.SQLITE_BUSY_TIMEOUT_MS / 1000)
        conn.row_factory = sqlite3.Row  # 支持字典式访问
        conn.execute("PRAGMA foreign_keys = ON")  # 启用外键约束
        conn.execute("PRAGMA journal_mode = WAL")  # 使用 WAL 模式提升并发性能
        conn.execute("PRAGMA synchronous = NORMAL")  # 平衡性能与安全
        conn.execute(f"PRAGMA busy_timeout = {config.SQLITE_BUSY_TIMEOUT_MS}")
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

    def _create_tables(self) -> None:
        """执行数据库迁移并初始化必要数据。"""
        with self.get_connection() as conn:
            # Streamlit 多页面可能同时导入本模块，写锁保证迁移检查与应用原子化。
            conn.execute("BEGIN IMMEDIATE")
            self._create_migrations_table(conn)
            self._apply_migrations(conn)
            self._create_default_admin(conn)
            logger.info("所有数据库迁移执行完成")

    def _create_migrations_table(self, conn: sqlite3.Connection) -> None:
        """创建数据库迁移历史表。"""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                checksum TEXT NOT NULL,
                applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

    def _apply_migrations(self, conn: sqlite3.Connection) -> None:
        """执行未应用迁移，并校验已应用迁移摘要。"""
        self._apply_migration(
            conn,
            BASELINE_MIGRATION_VERSION,
            BASELINE_MIGRATION_NAME,
            BASELINE_MIGRATION_SIGNATURE,
            self._apply_baseline_migration,
        )
        self._apply_migration(
            conn,
            PASSWORD_MIGRATION_VERSION,
            PASSWORD_MIGRATION_NAME,
            PASSWORD_MIGRATION_SIGNATURE,
            self._apply_password_security_migration,
        )
        self._apply_migration(
            conn,
            LIFECYCLE_MIGRATION_VERSION,
            LIFECYCLE_MIGRATION_NAME,
            LIFECYCLE_MIGRATION_SIGNATURE,
            self._apply_lifecycle_migration,
        )
        self._apply_migration(
            conn,
            AUDIT_MIGRATION_VERSION,
            AUDIT_MIGRATION_NAME,
            AUDIT_MIGRATION_SIGNATURE,
            self._apply_audit_migration,
        )
        self._apply_migration(
            conn,
            CARD_MIGRATION_VERSION,
            CARD_MIGRATION_NAME,
            CARD_MIGRATION_SIGNATURE,
            self._apply_card_migration,
        )
        self._apply_migration(
            conn,
            ACCESS_MIGRATION_VERSION,
            ACCESS_MIGRATION_NAME,
            ACCESS_MIGRATION_SIGNATURE,
            self._apply_access_migration,
        )
        self._apply_migration(
            conn,
            LEDGER_MIGRATION_VERSION,
            LEDGER_MIGRATION_NAME,
            LEDGER_MIGRATION_SIGNATURE,
            self._apply_ledger_migration,
        )
        self._apply_migration(
            conn,
            OFFLINE_MIGRATION_VERSION,
            OFFLINE_MIGRATION_NAME,
            OFFLINE_MIGRATION_SIGNATURE,
            self._apply_offline_migration,
        )
        self._apply_migration(
            conn,
            OFFLINE_REVOCATION_MIGRATION_VERSION,
            OFFLINE_REVOCATION_MIGRATION_NAME,
            OFFLINE_REVOCATION_MIGRATION_SIGNATURE,
            self._apply_offline_revocation_migration,
        )
        self._apply_migration(
            conn,
            TERMINAL_REQUEST_MIGRATION_VERSION,
            TERMINAL_REQUEST_MIGRATION_NAME,
            TERMINAL_REQUEST_MIGRATION_SIGNATURE,
            self._apply_terminal_request_migration,
        )

    def _apply_migration(
        self,
        conn: sqlite3.Connection,
        version: int,
        name: str,
        signature: str,
        apply_function,
    ) -> None:
        """执行或校验单个数据库迁移。"""
        checksum = hashlib.sha256(signature.encode("utf-8")).hexdigest()
        existing = conn.execute(
            "SELECT name, checksum FROM schema_migrations WHERE version = ?",
            (version,),
        ).fetchone()

        if existing:
            if existing["name"] != name or existing["checksum"] != checksum:
                raise RuntimeError("数据库迁移摘要不一致，请停止写入并检查数据库版本")
            return

        apply_function(conn)
        conn.execute(
            "INSERT INTO schema_migrations (version, name, checksum) VALUES (?, ?, ?)",
            (version, name, checksum),
        )
        logger.info("数据库迁移已应用: V%s %s", version, name)

    def _apply_baseline_migration(self, conn: sqlite3.Connection) -> None:
        """应用 V1 基础业务表结构迁移。"""
        self._create_users_table(conn)
        self._create_classrooms_table(conn)
        self._create_subjects_table(conn)
        self._create_students_table(conn)
        self._create_scores_table(conn)

    def _apply_password_security_migration(self, conn: sqlite3.Connection) -> None:
        """应用 V2 用户密码安全参数迁移。"""
        conn.execute(
            "ALTER TABLE users ADD COLUMN password_algorithm TEXT NOT NULL "
            "DEFAULT 'sha256_legacy'"
        )
        conn.execute("ALTER TABLE users ADD COLUMN password_salt TEXT")
        conn.execute("ALTER TABLE users ADD COLUMN password_iterations INTEGER")
        conn.execute(
            "ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 1"
        )

    def _apply_lifecycle_migration(self, conn: sqlite3.Connection) -> None:
        """应用 V3 学生和成绩生命周期迁移。"""
        conn.execute(
            "ALTER TABLE students ADD COLUMN status TEXT NOT NULL DEFAULT 'active' "
            "CHECK(status IN ('active', 'inactive'))"
        )
        conn.execute("ALTER TABLE students ADD COLUMN deactivated_at DATETIME")
        conn.execute(
            "ALTER TABLE scores ADD COLUMN status TEXT NOT NULL DEFAULT 'active' "
            "CHECK(status IN ('active', 'revoked'))"
        )
        conn.execute("ALTER TABLE scores ADD COLUMN updated_at DATETIME")
        conn.execute("ALTER TABLE scores ADD COLUMN revoked_at DATETIME")
        conn.execute("ALTER TABLE scores ADD COLUMN revoke_reason TEXT")
        conn.execute("""
            CREATE UNIQUE INDEX idx_scores_unique_active_exam
            ON scores (
                student_id,
                subject_id,
                COALESCE(exam_name, ''),
                COALESCE(exam_date, '')
            )
            WHERE status = 'active'
        """)

    def _apply_audit_migration(self, conn: sqlite3.Connection) -> None:
        """应用 V4 事务审计日志迁移。"""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_username TEXT NOT NULL,
                actor_role TEXT NOT NULL,
                action TEXT NOT NULL,
                entity_type TEXT NOT NULL,
                entity_id TEXT,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                previous_hash TEXT NOT NULL,
                record_hash TEXT UNIQUE NOT NULL
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at "
            "ON audit_logs(created_at)"
        )

    def _apply_card_migration(self, conn: sqlite3.Connection) -> None:
        """应用 V5 校园卡身份中心迁移。"""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                public_id TEXT UNIQUE NOT NULL,
                card_number_digest TEXT UNIQUE NOT NULL,
                card_number_masked TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'lost', 'frozen', 'replaced', 'revoked')),
                credential_id TEXT UNIQUE NOT NULL,
                credential_version INTEGER NOT NULL DEFAULT 1
                    CHECK(credential_version > 0),
                last_counter INTEGER NOT NULL DEFAULT 0 CHECK(last_counter >= 0),
                issued_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                revoked_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS card_bindings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                card_id INTEGER NOT NULL REFERENCES cards(id),
                student_id INTEGER NOT NULL REFERENCES students(id),
                binding_type TEXT NOT NULL DEFAULT 'primary'
                    CHECK(binding_type = 'primary'),
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
                bound_at TEXT NOT NULL,
                unbound_at TEXT,
                CHECK((active = 1 AND unbound_at IS NULL)
                    OR (active = 0 AND unbound_at IS NOT NULL))
            )
        """)
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_card_bindings_active_student
            ON card_bindings(student_id) WHERE active = 1
        """)
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_card_bindings_active_card
            ON card_bindings(card_id) WHERE active = 1
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS card_status_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                card_id INTEGER NOT NULL REFERENCES cards(id),
                old_status TEXT CHECK(old_status IS NULL OR old_status IN
                    ('active', 'lost', 'frozen', 'replaced', 'revoked')),
                new_status TEXT NOT NULL CHECK(new_status IN
                    ('active', 'lost', 'frozen', 'replaced', 'revoked')),
                reason TEXT NOT NULL,
                actor_username TEXT NOT NULL,
                changed_at TEXT NOT NULL
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_card_status_history_card "
            "ON card_status_history(card_id, id)"
        )
        conn.execute("""
            CREATE TABLE IF NOT EXISTS card_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_no TEXT UNIQUE NOT NULL,
                order_type TEXT NOT NULL
                    CHECK(order_type IN ('initial_issue', 'replacement')),
                student_id INTEGER NOT NULL REFERENCES students(id),
                old_card_id INTEGER REFERENCES cards(id),
                new_card_id INTEGER NOT NULL UNIQUE REFERENCES cards(id),
                amount_cents INTEGER NOT NULL CHECK(amount_cents >= 0),
                status TEXT NOT NULL
                    CHECK(status IN ('waived', 'pending_payment', 'paid', 'cancelled')),
                created_at TEXT NOT NULL,
                CHECK(
                    (order_type = 'initial_issue' AND old_card_id IS NULL
                        AND amount_cents = 0 AND status = 'waived')
                    OR
                    (order_type = 'replacement' AND old_card_id IS NOT NULL
                        AND amount_cents = 2000
                        AND status IN ('pending_payment', 'paid', 'cancelled'))
                )
            )
        """)

    def _apply_access_migration(self, conn: sqlite3.Connection) -> None:
        """应用 V6 门禁设备、授权、离线快照和事件迁移。"""
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS access_zones (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                risk_level TEXT NOT NULL DEFAULT 'normal'
                    CHECK(risk_level IN ('normal', 'high')),
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS access_schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                weekday_mask INTEGER NOT NULL CHECK(weekday_mask BETWEEN 1 AND 127),
                start_time TEXT NOT NULL CHECK(start_time GLOB '[0-2][0-9]:[0-5][0-9]'),
                end_time TEXT NOT NULL CHECK(end_time GLOB '[0-2][0-9]:[0-5][0-9]'),
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK(start_time < end_time),
                CHECK(substr(start_time, 1, 2) BETWEEN '00' AND '23'),
                CHECK(substr(end_time, 1, 2) BETWEEN '00' AND '23')
            );

            CREATE TABLE IF NOT EXISTS access_devices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_code TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                zone_id INTEGER NOT NULL REFERENCES access_zones(id),
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'revoked')),
                protocol_version INTEGER NOT NULL DEFAULT 1 CHECK(protocol_version > 0),
                key_version INTEGER NOT NULL DEFAULT 1 CHECK(key_version > 0),
                last_heartbeat_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                revoked_at TEXT
            );

            CREATE TABLE IF NOT EXISTS device_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id INTEGER NOT NULL REFERENCES access_devices(id),
                request_id TEXT NOT NULL,
                nonce TEXT NOT NULL,
                request_timestamp INTEGER NOT NULL,
                payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64),
                received_at TEXT NOT NULL,
                UNIQUE(device_id, request_id),
                UNIQUE(device_id, nonce)
            );

            CREATE TABLE IF NOT EXISTS access_permissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER REFERENCES students(id),
                card_id INTEGER REFERENCES cards(id),
                zone_id INTEGER NOT NULL REFERENCES access_zones(id),
                schedule_id INTEGER NOT NULL REFERENCES access_schedules(id),
                valid_from TEXT NOT NULL,
                valid_until TEXT,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'revoked')),
                created_at TEXT NOT NULL,
                revoked_at TEXT,
                CHECK((student_id IS NOT NULL) != (card_id IS NOT NULL)),
                CHECK(valid_until IS NULL OR valid_until > valid_from)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_access_permissions_active_student
                ON access_permissions(student_id, zone_id) WHERE status = 'active' AND student_id IS NOT NULL;
            CREATE UNIQUE INDEX IF NOT EXISTS idx_access_permissions_active_card
                ON access_permissions(card_id, zone_id) WHERE status = 'active' AND card_id IS NOT NULL;

            CREATE TABLE IF NOT EXISTS access_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id INTEGER NOT NULL REFERENCES access_devices(id),
                version INTEGER NOT NULL CHECK(version > 0),
                payload_json TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64),
                signature TEXT NOT NULL,
                key_version INTEGER NOT NULL CHECK(key_version > 0),
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'superseded', 'expired')),
                generated_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                UNIQUE(device_id, version),
                CHECK(expires_at > generated_at)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_access_snapshots_active_device
                ON access_snapshots(device_id) WHERE status = 'active';

            CREATE TABLE IF NOT EXISTS access_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id INTEGER NOT NULL REFERENCES access_devices(id),
                device_event_id TEXT NOT NULL,
                event_type TEXT NOT NULL CHECK(event_type IN
                    ('access_attempt', 'forced_open', 'door_held_open', 'device_offline')),
                decision TEXT CHECK(decision IS NULL OR decision IN ('allow', 'deny')),
                reason_code TEXT,
                card_public_id TEXT,
                snapshot_version INTEGER,
                offline INTEGER NOT NULL DEFAULT 0 CHECK(offline IN (0, 1)),
                occurred_at TEXT NOT NULL,
                received_at TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}',
                UNIQUE(device_id, device_event_id)
            );

            CREATE TABLE IF NOT EXISTS integration_outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'normal' CHECK(priority IN ('high', 'normal')),
                aggregate_type TEXT NOT NULL,
                aggregate_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'processing', 'confirmed', 'retry', 'terminated')),
                attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
                available_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                processed_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_integration_outbox_dispatch
                ON integration_outbox(status, priority, available_at, id);
        """)

    def _apply_ledger_migration(self, conn: sqlite3.Connection) -> None:
        """应用 V7 钱包、复式账务和支付订单迁移。"""
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS wallet_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_no TEXT UNIQUE NOT NULL,
                student_id INTEGER UNIQUE NOT NULL REFERENCES students(id),
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'frozen', 'closed')),
                balance_cents INTEGER NOT NULL DEFAULT 0
                    CHECK(typeof(balance_cents) = 'integer' AND balance_cents >= 0),
                available_balance_cents INTEGER NOT NULL DEFAULT 0
                    CHECK(typeof(available_balance_cents) = 'integer'
                        AND available_balance_cents >= 0
                        AND available_balance_cents <= balance_cents),
                version INTEGER NOT NULL DEFAULT 0 CHECK(version >= 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                closed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS ledger_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_code TEXT UNIQUE NOT NULL,
                account_name TEXT NOT NULL,
                account_type TEXT NOT NULL
                    CHECK(account_type IN ('asset', 'liability', 'revenue', 'expense', 'equity')),
                normal_side TEXT NOT NULL CHECK(normal_side IN ('debit', 'credit')),
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ledger_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                transaction_no TEXT UNIQUE NOT NULL,
                transaction_type TEXT NOT NULL CHECK(transaction_type IN
                    ('recharge', 'consumption', 'refund', 'reversal', 'adjustment', 'card_fee')),
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'completed', 'cancelled')),
                idempotency_key TEXT UNIQUE NOT NULL,
                request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
                related_transaction_id INTEGER REFERENCES ledger_transactions(id),
                description TEXT NOT NULL,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                CHECK((status = 'completed' AND completed_at IS NOT NULL)
                    OR (status != 'completed' AND completed_at IS NULL)),
                CHECK(transaction_type NOT IN ('refund', 'reversal')
                    OR related_transaction_id IS NOT NULL)
            );

            CREATE TABLE IF NOT EXISTS ledger_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                transaction_id INTEGER NOT NULL REFERENCES ledger_transactions(id),
                sequence_no INTEGER NOT NULL CHECK(sequence_no > 0),
                ledger_account_id INTEGER NOT NULL REFERENCES ledger_accounts(id),
                wallet_account_id INTEGER REFERENCES wallet_accounts(id),
                side TEXT NOT NULL CHECK(side IN ('debit', 'credit')),
                amount_cents INTEGER NOT NULL
                    CHECK(typeof(amount_cents) = 'integer' AND amount_cents > 0),
                created_at TEXT NOT NULL,
                UNIQUE(transaction_id, sequence_no)
            );
            CREATE INDEX IF NOT EXISTS idx_ledger_entries_transaction
                ON ledger_entries(transaction_id, side);
            CREATE INDEX IF NOT EXISTS idx_ledger_entries_wallet
                ON ledger_entries(wallet_account_id, id);

            CREATE TABLE IF NOT EXISTS wallet_balance_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                wallet_account_id INTEGER NOT NULL REFERENCES wallet_accounts(id),
                transaction_id INTEGER NOT NULL REFERENCES ledger_transactions(id),
                balance_cents INTEGER NOT NULL
                    CHECK(typeof(balance_cents) = 'integer' AND balance_cents >= 0),
                available_balance_cents INTEGER NOT NULL
                    CHECK(typeof(available_balance_cents) = 'integer'
                        AND available_balance_cents >= 0
                        AND available_balance_cents <= balance_cents),
                account_version INTEGER NOT NULL CHECK(account_version > 0),
                created_at TEXT NOT NULL,
                UNIQUE(wallet_account_id, transaction_id),
                UNIQUE(wallet_account_id, account_version)
            );

            CREATE TABLE IF NOT EXISTS payment_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_no TEXT UNIQUE NOT NULL,
                wallet_account_id INTEGER NOT NULL REFERENCES wallet_accounts(id),
                channel TEXT NOT NULL CHECK(channel IN ('wechat', 'alipay', 'bank')),
                amount_cents INTEGER NOT NULL
                    CHECK(typeof(amount_cents) = 'integer' AND amount_cents > 0),
                status TEXT NOT NULL DEFAULT 'created' CHECK(status IN
                    ('created', 'pending', 'succeeded', 'failed', 'timeout',
                     'partially_refunded', 'refunded')),
                idempotency_key TEXT UNIQUE NOT NULL,
                request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
                channel_order_no TEXT,
                channel_transaction_no TEXT,
                ledger_transaction_id INTEGER UNIQUE REFERENCES ledger_transactions(id),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                succeeded_at TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_channel_order
                ON payment_orders(channel, channel_order_no) WHERE channel_order_no IS NOT NULL;
            CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_channel_transaction
                ON payment_orders(channel, channel_transaction_no)
                WHERE channel_transaction_no IS NOT NULL;

            CREATE TABLE IF NOT EXISTS payment_notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                payment_order_id INTEGER NOT NULL REFERENCES payment_orders(id),
                channel TEXT NOT NULL CHECK(channel IN ('wechat', 'alipay', 'bank')),
                notification_id TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64),
                status TEXT NOT NULL CHECK(status IN ('succeeded', 'failed', 'timeout')),
                received_at TEXT NOT NULL,
                UNIQUE(channel, notification_id)
            );

            CREATE TABLE IF NOT EXISTS refund_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                refund_no TEXT UNIQUE NOT NULL,
                payment_order_id INTEGER NOT NULL REFERENCES payment_orders(id),
                channel TEXT NOT NULL CHECK(channel IN ('wechat', 'alipay', 'bank')),
                amount_cents INTEGER NOT NULL
                    CHECK(typeof(amount_cents) = 'integer' AND amount_cents > 0),
                status TEXT NOT NULL DEFAULT 'requested' CHECK(status IN
                    ('requested', 'approved', 'processing', 'succeeded', 'failed', 'manual_review')),
                idempotency_key TEXT UNIQUE NOT NULL,
                request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
                reason TEXT NOT NULL,
                channel_refund_no TEXT,
                ledger_transaction_id INTEGER UNIQUE REFERENCES ledger_transactions(id),
                requested_by TEXT NOT NULL,
                approved_by TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                reviewed_at TEXT,
                reserved_at TEXT,
                CHECK(approved_by IS NULL OR approved_by != requested_by)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_refund_channel_number
                ON refund_orders(channel, channel_refund_no) WHERE channel_refund_no IS NOT NULL;

            CREATE TABLE IF NOT EXISTS refund_notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                refund_order_id INTEGER NOT NULL REFERENCES refund_orders(id),
                channel TEXT NOT NULL CHECK(channel IN ('wechat', 'alipay', 'bank')),
                notification_id TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64),
                status TEXT NOT NULL CHECK(status IN ('succeeded', 'failed', 'timeout')),
                received_at TEXT NOT NULL,
                UNIQUE(channel, notification_id)
            );

            CREATE TABLE IF NOT EXISTS financial_exception_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                exception_type TEXT NOT NULL CHECK(exception_type IN ('refund_channel_failure')),
                refund_order_id INTEGER NOT NULL REFERENCES refund_orders(id),
                channel TEXT NOT NULL CHECK(channel IN ('wechat', 'alipay', 'bank')),
                reason_code TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'processing', 'resolved', 'terminated')),
                created_at TEXT NOT NULL,
                resolved_at TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_financial_exception_active_refund
                ON financial_exception_queue(refund_order_id)
                WHERE status IN ('pending', 'processing');

            CREATE TABLE IF NOT EXISTS reconciliation_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel TEXT NOT NULL CHECK(channel IN ('wechat', 'alipay', 'bank')),
                business_date TEXT NOT NULL,
                file_sha256 TEXT NOT NULL CHECK(length(file_sha256) = 64),
                status TEXT NOT NULL DEFAULT 'imported'
                    CHECK(status IN ('imported', 'reconciled')),
                record_count INTEGER NOT NULL CHECK(record_count >= 0),
                imported_by TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                reconciled_at TEXT,
                UNIQUE(channel, business_date, file_sha256)
            );

            CREATE TABLE IF NOT EXISTS reconciliation_channel_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id INTEGER NOT NULL REFERENCES reconciliation_batches(id),
                source_line_no INTEGER NOT NULL CHECK(source_line_no > 1),
                channel_transaction_no TEXT NOT NULL,
                merchant_order_no TEXT NOT NULL,
                amount_cents INTEGER NOT NULL
                    CHECK(typeof(amount_cents) = 'integer' AND amount_cents > 0),
                status TEXT NOT NULL CHECK(status IN ('succeeded', 'failed', 'timeout')),
                occurred_at TEXT NOT NULL,
                UNIQUE(batch_id, source_line_no)
            );
            CREATE INDEX IF NOT EXISTS idx_reconciliation_channel_txn
                ON reconciliation_channel_records(batch_id, channel_transaction_no);

            CREATE TABLE IF NOT EXISTS reconciliation_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id INTEGER NOT NULL REFERENCES reconciliation_batches(id),
                category TEXT NOT NULL CHECK(category IN
                    ('matched', 'local_only', 'channel_only', 'amount_mismatch',
                     'status_mismatch', 'duplicate_channel')),
                payment_order_id INTEGER REFERENCES payment_orders(id),
                channel_record_id INTEGER REFERENCES reconciliation_channel_records(id),
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_reconciliation_results_batch
                ON reconciliation_results(batch_id, category);

            CREATE TABLE IF NOT EXISTS financial_approval_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_no TEXT UNIQUE NOT NULL,
                task_type TEXT NOT NULL CHECK(task_type IN
                    ('adjustment_increase', 'adjustment_decrease', 'account_close')),
                wallet_account_id INTEGER NOT NULL REFERENCES wallet_accounts(id),
                amount_cents INTEGER NOT NULL DEFAULT 0
                    CHECK(typeof(amount_cents) = 'integer' AND amount_cents >= 0),
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'requested'
                    CHECK(status IN ('requested', 'executed', 'rejected')),
                idempotency_key TEXT UNIQUE NOT NULL,
                request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
                requested_by TEXT NOT NULL,
                reviewed_by TEXT,
                ledger_transaction_id INTEGER UNIQUE REFERENCES ledger_transactions(id),
                created_at TEXT NOT NULL,
                reviewed_at TEXT,
                CHECK(reviewed_by IS NULL OR reviewed_by != requested_by),
                CHECK((task_type = 'account_close' AND amount_cents = 0)
                    OR (task_type != 'account_close' AND amount_cents > 0))
            );

            CREATE TRIGGER IF NOT EXISTS trg_completed_transaction_no_update
            BEFORE UPDATE ON ledger_transactions
            WHEN OLD.status = 'completed'
            BEGIN
                SELECT RAISE(ABORT, 'completed ledger transaction is immutable');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_completed_transaction_no_delete
            BEFORE DELETE ON ledger_transactions
            WHEN OLD.status = 'completed'
            BEGIN
                SELECT RAISE(ABORT, 'completed ledger transaction is immutable');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_completed_entries_no_insert
            BEFORE INSERT ON ledger_entries
            WHEN (SELECT status FROM ledger_transactions WHERE id = NEW.transaction_id) = 'completed'
            BEGIN
                SELECT RAISE(ABORT, 'completed ledger entries are immutable');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_completed_entries_no_update
            BEFORE UPDATE ON ledger_entries
            WHEN (SELECT status FROM ledger_transactions WHERE id = OLD.transaction_id) = 'completed'
            BEGIN
                SELECT RAISE(ABORT, 'completed ledger entries are immutable');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_completed_entries_no_delete
            BEFORE DELETE ON ledger_entries
            WHEN (SELECT status FROM ledger_transactions WHERE id = OLD.transaction_id) = 'completed'
            BEGIN
                SELECT RAISE(ABORT, 'completed ledger entries are immutable');
            END;
        """)
        now = datetime.now().astimezone().isoformat(timespec="microseconds")
        ledger_accounts = (
            ("CASH_CLEARING", "渠道清算资金", "asset", "debit"),
            ("WALLET_LIABILITY", "学生钱包负债", "liability", "credit"),
            ("CONSUMPTION_CLEARING", "消费清算资金", "asset", "debit"),
            ("CARD_FEE_REVENUE", "补卡费收入", "revenue", "credit"),
            ("ADJUSTMENT_CLEARING", "调账清算权益", "equity", "credit"),
        )
        conn.executemany(
            "INSERT OR IGNORE INTO ledger_accounts "
            "(account_code, account_name, account_type, normal_side, active, created_at) "
            "VALUES (?, ?, ?, ?, 1, ?)",
            [(*account, now) for account in ledger_accounts],
        )

    def _apply_offline_migration(self, conn: sqlite3.Connection) -> None:
        """应用 V8 离线钱包、消费终端和补传交易迁移。"""
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS offline_wallet_allocations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                allocation_no TEXT UNIQUE NOT NULL,
                wallet_account_id INTEGER NOT NULL REFERENCES wallet_accounts(id),
                card_id INTEGER NOT NULL REFERENCES cards(id),
                business_date TEXT NOT NULL,
                total_cents INTEGER NOT NULL
                    CHECK(typeof(total_cents) = 'integer' AND total_cents > 0
                        AND total_cents <= 10000),
                remaining_cents INTEGER NOT NULL
                    CHECK(typeof(remaining_cents) = 'integer' AND remaining_cents >= 0
                        AND remaining_cents <= total_cents),
                last_counter INTEGER NOT NULL DEFAULT 0 CHECK(last_counter >= 0),
                credential_version INTEGER NOT NULL CHECK(credential_version > 0),
                payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64),
                signature TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'settled', 'revoked')),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                settled_at TEXT,
                CHECK(expires_at > created_at)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_offline_allocation_active_card_date
                ON offline_wallet_allocations(card_id, business_date)
                WHERE status = 'active';

            CREATE TABLE IF NOT EXISTS consumption_terminals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                terminal_code TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'revoked')),
                key_version INTEGER NOT NULL DEFAULT 1 CHECK(key_version > 0),
                last_heartbeat_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                revoked_at TEXT
            );

            CREATE TABLE IF NOT EXISTS offline_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                allocation_id INTEGER NOT NULL REFERENCES offline_wallet_allocations(id),
                terminal_id INTEGER NOT NULL REFERENCES consumption_terminals(id),
                terminal_transaction_no TEXT NOT NULL,
                card_id INTEGER NOT NULL REFERENCES cards(id),
                card_counter INTEGER NOT NULL CHECK(card_counter > 0),
                amount_cents INTEGER NOT NULL
                    CHECK(typeof(amount_cents) = 'integer' AND amount_cents > 0
                        AND amount_cents <= 3000),
                occurred_at TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64),
                card_signature TEXT NOT NULL,
                terminal_signature TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'uploaded'
                    CHECK(status IN ('uploaded', 'settled', 'rejected')),
                ledger_transaction_id INTEGER UNIQUE REFERENCES ledger_transactions(id),
                received_at TEXT NOT NULL,
                settled_at TEXT,
                UNIQUE(terminal_id, terminal_transaction_no),
                UNIQUE(card_id, card_counter)
            );
            CREATE INDEX IF NOT EXISTS idx_offline_transactions_allocation
                ON offline_transactions(allocation_id, status, id);
        """)

    def _apply_offline_revocation_migration(self, conn: sqlite3.Connection) -> None:
        """为离线额度增加可审计的撤销时间，用于限制失效卡补传边界。"""
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(offline_wallet_allocations)")
        }
        if "revoked_at" not in columns:
            conn.execute("ALTER TABLE offline_wallet_allocations ADD COLUMN revoked_at TEXT")

    def _apply_terminal_request_migration(self, conn: sqlite3.Connection) -> None:
        """建立消费终端独立的请求防重放记录。"""
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS consumption_terminal_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                terminal_id INTEGER NOT NULL REFERENCES consumption_terminals(id),
                request_id TEXT NOT NULL,
                nonce TEXT NOT NULL,
                request_timestamp INTEGER NOT NULL,
                payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64),
                received_at TEXT NOT NULL,
                UNIQUE(terminal_id, request_id),
                UNIQUE(terminal_id, nonce)
            );
        """)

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
        existing = conn.execute(
            "SELECT id FROM users WHERE username = ?",
            (config.DEFAULT_ADMIN_USERNAME,),
        ).fetchone()
        if existing:
            logger.debug("初始管理员账号已存在，跳过创建")
            return

        if not config.DEFAULT_ADMIN_PASSWORD:
            raise RuntimeError(
                "首次启动前必须通过 ADMIN_PASSWORD 环境变量设置初始管理员密码"
            )
        if len(config.DEFAULT_ADMIN_PASSWORD) < 12:
            raise RuntimeError("初始管理员密码不得少于 12 位")

        password_record = create_password_record(config.DEFAULT_ADMIN_PASSWORD)

        conn.execute(
            "INSERT INTO users (username, password_hash, password_algorithm, "
            "password_salt, password_iterations, must_change_password, role) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                config.DEFAULT_ADMIN_USERNAME,
                password_record.password_hash,
                password_record.algorithm,
                password_record.salt,
                password_record.iterations,
                1,
                "admin",
            ),
        )
        logger.info("初始管理员账号已创建: %s", config.DEFAULT_ADMIN_USERNAME)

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

    def execute_audited_write(self, sql: str, params: tuple, audit: dict) -> int:
        """在同一事务内执行写入并追加审计日志。"""
        with self.get_connection() as conn:
            cursor = conn.execute(sql, params)
            if cursor.rowcount > 0:
                self._insert_audit_log(conn, audit)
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

    def execute_audited_insert(self, sql: str, params: tuple, audit: dict) -> int:
        """在同一事务内执行新增并追加包含新 ID 的审计日志。"""
        with self.get_connection() as conn:
            cursor = conn.execute(sql, params)
            audit_with_id = dict(audit)
            audit_with_id["entity_id"] = str(cursor.lastrowid)
            self._insert_audit_log(conn, audit_with_id)
            return cursor.lastrowid

    def _insert_audit_log(self, conn: sqlite3.Connection, audit: dict) -> None:
        """追加一条带连续摘要的审计日志。"""
        required_fields = {"actor_username", "actor_role", "action", "entity_type"}
        if not required_fields <= audit.keys() or not all(
            audit[field] for field in required_fields
        ):
            raise ValueError("审计信息缺少操作人、角色、动作或对象类型")

        previous = conn.execute(
            "SELECT record_hash FROM audit_logs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        previous_hash = previous["record_hash"] if previous else "0" * 64
        created_at = datetime.now().astimezone().isoformat(timespec="microseconds")
        details_json = json.dumps(
            audit.get("details", {}), ensure_ascii=False, sort_keys=True
        )
        payload = {
            "actor_username": audit["actor_username"],
            "actor_role": audit["actor_role"],
            "action": audit["action"],
            "entity_type": audit["entity_type"],
            "entity_id": str(audit.get("entity_id", "")),
            "details_json": details_json,
            "created_at": created_at,
            "previous_hash": previous_hash,
        }
        record_hash = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        conn.execute(
            "INSERT INTO audit_logs (actor_username, actor_role, action, entity_type, "
            "entity_id, details_json, created_at, previous_hash, record_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                payload["actor_username"],
                payload["actor_role"],
                payload["action"],
                payload["entity_type"],
                payload["entity_id"],
                details_json,
                created_at,
                previous_hash,
                record_hash,
            ),
        )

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

    def get_schema_version(self) -> int:
        """
        获取当前数据库迁移版本。

        Returns:
            当前最高迁移版本；尚无迁移记录时返回 0
        """
        result = self.execute_query(
            "SELECT MAX(version) AS version FROM schema_migrations"
        )
        if not result or result[0]["version"] is None:
            return 0
        return int(result[0]["version"])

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
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_path = os.path.join(backup_dir, f"sims_backup_{timestamp}.db")

        with self.get_connection() as conn:
            with closing(sqlite3.connect(backup_path)) as backup_conn:
                conn.backup(backup_conn)

        logger.info(f"数据库已备份至: {backup_path}")
        return backup_path


# 全局单例
db = DatabaseManager()
