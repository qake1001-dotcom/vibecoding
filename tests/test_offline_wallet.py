"""离线额度预冻结、签名钱包和未用额度释放测试。"""

import hashlib
import hmac
import json
import base64
import sqlite3
from dataclasses import replace
from datetime import timedelta
from datetime import datetime

import pytest

import core.account_service as account_module
import core.card_service as card_module
import core.ledger_service as ledger_module
import core.offline_wallet_service as offline_module
import core.consumption_terminal_service as terminal_module
import core.offline_transaction_service as transaction_module
from core.account_service import AccountService
from core.card_service import CardService
from core.db_manager import DatabaseManager
from core.ledger_service import LedgerService
from core.offline_wallet_service import OfflineWalletService
from core.consumption_terminal_service import ConsumptionTerminalService
from core.offline_transaction_service import OfflineTransactionService


def create_offline_environment(tmp_path, monkeypatch, balance: int = 20_000) -> tuple:
    """创建隔离学生、钱包、有效卡和中心余额。"""
    database = DatabaseManager(str(tmp_path / "offline-wallet.db"))
    for module in (
        account_module, card_module, ledger_module, offline_module,
        terminal_module, transaction_module,
    ):
        monkeypatch.setattr(module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES ('S-OFFLINE-1', '离线学生', 'active')"
    )
    account = AccountService.open_account(
        student_id, actor_role="finance_operator", actor_username="operator_a"
    )
    card = CardService.issue_card(
        student_id, "OFFLINECARD001", actor_role="card_admin", actor_username="card_a"
    )
    if balance:
        LedgerService.post_recharge(
            account["account_id"], balance, "OFFLINE-INITIAL-BALANCE",
            actor_role="system", actor_username="payment_service",
        )
    return database, student_id, account["account_id"], card["card_id"]


def test_allocate_freezes_available_balance_and_returns_valid_signature(tmp_path, monkeypatch) -> None:
    """离线钱包应绑定卡片和日期、预冻结可用余额并提供有效 HMAC 签名。"""
    database, _, wallet_id, card_id = create_offline_environment(tmp_path, monkeypatch)
    today = datetime.now().astimezone().date()

    wallet = OfflineWalletService.allocate(
        card_id, 10_000, today,
        actor_role="finance_operator", actor_username="operator_a",
    )
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    payload = {
        "allocation_no": wallet.allocation_no, "business_date": wallet.business_date,
        "card_public_id": wallet.card_public_id,
        "credential_version": wallet.credential_version, "expires_at": wallet.expires_at,
        "last_counter": 0, "remaining_cents": 10_000, "total_cents": 10_000,
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=True, sort_keys=True,
                   separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    key = CardService._derive_card_key(
        CardService._get_master_key(), wallet.card_public_id, wallet.credential_version
    )

    assert account["balance_cents"] == 20_000
    assert account["available_balance_cents"] == 10_000
    assert hmac.compare_digest(wallet.payload_sha256, digest)
    assert hmac.compare_digest(
        wallet.signature, hmac.new(key, digest.encode("ascii"), hashlib.sha256).hexdigest()
    )
    assert database.get_table_count("offline_wallet_allocations") == 1


@pytest.mark.parametrize("invalid_amount", [10_001, 0, -1, 10.5, True])
def test_allocate_rejects_invalid_or_over_limit_amount(
    tmp_path, monkeypatch, invalid_amount
) -> None:
    """离线额度必须是正整数分且不超过每日 100 元。"""
    _, _, _, card_id = create_offline_environment(tmp_path, monkeypatch)

    with pytest.raises(ValueError):
        OfflineWalletService.allocate(
            card_id, invalid_amount, datetime.now().astimezone().date(),
            actor_role="finance_operator", actor_username="operator_a",
        )


def test_same_card_cannot_receive_two_active_daily_wallets(tmp_path, monkeypatch) -> None:
    """同一张卡同一自然日只能有一个活动离线钱包。"""
    _, _, _, card_id = create_offline_environment(tmp_path, monkeypatch)
    today = datetime.now().astimezone().date()
    OfflineWalletService.allocate(
        card_id, 5_000, today, actor_role="finance_operator", actor_username="operator_a"
    )

    with pytest.raises(ValueError, match="已有活动"):
        OfflineWalletService.allocate(
            card_id, 1_000, today,
            actor_role="finance_operator", actor_username="operator_a",
        )


def test_insufficient_balance_and_lost_card_leave_no_partial_freeze(tmp_path, monkeypatch) -> None:
    """余额不足或卡片失效时不得留下额度记录或可用余额修改。"""
    database, _, wallet_id, card_id = create_offline_environment(tmp_path, monkeypatch, 5_000)
    today = datetime.now().astimezone().date()
    with pytest.raises(ValueError, match="余额不足"):
        OfflineWalletService.allocate(
            card_id, 5_001, today,
            actor_role="finance_operator", actor_username="operator_a",
        )
    CardService.change_status(
        card_id, "lost", "离线额度前挂失",
        actor_role="card_admin", actor_username="card_a",
    )
    with pytest.raises(ValueError, match="不存在"):
        OfflineWalletService.allocate(
            card_id, 1_000, today,
            actor_role="finance_operator", actor_username="operator_a",
        )

    assert AccountService.get_account(
        wallet_id, actor_role="finance_operator"
    )["available_balance_cents"] == 5_000
    assert database.get_table_count("offline_wallet_allocations") == 0


def test_release_unused_restores_available_not_total_balance(tmp_path, monkeypatch) -> None:
    """释放未用额度应恢复可用余额但不改变总余额或账务分录。"""
    database, _, wallet_id, card_id = create_offline_environment(tmp_path, monkeypatch)
    wallet = OfflineWalletService.allocate(
        card_id, 6_000, datetime.now().astimezone().date(),
        actor_role="finance_operator", actor_username="operator_a",
    )
    ledger_count = database.get_table_count("ledger_transactions")

    with pytest.raises(ValueError, match="确认相关终端"):
        OfflineWalletService.release_unused(
            wallet.allocation_id,
            actor_role="finance_operator", actor_username="operator_a",
        )

    released = OfflineWalletService.release_unused(
        wallet.allocation_id,
        actor_role="finance_operator", actor_username="operator_a",
        terminal_sync_confirmed=True,
    )
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")

    assert released == 6_000
    assert account["balance_cents"] == account["available_balance_cents"] == 20_000
    assert database.get_table_count("ledger_transactions") == ledger_count
    assert database.execute_query(
        "SELECT status, remaining_cents FROM offline_wallet_allocations WHERE id = ?",
        (wallet.allocation_id,),
    )[0] == {"status": "settled", "remaining_cents": 0}


def test_offline_purchase_supports_consecutive_signed_deductions_without_database(
    tmp_path, monkeypatch
) -> None:
    """终端断网时应仅依赖卡内状态完成连续扣款，并为每次新状态重新签名。"""
    _, _, _, card_id = create_offline_environment(tmp_path, monkeypatch)
    wallet = OfflineWalletService.allocate(
        card_id, 5_000, datetime.now().astimezone().date(),
        actor_role="finance_operator", actor_username="operator_a",
    )

    class FailingDatabase:
        def __getattr__(self, name):
            raise AssertionError(f"离线消费不得访问数据库：{name}")

    monkeypatch.setattr(offline_module, "db", FailingDatabase())
    occurred_at = datetime.now().astimezone()
    terminal_key = bytes(range(32))
    wallet, first = OfflineWalletService.create_offline_purchase(
        wallet, 2_000, 1, "TERM-001", terminal_key, occurred_at, "TERM-TXN-0001"
    )
    wallet, second = OfflineWalletService.create_offline_purchase(
        wallet, 1_000, 2, "TERM-001", terminal_key, occurred_at, "TERM-TXN-0002"
    )

    OfflineWalletService.verify_signed_wallet(wallet)
    assert first.remaining_cents == 3_000
    assert second.remaining_cents == wallet.remaining_cents == 2_000
    assert wallet.last_counter == 2


@pytest.mark.parametrize("amount", [3_001, 0, -1, 1.5, True])
def test_offline_purchase_rejects_invalid_single_amount(tmp_path, monkeypatch, amount) -> None:
    """离线单笔金额必须是正整数分且不超过三十元。"""
    _, _, _, card_id = create_offline_environment(tmp_path, monkeypatch)
    wallet = OfflineWalletService.allocate(
        card_id, 5_000, datetime.now().astimezone().date(),
        actor_role="finance_operator", actor_username="operator_a",
    )
    with pytest.raises(ValueError):
        OfflineWalletService.create_offline_purchase(
            wallet, amount, 1, "TERM-001", bytes(32), datetime.now().astimezone()
        )


def test_offline_purchase_rejects_tampering_counter_date_expiry_and_insufficient_allowance(
    tmp_path, monkeypatch
) -> None:
    """钱包篡改、计数器回退、跨日、过期或额度不足均必须拒绝。"""
    _, _, _, card_id = create_offline_environment(tmp_path, monkeypatch)
    now = datetime.now().astimezone()
    wallet = OfflineWalletService.allocate(
        card_id, 1_000, now.date(),
        actor_role="finance_operator", actor_username="operator_a",
    )
    terminal_key = bytes(32)

    with pytest.raises(ValueError, match="签名无效"):
        OfflineWalletService.create_offline_purchase(
            replace(wallet, remaining_cents=9_999), 100, 1, "TERM-001", terminal_key, now
        )
    for counter in (0, -1):
        with pytest.raises(ValueError, match="计数器"):
            OfflineWalletService.create_offline_purchase(
                wallet, 100, counter, "TERM-001", terminal_key, now
            )
    with pytest.raises(ValueError, match="额度不足"):
        OfflineWalletService.create_offline_purchase(
            wallet, 1_001, 1, "TERM-001", terminal_key, now
        )
    with pytest.raises(ValueError, match="跨自然日"):
        OfflineWalletService.create_offline_purchase(
            wallet, 100, 1, "TERM-001", terminal_key, now + timedelta(days=1)
        )
    expired = OfflineWalletService.sign_wallet_state(
        replace(wallet, expires_at=(now - timedelta(seconds=1)).isoformat(timespec="microseconds"))
    )
    with pytest.raises(ValueError, match="已过期"):
        OfflineWalletService.create_offline_purchase(
            expired, 100, 1, "TERM-001", terminal_key, now
        )


def test_upload_settles_reserved_funds_once_and_duplicate_is_idempotent(
    tmp_path, monkeypatch
) -> None:
    """补传应只扣中心总余额一次，已冻结可用余额不得二次扣减。"""
    database, _, wallet_id, card_id = create_offline_environment(tmp_path, monkeypatch)
    terminal = ConsumptionTerminalService.register(
        "TERM-SETTLE-1", "离线结算终端", actor_role="terminal_admin",
        actor_username="terminal_a",
    )
    wallet = OfflineWalletService.allocate(
        card_id, 5_000, datetime.now().astimezone().date(),
        actor_role="finance_operator", actor_username="operator_a",
    )
    _, purchase = OfflineWalletService.create_offline_purchase(
        wallet, 2_000, 1, terminal["terminal_code"],
        base64.b64decode(terminal["terminal_key"]), datetime.now().astimezone(),
        "TERM-SETTLE-TXN-0001",
    )

    first = OfflineTransactionService.upload_and_settle(purchase)
    duplicate = OfflineTransactionService.upload_and_settle(purchase)
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")

    assert first["status"] == "settled" and first["duplicate"] is False
    assert duplicate["ledger_transaction_id"] == first["ledger_transaction_id"]
    assert duplicate["duplicate"] is True
    assert account["balance_cents"] == 18_000
    assert account["available_balance_cents"] == 15_000
    assert database.get_table_count("offline_transactions") == 1
    assert database.execute_query(
        "SELECT remaining_cents, last_counter FROM offline_wallet_allocations WHERE id = ?",
        (wallet.allocation_id,),
    )[0] == {"remaining_cents": 3_000, "last_counter": 1}

    released = OfflineWalletService.release_unused(
        wallet.allocation_id, actor_role="finance_operator", actor_username="operator_a",
        terminal_sync_confirmed=True,
    )
    released_account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    assert released == 3_000
    assert released_account["balance_cents"] == 18_000
    assert released_account["available_balance_cents"] == 18_000


def test_upload_rejects_tampered_signature_without_partial_financial_write(
    tmp_path, monkeypatch
) -> None:
    """任一签名被篡改时不得生成补传记录、分录或余额变化。"""
    database, _, wallet_id, card_id = create_offline_environment(tmp_path, monkeypatch)
    terminal = ConsumptionTerminalService.register(
        "TERM-SETTLE-2", "篡改测试终端", actor_role="terminal_admin",
        actor_username="terminal_a",
    )
    wallet = OfflineWalletService.allocate(
        card_id, 5_000, datetime.now().astimezone().date(),
        actor_role="finance_operator", actor_username="operator_a",
    )
    _, purchase = OfflineWalletService.create_offline_purchase(
        wallet, 1_000, 1, terminal["terminal_code"],
        base64.b64decode(terminal["terminal_key"]), datetime.now().astimezone(),
        "TERM-SETTLE-TXN-0002",
    )
    ledger_count = database.get_table_count("ledger_transactions")

    with pytest.raises(ValueError, match="签名"):
        OfflineTransactionService.upload_and_settle(
            replace(purchase, terminal_signature="0" * 64)
        )

    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    assert account == {
        **account,
        "balance_cents": 20_000,
        "available_balance_cents": 15_000,
    }
    assert database.get_table_count("offline_transactions") == 0
    assert database.get_table_count("ledger_transactions") == ledger_count


def test_upload_requires_card_transaction_order(tmp_path, monkeypatch) -> None:
    """乱序补传必须拒绝，按卡内顺序重试后可分别且仅结算一次。"""
    _, _, _, card_id = create_offline_environment(tmp_path, monkeypatch)
    terminal = ConsumptionTerminalService.register(
        "TERM-SETTLE-3", "顺序测试终端", actor_role="terminal_admin",
        actor_username="terminal_a",
    )
    wallet = OfflineWalletService.allocate(
        card_id, 5_000, datetime.now().astimezone().date(),
        actor_role="finance_operator", actor_username="operator_a",
    )
    key = base64.b64decode(terminal["terminal_key"])
    now = datetime.now().astimezone()
    wallet, first = OfflineWalletService.create_offline_purchase(
        wallet, 1_000, 1, terminal["terminal_code"], key, now, "TERM-ORDER-TXN-0001"
    )
    _, second = OfflineWalletService.create_offline_purchase(
        wallet, 1_000, 2, terminal["terminal_code"], key, now, "TERM-ORDER-TXN-0002"
    )

    with pytest.raises(ValueError, match="清算顺序"):
        OfflineTransactionService.upload_and_settle(second)
    OfflineTransactionService.upload_and_settle(first)
    assert OfflineTransactionService.upload_and_settle(second)["status"] == "settled"


def test_lost_card_revokes_allocation_preserves_freeze_and_accepts_only_prior_purchase(
    tmp_path, monkeypatch
) -> None:
    """挂失应撤销额度但保留冻结资金，仅允许结算挂失前已发生的双签流水。"""
    database, _, wallet_id, card_id = create_offline_environment(tmp_path, monkeypatch)
    terminal = ConsumptionTerminalService.register(
        "TERM-REVOKE-1", "撤销测试终端", actor_role="terminal_admin",
        actor_username="terminal_a",
    )
    wallet = OfflineWalletService.allocate(
        card_id, 5_000, datetime.now().astimezone().date(),
        actor_role="finance_operator", actor_username="operator_a",
    )
    key = base64.b64decode(terminal["terminal_key"])
    before_revocation = datetime.now().astimezone() - timedelta(seconds=1)
    updated_wallet, prior_purchase = OfflineWalletService.create_offline_purchase(
        wallet, 1_000, 1, terminal["terminal_code"], key, before_revocation,
        "TERM-REVOKE-TXN-0001",
    )
    lost = CardService.change_status(
        card_id, "lost", "学生报告卡片遗失",
        actor_role="card_admin", actor_username="card_a",
    )
    allocation = database.execute_query(
        "SELECT status, revoked_at, remaining_cents FROM offline_wallet_allocations WHERE id = ?",
        (wallet.allocation_id,),
    )[0]

    assert lost["success"]
    assert allocation["status"] == "revoked" and allocation["revoked_at"]
    assert allocation["remaining_cents"] == 5_000
    assert AccountService.get_account(
        wallet_id, actor_role="finance_operator"
    )["available_balance_cents"] == 15_000
    assert OfflineTransactionService.upload_and_settle(prior_purchase)["status"] == "settled"

    after_revocation = datetime.fromisoformat(allocation["revoked_at"]) + timedelta(microseconds=1)
    _, late_purchase = OfflineWalletService.create_offline_purchase(
        updated_wallet, 500, 2, terminal["terminal_code"], key, after_revocation,
        "TERM-REVOKE-TXN-0002",
    )
    with pytest.raises(ValueError, match="失效后"):
        OfflineTransactionService.upload_and_settle(late_purchase)
    with pytest.raises(ValueError, match="确认相关终端"):
        OfflineWalletService.release_unused(
            wallet.allocation_id, actor_role="finance_operator", actor_username="operator_a"
        )

    released = OfflineWalletService.release_unused(
        wallet.allocation_id, actor_role="finance_operator", actor_username="operator_a",
        terminal_sync_confirmed=True,
    )
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    assert released == 4_000
    assert account["balance_cents"] == account["available_balance_cents"] == 19_000


def test_card_replacement_revokes_old_card_offline_allocation(tmp_path, monkeypatch) -> None:
    """补卡必须在同一事务撤销旧卡离线额度，新卡仍绑定原钱包账户。"""
    database, student_id, wallet_id, card_id = create_offline_environment(tmp_path, monkeypatch)
    wallet = OfflineWalletService.allocate(
        card_id, 3_000, datetime.now().astimezone().date(),
        actor_role="finance_operator", actor_username="operator_a",
    )
    result = CardService.replace_card(
        student_id, "OFFLINECARD002", "遗失后申请补卡",
        actor_role="card_admin", actor_username="card_a",
    )

    assert result["success"] and result["old_card_id"] == card_id
    assert database.execute_query(
        "SELECT status, revoked_at FROM offline_wallet_allocations WHERE id = ?",
        (wallet.allocation_id,),
    )[0]["status"] == "revoked"
    assert AccountService.get_account(wallet_id, actor_role="finance_operator")[
        "available_balance_cents"
    ] == 17_000


def test_database_busy_leaves_no_partial_settlement_and_retry_succeeds(
    tmp_path, monkeypatch
) -> None:
    """数据库写锁期间补传不得部分入账，锁释放后原流水应可安全重试。"""
    import config as app_config

    database, _, wallet_id, card_id = create_offline_environment(tmp_path, monkeypatch)
    monkeypatch.setattr(app_config, "SQLITE_BUSY_TIMEOUT_MS", 50)
    terminal = ConsumptionTerminalService.register(
        "TERM-BUSY-1", "繁忙恢复终端", actor_role="terminal_admin",
        actor_username="terminal_a",
    )
    wallet = OfflineWalletService.allocate(
        card_id, 3_000, datetime.now().astimezone().date(),
        actor_role="finance_operator", actor_username="operator_a",
    )
    _, purchase = OfflineWalletService.create_offline_purchase(
        wallet, 1_000, 1, terminal["terminal_code"],
        base64.b64decode(terminal["terminal_key"]), datetime.now().astimezone(),
        "TERM-BUSY-TXN-0001",
    )
    lock_connection = sqlite3.connect(database.db_path, timeout=0.05)
    lock_connection.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            OfflineTransactionService.upload_and_settle(purchase)
    finally:
        lock_connection.rollback()
        lock_connection.close()

    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    assert account["balance_cents"] == 20_000
    assert account["available_balance_cents"] == 17_000
    assert database.get_table_count("offline_transactions") == 0
    assert OfflineTransactionService.upload_and_settle(purchase)["status"] == "settled"


def test_settlement_failure_rolls_back_upload_ledger_and_allocation(
    tmp_path, monkeypatch
) -> None:
    """模拟过账中断时，补传占位、额度计数器和资金变化必须整体回滚。"""
    database, _, wallet_id, card_id = create_offline_environment(tmp_path, monkeypatch)
    terminal = ConsumptionTerminalService.register(
        "TERM-POWER-1", "断电恢复终端", actor_role="terminal_admin",
        actor_username="terminal_a",
    )
    wallet = OfflineWalletService.allocate(
        card_id, 3_000, datetime.now().astimezone().date(),
        actor_role="finance_operator", actor_username="operator_a",
    )
    _, purchase = OfflineWalletService.create_offline_purchase(
        wallet, 1_000, 1, terminal["terminal_code"],
        base64.b64decode(terminal["terminal_key"]), datetime.now().astimezone(),
        "TERM-POWER-TXN-0001",
    )

    def fail_ledger(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("模拟账务提交前断电")

    monkeypatch.setattr(LedgerService, "post_offline_consumption_in_transaction", fail_ledger)
    with pytest.raises(RuntimeError, match="断电"):
        OfflineTransactionService.upload_and_settle(purchase)

    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    allocation = database.execute_query(
        "SELECT remaining_cents, last_counter FROM offline_wallet_allocations WHERE id = ?",
        (wallet.allocation_id,),
    )[0]
    assert account["balance_cents"] == 20_000
    assert account["available_balance_cents"] == 17_000
    assert allocation == {"remaining_cents": 3_000, "last_counter": 0}
    assert database.get_table_count("offline_transactions") == 0
