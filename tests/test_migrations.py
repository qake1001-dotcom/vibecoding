"""数据库迁移机制测试。"""

import sqlite3

import pytest

import config
from core.db_manager import (
    BASELINE_MIGRATION_NAME,
    BASELINE_MIGRATION_VERSION,
    CURRENT_SCHEMA_VERSION,
    DatabaseManager,
)


def test_baseline_migration_is_recorded(tmp_path) -> None:
    """新数据库必须执行并登记 V1 基线迁移。"""
    database = DatabaseManager(str(tmp_path / "migration.db"))

    assert database.table_exists("schema_migrations")
    assert database.get_schema_version() == CURRENT_SCHEMA_VERSION


def test_baseline_migration_is_idempotent(tmp_path) -> None:
    """重复初始化同一数据库不得重复写入迁移记录。"""
    database_path = tmp_path / "migration.db"
    DatabaseManager(str(database_path))
    DatabaseManager(str(database_path))

    with sqlite3.connect(database_path) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = ?",
            (BASELINE_MIGRATION_VERSION,),
        ).fetchone()[0]

    assert count == 1


def test_changed_migration_checksum_blocks_startup(tmp_path) -> None:
    """已应用迁移摘要被篡改时必须拒绝继续初始化。"""
    database_path = tmp_path / "migration.db"
    DatabaseManager(str(database_path))

    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "UPDATE schema_migrations SET checksum = ? WHERE name = ?",
            ("invalid", BASELINE_MIGRATION_NAME),
        )

    with pytest.raises(RuntimeError, match="迁移摘要不一致"):
        DatabaseManager(str(database_path))


def test_new_database_requires_explicit_admin_password(tmp_path, monkeypatch) -> None:
    """空数据库未配置初始管理员密码时必须拒绝初始化。"""
    monkeypatch.setattr(config, "DEFAULT_ADMIN_PASSWORD", None)

    with pytest.raises(RuntimeError, match="ADMIN_PASSWORD"):
        DatabaseManager(str(tmp_path / "missing_password.db"))


def test_existing_admin_does_not_require_environment_password(
    tmp_path, monkeypatch
) -> None:
    """管理员已存在时，后续启动不得依赖环境中的初始密码。"""
    database_path = tmp_path / "existing_admin.db"
    DatabaseManager(str(database_path))
    monkeypatch.setattr(config, "DEFAULT_ADMIN_PASSWORD", None)

    database = DatabaseManager(str(database_path))

    assert database.get_table_count("users") == 1


def test_lifecycle_migration_adds_status_and_unique_index(tmp_path) -> None:
    """V3 必须增加生命周期字段和有效成绩唯一索引。"""
    database_path = tmp_path / "lifecycle.db"
    DatabaseManager(str(database_path))

    with sqlite3.connect(database_path) as connection:
        student_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(students)")
        }
        score_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(scores)")
        }
        score_indexes = {
            row[1] for row in connection.execute("PRAGMA index_list(scores)")
        }

    assert {"status", "deactivated_at"} <= student_columns
    assert {"status", "updated_at", "revoked_at", "revoke_reason"} <= score_columns
    assert "idx_scores_unique_active_exam" in score_indexes


def test_audit_migration_recovers_when_table_already_exists(tmp_path) -> None:
    """V4 表已存在但迁移记录缺失时，初始化应能继续并补齐版本记录。"""
    database_path = tmp_path / "partial_audit.db"
    DatabaseManager(str(database_path))
    with sqlite3.connect(database_path) as connection:
        connection.execute("DELETE FROM schema_migrations WHERE version = 4")

    database = DatabaseManager(str(database_path))

    assert database.get_schema_version() == CURRENT_SCHEMA_VERSION
    assert database.table_exists("audit_logs")


def test_card_migration_adds_tables_and_unique_constraints(tmp_path) -> None:
    """V5 必须建立卡片、绑定、状态历史和卡务订单约束。"""
    database_path = tmp_path / "cards.db"
    database = DatabaseManager(str(database_path))

    assert database.get_schema_version() == CURRENT_SCHEMA_VERSION
    for table_name in (
        "cards",
        "card_bindings",
        "card_status_history",
        "card_orders",
    ):
        assert database.table_exists(table_name)

    with sqlite3.connect(database_path) as connection:
        binding_indexes = {
            row[1] for row in connection.execute("PRAGMA index_list(card_bindings)")
        }

    assert "idx_card_bindings_active_student" in binding_indexes
    assert "idx_card_bindings_active_card" in binding_indexes


def test_access_migration_adds_security_and_offline_tables(tmp_path) -> None:
    """V6 必须建立设备防重放、授权、离线快照、事件和发件箱约束。"""
    database_path = tmp_path / "access.db"
    database = DatabaseManager(str(database_path))

    for table_name in (
        "access_zones",
        "access_schedules",
        "access_devices",
        "device_requests",
        "access_permissions",
        "access_snapshots",
        "access_events",
        "integration_outbox",
    ):
        assert database.table_exists(table_name)

    with sqlite3.connect(database_path) as connection:
        request_indexes = connection.execute(
            "PRAGMA index_list(device_requests)"
        ).fetchall()
        permission_indexes = {
            row[1]
            for row in connection.execute("PRAGMA index_list(access_permissions)")
        }
        snapshot_indexes = {
            row[1]
            for row in connection.execute("PRAGMA index_list(access_snapshots)")
        }

    assert sum(row[2] for row in request_indexes) >= 2
    assert "idx_access_permissions_active_student" in permission_indexes
    assert "idx_access_permissions_active_card" in permission_indexes
    assert "idx_access_snapshots_active_device" in snapshot_indexes


def test_ledger_migration_adds_wallet_ledger_and_payment_tables(tmp_path) -> None:
    """V7 必须建立钱包、复式账务、余额快照、支付和退款表。"""
    database = DatabaseManager(str(tmp_path / "ledger.db"))

    for table_name in (
        "wallet_accounts",
        "ledger_accounts",
        "ledger_transactions",
        "ledger_entries",
        "wallet_balance_snapshots",
        "payment_orders",
        "payment_notifications",
        "refund_orders",
        "refund_notifications",
        "financial_exception_queue",
        "reconciliation_batches",
        "reconciliation_channel_records",
        "reconciliation_results",
        "financial_approval_tasks",
    ):
        assert database.table_exists(table_name)
    assert database.get_schema_version() == CURRENT_SCHEMA_VERSION
    assert database.get_table_count("ledger_accounts") == 5


def test_ledger_schema_rejects_float_money_negative_balance_and_duplicate_account(
    tmp_path,
) -> None:
    """金额必须是整数分，余额不得为负，一个学生只能有一个钱包。"""
    database_path = tmp_path / "money-constraints.db"
    DatabaseManager(str(database_path))
    with sqlite3.connect(database_path) as connection:
        student_id = connection.execute(
            "INSERT INTO students (student_no, name, status) VALUES ('S-MONEY-1', '资金学生', 'active')"
        ).lastrowid
        timestamp = "2026-07-17T12:00:00+08:00"
        connection.execute(
            "INSERT INTO wallet_accounts "
            "(account_no, student_id, balance_cents, available_balance_cents, created_at, updated_at) "
            "VALUES ('WALLET-1', ?, 1000, 1000, ?, ?)",
            (student_id, timestamp, timestamp),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE wallet_accounts SET balance_cents = -1 WHERE student_id = ?",
                (student_id,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE wallet_accounts SET balance_cents = 10.5 WHERE student_id = ?",
                (student_id,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO wallet_accounts "
                "(account_no, student_id, created_at, updated_at) VALUES ('WALLET-2', ?, ?, ?)",
                (student_id, timestamp, timestamp),
            )


def test_completed_ledger_transaction_and_entries_are_immutable(tmp_path) -> None:
    """已完成账务交易及其分录不得更新、删除或追加。"""
    database_path = tmp_path / "immutable-ledger.db"
    DatabaseManager(str(database_path))
    with sqlite3.connect(database_path) as connection:
        timestamp = "2026-07-17T12:00:00+08:00"
        ledger_account_id = connection.execute(
            "SELECT id FROM ledger_accounts WHERE account_code = 'CASH_CLEARING'"
        ).fetchone()[0]
        transaction_id = connection.execute(
            "INSERT INTO ledger_transactions "
            "(transaction_no, transaction_type, status, idempotency_key, request_fingerprint, "
            "description, created_at) "
            "VALUES ('TX-1', 'recharge', 'pending', 'IDEM-1', ?, '测试充值', ?)",
            ("0" * 64, timestamp),
        ).lastrowid
        connection.execute(
            "INSERT INTO ledger_entries "
            "(transaction_id, sequence_no, ledger_account_id, side, amount_cents, created_at) "
            "VALUES (?, 1, ?, 'debit', 1000, ?)",
            (transaction_id, ledger_account_id, timestamp),
        )
        connection.execute(
            "UPDATE ledger_transactions SET status = 'completed', completed_at = ? WHERE id = ?",
            (timestamp, transaction_id),
        )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                "UPDATE ledger_transactions SET description = '篡改' WHERE id = ?",
                (transaction_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("DELETE FROM ledger_entries WHERE transaction_id = ?", (transaction_id,))
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                "INSERT INTO ledger_entries "
                "(transaction_id, sequence_no, ledger_account_id, side, amount_cents, created_at) "
                "VALUES (?, 2, ?, 'credit', 1000, ?)",
                (transaction_id, ledger_account_id, timestamp),
            )


def test_payment_idempotency_and_refund_separation_constraints(tmp_path) -> None:
    """支付幂等键必须唯一，退款发起人不能复核自己的业务。"""
    database_path = tmp_path / "payment-constraints.db"
    DatabaseManager(str(database_path))
    with sqlite3.connect(database_path) as connection:
        timestamp = "2026-07-17T12:00:00+08:00"
        student_id = connection.execute(
            "INSERT INTO students (student_no, name, status) VALUES ('S-PAY-1', '支付学生', 'active')"
        ).lastrowid
        wallet_id = connection.execute(
            "INSERT INTO wallet_accounts "
            "(account_no, student_id, created_at, updated_at) VALUES ('W-PAY-1', ?, ?, ?)",
            (student_id, timestamp, timestamp),
        ).lastrowid
        payment_id = connection.execute(
            "INSERT INTO payment_orders "
            "(order_no, wallet_account_id, channel, amount_cents, idempotency_key, "
            "request_fingerprint, created_at, updated_at) "
            "VALUES ('PAY-1', ?, 'wechat', 1000, 'PAY-IDEM-1', ?, ?, ?)",
            (wallet_id, "1" * 64, timestamp, timestamp),
        ).lastrowid
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO payment_orders "
                "(order_no, wallet_account_id, channel, amount_cents, idempotency_key, "
                "request_fingerprint, created_at, updated_at) "
                "VALUES ('PAY-2', ?, 'alipay', 1000, 'PAY-IDEM-1', ?, ?, ?)",
                (wallet_id, "2" * 64, timestamp, timestamp),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO refund_orders "
                "(refund_no, payment_order_id, channel, amount_cents, idempotency_key, "
                "request_fingerprint, reason, requested_by, approved_by, created_at, updated_at) "
                "VALUES ('REF-1', ?, 'wechat', 500, 'REF-IDEM-1', ?, '测试退款', "
                "'operator', 'operator', ?, ?)",
                (payment_id, "3" * 64, timestamp, timestamp),
            )


def test_offline_migration_adds_daily_wallet_terminal_and_transaction_constraints(
    tmp_path,
) -> None:
    """V8 必须建立离线钱包、消费终端和单笔 3000 分交易约束。"""
    database_path = tmp_path / "offline.db"
    database = DatabaseManager(str(database_path))

    for table_name in (
        "offline_wallet_allocations", "consumption_terminals", "offline_transactions"
    ):
        assert database.table_exists(table_name)
    assert database.get_schema_version() == CURRENT_SCHEMA_VERSION

    with sqlite3.connect(database_path) as connection:
        timestamp = "2026-07-17T10:00:00+08:00"
        terminal_id = connection.execute(
            "INSERT INTO consumption_terminals "
            "(terminal_code, name, status, key_version, created_at, updated_at) "
            "VALUES ('TERM-1', '测试终端', 'active', 1, ?, ?)",
            (timestamp, timestamp),
        ).lastrowid
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO offline_transactions "
                "(allocation_id, terminal_id, terminal_transaction_no, card_id, card_counter, "
                "amount_cents, occurred_at, payload_sha256, card_signature, terminal_signature, received_at) "
                "VALUES (999, ?, 'TX-1', 999, 1, 3001, ?, ?, 'x', 'y', ?)",
                (terminal_id, timestamp, "0" * 64, timestamp),
            )


def test_offline_revocation_migration_adds_revoked_timestamp(tmp_path) -> None:
    """V9 必须为离线额度增加撤销时间且迁移到当前版本。"""
    database = DatabaseManager(str(tmp_path / "offline-revocation.db"))
    columns = {
        row["name"] for row in database.execute_query(
            "PRAGMA table_info(offline_wallet_allocations)"
        )
    }
    assert "revoked_at" in columns
    assert database.table_exists("consumption_terminal_requests")
    assert database.get_schema_version() == CURRENT_SCHEMA_VERSION
