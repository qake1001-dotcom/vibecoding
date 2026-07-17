"""校园卡发行、生命周期、卡务订单和虚拟安全卡服务。"""

import base64
import binascii
import hashlib
import hmac
import json
import logging
import secrets
import sqlite3
from datetime import datetime
from typing import Dict, List

import config
from core.audit_service import audit_service
from core.access_service import AccessService
from core.auth_service import PERMISSION_CARD_MANAGE, AuthService
from core.db_manager import db
from models.card import CardStatus, VirtualCardToken

logger = logging.getLogger("card_service")

CARD_NUMBER_MIN_LENGTH = 8
CARD_NUMBER_MAX_LENGTH = 32
REPLACEMENT_FEE_CENTS = 2000

ALLOWED_TRANSITIONS = {
    CardStatus.ACTIVE: {CardStatus.LOST, CardStatus.FROZEN, CardStatus.REVOKED},
    CardStatus.LOST: {CardStatus.ACTIVE, CardStatus.FROZEN, CardStatus.REVOKED},
    CardStatus.FROZEN: {CardStatus.ACTIVE, CardStatus.LOST, CardStatus.REVOKED},
    CardStatus.REPLACED: set(),
    CardStatus.REVOKED: set(),
}


class CardService:
    """提供校园卡身份中心的事务化业务能力。"""

    @staticmethod
    def issue_card(
        student_id: int,
        card_number: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """为活动学生首次免费发行主卡。"""
        try:
            AuthService.require_permission(actor_role, PERMISSION_CARD_MANAGE)
            normalized_number = CardService._validate_card_number(card_number)
            master_key = CardService._get_master_key()
            now = datetime.now().astimezone().isoformat(timespec="microseconds")
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                CardService._require_active_student(connection, student_id)
                CardService._require_no_active_binding(connection, student_id)
                card_id, public_id = CardService._insert_card(
                    connection, normalized_number, master_key, now
                )
                CardService._bind_card(connection, card_id, student_id, now)
                CardService._insert_status_history(
                    connection,
                    card_id,
                    None,
                    CardStatus.ACTIVE,
                    "首次发卡",
                    actor_username,
                    now,
                )
                order_no = CardService._insert_order(
                    connection,
                    "initial_issue",
                    student_id,
                    None,
                    card_id,
                    0,
                    "waived",
                    now,
                )
                db._insert_audit_log(
                    connection,
                    audit_service.build_entry(
                        actor_username,
                        actor_role,
                        "card.issue",
                        "card",
                        {
                            "student_id": student_id,
                            "order_no": order_no,
                            "amount_cents": 0,
                        },
                        card_id,
                    ),
                )
            return {
                "success": True,
                "card_id": card_id,
                "card_public_id": public_id,
                "order_no": order_no,
                "amount_cents": 0,
            }
        except sqlite3.IntegrityError as error:
            logger.warning("首次发卡数据约束失败: %s", error)
            return {"success": False, "error": CardService._constraint_error(error)}
        except Exception as error:
            logger.error("首次发卡失败: %s", error)
            return {"success": False, "error": str(error)}

    @staticmethod
    def replace_card(
        student_id: int,
        new_card_number: str,
        reason: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """注销学生旧主卡并发行新卡，创建 2000 分待支付卡务订单。"""
        try:
            AuthService.require_permission(actor_role, PERMISSION_CARD_MANAGE)
            normalized_number = CardService._validate_card_number(new_card_number)
            normalized_reason = CardService._validate_reason(reason)
            master_key = CardService._get_master_key()
            now = datetime.now().astimezone().isoformat(timespec="microseconds")
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                CardService._require_active_student(connection, student_id)
                old_card = connection.execute(
                    "SELECT c.id, c.status FROM cards c "
                    "JOIN card_bindings b ON b.card_id = c.id "
                    "WHERE b.student_id = ? AND b.active = 1",
                    (student_id,),
                ).fetchone()
                if not old_card:
                    raise ValueError("学生没有可补办的有效主卡")
                if old_card["status"] not in {
                    CardStatus.ACTIVE.value,
                    CardStatus.LOST.value,
                    CardStatus.FROZEN.value,
                }:
                    raise ValueError("当前卡片状态不允许补卡")

                new_card_id, new_public_id = CardService._insert_card(
                    connection, normalized_number, master_key, now
                )
                connection.execute(
                    "UPDATE card_bindings SET active = 0, unbound_at = ? "
                    "WHERE card_id = ? AND active = 1",
                    (now, old_card["id"]),
                )
                connection.execute(
                    "UPDATE cards SET status = 'replaced', updated_at = ?, revoked_at = ? "
                    "WHERE id = ?",
                    (now, now, old_card["id"]),
                )
                CardService._insert_status_history(
                    connection,
                    old_card["id"],
                    CardStatus(old_card["status"]),
                    CardStatus.REPLACED,
                    normalized_reason,
                    actor_username,
                    now,
                )
                AccessService.enqueue_revocation(
                    connection,
                    "card",
                    old_card["id"],
                    "card_replaced",
                    now,
                )
                from core.offline_wallet_service import OfflineWalletService

                OfflineWalletService.revoke_for_card_in_transaction(
                    connection, old_card["id"], now, actor_role=actor_role,
                    actor_username=actor_username, reason="card_replaced",
                )
                CardService._bind_card(connection, new_card_id, student_id, now)
                CardService._insert_status_history(
                    connection,
                    new_card_id,
                    None,
                    CardStatus.ACTIVE,
                    "补卡发卡",
                    actor_username,
                    now,
                )
                order_no = CardService._insert_order(
                    connection,
                    "replacement",
                    student_id,
                    old_card["id"],
                    new_card_id,
                    REPLACEMENT_FEE_CENTS,
                    "pending_payment",
                    now,
                )
                db._insert_audit_log(
                    connection,
                    audit_service.build_entry(
                        actor_username,
                        actor_role,
                        "card.replace",
                        "card",
                        {
                            "student_id": student_id,
                            "old_card_id": old_card["id"],
                            "new_card_id": new_card_id,
                            "order_no": order_no,
                            "amount_cents": REPLACEMENT_FEE_CENTS,
                        },
                        new_card_id,
                    ),
                )
            return {
                "success": True,
                "old_card_id": old_card["id"],
                "new_card_id": new_card_id,
                "card_public_id": new_public_id,
                "order_no": order_no,
                "amount_cents": REPLACEMENT_FEE_CENTS,
                "payment_status": "pending_payment",
            }
        except sqlite3.IntegrityError as error:
            logger.warning("补卡数据约束失败: %s", error)
            return {"success": False, "error": CardService._constraint_error(error)}
        except Exception as error:
            logger.error("补卡失败: %s", error)
            return {"success": False, "error": str(error)}

    @staticmethod
    def change_status(
        card_id: int,
        target_status: CardStatus | str,
        reason: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """按状态机执行挂失、解挂、冻结、解冻或注销。"""
        try:
            AuthService.require_permission(actor_role, PERMISSION_CARD_MANAGE)
            target = CardStatus(target_status)
            normalized_reason = CardService._validate_reason(reason)
            if target == CardStatus.REPLACED:
                raise ValueError("补卡状态只能通过补卡流程产生")
            now = datetime.now().astimezone().isoformat(timespec="microseconds")
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                card = connection.execute(
                    "SELECT id, status FROM cards WHERE id = ?", (card_id,)
                ).fetchone()
                if not card:
                    raise ValueError("卡片不存在")
                current = CardStatus(card["status"])
                if target not in ALLOWED_TRANSITIONS[current]:
                    raise ValueError(f"卡片状态不能从 {current.value} 变更为 {target.value}")
                revoked_at = now if target == CardStatus.REVOKED else None
                connection.execute(
                    "UPDATE cards SET status = ?, updated_at = ?, revoked_at = ? "
                    "WHERE id = ? AND status = ?",
                    (target.value, now, revoked_at, card_id, current.value),
                )
                if target == CardStatus.REVOKED:
                    connection.execute(
                        "UPDATE card_bindings SET active = 0, unbound_at = ? "
                        "WHERE card_id = ? AND active = 1",
                        (now, card_id),
                    )
                CardService._insert_status_history(
                    connection,
                    card_id,
                    current,
                    target,
                    normalized_reason,
                    actor_username,
                    now,
                )
                if target in {
                    CardStatus.LOST,
                    CardStatus.FROZEN,
                    CardStatus.REVOKED,
                }:
                    AccessService.enqueue_revocation(
                        connection,
                        "card",
                        card_id,
                        f"card_{target.value}",
                        now,
                    )
                    from core.offline_wallet_service import OfflineWalletService

                    OfflineWalletService.revoke_for_card_in_transaction(
                        connection, card_id, now, actor_role=actor_role,
                        actor_username=actor_username, reason=f"card_{target.value}",
                    )
                db._insert_audit_log(
                    connection,
                    audit_service.build_entry(
                        actor_username,
                        actor_role,
                        "card.status_change",
                        "card",
                        {
                            "old_status": current.value,
                            "new_status": target.value,
                            "reason": normalized_reason,
                        },
                        card_id,
                    ),
                )
            return {"success": True, "status": target.value}
        except Exception as error:
            logger.error("卡片状态变更失败: %s", error)
            return {"success": False, "error": str(error)}

    @staticmethod
    def list_cards(*, actor_role: str | None, search: str = "") -> List[Dict]:
        """查询卡片、当前绑定学生和最近卡务状态。"""
        AuthService.require_permission(actor_role, PERMISSION_CARD_MANAGE)
        keyword = f"%{search.strip()}%"
        return db.execute_query(
            "SELECT c.id, c.public_id, c.card_number_masked, c.status, "
            "c.credential_id, c.credential_version, c.last_counter, c.issued_at, "
            "b.student_id, s.student_no, s.name AS student_name "
            "FROM cards c "
            "LEFT JOIN card_bindings b ON b.card_id = c.id AND b.active = 1 "
            "LEFT JOIN students s ON s.id = b.student_id "
            "WHERE (? = '%%' OR c.card_number_masked LIKE ? "
            "OR s.student_no LIKE ? OR s.name LIKE ?) "
            "ORDER BY c.id DESC",
            (keyword, keyword, keyword, keyword),
        )

    @staticmethod
    def create_virtual_token(
        card_id: int, counter: int, challenge: str
    ) -> VirtualCardToken:
        """模拟安全卡对挑战和单调计数器进行 HMAC-SHA256 签名。"""
        if not isinstance(counter, int) or counter <= 0:
            raise ValueError("虚拟卡计数器必须是正整数")
        normalized_challenge = challenge.strip()
        if not 8 <= len(normalized_challenge) <= 128:
            raise ValueError("虚拟卡挑战长度必须为 8 到 128 个字符")
        cards = db.execute_query(
            "SELECT public_id, credential_id, credential_version, last_counter, status "
            "FROM cards WHERE id = ?",
            (card_id,),
        )
        if not cards or cards[0]["status"] != CardStatus.ACTIVE.value:
            raise ValueError("卡片无效，不能生成虚拟安全卡令牌")
        card = cards[0]
        if counter <= card["last_counter"]:
            raise ValueError("虚拟卡计数器必须大于中心已接收计数器")
        token_payload = CardService._token_payload(
            card["public_id"],
            card["credential_id"],
            card["credential_version"],
            counter,
            normalized_challenge,
        )
        signature = hmac.new(
            CardService._derive_card_key(
                CardService._get_master_key(),
                card["public_id"],
                card["credential_version"],
            ),
            token_payload,
            hashlib.sha256,
        ).hexdigest()
        return VirtualCardToken(
            card_public_id=card["public_id"],
            credential_id=card["credential_id"],
            credential_version=card["credential_version"],
            counter=counter,
            challenge=normalized_challenge,
            signature=signature,
        )

    @staticmethod
    def verify_virtual_token(token: VirtualCardToken) -> Dict:
        """验证虚拟卡签名和计数器，并原子记录最新计数器防止重放。"""
        try:
            master_key = CardService._get_master_key()
            expected_signature = hmac.new(
                CardService._derive_card_key(
                    master_key, token.card_public_id, token.credential_version
                ),
                CardService._token_payload(
                    token.card_public_id,
                    token.credential_id,
                    token.credential_version,
                    token.counter,
                    token.challenge,
                ),
                hashlib.sha256,
            ).hexdigest()
            if not hmac.compare_digest(expected_signature, token.signature):
                raise ValueError("虚拟安全卡签名无效")
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                card = connection.execute(
                    "SELECT c.id, c.status, c.credential_id, c.credential_version "
                    "FROM cards c JOIN card_bindings b ON b.card_id = c.id AND b.active = 1 "
                    "JOIN students s ON s.id = b.student_id AND s.status = 'active' "
                    "WHERE c.public_id = ?",
                    (token.card_public_id,),
                ).fetchone()
                if not card or card["status"] != CardStatus.ACTIVE.value:
                    raise ValueError("卡片或学生状态无效")
                if (
                    card["credential_id"] != token.credential_id
                    or card["credential_version"] != token.credential_version
                ):
                    raise ValueError("虚拟安全卡凭证版本无效")
                updated = connection.execute(
                    "UPDATE cards SET last_counter = ?, updated_at = ? "
                    "WHERE id = ? AND status = 'active' AND last_counter < ?",
                    (
                        token.counter,
                        datetime.now().astimezone().isoformat(timespec="microseconds"),
                        card["id"],
                        token.counter,
                    ),
                ).rowcount
                if updated != 1:
                    raise ValueError("虚拟安全卡计数器回退或令牌已被使用")
                db._insert_audit_log(
                    connection,
                    audit_service.build_entry(
                        "virtual_card",
                        "system",
                        "card.virtual_verify",
                        "card",
                        {"counter": token.counter},
                        card["id"],
                    ),
                )
            return {"success": True, "card_id": card["id"], "counter": token.counter}
        except Exception as error:
            logger.warning("虚拟安全卡验证失败: %s", error)
            return {"success": False, "error": str(error)}

    @staticmethod
    def _insert_card(
        connection: sqlite3.Connection,
        card_number: str,
        master_key: bytes,
        now: str,
    ) -> tuple[int, str]:
        """在现有事务中新增不保存明文卡号的卡片记录。"""
        public_id = secrets.token_hex(16)
        credential_id = secrets.token_hex(12)
        card_digest = hmac.new(
            master_key, f"card-number:{card_number}".encode("utf-8"), hashlib.sha256
        ).hexdigest()
        cursor = connection.execute(
            "INSERT INTO cards (public_id, card_number_digest, card_number_masked, "
            "status, credential_id, credential_version, last_counter, issued_at, updated_at) "
            "VALUES (?, ?, ?, 'active', ?, 1, 0, ?, ?)",
            (
                public_id,
                card_digest,
                CardService._mask_card_number(card_number),
                credential_id,
                now,
                now,
            ),
        )
        return int(cursor.lastrowid), public_id

    @staticmethod
    def _bind_card(
        connection: sqlite3.Connection, card_id: int, student_id: int, now: str
    ) -> None:
        """在现有事务中建立有效主卡绑定。"""
        connection.execute(
            "INSERT INTO card_bindings (card_id, student_id, active, bound_at) "
            "VALUES (?, ?, 1, ?)",
            (card_id, student_id, now),
        )

    @staticmethod
    def _insert_status_history(
        connection: sqlite3.Connection,
        card_id: int,
        old_status: CardStatus | None,
        new_status: CardStatus,
        reason: str,
        actor_username: str | None,
        now: str,
    ) -> None:
        """在现有事务中追加卡片状态历史。"""
        if not actor_username:
            raise PermissionError("缺少可识别的操作人")
        connection.execute(
            "INSERT INTO card_status_history "
            "(card_id, old_status, new_status, reason, actor_username, changed_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                card_id,
                old_status.value if old_status else None,
                new_status.value,
                reason,
                actor_username,
                now,
            ),
        )

    @staticmethod
    def _insert_order(
        connection: sqlite3.Connection,
        order_type: str,
        student_id: int,
        old_card_id: int | None,
        new_card_id: int,
        amount_cents: int,
        status: str,
        now: str,
    ) -> str:
        """在现有事务中创建卡务订单，不执行钱包或账务写入。"""
        order_no = f"CARD-{now.replace(':', '').replace('-', '').replace('.', '')}-{secrets.token_hex(4)}"
        connection.execute(
            "INSERT INTO card_orders "
            "(order_no, order_type, student_id, old_card_id, new_card_id, "
            "amount_cents, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                order_no,
                order_type,
                student_id,
                old_card_id,
                new_card_id,
                amount_cents,
                status,
                now,
            ),
        )
        return order_no

    @staticmethod
    def _require_active_student(
        connection: sqlite3.Connection, student_id: int
    ) -> None:
        """确认学生存在且处于活动状态。"""
        student = connection.execute(
            "SELECT id FROM students WHERE id = ? AND status = 'active'", (student_id,)
        ).fetchone()
        if not student:
            raise ValueError("活动学生不存在")

    @staticmethod
    def _require_no_active_binding(
        connection: sqlite3.Connection, student_id: int
    ) -> None:
        """确认学生当前没有有效主卡绑定。"""
        existing = connection.execute(
            "SELECT id FROM card_bindings WHERE student_id = ? AND active = 1",
            (student_id,),
        ).fetchone()
        if existing:
            raise ValueError("学生已有有效主卡")

    @staticmethod
    def _get_master_key() -> bytes:
        """读取并校验虚拟安全卡 256 位主密钥。"""
        if not config.CARD_MASTER_KEY:
            raise RuntimeError("未配置 CARD_MASTER_KEY，无法执行校园卡安全操作")
        try:
            key = base64.b64decode(config.CARD_MASTER_KEY, validate=True)
        except (binascii.Error, ValueError) as error:
            raise RuntimeError("CARD_MASTER_KEY 必须是有效的标准 Base64") from error
        if len(key) != 32:
            raise RuntimeError("CARD_MASTER_KEY 解码后必须正好为 32 字节")
        return key

    @staticmethod
    def _derive_card_key(master_key: bytes, public_id: str, version: int) -> bytes:
        """从主密钥、卡片公开 ID 和版本派生每卡 HMAC 密钥。"""
        return hmac.new(
            master_key,
            f"virtual-card:{public_id}:{version}".encode("utf-8"),
            hashlib.sha256,
        ).digest()

    @staticmethod
    def _token_payload(
        public_id: str,
        credential_id: str,
        version: int,
        counter: int,
        challenge: str,
    ) -> bytes:
        """生成稳定的虚拟安全卡签名载荷。"""
        payload = {
            "card_public_id": public_id,
            "challenge": challenge,
            "counter": counter,
            "credential_id": credential_id,
            "credential_version": version,
        }
        return json.dumps(payload, ensure_ascii=True, sort_keys=True).encode("utf-8")

    @staticmethod
    def _validate_card_number(card_number: str) -> str:
        """校验并规范化卡号，卡号只允许 ASCII 字母和数字。"""
        normalized = card_number.strip().upper()
        if not CARD_NUMBER_MIN_LENGTH <= len(normalized) <= CARD_NUMBER_MAX_LENGTH:
            raise ValueError("卡号长度必须为 8 到 32 个字符")
        if not normalized.isascii() or not normalized.isalnum():
            raise ValueError("卡号只能包含 ASCII 字母和数字")
        return normalized

    @staticmethod
    def _validate_reason(reason: str) -> str:
        """校验卡片状态变更原因。"""
        normalized = reason.strip()
        if not 2 <= len(normalized) <= 200:
            raise ValueError("操作原因长度必须为 2 到 200 个字符")
        return normalized

    @staticmethod
    def _mask_card_number(card_number: str) -> str:
        """仅保留卡号前两位和后四位。"""
        hidden_length = max(len(card_number) - 6, 2)
        return f"{card_number[:2]}{'*' * hidden_length}{card_number[-4:]}"

    @staticmethod
    def _constraint_error(error: sqlite3.IntegrityError) -> str:
        """将数据库约束错误转换为不暴露 schema 的中文说明。"""
        message = str(error)
        if "card_number_digest" in message:
            return "卡号已存在，不能重复发卡"
        if "card_bindings.student_id" in message:
            return "学生已有有效主卡"
        return "校园卡数据约束校验失败，请检查输入后重试"


card_service = CardService()
