"""离线额度预冻结、签名卡内钱包和未用额度释放服务。"""

import hashlib
import hmac
import json
import secrets
import sqlite3
from dataclasses import replace
from datetime import date, datetime, time, timedelta

import config
from core.audit_service import audit_service
from core.auth_service import PERMISSION_FINANCE_OPERATE, AuthService
from core.card_service import CardService
from core.db_manager import db
from core.device_service import DeviceService
from models.offline_wallet import OfflinePurchase, SignedOfflineWallet


class OfflineWalletService:
    """负责联网预冻结并生成绑定卡片和日期的签名离线钱包。"""

    @staticmethod
    def allocate(
        card_id: int,
        amount_cents: int,
        business_date: date,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> SignedOfflineWallet:
        """为有效主卡预冻结单日离线额度并返回签名钱包。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        if not actor_username:
            raise PermissionError("缺少可识别的离线额度操作人")
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int):
            raise ValueError("离线额度必须是整数分")
        if not 0 < amount_cents <= config.OFFLINE_DAILY_LIMIT_CENTS:
            raise ValueError("离线额度必须大于零且不超过每日 100 元")
        today = datetime.now().astimezone().date()
        if business_date != today:
            raise ValueError("只能为当前自然日分配离线额度")
        now_dt = datetime.now().astimezone()
        expires_dt = datetime.combine(
            business_date + timedelta(days=1), time.min, tzinfo=now_dt.tzinfo
        )
        now = now_dt.isoformat(timespec="microseconds")
        expires_at = expires_dt.isoformat(timespec="microseconds")
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            card = connection.execute(
                "SELECT c.id, c.public_id, c.status, c.credential_version, b.student_id, "
                "s.status AS student_status, w.id AS wallet_account_id "
                "FROM cards c JOIN card_bindings b ON b.card_id = c.id AND b.active = 1 "
                "JOIN students s ON s.id = b.student_id "
                "JOIN wallet_accounts w ON w.student_id = s.id AND w.status = 'active' "
                "WHERE c.id = ?", (card_id,),
            ).fetchone()
            if not card or card["status"] != "active" or card["student_status"] != "active":
                raise ValueError("活动卡片、学生或钱包不存在")
            existing = connection.execute(
                "SELECT id FROM offline_wallet_allocations "
                "WHERE card_id = ? AND business_date = ? AND status = 'active'",
                (card_id, business_date.isoformat()),
            ).fetchone()
            if existing:
                raise ValueError("该卡当前自然日已有活动离线钱包")
            frozen = connection.execute(
                "UPDATE wallet_accounts SET available_balance_cents = available_balance_cents - ?, "
                "version = version + 1, updated_at = ? WHERE id = ? AND status = 'active' "
                "AND available_balance_cents >= ?",
                (amount_cents, now, card["wallet_account_id"], amount_cents),
            ).rowcount
            if frozen != 1:
                raise ValueError("钱包可用余额不足，无法预冻结离线额度")
            allocation_no = f"OFFLINE-{business_date.strftime('%Y%m%d')}-{secrets.token_hex(8).upper()}"
            payload = {
                "allocation_no": allocation_no,
                "business_date": business_date.isoformat(),
                "card_public_id": card["public_id"],
                "credential_version": card["credential_version"],
                "expires_at": expires_at,
                "last_counter": 0,
                "remaining_cents": amount_cents,
                "total_cents": amount_cents,
            }
            payload_json = json.dumps(
                payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")
            )
            digest = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
            key = CardService._derive_card_key(
                CardService._get_master_key(), card["public_id"], card["credential_version"]
            )
            signature = hmac.new(key, digest.encode("ascii"), hashlib.sha256).hexdigest()
            cursor = connection.execute(
                "INSERT INTO offline_wallet_allocations "
                "(allocation_no, wallet_account_id, card_id, business_date, total_cents, "
                "remaining_cents, last_counter, credential_version, payload_sha256, signature, "
                "status, created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, 'active', ?, ?)",
                (allocation_no, card["wallet_account_id"], card_id, business_date.isoformat(),
                 amount_cents, amount_cents, card["credential_version"], digest, signature,
                 now, expires_at),
            )
            allocation_id = int(cursor.lastrowid)
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "offline_wallet.allocate", "offline_wallet",
                    {"card_id": card_id, "wallet_account_id": card["wallet_account_id"],
                     "amount_cents": amount_cents, "business_date": business_date.isoformat()},
                    allocation_id,
                ),
            )
        return SignedOfflineWallet(
            allocation_id, allocation_no, card["public_id"], business_date.isoformat(),
            amount_cents, amount_cents, 0, card["credential_version"], expires_at,
            digest, signature,
        )

    @staticmethod
    def list_allocations(*, actor_role: str | None) -> list[dict]:
        """列出离线额度及关联卡片和学生，不返回签名或密钥材料。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        return db.execute_query(
            "SELECT a.id, a.allocation_no, a.business_date, a.total_cents, "
            "a.remaining_cents, a.last_counter, a.status, a.created_at, a.expires_at, "
            "a.revoked_at, c.public_id AS card_public_id, c.card_number_masked, "
            "s.student_no, s.name AS student_name FROM offline_wallet_allocations a "
            "JOIN cards c ON c.id = a.card_id "
            "JOIN card_bindings b ON b.card_id = c.id "
            "JOIN students s ON s.id = b.student_id ORDER BY a.id DESC"
        )

    @staticmethod
    def release_unused(
        allocation_id: int, *, actor_role: str | None, actor_username: str | None,
        terminal_sync_confirmed: bool = False,
    ) -> int:
        """结清无补传交易的离线钱包并释放全部未使用额度。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        if not actor_username:
            raise PermissionError("缺少可识别的离线额度操作人")
        now = datetime.now().astimezone().isoformat(timespec="microseconds")
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            allocation = connection.execute(
                "SELECT * FROM offline_wallet_allocations "
                "WHERE id = ? AND status IN ('active', 'revoked')",
                (allocation_id,),
            ).fetchone()
            if not allocation:
                raise ValueError("可清算的离线钱包不存在")
            if not terminal_sync_confirmed:
                raise ValueError("必须确认相关终端已完成补传后才能释放离线额度")
            pending_count = connection.execute(
                "SELECT COUNT(*) FROM offline_transactions "
                "WHERE allocation_id = ? AND status != 'settled'",
                (allocation_id,),
            ).fetchone()[0]
            if pending_count:
                raise ValueError("离线钱包存在消费交易，必须先完成补传清算")
            connection.execute(
                "UPDATE wallet_accounts SET available_balance_cents = available_balance_cents + ?, "
                "version = version + 1, updated_at = ? WHERE id = ? "
                "AND available_balance_cents + ? <= balance_cents",
                (allocation["remaining_cents"], now, allocation["wallet_account_id"],
                 allocation["remaining_cents"]),
            )
            connection.execute(
                "UPDATE offline_wallet_allocations SET remaining_cents = 0, status = 'settled', "
                "settled_at = ? WHERE id = ?", (now, allocation_id),
            )
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "offline_wallet.release", "offline_wallet",
                    {"released_cents": allocation["remaining_cents"],
                     "previous_status": allocation["status"],
                     "terminal_sync_confirmed": terminal_sync_confirmed}, allocation_id,
                ),
            )
        return allocation["remaining_cents"]

    @staticmethod
    def revoke_for_card_in_transaction(
        connection: sqlite3.Connection,
        card_id: int,
        revoked_at: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
        reason: str,
    ) -> int:
        """在卡务现有事务中撤销活动离线额度，但保留冻结资金等待补传清算。"""
        allocation_ids = [
            row["id"] for row in connection.execute(
                "SELECT id FROM offline_wallet_allocations "
                "WHERE card_id = ? AND status = 'active'", (card_id,)
            ).fetchall()
        ]
        if not allocation_ids:
            return 0
        connection.execute(
            "UPDATE offline_wallet_allocations SET status = 'revoked', revoked_at = ? "
            "WHERE card_id = ? AND status = 'active'",
            (revoked_at, card_id),
        )
        for allocation_id in allocation_ids:
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "offline_wallet.revoke", "offline_wallet",
                    {"card_id": card_id, "reason": reason}, allocation_id,
                ),
            )
        return len(allocation_ids)

    @staticmethod
    def create_offline_purchase(
        wallet: SignedOfflineWallet,
        amount_cents: int,
        card_counter: int,
        terminal_code: str,
        terminal_key: bytes,
        occurred_at: datetime,
        terminal_transaction_no: str | None = None,
        revoked_card_public_ids: set[str] | None = None,
    ) -> tuple[SignedOfflineWallet, OfflinePurchase]:
        """不访问中心数据库，使用卡片本地状态完成单笔离线扣款和双签名。"""
        OfflineWalletService.verify_signed_wallet(wallet)
        if wallet.card_public_id in (revoked_card_public_ids or set()):
            raise ValueError("校园卡已同步撤权，终端拒绝离线消费")
        terminal_code = DeviceService._validate_identifier(terminal_code, "终端编号")
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int):
            raise ValueError("离线消费金额必须是整数分")
        if not 0 < amount_cents <= config.OFFLINE_SINGLE_LIMIT_CENTS:
            raise ValueError("离线单笔消费不得超过 30 元")
        if occurred_at.tzinfo is None:
            raise ValueError("离线消费时间必须包含时区")
        if occurred_at.date().isoformat() != wallet.business_date:
            raise ValueError("离线钱包跨自然日无效")
        if occurred_at >= datetime.fromisoformat(wallet.expires_at):
            raise ValueError("离线钱包已过期")
        if card_counter <= wallet.last_counter:
            raise ValueError("卡片计数器回退或已使用")
        if amount_cents > wallet.remaining_cents:
            raise ValueError("离线钱包额度不足")
        if not isinstance(terminal_key, bytes) or len(terminal_key) != 32:
            raise ValueError("终端密钥必须为 32 字节")
        terminal_txn = terminal_transaction_no or (
            f"OFFTX-{terminal_code}-{secrets.token_hex(8).upper()}"
        )
        if not terminal_txn.isascii() or not 8 <= len(terminal_txn) <= 128:
            raise ValueError("终端流水号必须为 8 到 128 位 ASCII 字符")
        remaining = wallet.remaining_cents - amount_cents
        payload = OfflineWalletService.purchase_payload(
            wallet.allocation_no, wallet.card_public_id, terminal_code, terminal_txn,
            card_counter, amount_cents, remaining, occurred_at.isoformat(timespec="microseconds"),
        )
        digest = OfflineWalletService.payload_digest(payload)
        card_key = CardService._derive_card_key(
            CardService._get_master_key(), wallet.card_public_id, wallet.credential_version
        )
        card_signature = hmac.new(card_key, digest.encode("ascii"), hashlib.sha256).hexdigest()
        terminal_signature = hmac.new(
            terminal_key,
            f"{digest}:{card_signature}".encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        purchase = OfflinePurchase(
            wallet.allocation_no, wallet.card_public_id, terminal_code, terminal_txn,
            card_counter, amount_cents, remaining, payload["occurred_at"], digest,
            card_signature, terminal_signature,
        )
        updated_wallet = OfflineWalletService.sign_wallet_state(
            replace(wallet, remaining_cents=remaining, last_counter=card_counter)
        )
        return updated_wallet, purchase

    @staticmethod
    def sign_wallet_state(wallet: SignedOfflineWallet) -> SignedOfflineWallet:
        """由虚拟安全卡为更新后的本地钱包状态重新签名。"""
        payload = OfflineWalletService.wallet_payload(wallet)
        digest = OfflineWalletService.payload_digest(payload)
        key = CardService._derive_card_key(
            CardService._get_master_key(), wallet.card_public_id, wallet.credential_version
        )
        signature = hmac.new(key, digest.encode("ascii"), hashlib.sha256).hexdigest()
        return replace(wallet, payload_sha256=digest, signature=signature)

    @staticmethod
    def verify_signed_wallet(wallet: SignedOfflineWallet) -> None:
        """验证卡内离线钱包载荷摘要及卡片签名，篡改时抛出异常。"""
        payload = OfflineWalletService.wallet_payload(wallet)
        digest = OfflineWalletService.payload_digest(payload)
        key = CardService._derive_card_key(
            CardService._get_master_key(), wallet.card_public_id, wallet.credential_version
        )
        expected = hmac.new(key, digest.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(wallet.payload_sha256, digest) or not hmac.compare_digest(
            wallet.signature, expected
        ):
            raise ValueError("离线钱包签名无效")

    @staticmethod
    def wallet_payload(wallet: SignedOfflineWallet) -> dict:
        """构造离线钱包签名使用的唯一规范载荷。"""
        return {
            "allocation_no": wallet.allocation_no,
            "business_date": wallet.business_date,
            "card_public_id": wallet.card_public_id,
            "credential_version": wallet.credential_version,
            "expires_at": wallet.expires_at,
            "last_counter": wallet.last_counter,
            "remaining_cents": wallet.remaining_cents,
            "total_cents": wallet.total_cents,
        }

    @staticmethod
    def purchase_payload(
        allocation_no: str,
        card_public_id: str,
        terminal_code: str,
        terminal_transaction_no: str,
        card_counter: int,
        amount_cents: int,
        remaining_cents: int,
        occurred_at: str,
    ) -> dict:
        """构造离线消费签名使用的唯一规范载荷。"""
        return {
            "allocation_no": allocation_no,
            "amount_cents": amount_cents,
            "card_counter": card_counter,
            "card_public_id": card_public_id,
            "occurred_at": occurred_at,
            "remaining_cents": remaining_cents,
            "terminal_code": terminal_code,
            "terminal_transaction_no": terminal_transaction_no,
        }

    @staticmethod
    def payload_digest(payload: dict) -> str:
        """计算离线协议规范 JSON 载荷的 SHA-256 摘要。"""
        encoded = json.dumps(
            payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


offline_wallet_service = OfflineWalletService()
