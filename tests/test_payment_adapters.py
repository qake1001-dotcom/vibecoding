"""微信、支付宝和银行卡虚拟支付适配器合同测试。"""

import pytest

from core.payment_adapter import PaymentAdapter
from core.virtual_alipay_adapter import VirtualAlipayAdapter
from core.virtual_bank_adapter import VirtualBankAdapter
from core.virtual_wechat_adapter import VirtualWechatAdapter


@pytest.mark.parametrize(
    ("adapter_class", "channel"),
    [
        (VirtualWechatAdapter, "wechat"),
        (VirtualAlipayAdapter, "alipay"),
        (VirtualBankAdapter, "bank"),
    ],
)
def test_three_sandboxes_follow_unified_order_contract(adapter_class, channel) -> None:
    """三种虚拟渠道均应实现统一的创建、查询和通知验证合同。"""
    adapter = adapter_class()

    assert isinstance(adapter, PaymentAdapter)
    order = adapter.create_order(f"MERCHANT-{channel}-001", 10_000)
    queried = adapter.query_order(order.channel_order_no)
    payload, signature = adapter.simulate_result(order.channel_order_no, "succeeded")
    notification = adapter.verify_notification(payload, signature)

    assert queried.status == "pending"
    assert notification.channel == channel
    assert notification.amount_cents == 10_000
    assert notification.status == "succeeded"
    assert notification.channel_transaction_no


@pytest.mark.parametrize("status", ["succeeded", "failed", "timeout"])
def test_sandbox_supports_all_terminal_results(status: str) -> None:
    """沙箱必须可控地模拟成功、失败和超时终态。"""
    adapter = VirtualWechatAdapter()
    order = adapter.create_order(f"MERCHANT-RESULT-{status}", 2_000)

    payload, signature = adapter.simulate_result(order.channel_order_no, status)
    notification = adapter.verify_notification(payload, signature)

    assert adapter.query_order(order.channel_order_no).status == status
    assert notification.status == status
    assert (notification.channel_transaction_no is not None) == (status == "succeeded")


def test_create_order_is_idempotent_and_conflicting_amount_is_rejected() -> None:
    """相同商户订单和金额返回同一渠道单，不同金额不得复用订单号。"""
    adapter = VirtualAlipayAdapter()
    first = adapter.create_order("MERCHANT-IDEMPOTENT-001", 3_000)
    retry = adapter.create_order("MERCHANT-IDEMPOTENT-001", 3_000)

    assert retry == first
    with pytest.raises(ValueError, match="不同金额"):
        adapter.create_order("MERCHANT-IDEMPOTENT-001", 3_001)


def test_notification_tampering_and_cross_channel_signature_are_rejected() -> None:
    """金额篡改或使用其他渠道验签时必须拒绝通知。"""
    wechat = VirtualWechatAdapter()
    alipay = VirtualAlipayAdapter()
    order = wechat.create_order("MERCHANT-SIGNATURE-001", 4_000)
    payload, signature = wechat.simulate_result(order.channel_order_no, "succeeded")

    with pytest.raises(PermissionError, match="签名无效"):
        wechat.verify_notification({**payload, "amount_cents": 4_001}, signature)
    with pytest.raises(PermissionError, match="签名无效"):
        alipay.verify_notification(payload, signature)


def test_sandbox_rejects_float_boolean_and_non_positive_money() -> None:
    """支付适配器只能接受正整数分金额。"""
    adapter = VirtualBankAdapter()

    for invalid_amount in (10.5, True, 0, -1):
        with pytest.raises(ValueError, match="正整数分"):
            adapter.create_order("MERCHANT-AMOUNT-001", invalid_amount)


def test_terminal_order_cannot_change_to_another_result() -> None:
    """渠道订单进入终态后不得被模拟成另一终态。"""
    adapter = VirtualBankAdapter()
    order = adapter.create_order("MERCHANT-TERMINAL-001", 5_000)
    adapter.simulate_result(order.channel_order_no, "failed")

    with pytest.raises(ValueError, match="其他终态"):
        adapter.simulate_result(order.channel_order_no, "succeeded")
