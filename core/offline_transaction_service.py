"""离线消费流水补传验签、幂等入库和中心账务结算服务。"""

import hashlib
import hmac
from datetime import datetime

import config
from core.audit_service import audit_service
from core.card_service import CardService
from core.consumption_terminal_service import ConsumptionTerminalService
from core.db_manager import db
from core.ledger_service import LedgerService
from core.offline_wallet_service import OfflineWalletService
from models.offline_wallet import OfflinePurchase


class OfflineTransactionService:
    """负责验证离线双签并保证每笔补传只结算一次。"""

    @staticmethod
    def upload_and_settle(purchase: OfflinePurchase) -> dict:
        """补传一笔离线消费；重复的完全相同流水返回原结算结果。"""
        OfflineTransactionService._validate_purchase_shape(purchase)
        now = datetime.now().astimezone().isoformat(timespec="microseconds")
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            terminal = connection.execute(
                "SELECT id, terminal_code, status, key_version FROM consumption_terminals "
                "WHERE terminal_code = ?", (purchase.terminal_code,),
            ).fetchone()
            if not terminal or terminal["status"] != "active":
                raise ValueError("消费终端不存在或已吊销")
            allocation = connection.execute(
                "SELECT a.*, c.public_id, c.credential_version AS current_credential_version "
                "FROM offline_wallet_allocations a JOIN cards c ON c.id = a.card_id "
                "WHERE a.allocation_no = ?", (purchase.allocation_no,),
            ).fetchone()
            if not allocation or allocation["status"] not in {"active", "revoked"}:
                raise ValueError("可补传的离线额度不存在")

            payload = OfflineWalletService.purchase_payload(
                purchase.allocation_no, purchase.card_public_id, purchase.terminal_code,
                purchase.terminal_transaction_no, purchase.card_counter, purchase.amount_cents,
                purchase.remaining_cents, purchase.occurred_at,
            )
            digest = OfflineWalletService.payload_digest(payload)
            card_key = CardService._derive_card_key(
                CardService._get_master_key(), allocation["public_id"],
                allocation["credential_version"],
            )
            terminal_key = ConsumptionTerminalService._derive_key(
                terminal["terminal_code"], terminal["key_version"]
            )
            expected_card_signature = hmac.new(
                card_key, digest.encode("ascii"), hashlib.sha256
            ).hexdigest()
            expected_terminal_signature = hmac.new(
                terminal_key,
                f"{digest}:{purchase.card_signature}".encode("ascii"),
                hashlib.sha256,
            ).hexdigest()
            if (
                allocation["public_id"] != purchase.card_public_id
                or allocation["credential_version"] != allocation["current_credential_version"]
                or not hmac.compare_digest(purchase.payload_sha256, digest)
                or not hmac.compare_digest(purchase.card_signature, expected_card_signature)
                or not hmac.compare_digest(purchase.terminal_signature, expected_terminal_signature)
            ):
                raise ValueError("离线消费签名或卡片凭证无效")

            existing = connection.execute(
                "SELECT * FROM offline_transactions WHERE terminal_id = ? "
                "AND terminal_transaction_no = ?",
                (terminal["id"], purchase.terminal_transaction_no),
            ).fetchone()
            if existing:
                if existing["payload_sha256"] != digest:
                    raise ValueError("终端流水号已被不同请求使用")
                return OfflineTransactionService._result(existing, True)
            counter_owner = connection.execute(
                "SELECT payload_sha256 FROM offline_transactions WHERE card_id = ? AND card_counter = ?",
                (allocation["card_id"], purchase.card_counter),
            ).fetchone()
            if counter_owner:
                raise ValueError("卡片计数器已被其他流水使用")

            occurred = datetime.fromisoformat(purchase.occurred_at)
            if occurred.tzinfo is None or occurred.date().isoformat() != allocation["business_date"]:
                raise ValueError("离线消费日期无效")
            if (
                allocation["status"] == "revoked"
                and occurred >= datetime.fromisoformat(allocation["revoked_at"])
            ):
                raise ValueError("卡片失效后发生的离线消费不得结算")
            if purchase.card_counter <= allocation["last_counter"]:
                raise ValueError("卡片计数器回退或重复")
            if purchase.amount_cents > allocation["remaining_cents"]:
                raise ValueError("中心离线额度不足")
            expected_remaining = allocation["remaining_cents"] - purchase.amount_cents
            if purchase.remaining_cents != expected_remaining:
                raise ValueError("卡内剩余额度与中心清算顺序不一致")

            cursor = connection.execute(
                "INSERT INTO offline_transactions "
                "(allocation_id, terminal_id, terminal_transaction_no, card_id, card_counter, "
                "amount_cents, occurred_at, payload_sha256, card_signature, terminal_signature, "
                "status, received_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'uploaded', ?)",
                (allocation["id"], terminal["id"], purchase.terminal_transaction_no,
                 allocation["card_id"], purchase.card_counter, purchase.amount_cents,
                 purchase.occurred_at, digest, purchase.card_signature,
                 purchase.terminal_signature, now),
            )
            offline_transaction_id = int(cursor.lastrowid)
            ledger_key_source = (
                f"{terminal['id']}:{purchase.terminal_transaction_no}".encode("utf-8")
            )
            ledger_idempotency_key = f"OFFLINE:{hashlib.sha256(ledger_key_source).hexdigest()}"
            ledger = LedgerService.post_offline_consumption_in_transaction(
                connection, allocation["wallet_account_id"], purchase.amount_cents,
                ledger_idempotency_key,
                actor_username="offline_settlement_service",
            )
            connection.execute(
                "UPDATE offline_wallet_allocations SET remaining_cents = ?, last_counter = ? "
                "WHERE id = ? AND status IN ('active', 'revoked')",
                (purchase.remaining_cents, purchase.card_counter, allocation["id"]),
            )
            connection.execute(
                "UPDATE offline_transactions SET status = 'settled', ledger_transaction_id = ?, "
                "settled_at = ? WHERE id = ?",
                (ledger.transaction_id, now, offline_transaction_id),
            )
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    "offline_settlement_service", "system", "offline_transaction.settle",
                    "offline_transaction",
                    {"allocation_id": allocation["id"], "amount_cents": purchase.amount_cents,
                     "terminal_code": purchase.terminal_code},
                    offline_transaction_id,
                ),
            )
            settled = connection.execute(
                "SELECT * FROM offline_transactions WHERE id = ?", (offline_transaction_id,)
            ).fetchone()
            return OfflineTransactionService._result(settled, False)

    @staticmethod
    def list_card_revocations() -> list[dict]:
        """返回消费终端必须优先同步的失效卡片公开标识和撤销时间。"""
        return db.execute_query(
            "SELECT public_id AS card_public_id, status, revoked_at, updated_at "
            "FROM cards WHERE status IN ('lost', 'frozen', 'replaced', 'revoked') "
            "ORDER BY updated_at, id"
        )

    @staticmethod
    def _validate_purchase_shape(purchase: OfflinePurchase) -> None:
        """在开启写事务前校验离线流水的基础边界。"""
        if isinstance(purchase.amount_cents, bool) or not isinstance(purchase.amount_cents, int):
            raise ValueError("离线消费金额必须为整数分")
        if not 0 < purchase.amount_cents <= config.OFFLINE_SINGLE_LIMIT_CENTS:
            raise ValueError("离线单笔消费不得超过 30 元")
        if not isinstance(purchase.card_counter, int) or purchase.card_counter <= 0:
            raise ValueError("卡片计数器无效")

    @staticmethod
    def _result(row, duplicate: bool) -> dict:
        """构造不包含密钥和完整签名的补传结果。"""
        return {
            "offline_transaction_id": row["id"],
            "status": row["status"],
            "ledger_transaction_id": row["ledger_transaction_id"],
            "duplicate": duplicate,
        }


offline_transaction_service = OfflineTransactionService()
