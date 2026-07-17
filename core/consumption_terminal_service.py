"""消费终端注册、独立密钥派生、轮换和吊销服务。"""

import base64
import hashlib
import hmac
import secrets
import json
import sqlite3
import time
from datetime import datetime
from typing import Dict, List

import config

from core.audit_service import audit_service
from core.auth_service import PERMISSION_TERMINAL_MANAGE, AuthService
from core.db_manager import db
from core.device_service import DeviceService
from models.offline_wallet import SignedTerminalRequest


class ConsumptionTerminalService:
    """负责虚拟消费终端身份，不处理钱包余额或账务。"""

    @staticmethod
    def register(
        terminal_code: str,
        name: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """注册终端并一次性返回每终端派生密钥。"""
        AuthService.require_permission(actor_role, PERMISSION_TERMINAL_MANAGE)
        code = DeviceService._validate_identifier(terminal_code, "终端编号")
        normalized_name = name.strip()
        if not 2 <= len(normalized_name) <= 100:
            raise ValueError("终端名称长度必须为 2 到 100 个字符")
        now = ConsumptionTerminalService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "INSERT INTO consumption_terminals "
                "(terminal_code, name, status, key_version, created_at, updated_at) "
                "VALUES (?, ?, 'active', 1, ?, ?)",
                (code, normalized_name, now, now),
            )
            terminal_id = int(cursor.lastrowid)
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "terminal.register", "consumption_terminal",
                    {"terminal_code": code, "key_version": 1}, terminal_id,
                ),
            )
        key = ConsumptionTerminalService._derive_key(code, 1)
        return {"terminal_id": terminal_id, "terminal_code": code, "protocol_version": 1,
                "key_version": 1,
                "terminal_key": base64.b64encode(key).decode("ascii")}

    @staticmethod
    def verify_request(request: SignedTerminalRequest, payload: dict) -> Dict:
        """验证终端请求签名、时间窗和版本，并原子登记防重放标识。"""
        ConsumptionTerminalService._validate_request_envelope(request)
        digest = ConsumptionTerminalService.payload_digest(payload)
        if not hmac.compare_digest(digest, request.payload_sha256):
            raise ValueError("消费终端请求载荷摘要不匹配")
        if abs(int(time.time()) - request.timestamp) > config.DEVICE_REQUEST_WINDOW_SECONDS:
            raise ValueError("消费终端请求时间戳超出允许窗口")
        if request.protocol_version != 1:
            raise ValueError("消费终端协议版本无效")
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            terminal = connection.execute(
                "SELECT id, terminal_code, status, key_version FROM consumption_terminals "
                "WHERE terminal_code = ?", (request.terminal_code,),
            ).fetchone()
            if not terminal or terminal["status"] != "active":
                raise PermissionError("消费终端无效或已吊销")
            if request.key_version != terminal["key_version"]:
                raise ValueError("消费终端密钥版本无效")
            expected = ConsumptionTerminalService.sign_request(
                request,
                ConsumptionTerminalService._derive_key(
                    terminal["terminal_code"], terminal["key_version"]
                ),
            )
            if not hmac.compare_digest(expected, request.signature):
                raise PermissionError("消费终端请求签名无效")
            try:
                connection.execute(
                    "INSERT INTO consumption_terminal_requests "
                    "(terminal_id, request_id, nonce, request_timestamp, payload_sha256, received_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (terminal["id"], request.request_id, request.nonce, request.timestamp,
                     request.payload_sha256, ConsumptionTerminalService._now()),
                )
            except sqlite3.IntegrityError as error:
                raise ValueError("消费终端请求已处理或随机数已使用") from error
        return {"terminal_id": terminal["id"], "authenticated": True}

    @staticmethod
    def _validate_request_envelope(request: SignedTerminalRequest) -> None:
        """限制协议标识和摘要长度，避免无界或非规范数据进入防重放表。"""
        for value, label in (
            (request.request_id, "请求 ID"),
            (request.nonce, "随机数"),
        ):
            if not isinstance(value, str) or not value.isascii() or not 8 <= len(value) <= 128:
                raise ValueError(f"{label}必须是 8 到 128 位 ASCII 字符")
        for value, label in (
            (request.payload_sha256, "载荷摘要"),
            (request.signature, "请求签名"),
        ):
            if (
                not isinstance(value, str) or len(value) != 64
                or any(character not in "0123456789abcdefABCDEF" for character in value)
            ):
                raise ValueError(f"{label}必须是 64 位十六进制字符串")
        if isinstance(request.timestamp, bool) or not isinstance(request.timestamp, int):
            raise ValueError("消费终端请求时间戳必须是整数")

    @staticmethod
    def payload_digest(payload: dict) -> str:
        """计算消费终端协议规范 JSON 载荷摘要。"""
        encoded = json.dumps(
            payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def sign_request(request: SignedTerminalRequest, terminal_key: bytes) -> str:
        """计算消费终端协议请求 HMAC-SHA256 签名。"""
        fields = [
            request.terminal_code, str(request.protocol_version), str(request.key_version),
            request.request_id, request.nonce, str(request.timestamp), request.payload_sha256,
        ]
        return hmac.new(
            terminal_key, "\n".join(fields).encode("utf-8"), hashlib.sha256
        ).hexdigest()

    @staticmethod
    def rotate_key(
        terminal_id: int, *, actor_role: str | None, actor_username: str | None
    ) -> Dict:
        """轮换活动消费终端密钥。"""
        AuthService.require_permission(actor_role, PERMISSION_TERMINAL_MANAGE)
        now = ConsumptionTerminalService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            terminal = connection.execute(
                "SELECT terminal_code, key_version FROM consumption_terminals "
                "WHERE id = ? AND status = 'active'", (terminal_id,),
            ).fetchone()
            if not terminal:
                raise ValueError("活动消费终端不存在")
            version = terminal["key_version"] + 1
            connection.execute(
                "UPDATE consumption_terminals SET key_version = ?, updated_at = ? WHERE id = ?",
                (version, now, terminal_id),
            )
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "terminal.key_rotate", "consumption_terminal",
                    {"key_version": version}, terminal_id,
                ),
            )
        return {"key_version": version, "terminal_key": base64.b64encode(
            ConsumptionTerminalService._derive_key(terminal["terminal_code"], version)
        ).decode("ascii")}

    @staticmethod
    def revoke(
        terminal_id: int, *, actor_role: str | None, actor_username: str | None
    ) -> None:
        """吊销消费终端。"""
        AuthService.require_permission(actor_role, PERMISSION_TERMINAL_MANAGE)
        now = ConsumptionTerminalService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                "UPDATE consumption_terminals SET status = 'revoked', revoked_at = ?, updated_at = ? "
                "WHERE id = ? AND status = 'active'", (now, now, terminal_id),
            ).rowcount
            if updated != 1:
                raise ValueError("活动消费终端不存在")
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "terminal.revoke", "consumption_terminal",
                    {}, terminal_id,
                ),
            )

    @staticmethod
    def list_terminals(*, actor_role: str | None) -> List[Dict]:
        """列出消费终端，不返回密钥。"""
        AuthService.require_permission(actor_role, PERMISSION_TERMINAL_MANAGE)
        return db.execute_query(
            "SELECT id, terminal_code, name, status, key_version, last_heartbeat_at, created_at "
            "FROM consumption_terminals ORDER BY id DESC"
        )

    @staticmethod
    def _derive_key(terminal_code: str, key_version: int) -> bytes:
        """从设备主密钥派生每终端每版本独立密钥。"""
        return hmac.new(
            DeviceService._get_master_key(),
            f"consumption-terminal:{terminal_code}:{key_version}".encode("ascii"),
            hashlib.sha256,
        ).digest()

    @staticmethod
    def _now() -> str:
        """返回带时区当前时间。"""
        return datetime.now().astimezone().isoformat(timespec="microseconds")


consumption_terminal_service = ConsumptionTerminalService()
