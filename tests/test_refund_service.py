"""退款申请、原渠道、累计限额、职责分离和资金预留测试。"""

import pytest

import core.account_service as account_service_module
import core.ledger_service as ledger_service_module
import core.payment_service as payment_service_module
import core.refund_service as refund_service_module
from core.account_service import AccountService
from core.db_manager import DatabaseManager
from core.ledger_service import LedgerService
from core.payment_service import PaymentService
from core.refund_service import RefundService
from core.virtual_wechat_adapter import VirtualWechatAdapter
from core.virtual_alipay_adapter import VirtualAlipayAdapter


def create_refundable_payment(tmp_path, monkeypatch, amount_cents: int = 10_000) -> tuple:
    """创建隔离钱包并完成一笔微信沙箱充值。"""
    database = DatabaseManager(str(tmp_path / "refund.db"))
    for module in (
        account_service_module, ledger_service_module, payment_service_module, refund_service_module
    ):
        monkeypatch.setattr(module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES ('S-REFUND-1', '退款学生', 'active')"
    )
    account = AccountService.open_account(
        student_id, actor_role="finance_operator", actor_username="operator_a"
    )
    adapter = VirtualWechatAdapter()
    order = PaymentService.create_recharge_order(
        account["account_id"], "wechat", amount_cents, "REFUND-SOURCE-PAYMENT", adapter,
        actor_role="finance_operator", actor_username="operator_a",
    )
    payload, signature = adapter.simulate_result(order["channel_order_no"], "succeeded")
    PaymentService.process_notification(adapter, payload, signature)
    return database, account["account_id"], order["payment_order_id"], adapter


def test_refund_inherits_original_channel_and_is_idempotent(tmp_path, monkeypatch) -> None:
    """退款渠道必须来自原充值订单，相同申请重试不得重复占用可退金额。"""
    database, _, payment_id, _ = create_refundable_payment(tmp_path, monkeypatch)

    first = RefundService.request_refund(
        payment_id, 3_000, "学生申请退回部分充值", "REFUND-IDEM-001",
        actor_role="finance_operator", actor_username="operator_a",
    )
    retry = RefundService.request_refund(
        payment_id, 3_000, "学生申请退回部分充值", "REFUND-IDEM-001",
        actor_role="finance_operator", actor_username="operator_a",
    )

    assert first["channel"] == "wechat"
    assert retry["duplicate"] and retry["refund_id"] == first["refund_id"]
    assert database.get_table_count("refund_orders") == 1


def test_cumulative_refund_cannot_exceed_original_payment(tmp_path, monkeypatch) -> None:
    """申请中和已批准退款均计入累计金额，不得超过原充值。"""
    _, _, payment_id, _ = create_refundable_payment(tmp_path, monkeypatch)
    RefundService.request_refund(
        payment_id, 7_000, "第一笔退款申请", "REFUND-LIMIT-001",
        actor_role="finance_operator", actor_username="operator_a",
    )

    with pytest.raises(ValueError, match="超过原充值"):
        RefundService.request_refund(
            payment_id, 3_001, "第二笔超额退款", "REFUND-LIMIT-002",
            actor_role="finance_operator", actor_username="operator_a",
        )


def test_requester_cannot_approve_own_refund(tmp_path, monkeypatch) -> None:
    """退款发起人即使拥有复核角色也不能复核自己的申请。"""
    database, wallet_id, payment_id, _ = create_refundable_payment(tmp_path, monkeypatch)
    refund = RefundService.request_refund(
        payment_id, 2_000, "职责分离测试", "REFUND-SEPARATION-001",
        actor_role="finance_operator", actor_username="same_user",
    )

    with pytest.raises(PermissionError, match="不能复核"):
        RefundService.approve_refund(
            refund["refund_id"], actor_role="finance_reviewer", actor_username="same_user"
        )
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    assert account["available_balance_cents"] == 10_000
    assert database.execute_query(
        "SELECT status FROM refund_orders WHERE id = ?", (refund["refund_id"],)
    )[0]["status"] == "requested"


def test_independent_approval_reserves_available_balance_atomically(tmp_path, monkeypatch) -> None:
    """独立复核通过时只预留可用余额，总余额在渠道成功前保持不变。"""
    database, wallet_id, payment_id, _ = create_refundable_payment(tmp_path, monkeypatch)
    refund = RefundService.request_refund(
        payment_id, 4_000, "批准并预留退款", "REFUND-APPROVE-001",
        actor_role="finance_operator", actor_username="operator_a",
    )

    approved = RefundService.approve_refund(
        refund["refund_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    stored = database.execute_query(
        "SELECT status, approved_by, reserved_at FROM refund_orders WHERE id = ?",
        (refund["refund_id"],),
    )[0]

    assert approved["reserved_cents"] == 4_000
    assert account["balance_cents"] == 10_000
    assert account["available_balance_cents"] == 6_000
    assert stored["status"] == "approved" and stored["approved_by"] == "reviewer_b"
    assert stored["reserved_at"]


def test_insufficient_available_balance_rolls_back_approval(tmp_path, monkeypatch) -> None:
    """钱包可用余额不足时复核状态和余额版本均不得改变。"""
    database, wallet_id, payment_id, _ = create_refundable_payment(tmp_path, monkeypatch)
    database.execute_write(
        "UPDATE wallet_accounts SET available_balance_cents = 1000 WHERE id = ?", (wallet_id,)
    )
    refund = RefundService.request_refund(
        payment_id, 2_000, "余额不足退款", "REFUND-INSUFFICIENT-001",
        actor_role="finance_operator", actor_username="operator_a",
    )

    with pytest.raises(ValueError, match="余额不足"):
        RefundService.approve_refund(
            refund["refund_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
        )
    stored = database.execute_query(
        "SELECT status, approved_by FROM refund_orders WHERE id = ?", (refund["refund_id"],)
    )[0]
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    assert stored == {"status": "requested", "approved_by": None}
    assert account["available_balance_cents"] == 1_000


def test_successful_original_channel_refund_posts_reverse_ledger_and_updates_payment(
    tmp_path, monkeypatch
) -> None:
    """原渠道退款成功后反向分录、余额、快照和支付状态必须一致。"""
    database, wallet_id, payment_id, adapter = create_refundable_payment(tmp_path, monkeypatch)
    refund = RefundService.request_refund(
        payment_id, 4_000, "原路部分退款", "REFUND-SETTLE-001",
        actor_role="finance_operator", actor_username="operator_a",
    )
    RefundService.approve_refund(
        refund["refund_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )

    result = RefundService.submit_approved_refund(refund["refund_id"], adapter)
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    payment = database.execute_query(
        "SELECT status FROM payment_orders WHERE id = ?", (payment_id,)
    )[0]
    transaction = database.execute_query(
        "SELECT transaction_type, related_transaction_id, status FROM ledger_transactions "
        "WHERE id = ?", (result["ledger_transaction_id"],)
    )[0]

    assert result["status"] == "succeeded"
    assert account["balance_cents"] == account["available_balance_cents"] == 6_000
    assert LedgerService.rebuild_balance(wallet_id) == 6_000
    assert payment["status"] == "partially_refunded"
    assert transaction["transaction_type"] == "refund"
    assert transaction["related_transaction_id"]
    assert transaction["status"] == "completed"


def test_full_refund_marks_original_payment_refunded(tmp_path, monkeypatch) -> None:
    """累计成功退款达到原充值金额时原支付订单应标记为已退款。"""
    database, wallet_id, payment_id, adapter = create_refundable_payment(tmp_path, monkeypatch)
    refund = RefundService.request_refund(
        payment_id, 10_000, "原路全额退款", "REFUND-FULL-001",
        actor_role="finance_operator", actor_username="operator_a",
    )
    RefundService.approve_refund(
        refund["refund_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )

    first = RefundService.submit_approved_refund(refund["refund_id"], adapter)
    retry = RefundService.submit_approved_refund(refund["refund_id"], adapter)

    assert first["status"] == "succeeded"
    assert retry["duplicate"]
    assert AccountService.get_account(
        wallet_id, actor_role="finance_operator"
    )["balance_cents"] == 0
    assert database.execute_query(
        "SELECT status FROM payment_orders WHERE id = ?", (payment_id,)
    )[0]["status"] == "refunded"
    assert database.get_table_count("ledger_transactions") == 2


@pytest.mark.parametrize("failure_status", ["failed", "timeout"])
def test_channel_failure_releases_reservation_and_enters_manual_queue(
    tmp_path, monkeypatch, failure_status
) -> None:
    """原渠道失败或超时时不得换渠道，并应释放预留进入人工队列。"""
    database, wallet_id, payment_id, adapter = create_refundable_payment(tmp_path, monkeypatch)
    refund = RefundService.request_refund(
        payment_id, 3_000, "渠道异常退款", f"REFUND-FAIL-{failure_status}",
        actor_role="finance_operator", actor_username="operator_a",
    )
    RefundService.approve_refund(
        refund["refund_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )
    adapter.set_next_refund_status(failure_status)

    result = RefundService.submit_approved_refund(refund["refund_id"], adapter)
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    exception = database.execute_query(
        "SELECT channel, reason_code, status FROM financial_exception_queue"
    )[0]

    assert result["status"] == "manual_review"
    assert account["balance_cents"] == account["available_balance_cents"] == 10_000
    assert exception == {"channel": "wechat", "reason_code": failure_status, "status": "pending"}
    assert database.get_table_count("ledger_transactions") == 1


def test_wrong_channel_adapter_is_rejected_without_state_change(tmp_path, monkeypatch) -> None:
    """退款不得自动或手工切换到不同支付渠道。"""
    database, wallet_id, payment_id, _ = create_refundable_payment(tmp_path, monkeypatch)
    refund = RefundService.request_refund(
        payment_id, 2_000, "禁止切换渠道", "REFUND-CHANNEL-001",
        actor_role="finance_operator", actor_username="operator_a",
    )
    RefundService.approve_refund(
        refund["refund_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )

    with pytest.raises(ValueError, match="原支付渠道"):
        RefundService.submit_approved_refund(refund["refund_id"], VirtualAlipayAdapter())
    assert database.execute_query(
        "SELECT status FROM refund_orders WHERE id = ?", (refund["refund_id"],)
    )[0]["status"] == "approved"
    assert AccountService.get_account(
        wallet_id, actor_role="finance_operator"
    )["available_balance_cents"] == 8_000


def test_local_refund_ledger_failure_keeps_reservation_for_safe_retry(tmp_path, monkeypatch) -> None:
    """渠道成功但本地账务失败时保留 processing 和预留资金以便幂等恢复。"""
    database, wallet_id, payment_id, adapter = create_refundable_payment(tmp_path, monkeypatch)
    refund = RefundService.request_refund(
        payment_id, 2_500, "本地账务故障测试", "REFUND-LOCAL-FAIL-001",
        actor_role="finance_operator", actor_username="operator_a",
    )
    RefundService.approve_refund(
        refund["refund_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )

    def fail_refund_ledger(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("模拟本地退款账务失败")

    monkeypatch.setattr(LedgerService, "post_refund_in_transaction", fail_refund_ledger)
    with pytest.raises(RuntimeError, match="账务失败"):
        RefundService.submit_approved_refund(refund["refund_id"], adapter)

    stored = database.execute_query(
        "SELECT status, ledger_transaction_id FROM refund_orders WHERE id = ?",
        (refund["refund_id"],),
    )[0]
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    assert stored == {"status": "processing", "ledger_transaction_id": None}
    assert account["balance_cents"] == 10_000
    assert account["available_balance_cents"] == 7_500
    assert database.get_table_count("refund_notifications") == 0
