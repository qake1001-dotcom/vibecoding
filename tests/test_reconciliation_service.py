"""渠道 CSV 导入、自动对账分类和余额重建核对测试。"""

from datetime import date

import pytest

import core.account_service as account_service_module
import core.ledger_service as ledger_service_module
import core.reconciliation_service as reconciliation_service_module
from core.account_service import AccountService
from core.db_manager import DatabaseManager
from core.ledger_service import LedgerService
from core.reconciliation_service import ReconciliationService

BUSINESS_DATE = date(2026, 7, 17)
TIMESTAMP = "2026-07-17T10:00:00+08:00"


def create_reconciliation_database(tmp_path, monkeypatch) -> tuple[DatabaseManager, int]:
    """创建隔离数据库和钱包并接线对账服务。"""
    database = DatabaseManager(str(tmp_path / "reconciliation.db"))
    monkeypatch.setattr(account_service_module, "db", database)
    monkeypatch.setattr(ledger_service_module, "db", database)
    monkeypatch.setattr(reconciliation_service_module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES ('S-REC-1', '对账学生', 'active')"
    )
    account = AccountService.open_account(
        student_id, actor_role="finance_operator", actor_username="operator_a"
    )
    return database, account["account_id"]


def insert_local_payment(
    database: DatabaseManager,
    wallet_id: int,
    order_no: str,
    channel_transaction_no: str,
    amount_cents: int,
) -> int:
    """插入一条用于分类匹配的本地成功支付订单。"""
    return database.execute_insert(
        "INSERT INTO payment_orders "
        "(order_no, wallet_account_id, channel, amount_cents, status, idempotency_key, "
        "request_fingerprint, channel_order_no, channel_transaction_no, created_at, "
        "updated_at, succeeded_at) VALUES (?, ?, 'wechat', ?, 'succeeded', ?, ?, ?, ?, ?, ?, ?)",
        (order_no, wallet_id, amount_cents, f"IDEM-{order_no}", "a" * 64,
         f"CHORDER-{order_no}", channel_transaction_no, TIMESTAMP, TIMESTAMP, TIMESTAMP),
    )


def csv_bytes(rows: list[str]) -> bytes:
    """构造标准渠道 CSV 字节。"""
    header = "channel_transaction_no,merchant_order_no,amount_cents,status,occurred_at"
    return ("\n".join([header, *rows]) + "\n").encode("utf-8")


def test_reconciliation_classifies_match_mismatch_and_bilateral_missing(
    tmp_path, monkeypatch
) -> None:
    """对账应区分匹配、金额差异、渠道单边和本地单边。"""
    database, wallet_id = create_reconciliation_database(tmp_path, monkeypatch)
    insert_local_payment(database, wallet_id, "PAY-MATCH", "TXN-MATCH", 1_000)
    insert_local_payment(database, wallet_id, "PAY-AMOUNT", "TXN-AMOUNT", 2_000)
    insert_local_payment(database, wallet_id, "PAY-LOCAL", "TXN-LOCAL", 3_000)
    content = csv_bytes([
        "TXN-MATCH,PAY-MATCH,1000,succeeded,2026-07-17T10:00:00+08:00",
        "TXN-AMOUNT,PAY-AMOUNT,2001,succeeded,2026-07-17T11:00:00+08:00",
        "TXN-CHANNEL,PAY-CHANNEL,4000,succeeded,2026-07-17T12:00:00+08:00",
    ])
    imported = ReconciliationService.import_channel_csv(
        "wechat", BUSINESS_DATE, content,
        actor_role="finance_reviewer", actor_username="reviewer_b",
    )

    result = ReconciliationService.reconcile_batch(
        imported["batch_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )

    assert result["summary"] == {
        "amount_mismatch": 1, "channel_only": 1, "local_only": 1, "matched": 1
    }
    assert database.get_table_count("reconciliation_results") == 4


def test_duplicate_channel_transaction_and_status_mismatch_are_classified(
    tmp_path, monkeypatch
) -> None:
    """重复渠道流水和状态不一致必须单独分类。"""
    database, wallet_id = create_reconciliation_database(tmp_path, monkeypatch)
    insert_local_payment(database, wallet_id, "PAY-DUP", "TXN-DUP", 1_000)
    insert_local_payment(database, wallet_id, "PAY-STATUS", "TXN-STATUS", 2_000)
    content = csv_bytes([
        "TXN-DUP,PAY-DUP,1000,succeeded,2026-07-17T10:00:00+08:00",
        "TXN-DUP,PAY-DUP,1000,succeeded,2026-07-17T10:01:00+08:00",
        "TXN-STATUS,PAY-STATUS,2000,failed,2026-07-17T11:00:00+08:00",
    ])
    batch = ReconciliationService.import_channel_csv(
        "wechat", BUSINESS_DATE, content,
        actor_role="finance_reviewer", actor_username="reviewer_b",
    )

    result = ReconciliationService.reconcile_batch(
        batch["batch_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )

    assert result["summary"]["duplicate_channel"] == 2
    assert result["summary"]["status_mismatch"] == 1
    assert result["summary"]["local_only"] == 1


def test_same_file_and_reconciliation_retry_are_idempotent(tmp_path, monkeypatch) -> None:
    """相同文件重复导入和已完成批次重跑不得重复原始行或结果。"""
    database, _ = create_reconciliation_database(tmp_path, monkeypatch)
    content = csv_bytes([
        "TXN-ONLY,PAY-ONLY,1000,succeeded,2026-07-17T10:00:00+08:00"
    ])
    first = ReconciliationService.import_channel_csv(
        "wechat", BUSINESS_DATE, content,
        actor_role="finance_reviewer", actor_username="reviewer_b",
    )
    retry = ReconciliationService.import_channel_csv(
        "wechat", BUSINESS_DATE, content,
        actor_role="finance_reviewer", actor_username="reviewer_b",
    )
    first_run = ReconciliationService.reconcile_batch(
        first["batch_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )
    retry_run = ReconciliationService.reconcile_batch(
        first["batch_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )

    assert retry["duplicate"] and retry["batch_id"] == first["batch_id"]
    assert retry_run["duplicate"] and retry_run["summary"] == first_run["summary"]
    assert database.get_table_count("reconciliation_channel_records") == 1
    assert database.get_table_count("reconciliation_results") == 1


def test_invalid_csv_reports_original_line_number(tmp_path, monkeypatch) -> None:
    """非整数金额或错误日期必须报告渠道源文件行号。"""
    create_reconciliation_database(tmp_path, monkeypatch)
    content = csv_bytes([
        "TXN-OK,PAY-OK,1000,succeeded,2026-07-17T10:00:00+08:00",
        "TXN-BAD,PAY-BAD,10.5,succeeded,2026-07-17T11:00:00+08:00",
    ])

    with pytest.raises(ValueError, match="第 3 行"):
        ReconciliationService.import_channel_csv(
            "wechat", BUSINESS_DATE, content,
            actor_role="finance_reviewer", actor_username="reviewer_b",
        )


def test_wallet_balance_verification_detects_snapshot_or_current_drift(tmp_path, monkeypatch) -> None:
    """余额核对应比较当前余额、分录重建值和最新快照并暴露漂移。"""
    database, wallet_id = create_reconciliation_database(tmp_path, monkeypatch)
    LedgerService.post_recharge(
        wallet_id, 5_000, "RECONCILE-LEDGER-001",
        actor_role="system", actor_username="payment_service",
    )

    matched = ReconciliationService.verify_wallet_balances(actor_role="finance_reviewer")[0]
    database.execute_write(
        "UPDATE wallet_accounts SET balance_cents = 5001, available_balance_cents = 5001 "
        "WHERE id = ?", (wallet_id,),
    )
    drifted = ReconciliationService.verify_wallet_balances(actor_role="finance_reviewer")[0]

    assert matched["matched"]
    assert not drifted["matched"]
    assert drifted["rebuilt_balance_cents"] == drifted["snapshot_balance_cents"] == 5_000
    assert drifted["current_balance_cents"] == 5_001
