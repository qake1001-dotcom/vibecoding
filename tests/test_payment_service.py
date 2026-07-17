"""支付订单、可信通知、幂等和原子充值入账测试。"""

import pytest

import core.account_service as account_service_module
import core.ledger_service as ledger_service_module
import core.payment_service as payment_service_module
from core.account_service import AccountService
from core.db_manager import DatabaseManager
from core.ledger_service import LedgerService
from core.payment_service import PaymentService
from core.virtual_alipay_adapter import VirtualAlipayAdapter
from core.virtual_bank_adapter import VirtualBankAdapter
from core.virtual_wechat_adapter import VirtualWechatAdapter


def create_payment_environment(tmp_path, monkeypatch) -> tuple[DatabaseManager, int]:
    """创建隔离数据库、活动学生和钱包并接线支付服务。"""
    database = DatabaseManager(str(tmp_path / "payment-service.db"))
    monkeypatch.setattr(account_service_module, "db", database)
    monkeypatch.setattr(ledger_service_module, "db", database)
    monkeypatch.setattr(payment_service_module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES ('S-PAYMENT-1', '支付测试学生', 'active')"
    )
    account = AccountService.open_account(
        student_id, actor_role="finance_operator", actor_username="finance_a"
    )
    assert account["success"]
    return database, account["account_id"]


@pytest.mark.parametrize(
    ("adapter_class", "channel"),
    [(VirtualWechatAdapter, "wechat"), (VirtualAlipayAdapter, "alipay"),
     (VirtualBankAdapter, "bank")],
)
def test_three_channel_success_notifications_post_recharge_atomically(
    tmp_path, monkeypatch, adapter_class, channel
) -> None:
    """三渠道可信成功通知均应原子更新支付订单并完成复式充值。"""
    database, wallet_id = create_payment_environment(tmp_path, monkeypatch)
    adapter = adapter_class()
    order = PaymentService.create_recharge_order(
        wallet_id, channel, 10_000, f"PAYMENT-IDEM-{channel}", adapter,
        actor_role="finance_operator", actor_username="finance_a",
    )
    payload, signature = adapter.simulate_result(order["channel_order_no"], "succeeded")

    result = PaymentService.process_notification(adapter, payload, signature)
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    stored = database.execute_query(
        "SELECT status, ledger_transaction_id FROM payment_orders WHERE id = ?",
        (order["payment_order_id"],),
    )[0]

    assert result["status"] == "succeeded" and not result["duplicate"]
    assert stored["status"] == "succeeded"
    assert stored["ledger_transaction_id"] == result["ledger_transaction_id"]
    assert account["balance_cents"] == 10_000
    assert LedgerService.rebuild_balance(wallet_id) == 10_000
    assert database.get_table_count("payment_notifications") == 1


@pytest.mark.parametrize("terminal_status", ["failed", "timeout"])
def test_failed_and_timeout_notifications_do_not_post_money(
    tmp_path, monkeypatch, terminal_status
) -> None:
    """失败和超时通知只能更新订单状态，不得生成分录或改变余额。"""
    database, wallet_id = create_payment_environment(tmp_path, monkeypatch)
    adapter = VirtualWechatAdapter()
    order = PaymentService.create_recharge_order(
        wallet_id, "wechat", 3_000, f"PAYMENT-{terminal_status}-001", adapter,
        actor_role="finance_operator", actor_username="finance_a",
    )
    payload, signature = adapter.simulate_result(order["channel_order_no"], terminal_status)

    result = PaymentService.process_notification(adapter, payload, signature)

    assert result["status"] == terminal_status
    assert database.get_table_count("ledger_transactions") == 0
    assert AccountService.get_account(
        wallet_id, actor_role="finance_operator"
    )["balance_cents"] == 0


def test_duplicate_notification_and_order_retry_do_not_double_post(tmp_path, monkeypatch) -> None:
    """重复下单和重复成功通知均不得重复创建渠道单或重复入账。"""
    database, wallet_id = create_payment_environment(tmp_path, monkeypatch)
    adapter = VirtualAlipayAdapter()
    first_order = PaymentService.create_recharge_order(
        wallet_id, "alipay", 4_000, "PAYMENT-DUPLICATE-001", adapter,
        actor_role="finance_operator", actor_username="finance_a",
    )
    retry_order = PaymentService.create_recharge_order(
        wallet_id, "alipay", 4_000, "PAYMENT-DUPLICATE-001", adapter,
        actor_role="finance_operator", actor_username="finance_a",
    )
    payload, signature = adapter.simulate_result(first_order["channel_order_no"], "succeeded")
    first_notice = PaymentService.process_notification(adapter, payload, signature)
    retry_notice = PaymentService.process_notification(adapter, payload, signature)

    assert retry_order["duplicate"] and retry_order["channel_order_no"] == first_order["channel_order_no"]
    assert not first_notice["duplicate"] and retry_notice["duplicate"]
    assert database.get_table_count("ledger_transactions") == 1
    assert database.get_table_count("ledger_entries") == 2
    assert database.get_table_count("payment_notifications") == 1
    assert LedgerService.rebuild_balance(wallet_id) == 4_000


def test_payment_idempotency_conflict_and_notification_amount_tampering_are_rejected(
    tmp_path, monkeypatch
) -> None:
    """支付幂等键冲突和通知金额篡改必须在资金写入前拒绝。"""
    database, wallet_id = create_payment_environment(tmp_path, monkeypatch)
    adapter = VirtualBankAdapter()
    order = PaymentService.create_recharge_order(
        wallet_id, "bank", 5_000, "PAYMENT-CONFLICT-001", adapter,
        actor_role="finance_operator", actor_username="finance_a",
    )
    with pytest.raises(ValueError, match="不同请求"):
        PaymentService.create_recharge_order(
            wallet_id, "bank", 5_001, "PAYMENT-CONFLICT-001", adapter,
            actor_role="finance_operator", actor_username="finance_a",
        )
    payload, _ = adapter.simulate_result(order["channel_order_no"], "succeeded")
    tampered = {**payload, "amount_cents": 5_001}
    valid_tampered_signature = adapter._sign(tampered)
    with pytest.raises(ValueError, match="金额不匹配"):
        PaymentService.process_notification(adapter, tampered, valid_tampered_signature)

    assert database.get_table_count("payment_notifications") == 0
    assert database.get_table_count("ledger_transactions") == 0


def test_ledger_failure_rolls_back_notification_payment_and_balance(tmp_path, monkeypatch) -> None:
    """充值账务失败时通知、支付成功状态、余额和审计必须整体回滚。"""
    database, wallet_id = create_payment_environment(tmp_path, monkeypatch)
    adapter = VirtualWechatAdapter()
    order = PaymentService.create_recharge_order(
        wallet_id, "wechat", 6_000, "PAYMENT-ROLLBACK-001", adapter,
        actor_role="finance_operator", actor_username="finance_a",
    )
    payload, signature = adapter.simulate_result(order["channel_order_no"], "succeeded")
    audit_count = database.get_table_count("audit_logs")

    def fail_ledger(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("模拟充值账务失败")

    monkeypatch.setattr(LedgerService, "post_recharge_in_transaction", fail_ledger)
    with pytest.raises(RuntimeError, match="账务失败"):
        PaymentService.process_notification(adapter, payload, signature)

    stored = database.execute_query(
        "SELECT status, ledger_transaction_id FROM payment_orders WHERE id = ?",
        (order["payment_order_id"],),
    )[0]
    assert stored == {"status": "pending", "ledger_transaction_id": None}
    assert database.get_table_count("payment_notifications") == 0
    assert database.get_table_count("ledger_transactions") == 0
    assert AccountService.get_account(wallet_id, actor_role="finance_operator")["balance_cents"] == 0
    assert database.get_table_count("audit_logs") == audit_count
