"""复式记账、钱包条件更新和余额快照事务服务。"""

import hashlib
import json
import secrets
import sqlite3
from datetime import datetime

from core.audit_service import audit_service
from core.auth_service import PERMISSION_LEDGER_POST, AuthService
from core.db_manager import db
from models.ledger import LedgerResult


class LedgerService:
    """保证幂等、借贷平衡、非负余额和不可变分录的账务 owner。"""

    @staticmethod
    def post_recharge(
        wallet_account_id: int,
        amount_cents: int,
        idempotency_key: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> LedgerResult:
        """记录可信充值入账；后续仅由支付服务在可信回调后调用。"""
        return LedgerService._post_wallet_transaction(
            wallet_account_id, amount_cents, idempotency_key, "recharge", "increase",
            "CASH_CLEARING", "WALLET_LIABILITY", actor_role, actor_username,
        )

    @staticmethod
    def post_consumption(
        wallet_account_id: int,
        amount_cents: int,
        idempotency_key: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> LedgerResult:
        """记录在线消费，余额不足时整个事务拒绝。"""
        return LedgerService._post_wallet_transaction(
            wallet_account_id, amount_cents, idempotency_key, "consumption", "decrease",
            "WALLET_LIABILITY", "CONSUMPTION_CLEARING", actor_role, actor_username,
        )

    @staticmethod
    def rebuild_balance(wallet_account_id: int) -> int:
        """根据已完成交易中的钱包负债分录重建账面余额。"""
        rows = db.execute_query(
            "SELECT COALESCE(SUM(CASE e.side WHEN 'credit' THEN e.amount_cents "
            "ELSE -e.amount_cents END), 0) AS balance_cents "
            "FROM ledger_entries e JOIN ledger_transactions t ON t.id = e.transaction_id "
            "JOIN ledger_accounts a ON a.id = e.ledger_account_id "
            "WHERE e.wallet_account_id = ? AND a.account_code = 'WALLET_LIABILITY' "
            "AND t.status = 'completed'",
            (wallet_account_id,),
        )
        return int(rows[0]["balance_cents"])

    @staticmethod
    def post_recharge_in_transaction(
        connection: sqlite3.Connection,
        wallet_account_id: int,
        amount_cents: int,
        idempotency_key: str,
        *,
        actor_username: str,
    ) -> LedgerResult:
        """在支付服务现有事务中执行可信充值入账。"""
        LedgerService._validate_request(amount_cents, idempotency_key)
        return LedgerService._post_in_connection(
            connection, wallet_account_id, amount_cents, idempotency_key,
            "recharge", "increase", "CASH_CLEARING", "WALLET_LIABILITY",
            "system", actor_username,
        )

    @staticmethod
    def post_refund_in_transaction(
        connection: sqlite3.Connection,
        wallet_account_id: int,
        amount_cents: int,
        idempotency_key: str,
        original_ledger_transaction_id: int,
        *,
        actor_username: str,
    ) -> LedgerResult:
        """在退款服务事务中用已预留资金创建反向复式分录。"""
        LedgerService._validate_request(amount_cents, idempotency_key)
        return LedgerService._post_in_connection(
            connection, wallet_account_id, amount_cents, idempotency_key,
            "refund", "decrease_reserved", "WALLET_LIABILITY", "CASH_CLEARING",
            "system", actor_username, related_transaction_id=original_ledger_transaction_id,
        )

    @staticmethod
    def post_offline_consumption_in_transaction(
        connection: sqlite3.Connection,
        wallet_account_id: int,
        amount_cents: int,
        idempotency_key: str,
        *,
        actor_username: str,
    ) -> LedgerResult:
        """使用已冻结离线额度扣减中心总余额，并在现有事务内创建消费分录。"""
        LedgerService._validate_request(amount_cents, idempotency_key)
        return LedgerService._post_in_connection(
            connection, wallet_account_id, amount_cents, idempotency_key,
            "consumption", "decrease_reserved", "WALLET_LIABILITY", "CONSUMPTION_CLEARING",
            "system", actor_username,
        )

    @staticmethod
    def post_adjustment_in_transaction(
        connection: sqlite3.Connection,
        wallet_account_id: int,
        amount_cents: int,
        idempotency_key: str,
        direction: str,
        *,
        actor_username: str,
    ) -> LedgerResult:
        """在复核事务中创建增加或减少余额的调账复式分录。"""
        if direction not in {"increase", "decrease"}:
            raise ValueError("调账方向无效")
        LedgerService._validate_request(amount_cents, idempotency_key)
        debit_code = "ADJUSTMENT_CLEARING" if direction == "increase" else "WALLET_LIABILITY"
        credit_code = "WALLET_LIABILITY" if direction == "increase" else "ADJUSTMENT_CLEARING"
        return LedgerService._post_in_connection(
            connection, wallet_account_id, amount_cents, idempotency_key,
            "adjustment", direction, debit_code, credit_code,
            "finance_reviewer", actor_username,
        )

    @staticmethod
    def _post_wallet_transaction(
        wallet_account_id: int,
        amount_cents: int,
        idempotency_key: str,
        transaction_type: str,
        balance_direction: str,
        debit_account_code: str,
        credit_account_code: str,
        actor_role: str | None,
        actor_username: str | None,
        related_transaction_id: int | None = None,
    ) -> LedgerResult:
        """在单一事务中完成幂等、分录、余额更新、快照和审计。"""
        AuthService.require_permission(actor_role, PERMISSION_LEDGER_POST)
        LedgerService._validate_request(amount_cents, idempotency_key)
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return LedgerService._post_in_connection(
                connection, wallet_account_id, amount_cents, idempotency_key,
                transaction_type, balance_direction, debit_account_code,
                credit_account_code, actor_role, actor_username,
            )

    @staticmethod
    def _post_in_connection(
        connection: sqlite3.Connection,
        wallet_account_id: int,
        amount_cents: int,
        idempotency_key: str,
        transaction_type: str,
        balance_direction: str,
        debit_account_code: str,
        credit_account_code: str,
        actor_role: str | None,
        actor_username: str | None,
        related_transaction_id: int | None = None,
    ) -> LedgerResult:
        """使用调用方连接执行完整账务写入，不提交或回滚事务。"""
        fingerprint = LedgerService._fingerprint(
            wallet_account_id, amount_cents, transaction_type, related_transaction_id
        )
        now = datetime.now().astimezone().isoformat(timespec="microseconds")
        existing = connection.execute(
                "SELECT id, transaction_no, status, request_fingerprint "
                "FROM ledger_transactions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        if existing:
            if existing["request_fingerprint"] != fingerprint:
                raise ValueError("账务幂等键已被不同请求使用")
            if existing["status"] != "completed":
                raise RuntimeError("账务幂等记录状态异常，已停止资金写入")
            account = LedgerService._get_wallet(connection, wallet_account_id)
            return LedgerService._result(existing, account, wallet_account_id, amount_cents, True)

        LedgerService._get_wallet(connection, wallet_account_id)
        transaction_no = f"LEDGER-{now.replace(':', '').replace('-', '').replace('.', '')}-{secrets.token_hex(4)}"
        transaction_cursor = connection.execute(
                "INSERT INTO ledger_transactions "
                "(transaction_no, transaction_type, status, idempotency_key, request_fingerprint, "
                "related_transaction_id, description, created_at) "
                "VALUES (?, ?, 'pending', ?, ?, ?, ?, ?)",
                (transaction_no, transaction_type, idempotency_key, fingerprint,
                 related_transaction_id,
                 ("钱包充值" if transaction_type == "recharge" else
                  "钱包退款" if transaction_type == "refund" else "钱包消费"), now),
            )
        transaction_id = int(transaction_cursor.lastrowid)
        ledger_accounts = LedgerService._ledger_account_ids(
            connection, debit_account_code, credit_account_code
        )
        entries = (
            (1, ledger_accounts[debit_account_code], "debit"),
            (2, ledger_accounts[credit_account_code], "credit"),
        )
        for sequence_no, ledger_account_id, side in entries:
            wallet_reference = (
                wallet_account_id
                if ledger_account_id == ledger_accounts["WALLET_LIABILITY"] else None
            )
            connection.execute(
                    "INSERT INTO ledger_entries "
                    "(transaction_id, sequence_no, ledger_account_id, wallet_account_id, "
                    "side, amount_cents, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (transaction_id, sequence_no, ledger_account_id, wallet_reference,
                     side, amount_cents, now),
                )
        LedgerService._require_balanced(connection, transaction_id)
        LedgerService._update_balance(
            connection, wallet_account_id, amount_cents, balance_direction, now
        )
        updated_account = LedgerService._get_wallet(connection, wallet_account_id)
        connection.execute(
                "INSERT INTO wallet_balance_snapshots "
                "(wallet_account_id, transaction_id, balance_cents, available_balance_cents, "
                "account_version, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (wallet_account_id, transaction_id, updated_account["balance_cents"],
                 updated_account["available_balance_cents"], updated_account["version"], now),
            )
        connection.execute(
                "UPDATE ledger_transactions SET status = 'completed', completed_at = ? WHERE id = ?",
                (now, transaction_id),
            )
        db._insert_audit_log(
            connection,
            audit_service.build_entry(
                actor_username, actor_role, f"ledger.{transaction_type}", "ledger_transaction",
                {"wallet_account_id": wallet_account_id, "amount_cents": amount_cents}, transaction_id,
            ),
        )
        return LedgerResult(
            transaction_id, transaction_no, wallet_account_id,
            updated_account["balance_cents"], updated_account["available_balance_cents"],
            amount_cents, False,
        )

    @staticmethod
    def _validate_request(amount_cents: int, idempotency_key: str) -> None:
        """校验金额和幂等键。"""
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents <= 0:
            raise ValueError("账务金额必须是正整数分")
        if not 8 <= len(idempotency_key.strip()) <= 128 or not idempotency_key.isascii():
            raise ValueError("账务幂等键必须为 8 到 128 位 ASCII 字符")

    @staticmethod
    def _fingerprint(
        wallet_account_id: int,
        amount_cents: int,
        transaction_type: str,
        related_transaction_id: int | None = None,
    ) -> str:
        """计算幂等请求指纹。"""
        payload = {"amount_cents": amount_cents, "transaction_type": transaction_type,
                   "wallet_account_id": wallet_account_id,
                   "related_transaction_id": related_transaction_id}
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        ).hexdigest()

    @staticmethod
    def _get_wallet(connection: sqlite3.Connection, wallet_account_id: int) -> sqlite3.Row:
        """读取活动钱包并阻止无效账户写入。"""
        account = connection.execute(
            "SELECT id, status, balance_cents, available_balance_cents, version "
            "FROM wallet_accounts WHERE id = ?", (wallet_account_id,),
        ).fetchone()
        if not account or account["status"] != "active":
            raise ValueError("活动钱包账户不存在")
        return account

    @staticmethod
    def _ledger_account_ids(connection, debit_code: str, credit_code: str) -> dict[str, int]:
        """读取固定模板所需会计科目。"""
        required = {debit_code, credit_code, "WALLET_LIABILITY"}
        rows = connection.execute(
            f"SELECT id, account_code FROM ledger_accounts WHERE active = 1 "
            f"AND account_code IN ({','.join('?' for _ in required)})",
            tuple(required),
        ).fetchall()
        result = {row["account_code"]: row["id"] for row in rows}
        if set(result) != required:
            raise RuntimeError("账务模板科目不完整，已停止资金写入")
        return result

    @staticmethod
    def _require_balanced(connection: sqlite3.Connection, transaction_id: int) -> None:
        """完成交易前强制校验借贷总额相等且双方均大于零。"""
        totals = connection.execute(
            "SELECT COALESCE(SUM(CASE WHEN side = 'debit' THEN amount_cents END), 0) AS debit, "
            "COALESCE(SUM(CASE WHEN side = 'credit' THEN amount_cents END), 0) AS credit "
            "FROM ledger_entries WHERE transaction_id = ?", (transaction_id,),
        ).fetchone()
        if totals["debit"] <= 0 or totals["debit"] != totals["credit"]:
            raise RuntimeError("账务借贷不平，已停止资金写入")

    @staticmethod
    def _update_balance(connection, wallet_account_id: int, amount_cents: int,
                        direction: str, now: str) -> None:
        """使用条件更新增加或扣减钱包余额。"""
        if direction == "increase":
            sql = (
                "UPDATE wallet_accounts SET balance_cents = balance_cents + ?, "
                "available_balance_cents = available_balance_cents + ?, version = version + 1, "
                "updated_at = ? WHERE id = ? AND status = 'active'"
            )
        elif direction == "decrease":
            sql = (
                "UPDATE wallet_accounts SET balance_cents = balance_cents - ?, "
                "available_balance_cents = available_balance_cents - ?, version = version + 1, "
                "updated_at = ? WHERE id = ? AND status = 'active' "
                "AND balance_cents >= ? AND available_balance_cents >= ?"
            )
        else:
            sql = (
                "UPDATE wallet_accounts SET balance_cents = balance_cents - ?, "
                "version = version + 1, updated_at = ? WHERE id = ? AND status = 'active' "
                "AND balance_cents >= ? AND available_balance_cents <= balance_cents - ?"
            )
        if direction == "increase":
            params = (amount_cents, amount_cents, now, wallet_account_id)
        elif direction == "decrease":
            params = (amount_cents, amount_cents, now, wallet_account_id,
                      amount_cents, amount_cents)
        else:
            params = (amount_cents, now, wallet_account_id, amount_cents, amount_cents)
        if connection.execute(sql, params).rowcount != 1:
            raise ValueError("钱包可用余额不足或账户状态无效")

    @staticmethod
    def _result(existing, account, wallet_account_id, amount_cents, duplicate) -> LedgerResult:
        """构造幂等命中结果。"""
        return LedgerResult(
            existing["id"], existing["transaction_no"], wallet_account_id,
            account["balance_cents"], account["available_balance_cents"], amount_cents, duplicate,
        )


ledger_service = LedgerService()
