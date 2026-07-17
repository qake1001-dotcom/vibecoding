"""原路退款申请、累计限额和职责分离复核服务。"""

import hashlib
import json
import secrets
import sqlite3
from datetime import datetime
from typing import Dict

from core.audit_service import audit_service
from core.auth_service import (
    PERMISSION_FINANCE_OPERATE,
    PERMISSION_FINANCE_REVIEW,
    AuthService,
)
from core.db_manager import db
from core.ledger_service import LedgerService
from core.payment_adapter import PaymentAdapter


class RefundService:
    """负责退款申请、原渠道绑定、限额和钱包资金预留。"""

    @staticmethod
    def request_refund(
        payment_order_id: int,
        amount_cents: int,
        reason: str,
        idempotency_key: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """针对成功充值订单申请严格原渠道退款。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        RefundService._validate_request(amount_cents, reason, idempotency_key, actor_username)
        fingerprint = RefundService._fingerprint(payment_order_id, amount_cents, reason)
        now = RefundService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM refund_orders WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            if existing:
                if existing["request_fingerprint"] != fingerprint:
                    raise ValueError("退款幂等键已被不同请求使用")
                return RefundService._result(existing, duplicate=True)
            payment = connection.execute(
                "SELECT id, channel, amount_cents, status FROM payment_orders WHERE id = ?",
                (payment_order_id,),
            ).fetchone()
            if not payment or payment["status"] not in {
                "succeeded", "partially_refunded", "refunded"
            }:
                raise ValueError("仅成功充值订单允许申请退款")
            committed = connection.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) AS amount FROM refund_orders "
                "WHERE payment_order_id = ? AND status IN "
                "('requested', 'approved', 'processing', 'succeeded', 'manual_review')",
                (payment_order_id,),
            ).fetchone()["amount"]
            if committed + amount_cents > payment["amount_cents"]:
                raise ValueError("累计退款金额超过原充值可退金额")
            refund_no = f"REFUND-{now.replace(':', '').replace('-', '').replace('.', '')}-{secrets.token_hex(4)}"
            cursor = connection.execute(
                "INSERT INTO refund_orders "
                "(refund_no, payment_order_id, channel, amount_cents, status, idempotency_key, "
                "request_fingerprint, reason, requested_by, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'requested', ?, ?, ?, ?, ?, ?)",
                (refund_no, payment_order_id, payment["channel"], amount_cents,
                 idempotency_key, fingerprint, reason.strip(), actor_username, now, now),
            )
            refund_id = int(cursor.lastrowid)
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "refund.request", "refund_order",
                    {"payment_order_id": payment_order_id, "channel": payment["channel"],
                     "amount_cents": amount_cents}, refund_id,
                ),
            )
        return {"refund_id": refund_id, "refund_no": refund_no, "channel": payment["channel"],
                "amount_cents": amount_cents, "status": "requested", "duplicate": False}

    @staticmethod
    def approve_refund(
        refund_id: int, *, actor_role: str | None, actor_username: str | None
    ) -> Dict:
        """由独立复核人批准退款并原子预留钱包可用余额。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_REVIEW)
        if not actor_username:
            raise PermissionError("缺少可识别的退款复核人")
        now = RefundService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            refund = connection.execute(
                "SELECT r.*, p.wallet_account_id FROM refund_orders r "
                "JOIN payment_orders p ON p.id = r.payment_order_id WHERE r.id = ?",
                (refund_id,),
            ).fetchone()
            if not refund or refund["status"] != "requested":
                raise ValueError("待复核退款申请不存在")
            if refund["requested_by"] == actor_username:
                raise PermissionError("退款发起人不能复核自己的申请")
            reserved = connection.execute(
                "UPDATE wallet_accounts SET available_balance_cents = available_balance_cents - ?, "
                "version = version + 1, updated_at = ? WHERE id = ? AND status = 'active' "
                "AND available_balance_cents >= ?",
                (refund["amount_cents"], now, refund["wallet_account_id"], refund["amount_cents"]),
            ).rowcount
            if reserved != 1:
                raise ValueError("钱包可用余额不足，不能批准退款")
            connection.execute(
                "UPDATE refund_orders SET status = 'approved', approved_by = ?, reviewed_at = ?, "
                "reserved_at = ?, updated_at = ? WHERE id = ?",
                (actor_username, now, now, now, refund_id),
            )
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "refund.approve", "refund_order",
                    {"requested_by": refund["requested_by"],
                     "amount_cents": refund["amount_cents"]}, refund_id,
                ),
            )
        return {"refund_id": refund_id, "status": "approved",
                "reserved_cents": refund["amount_cents"]}

    @staticmethod
    def reject_refund(
        refund_id: int,
        reason: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> None:
        """由独立复核人拒绝尚未预留资金的退款申请。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_REVIEW)
        if not actor_username:
            raise PermissionError("缺少可识别的退款复核人")
        normalized_reason = reason.strip()
        if not 2 <= len(normalized_reason) <= 200:
            raise ValueError("拒绝原因长度必须为 2 到 200 个字符")
        now = RefundService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            refund = connection.execute(
                "SELECT requested_by FROM refund_orders WHERE id = ? AND status = 'requested'",
                (refund_id,),
            ).fetchone()
            if not refund:
                raise ValueError("待复核退款申请不存在")
            if refund["requested_by"] == actor_username:
                raise PermissionError("退款发起人不能复核自己的申请")
            connection.execute(
                "UPDATE refund_orders SET status = 'failed', approved_by = ?, reviewed_at = ?, "
                "updated_at = ? WHERE id = ?",
                (actor_username, now, now, refund_id),
            )
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "refund.reject", "refund_order",
                    {"reason": normalized_reason}, refund_id,
                ),
            )

    @staticmethod
    def submit_approved_refund(refund_id: int, adapter: PaymentAdapter) -> Dict:
        """提交已批准退款到原渠道，并处理渠道签名结果。"""
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            refund = connection.execute(
                "SELECT r.*, p.channel_transaction_no FROM refund_orders r "
                "JOIN payment_orders p ON p.id = r.payment_order_id WHERE r.id = ?",
                (refund_id,),
            ).fetchone()
            if refund and refund["status"] == "succeeded":
                return {
                    "refund_id": refund_id,
                    "status": "succeeded",
                    "duplicate": True,
                    "ledger_transaction_id": refund["ledger_transaction_id"],
                }
            if not refund or refund["status"] not in {"approved", "processing"}:
                raise ValueError("已批准或处理中的退款不存在")
            if refund["channel"] != adapter.channel:
                raise ValueError("退款必须使用原支付渠道适配器")
            if not refund["channel_transaction_no"]:
                raise RuntimeError("原支付渠道流水缺失，退款进入人工处理")
            if refund["status"] == "approved":
                connection.execute(
                    "UPDATE refund_orders SET status = 'processing', updated_at = ? WHERE id = ?",
                    (RefundService._now(), refund_id),
                )
        payload, signature = adapter.create_refund(
            refund["channel_transaction_no"], refund["refund_no"], refund["amount_cents"]
        )
        return RefundService.process_refund_notification(adapter, payload, signature)

    @staticmethod
    def process_refund_notification(
        adapter: PaymentAdapter, payload: dict, signature: str
    ) -> Dict:
        """验签并原子清算退款成功或渠道异常结果。"""
        notification = adapter.verify_refund_notification(payload, signature)
        payload_sha256 = hashlib.sha256(
            json.dumps(payload, ensure_ascii=True, sort_keys=True,
                       separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        now = RefundService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            refund = connection.execute(
                "SELECT r.*, p.wallet_account_id, p.amount_cents AS payment_amount_cents, "
                "p.channel_transaction_no, p.ledger_transaction_id AS original_ledger_id "
                "FROM refund_orders r JOIN payment_orders p ON p.id = r.payment_order_id "
                "WHERE r.refund_no = ?",
                (notification.merchant_refund_no,),
            ).fetchone()
            if not refund:
                raise ValueError("本地退款订单不存在")
            RefundService._validate_channel_notification(refund, notification, adapter)
            existing = connection.execute(
                "SELECT payload_sha256 FROM refund_notifications "
                "WHERE channel = ? AND notification_id = ?",
                (notification.channel, notification.notification_id),
            ).fetchone()
            if existing:
                if existing["payload_sha256"] != payload_sha256:
                    raise ValueError("退款通知编号重复但内容不一致")
                return {"refund_id": refund["id"], "status": refund["status"],
                        "duplicate": True, "ledger_transaction_id": refund["ledger_transaction_id"]}
            connection.execute(
                "INSERT INTO refund_notifications "
                "(refund_order_id, channel, notification_id, payload_sha256, status, received_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (refund["id"], notification.channel, notification.notification_id,
                 payload_sha256, notification.status, now),
            )
            if notification.status in {"failed", "timeout"}:
                if refund["status"] != "processing":
                    raise ValueError("退款订单不处于渠道处理中")
                released = connection.execute(
                    "UPDATE wallet_accounts SET available_balance_cents = available_balance_cents + ?, "
                    "version = version + 1, updated_at = ? WHERE id = ? "
                    "AND available_balance_cents + ? <= balance_cents",
                    (refund["amount_cents"], now, refund["wallet_account_id"],
                     refund["amount_cents"]),
                ).rowcount
                if released != 1:
                    raise RuntimeError("退款预留资金释放失败，已停止资金写入")
                connection.execute(
                    "UPDATE refund_orders SET status = 'manual_review', channel_refund_no = ?, "
                    "updated_at = ? WHERE id = ?",
                    (notification.channel_refund_no, now, refund["id"]),
                )
                connection.execute(
                    "INSERT INTO financial_exception_queue "
                    "(exception_type, refund_order_id, channel, reason_code, status, created_at) "
                    "VALUES ('refund_channel_failure', ?, ?, ?, 'pending', ?)",
                    (refund["id"], notification.channel, notification.status, now),
                )
                return {"refund_id": refund["id"], "status": "manual_review",
                        "duplicate": False, "ledger_transaction_id": None}
            if refund["status"] == "succeeded":
                return {"refund_id": refund["id"], "status": "succeeded",
                        "duplicate": True, "ledger_transaction_id": refund["ledger_transaction_id"]}
            if refund["status"] != "processing" or not refund["original_ledger_id"]:
                raise RuntimeError("退款账务关联状态异常，已停止资金写入")
            ledger_result = LedgerService.post_refund_in_transaction(
                connection, refund["wallet_account_id"], refund["amount_cents"],
                f"REFUND-{refund['refund_no']}", refund["original_ledger_id"],
                actor_username="refund_service",
            )
            connection.execute(
                "UPDATE refund_orders SET status = 'succeeded', channel_refund_no = ?, "
                "ledger_transaction_id = ?, updated_at = ? WHERE id = ?",
                (notification.channel_refund_no, ledger_result.transaction_id, now, refund["id"]),
            )
            succeeded_total = connection.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) FROM refund_orders "
                "WHERE payment_order_id = ? AND (status = 'succeeded' OR id = ?)",
                (refund["payment_order_id"], refund["id"]),
            ).fetchone()[0]
            payment_status = (
                "refunded" if succeeded_total >= refund["payment_amount_cents"]
                else "partially_refunded"
            )
            connection.execute(
                "UPDATE payment_orders SET status = ?, updated_at = ? WHERE id = ?",
                (payment_status, now, refund["payment_order_id"]),
            )
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    "refund_service", "system", "refund.succeeded", "refund_order",
                    {"channel": notification.channel, "amount_cents": refund["amount_cents"],
                     "ledger_transaction_id": ledger_result.transaction_id}, refund["id"],
                ),
            )
            return {"refund_id": refund["id"], "status": "succeeded", "duplicate": False,
                    "ledger_transaction_id": ledger_result.transaction_id}

    @staticmethod
    def _validate_channel_notification(refund, notification, adapter) -> None:
        """核对退款通知的原渠道、原流水、退款单号和金额。"""
        if refund["channel"] != adapter.channel or notification.channel != refund["channel"]:
            raise ValueError("退款通知不是原支付渠道")
        if notification.original_channel_transaction_no != refund["channel_transaction_no"]:
            raise ValueError("退款通知原支付流水不匹配")
        if notification.amount_cents != refund["amount_cents"]:
            raise ValueError("退款通知金额不匹配")

    @staticmethod
    def _validate_request(amount_cents, reason, idempotency_key, actor_username) -> None:
        """校验退款申请字段。"""
        if not actor_username:
            raise PermissionError("缺少可识别的退款发起人")
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents <= 0:
            raise ValueError("退款金额必须是正整数分")
        if not isinstance(reason, str) or not 2 <= len(reason.strip()) <= 200:
            raise ValueError("退款原因长度必须为 2 到 200 个字符")
        if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
            raise ValueError("退款幂等键长度必须为 8 到 128 个字符")
        if not idempotency_key.isascii():
            raise ValueError("退款幂等键必须使用 ASCII 字符")

    @staticmethod
    def list_refunds(*, actor_role: str | None) -> list[Dict]:
        """列出退款订单和原支付信息。"""
        if not (
            AuthService.has_permission(actor_role, PERMISSION_FINANCE_OPERATE)
            or AuthService.has_permission(actor_role, PERMISSION_FINANCE_REVIEW)
        ):
            raise PermissionError("权限不足，无法查询退款订单")
        return db.execute_query(
            "SELECT r.id, r.refund_no, r.payment_order_id, r.channel, r.amount_cents, "
            "r.status, r.reason, r.requested_by, r.approved_by, r.created_at, "
            "p.order_no AS payment_order_no FROM refund_orders r "
            "JOIN payment_orders p ON p.id = r.payment_order_id ORDER BY r.id DESC"
        )

    @staticmethod
    def list_exceptions(*, actor_role: str | None) -> list[Dict]:
        """列出待处理退款渠道异常。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_REVIEW)
        return db.execute_query(
            "SELECT q.id, q.refund_order_id, q.channel, q.reason_code, q.status, q.created_at, "
            "r.refund_no FROM financial_exception_queue q "
            "JOIN refund_orders r ON r.id = q.refund_order_id ORDER BY q.id DESC"
        )

    @staticmethod
    def _fingerprint(payment_order_id: int, amount_cents: int, reason: str) -> str:
        """计算退款申请指纹。"""
        payload = {"amount_cents": amount_cents, "payment_order_id": payment_order_id,
                   "reason": reason.strip()}
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=True, sort_keys=True,
                       separators=(",", ":")).encode("utf-8")
        ).hexdigest()

    @staticmethod
    def _result(refund, duplicate: bool) -> Dict:
        """构造退款申请结果。"""
        return {"refund_id": refund["id"], "refund_no": refund["refund_no"],
                "channel": refund["channel"], "amount_cents": refund["amount_cents"],
                "status": refund["status"], "duplicate": duplicate}

    @staticmethod
    def _now() -> str:
        """返回带时区的当前时间。"""
        return datetime.now().astimezone().isoformat(timespec="microseconds")


refund_service = RefundService()
