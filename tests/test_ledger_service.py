"""钱包账户、复式记账、非负余额和幂等事务测试。"""

import pytest

import core.account_service as account_service_module
import core.ledger_service as ledger_service_module
from core.account_service import AccountService
from core.db_manager import DatabaseManager
from core.ledger_service import LedgerService


def create_ledger_environment(tmp_path, monkeypatch) -> tuple[DatabaseManager, int, int]:
    """创建隔离数据库、活动学生和零余额钱包。"""
    database = DatabaseManager(str(tmp_path / "ledger-service.db"))
    monkeypatch.setattr(account_service_module, "db", database)
    monkeypatch.setattr(ledger_service_module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES ('S-LEDGER-1', '账务学生', 'active')"
    )
    account = AccountService.open_account(
        student_id, actor_role="finance_operator", actor_username="finance_a"
    )
    assert account["success"]
    return database, student_id, account["account_id"]


def test_wallet_account_is_unique_and_requires_finance_permission(tmp_path, monkeypatch) -> None:
    """钱包开立必须受财务权限控制，且一个学生只能有一个账户。"""
    database = DatabaseManager(str(tmp_path / "accounts.db"))
    monkeypatch.setattr(account_service_module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES ('S-ACCOUNT-1', '账户学生', 'active')"
    )

    with pytest.raises(PermissionError, match="权限不足"):
        AccountService.open_account(
            student_id, actor_role="card_admin", actor_username="card_a"
        )
    first = AccountService.open_account(
        student_id, actor_role="finance_operator", actor_username="finance_a"
    )
    duplicate = AccountService.open_account(
        student_id, actor_role="finance_operator", actor_username="finance_a"
    )

    assert first["success"]
    assert not duplicate["success"] and "已有钱包" in duplicate["error"]
    with pytest.raises(PermissionError, match="权限不足"):
        LedgerService.post_recharge(
            first["account_id"], 1000, "DIRECT-RECHARGE-001",
            actor_role="finance_operator", actor_username="finance_a",
        )


def test_recharge_posts_balanced_entries_updates_balance_and_snapshot(tmp_path, monkeypatch) -> None:
    """充值必须在同一事务形成平衡分录、余额版本和快照。"""
    database, _, wallet_id = create_ledger_environment(tmp_path, monkeypatch)

    result = LedgerService.post_recharge(
        wallet_id, 10_000, "RECHARGE-IDEM-001",
        actor_role="system", actor_username="payment_service",
    )
    entries = database.execute_query(
        "SELECT side, amount_cents FROM ledger_entries WHERE transaction_id = ? ORDER BY sequence_no",
        (result.transaction_id,),
    )
    snapshot = database.execute_query(
        "SELECT balance_cents, available_balance_cents, account_version "
        "FROM wallet_balance_snapshots WHERE transaction_id = ?",
        (result.transaction_id,),
    )[0]

    assert not result.duplicate
    assert result.balance_cents == result.available_balance_cents == 10_000
    assert entries == [
        {"side": "debit", "amount_cents": 10_000},
        {"side": "credit", "amount_cents": 10_000},
    ]
    assert snapshot == {
        "balance_cents": 10_000, "available_balance_cents": 10_000, "account_version": 1
    }
    assert LedgerService.rebuild_balance(wallet_id) == 10_000


def test_consumption_uses_conditional_balance_and_never_goes_negative(tmp_path, monkeypatch) -> None:
    """消费余额不足时交易、分录、快照和余额必须全部不变。"""
    database, _, wallet_id = create_ledger_environment(tmp_path, monkeypatch)
    LedgerService.post_recharge(
        wallet_id, 5_000, "RECHARGE-IDEM-002",
        actor_role="system", actor_username="payment_service",
    )
    before_transactions = database.get_table_count("ledger_transactions")

    with pytest.raises(ValueError, match="余额不足"):
        LedgerService.post_consumption(
            wallet_id, 5_001, "CONSUME-IDEM-001",
            actor_role="system", actor_username="online_terminal",
        )
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")

    assert account["balance_cents"] == account["available_balance_cents"] == 5_000
    assert database.get_table_count("ledger_transactions") == before_transactions
    assert LedgerService.rebuild_balance(wallet_id) == 5_000


def test_consumption_reduces_balance_and_rebuild_matches_snapshot(tmp_path, monkeypatch) -> None:
    """成功消费后中心余额、分录重建值和最新快照必须一致。"""
    database, _, wallet_id = create_ledger_environment(tmp_path, monkeypatch)
    LedgerService.post_recharge(
        wallet_id, 8_000, "RECHARGE-IDEM-003",
        actor_role="system", actor_username="payment_service",
    )
    consumption = LedgerService.post_consumption(
        wallet_id, 3_000, "CONSUME-IDEM-002",
        actor_role="system", actor_username="online_terminal",
    )
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")

    assert consumption.balance_cents == 5_000
    assert account["balance_cents"] == LedgerService.rebuild_balance(wallet_id) == 5_000
    assert database.get_table_count("wallet_balance_snapshots") == 2


def test_idempotent_retry_does_not_post_twice_and_conflict_is_rejected(tmp_path, monkeypatch) -> None:
    """相同请求重试只入账一次，同一幂等键的不同请求必须拒绝。"""
    database, _, wallet_id = create_ledger_environment(tmp_path, monkeypatch)
    first = LedgerService.post_recharge(
        wallet_id, 2_000, "RECHARGE-IDEM-004",
        actor_role="system", actor_username="payment_service",
    )
    retry = LedgerService.post_recharge(
        wallet_id, 2_000, "RECHARGE-IDEM-004",
        actor_role="system", actor_username="payment_service",
    )

    assert retry.duplicate and retry.transaction_id == first.transaction_id
    assert retry.balance_cents == 2_000
    assert database.get_table_count("ledger_transactions") == 1
    assert database.get_table_count("ledger_entries") == 2
    with pytest.raises(ValueError, match="不同请求"):
        LedgerService.post_recharge(
            wallet_id, 2_001, "RECHARGE-IDEM-004",
            actor_role="system", actor_username="payment_service",
        )


def test_balance_validation_failure_rolls_back_every_financial_write(tmp_path, monkeypatch) -> None:
    """借贷校验异常时交易、分录、余额、快照和审计必须整体回滚。"""
    database, _, wallet_id = create_ledger_environment(tmp_path, monkeypatch)
    audit_count = database.get_table_count("audit_logs")

    def fail_balance(connection, transaction_id):
        del connection, transaction_id
        raise RuntimeError("模拟借贷不平")

    monkeypatch.setattr(LedgerService, "_require_balanced", fail_balance)
    with pytest.raises(RuntimeError, match="借贷不平"):
        LedgerService.post_recharge(
            wallet_id, 1_000, "RECHARGE-IDEM-005",
            actor_role="system", actor_username="payment_service",
        )

    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    assert account["balance_cents"] == 0 and account["version"] == 0
    assert database.get_table_count("ledger_transactions") == 0
    assert database.get_table_count("ledger_entries") == 0
    assert database.get_table_count("wallet_balance_snapshots") == 0
    assert database.get_table_count("audit_logs") == audit_count
