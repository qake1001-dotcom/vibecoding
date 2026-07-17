"""支付适配器订单和可信通知数据结构。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ChannelOrder:
    """支付渠道创建或查询返回的订单状态。"""

    channel: str
    merchant_order_no: str
    channel_order_no: str
    amount_cents: int
    status: str


@dataclass(frozen=True)
class PaymentNotification:
    """通过渠道签名验证后的结构化支付通知。"""

    channel: str
    notification_id: str
    merchant_order_no: str
    channel_order_no: str
    channel_transaction_no: str | None
    amount_cents: int
    status: str


@dataclass(frozen=True)
class RefundNotification:
    """通过原支付渠道签名验证后的退款通知。"""

    channel: str
    notification_id: str
    merchant_refund_no: str
    original_channel_transaction_no: str
    channel_refund_no: str
    amount_cents: int
    status: str
