"""统一支付适配器协议和虚拟支付沙箱基础实现。"""

import base64
import binascii
import hashlib
import hmac
import json
import secrets
from abc import ABC, abstractmethod
from dataclasses import asdict
from typing import Dict

import config
from models.payment import ChannelOrder, PaymentNotification, RefundNotification


class PaymentAdapter(ABC):
    """支付渠道适配器必须实现的最小协议。"""

    channel: str

    @abstractmethod
    def create_order(self, merchant_order_no: str, amount_cents: int) -> ChannelOrder:
        """在渠道创建支付订单。"""

    @abstractmethod
    def query_order(self, channel_order_no: str) -> ChannelOrder:
        """查询渠道订单当前状态。"""

    @abstractmethod
    def verify_notification(self, payload: dict, signature: str) -> PaymentNotification:
        """验证并解析渠道异步通知。"""

    @abstractmethod
    def create_refund(
        self, original_channel_transaction_no: str, merchant_refund_no: str, amount_cents: int
    ) -> tuple[dict, str]:
        """向原支付渠道提交退款并返回签名结果。"""

    @abstractmethod
    def verify_refund_notification(
        self, payload: dict, signature: str
    ) -> RefundNotification:
        """验证并解析原渠道退款通知。"""


class VirtualPaymentAdapter(PaymentAdapter):
    """无网络、可控状态且使用 HMAC 签名的支付渠道沙箱。"""

    VALID_RESULTS = {"succeeded", "failed", "timeout"}

    def __init__(self, channel: str) -> None:
        """初始化指定渠道的内存订单沙箱。"""
        if channel not in {"wechat", "alipay", "bank"}:
            raise ValueError("虚拟支付渠道无效")
        self.channel = channel
        self._orders: Dict[str, ChannelOrder] = {}
        self._merchant_index: Dict[str, str] = {}
        self._key = self._derive_channel_key(self._master_key(), channel)
        self._refunds: Dict[str, tuple[dict, str]] = {}
        self._next_refund_status = "succeeded"

    def create_order(self, merchant_order_no: str, amount_cents: int) -> ChannelOrder:
        """幂等创建虚拟渠道待支付订单。"""
        self._validate_order_request(merchant_order_no, amount_cents)
        existing_no = self._merchant_index.get(merchant_order_no)
        if existing_no:
            existing = self._orders[existing_no]
            if existing.amount_cents != amount_cents:
                raise ValueError("商户订单号已被不同金额使用")
            return existing
        channel_order_no = f"{self.channel.upper()}-{secrets.token_hex(12).upper()}"
        order = ChannelOrder(
            self.channel, merchant_order_no, channel_order_no, amount_cents, "pending"
        )
        self._orders[channel_order_no] = order
        self._merchant_index[merchant_order_no] = channel_order_no
        return order

    def query_order(self, channel_order_no: str) -> ChannelOrder:
        """查询虚拟渠道订单。"""
        order = self._orders.get(channel_order_no)
        if not order:
            raise ValueError("虚拟渠道订单不存在")
        return order

    def simulate_result(self, channel_order_no: str, status: str) -> tuple[dict, str]:
        """模拟渠道终态并返回带签名的异步通知。"""
        if status not in self.VALID_RESULTS:
            raise ValueError("虚拟渠道结果必须是 succeeded、failed 或 timeout")
        order = self.query_order(channel_order_no)
        if order.status != "pending":
            if order.status != status:
                raise ValueError("虚拟渠道订单已进入其他终态")
        else:
            order = ChannelOrder(
                order.channel, order.merchant_order_no, order.channel_order_no,
                order.amount_cents, status,
            )
            self._orders[channel_order_no] = order
        payload = {
            **asdict(order),
            "notification_id": f"NOTICE-{self.channel.upper()}-{secrets.token_hex(10).upper()}",
            "channel_transaction_no": (
                f"TXN-{self.channel.upper()}-{secrets.token_hex(12).upper()}"
                if status == "succeeded" else None
            ),
        }
        return payload, self._sign(payload)

    def verify_notification(self, payload: dict, signature: str) -> PaymentNotification:
        """使用恒定时间比较验证虚拟渠道通知。"""
        if not isinstance(payload, dict):
            raise ValueError("支付通知必须是 JSON 对象")
        expected = self._sign(payload)
        if not isinstance(signature, str) or not hmac.compare_digest(expected, signature):
            raise PermissionError("支付通知签名无效")
        required = {
            "channel", "notification_id", "merchant_order_no", "channel_order_no",
            "channel_transaction_no", "amount_cents", "status",
        }
        if set(payload) != required:
            raise ValueError("支付通知字段不完整或包含未知字段")
        if payload["channel"] != self.channel:
            raise ValueError("支付通知渠道不匹配")
        if payload["status"] not in self.VALID_RESULTS:
            raise ValueError("支付通知状态无效")
        self._validate_order_request(payload["merchant_order_no"], payload["amount_cents"])
        if not all(
            isinstance(payload[field], str) and payload[field]
            for field in ("notification_id", "channel_order_no")
        ):
            raise ValueError("支付通知标识无效")
        if payload["status"] == "succeeded" and not payload["channel_transaction_no"]:
            raise ValueError("支付成功通知缺少渠道流水号")
        return PaymentNotification(**payload)

    def set_next_refund_status(self, status: str) -> None:
        """设置下一笔虚拟退款的成功、失败或超时结果。"""
        if status not in self.VALID_RESULTS:
            raise ValueError("虚拟退款结果无效")
        self._next_refund_status = status

    def create_refund(
        self, original_channel_transaction_no: str, merchant_refund_no: str, amount_cents: int
    ) -> tuple[dict, str]:
        """幂等模拟严格原渠道退款并返回签名通知。"""
        self._validate_order_request(merchant_refund_no, amount_cents)
        if not isinstance(original_channel_transaction_no, str) or not original_channel_transaction_no:
            raise ValueError("原渠道支付流水号不能为空")
        existing = self._refunds.get(merchant_refund_no)
        if existing:
            payload, signature = existing
            if (payload["amount_cents"] != amount_cents
                    or payload["original_channel_transaction_no"] != original_channel_transaction_no):
                raise ValueError("退款单号已被不同请求使用")
            return existing
        status = self._next_refund_status
        self._next_refund_status = "succeeded"
        payload = {
            "channel": self.channel,
            "notification_id": f"REFNOTICE-{self.channel.upper()}-{secrets.token_hex(10).upper()}",
            "merchant_refund_no": merchant_refund_no,
            "original_channel_transaction_no": original_channel_transaction_no,
            "channel_refund_no": f"REF-{self.channel.upper()}-{secrets.token_hex(12).upper()}",
            "amount_cents": amount_cents,
            "status": status,
        }
        result = (payload, self._sign(payload))
        self._refunds[merchant_refund_no] = result
        return result

    def verify_refund_notification(
        self, payload: dict, signature: str
    ) -> RefundNotification:
        """验证虚拟原渠道退款通知。"""
        if not isinstance(payload, dict) or not hmac.compare_digest(self._sign(payload), signature):
            raise PermissionError("退款通知签名无效")
        required = {
            "channel", "notification_id", "merchant_refund_no",
            "original_channel_transaction_no", "channel_refund_no", "amount_cents", "status",
        }
        if set(payload) != required:
            raise ValueError("退款通知字段不完整或包含未知字段")
        if payload["channel"] != self.channel or payload["status"] not in self.VALID_RESULTS:
            raise ValueError("退款通知渠道或状态无效")
        self._validate_order_request(payload["merchant_refund_no"], payload["amount_cents"])
        for field in (
            "notification_id", "original_channel_transaction_no", "channel_refund_no"
        ):
            if not isinstance(payload[field], str) or not payload[field]:
                raise ValueError("退款通知标识无效")
        return RefundNotification(**payload)

    def _sign(self, payload: dict) -> str:
        """对规范 JSON 通知计算 HMAC-SHA256。"""
        encoded = json.dumps(
            payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return hmac.new(self._key, encoded, hashlib.sha256).hexdigest()

    @staticmethod
    def _validate_order_request(merchant_order_no: str, amount_cents: int) -> None:
        """校验渠道订单号和整数分金额。"""
        if not isinstance(merchant_order_no, str) or not 8 <= len(merchant_order_no) <= 128:
            raise ValueError("商户订单号长度必须为 8 到 128 个字符")
        if not merchant_order_no.isascii():
            raise ValueError("商户订单号必须使用 ASCII 字符")
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents <= 0:
            raise ValueError("支付金额必须是正整数分")

    @staticmethod
    def _master_key() -> bytes:
        """读取并校验支付沙箱 256 位主密钥。"""
        if not config.PAYMENT_SANDBOX_MASTER_KEY:
            raise RuntimeError("未配置 PAYMENT_SANDBOX_MASTER_KEY")
        try:
            key = base64.b64decode(config.PAYMENT_SANDBOX_MASTER_KEY, validate=True)
        except (binascii.Error, ValueError) as error:
            raise RuntimeError("PAYMENT_SANDBOX_MASTER_KEY 必须是有效 Base64") from error
        if len(key) != 32:
            raise RuntimeError("PAYMENT_SANDBOX_MASTER_KEY 解码后必须为 32 字节")
        return key

    @staticmethod
    def _derive_channel_key(master_key: bytes, channel: str) -> bytes:
        """为每个虚拟支付渠道派生独立通知密钥。"""
        return hmac.new(
            master_key, f"payment-sandbox:{channel}:v1".encode("ascii"), hashlib.sha256
        ).digest()
