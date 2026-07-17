"""调账和钱包销户的双人复核审批服务。"""

import hashlib
import json
import secrets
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


class FinancialApprovalService:
    """负责调账和销户申请、职责分离复核及原子执行。"""

    @staticmethod
    def request_adjustment(
        wallet_account_id: int,
        direction: str,
        amount_cents: int,
        reason: str,
        idempotency_key: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """由财务操作员发起增加或减少钱包余额的调账申请。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        if direction not in {"increase", "decrease"}:
            raise ValueError("调账方向必须是 increase 或 decrease")
        FinancialApprovalService._validate_common(reason, idempotency_key, actor_username)
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents <= 0:
            raise ValueError("调账金额必须是正整数分")
        return FinancialApprovalService._create_task(
            f"adjustment_{direction}", wallet_account_id, amount_cents,
            reason, idempotency_key, actor_role, actor_username,
        )

    @staticmethod
    def request_account_close(
        wallet_account_id: int,
        reason: str,
        idempotency_key: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """由财务操作员发起零余额钱包销户申请。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        FinancialApprovalService._validate_common(reason, idempotency_key, actor_username)
        return FinancialApprovalService._create_task(
            "account_close", wallet_account_id, 0, reason,
            idempotency_key, actor_role, actor_username,
        )

    @staticmethod
    def approve_task(
        task_id: int, *, actor_role: str | None, actor_username: str | None
    ) -> Dict:
        """由独立复核人批准并在同一事务执行调账或零余额销户。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_REVIEW)
        if not actor_username:
            raise PermissionError("缺少可识别的财务复核人")
        now = FinancialApprovalService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            task = connection.execute(
                "SELECT * FROM financial_approval_tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if not task or task["status"] != "requested":
                raise ValueError("待复核财务任务不存在")
            if task["requested_by"] == actor_username:
                raise PermissionError("财务任务发起人不能复核自己的申请")
            wallet = connection.execute(
                "SELECT status, balance_cents, available_balance_cents FROM wallet_accounts "
                "WHERE id = ?", (task["wallet_account_id"],),
            ).fetchone()
            if not wallet or wallet["status"] != "active":
                raise ValueError("活动钱包账户不存在")
            ledger_transaction_id = None
            if task["task_type"] == "account_close":
                if wallet["balance_cents"] != 0 or wallet["available_balance_cents"] != 0:
                    raise ValueError("钱包余额和可用余额必须均为零才能销户")
                connection.execute(
                    "UPDATE wallet_accounts SET status = 'closed', closed_at = ?, updated_at = ? "
                    "WHERE id = ? AND status = 'active'",
                    (now, now, task["wallet_account_id"]),
                )
            else:
                direction = task["task_type"].removeprefix("adjustment_")
                result = LedgerService.post_adjustment_in_transaction(
                    connection, task["wallet_account_id"], task["amount_cents"],
                    f"APPROVAL-{task['task_no']}", direction, actor_username=actor_username,
                )
                ledger_transaction_id = result.transaction_id
            connection.execute(
                "UPDATE financial_approval_tasks SET status = 'executed', reviewed_by = ?, "
                "reviewed_at = ?, ledger_transaction_id = ? WHERE id = ?",
                (actor_username, now, ledger_transaction_id, task_id),
            )
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "financial_approval.execute",
                    "financial_approval_task",
                    {"task_type": task["task_type"], "requested_by": task["requested_by"],
                     "amount_cents": task["amount_cents"],
                     "ledger_transaction_id": ledger_transaction_id}, task_id,
                ),
            )
        return {"task_id": task_id, "status": "executed",
                "ledger_transaction_id": ledger_transaction_id}

    @staticmethod
    def reject_task(
        task_id: int, *, actor_role: str | None, actor_username: str | None
    ) -> None:
        """由独立复核人拒绝财务任务。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_REVIEW)
        if not actor_username:
            raise PermissionError("缺少可识别的财务复核人")
        now = FinancialApprovalService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            task = connection.execute(
                "SELECT requested_by FROM financial_approval_tasks "
                "WHERE id = ? AND status = 'requested'", (task_id,),
            ).fetchone()
            if not task:
                raise ValueError("待复核财务任务不存在")
            if task["requested_by"] == actor_username:
                raise PermissionError("财务任务发起人不能复核自己的申请")
            connection.execute(
                "UPDATE financial_approval_tasks SET status = 'rejected', reviewed_by = ?, "
                "reviewed_at = ? WHERE id = ?", (actor_username, now, task_id),
            )

    @staticmethod
    def list_tasks(*, actor_role: str | None) -> list[Dict]:
        """列出调账和销户审批任务。"""
        if not (
            AuthService.has_permission(actor_role, PERMISSION_FINANCE_OPERATE)
            or AuthService.has_permission(actor_role, PERMISSION_FINANCE_REVIEW)
        ):
            raise PermissionError("权限不足，无法查询财务审批任务")
        return db.execute_query(
            "SELECT t.*, w.account_no FROM financial_approval_tasks t "
            "JOIN wallet_accounts w ON w.id = t.wallet_account_id ORDER BY t.id DESC"
        )

    @staticmethod
    def _create_task(task_type, wallet_id, amount, reason, idem, role, username) -> Dict:
        """幂等创建财务审批任务。"""
        fingerprint = FinancialApprovalService._fingerprint(
            task_type, wallet_id, amount, reason.strip()
        )
        now = FinancialApprovalService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            wallet = connection.execute(
                "SELECT id FROM wallet_accounts WHERE id = ? AND status = 'active'", (wallet_id,)
            ).fetchone()
            if not wallet:
                raise ValueError("活动钱包账户不存在")
            existing = connection.execute(
                "SELECT * FROM financial_approval_tasks WHERE idempotency_key = ?", (idem,)
            ).fetchone()
            if existing:
                if existing["request_fingerprint"] != fingerprint:
                    raise ValueError("财务审批幂等键已被不同请求使用")
                return {"task_id": existing["id"], "task_no": existing["task_no"],
                        "status": existing["status"], "duplicate": True}
            task_no = f"APPROVAL-{now.replace(':', '').replace('-', '').replace('.', '')}-{secrets.token_hex(4)}"
            cursor = connection.execute(
                "INSERT INTO financial_approval_tasks "
                "(task_no, task_type, wallet_account_id, amount_cents, reason, status, "
                "idempotency_key, request_fingerprint, requested_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'requested', ?, ?, ?, ?)",
                (task_no, task_type, wallet_id, amount, reason.strip(), idem,
                 fingerprint, username, now),
            )
            task_id = int(cursor.lastrowid)
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    username, role, "financial_approval.request", "financial_approval_task",
                    {"task_type": task_type, "wallet_account_id": wallet_id,
                     "amount_cents": amount}, task_id,
                ),
            )
        return {"task_id": task_id, "task_no": task_no,
                "status": "requested", "duplicate": False}

    @staticmethod
    def _validate_common(reason, idempotency_key, username) -> None:
        """校验财务审批申请通用字段。"""
        if not username:
            raise PermissionError("缺少可识别的财务任务发起人")
        if not isinstance(reason, str) or not 2 <= len(reason.strip()) <= 200:
            raise ValueError("申请原因长度必须为 2 到 200 个字符")
        if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
            raise ValueError("审批幂等键长度必须为 8 到 128 个字符")
        if not idempotency_key.isascii():
            raise ValueError("审批幂等键必须使用 ASCII 字符")

    @staticmethod
    def _fingerprint(task_type, wallet_id, amount, reason) -> str:
        """计算财务审批请求指纹。"""
        payload = {"amount_cents": amount, "reason": reason,
                   "task_type": task_type, "wallet_account_id": wallet_id}
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=True, sort_keys=True,
                       separators=(",", ":")).encode("utf-8")
        ).hexdigest()

    @staticmethod
    def _now() -> str:
        """返回带时区当前时间。"""
        return datetime.now().astimezone().isoformat(timespec="microseconds")


financial_approval_service = FinancialApprovalService()
