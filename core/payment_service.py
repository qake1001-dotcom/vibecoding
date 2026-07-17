"""支付订单、渠道调用和可信通知充值入账服务。"""

import hashlib
import json
import secrets
import sqlite3
from datetime import datetime
from typing import Dict

from core.audit_service import audit_service
from core.auth_service import PERMISSION_FINANCE_OPERATE, AuthService
from core.db_manager import db
from core.ledger_service import LedgerService
from core.payment_adapter import PaymentAdapter


class PaymentService:
    """编排本地支付订单、外部适配器和原子充值入账。"""

    @staticmethod
    def create_recharge_order(
        wallet_account_id: int,
        channel: str,
        amount_cents: int,
        idempotency_key: str,
        adapter: PaymentAdapter,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """创建本地充值订单，并在事务外调用支付渠道下单。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        PaymentService._validate_create_request(channel, amount_cents, idempotency_key, adapter)
        fingerprint = PaymentService._fingerprint(wallet_account_id, channel, amount_cents)
        now = PaymentService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM payment_orders WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            if existing:
                if existing["request_fingerprint"] != fingerprint:
                    raise ValueError("支付幂等键已被不同请求使用")
                local_order = dict(existing)
            else:
                wallet = connection.execute(
                    "SELECT id FROM wallet_accounts WHERE id = ? AND status = 'active'",
                    (wallet_account_id,),
                ).fetchone()
                if not wallet:
                    raise ValueError("活动钱包账户不存在")
                order_no = f"PAY-{now.replace(':', '').replace('-', '').replace('.', '')}-{secrets.token_hex(4)}"
                cursor = connection.execute(
                    "INSERT INTO payment_orders "
                    "(order_no, wallet_account_id, channel, amount_cents, status, idempotency_key, "
                    "request_fingerprint, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 'created', ?, ?, ?, ?)",
                    (order_no, wallet_account_id, channel, amount_cents, idempotency_key,
                     fingerprint, now, now),
                )
                payment_order_id = int(cursor.lastrowid)
                db._insert_audit_log(
                    connection,
                    audit_service.build_entry(
                        actor_username, actor_role, "payment.create", "payment_order",
                        {"wallet_account_id": wallet_account_id, "channel": channel,
                         "amount_cents": amount_cents}, payment_order_id,
                    ),
                )
                local_order = {
                    "id": payment_order_id, "order_no": order_no, "status": "created",
                    "channel_order_no": None,
                }
        if local_order["status"] != "created":
            return PaymentService._order_result(local_order, duplicate=True)

        try:
            channel_order = adapter.create_order(local_order["order_no"], amount_cents)
        except Exception:
            db.execute_write(
                "UPDATE payment_orders SET status = 'failed', updated_at = ? "
                "WHERE id = ? AND status = 'created'",
                (PaymentService._now(), local_order["id"]),
            )
            raise
        updated = db.execute_write(
            "UPDATE payment_orders SET status = 'pending', channel_order_no = ?, updated_at = ? "
            "WHERE id = ? AND status = 'created'",
            (channel_order.channel_order_no, PaymentService._now(), local_order["id"]),
        )
        if updated != 1:
            raise RuntimeError("支付订单渠道下单后本地状态异常，已停止后续处理")
        return {
            "payment_order_id": local_order["id"],
            "order_no": local_order["order_no"],
            "channel_order_no": channel_order.channel_order_no,
            "status": "pending",
            "duplicate": False,
        }

    @staticmethod
    def process_notification(
        adapter: PaymentAdapter, payload: dict, signature: str
    ) -> Dict:
        """验签后原子处理支付终态；成功通知同时完成充值复式入账。"""
        notification = adapter.verify_notification(payload, signature)
        payload_sha256 = hashlib.sha256(
            json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        now = PaymentService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            order = connection.execute(
                "SELECT * FROM payment_orders WHERE order_no = ?",
                (notification.merchant_order_no,),
            ).fetchone()
            if not order:
                raise ValueError("本地支付订单不存在")
            PaymentService._validate_notification_order(order, notification)
            existing_notice = connection.execute(
                "SELECT id, payload_sha256 FROM payment_notifications "
                "WHERE channel = ? AND notification_id = ?",
                (notification.channel, notification.notification_id),
            ).fetchone()
            if existing_notice:
                if existing_notice["payload_sha256"] != payload_sha256:
                    raise ValueError("支付通知编号重复但内容不一致")
                return PaymentService._notification_result(order, duplicate=True)
            connection.execute(
                "INSERT INTO payment_notifications "
                "(payment_order_id, channel, notification_id, payload_sha256, status, received_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (order["id"], notification.channel, notification.notification_id,
                 payload_sha256, notification.status, now),
            )
            if notification.status in {"failed", "timeout"}:
                if order["status"] == "succeeded":
                    raise ValueError("已成功支付订单不能回退为失败或超时")
                connection.execute(
                    "UPDATE payment_orders SET status = ?, updated_at = ? WHERE id = ?",
                    (notification.status, now, order["id"]),
                )
                return {
                    "payment_order_id": order["id"], "status": notification.status,
                    "duplicate": False, "ledger_transaction_id": None,
                }
            if order["status"] == "succeeded":
                return PaymentService._notification_result(order, duplicate=True)
            if order["status"] == "failed":
                raise ValueError("失败支付订单不能变更为成功")
            ledger_result = LedgerService.post_recharge_in_transaction(
                connection, order["wallet_account_id"], order["amount_cents"],
                f"PAYMENT-{order['order_no']}", actor_username="payment_service",
            )
            connection.execute(
                "UPDATE payment_orders SET status = 'succeeded', channel_transaction_no = ?, "
                "ledger_transaction_id = ?, succeeded_at = ?, updated_at = ? WHERE id = ?",
                (notification.channel_transaction_no, ledger_result.transaction_id,
                 now, now, order["id"]),
            )
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    "payment_service", "system", "payment.succeeded", "payment_order",
                    {"channel": notification.channel, "amount_cents": order["amount_cents"],
                     "ledger_transaction_id": ledger_result.transaction_id}, order["id"],
                ),
            )
            return {
                "payment_order_id": order["id"], "status": "succeeded", "duplicate": False,
                "ledger_transaction_id": ledger_result.transaction_id,
            }

    @staticmethod
    def query_order(order_no: str, adapter: PaymentAdapter, *, actor_role: str | None) -> Dict:
        """查询本地订单和渠道订单，不以查询页面结果直接入账。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        orders = db.execute_query("SELECT * FROM payment_orders WHERE order_no = ?", (order_no,))
        if not orders:
            raise ValueError("本地支付订单不存在")
        order = orders[0]
        if order["channel"] != adapter.channel:
            raise ValueError("支付订单渠道与适配器不匹配")
        channel_status = None
        if order["channel_order_no"]:
            channel_status = adapter.query_order(order["channel_order_no"]).status
        return {"order_no": order_no, "local_status": order["status"],
                "channel_status": channel_status, "amount_cents": order["amount_cents"]}

    @staticmethod
    def list_orders(*, actor_role: str | None) -> list[Dict]:
        """列出充值支付订单及钱包学生标识。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        return db.execute_query(
            "SELECT p.id, p.order_no, p.wallet_account_id, p.channel, p.amount_cents, "
            "p.status, p.channel_order_no, p.created_at, s.student_no, s.name AS student_name "
            "FROM payment_orders p JOIN wallet_accounts w ON w.id = p.wallet_account_id "
            "JOIN students s ON s.id = w.student_id ORDER BY p.id DESC"
        )

    @staticmethod
    def _validate_create_request(channel, amount_cents, idempotency_key, adapter) -> None:
        """校验支付创建请求。"""
        if channel != adapter.channel or channel not in {"wechat", "alipay", "bank"}:
            raise ValueError("支付渠道与适配器不匹配")
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents <= 0:
            raise ValueError("支付金额必须是正整数分")
        if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
            raise ValueError("支付幂等键长度必须为 8 到 128 个字符")
        if not idempotency_key.isascii():
            raise ValueError("支付幂等键必须使用 ASCII 字符")

    @staticmethod
    def _validate_notification_order(order, notification) -> None:
        """核对通知渠道、渠道订单号和金额。"""
        if order["channel"] != notification.channel:
            raise ValueError("支付通知渠道不匹配")
        if order["channel_order_no"] != notification.channel_order_no:
            raise ValueError("支付通知渠道订单号不匹配")
        if order["amount_cents"] != notification.amount_cents:
            raise ValueError("支付通知金额不匹配")

    @staticmethod
    def _fingerprint(wallet_account_id: int, channel: str, amount_cents: int) -> str:
        """计算支付创建请求指纹。"""
        payload = {"amount_cents": amount_cents, "channel": channel,
                   "wallet_account_id": wallet_account_id}
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        ).hexdigest()

    @staticmethod
    def _order_result(order, duplicate: bool) -> Dict:
        """构造本地订单结果。"""
        return {"payment_order_id": order["id"], "order_no": order["order_no"],
                "channel_order_no": order["channel_order_no"], "status": order["status"],
                "duplicate": duplicate}

    @staticmethod
    def _notification_result(order, duplicate: bool) -> Dict:
        """构造通知幂等结果。"""
        return {"payment_order_id": order["id"], "status": order["status"],
                "duplicate": duplicate, "ledger_transaction_id": order["ledger_transaction_id"]}

    @staticmethod
    def _now() -> str:
        """返回带时区的当前时间。"""
        return datetime.now().astimezone().isoformat(timespec="microseconds")


payment_service = PaymentService()
