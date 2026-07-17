"""门禁设备注册、密钥生命周期和签名请求防重放服务。"""

import base64
import binascii
import hashlib
import hmac
import json
import logging
import secrets
import sqlite3
import time
from datetime import datetime
from typing import Any, Dict, List

import config
from core.audit_service import audit_service
from core.auth_service import PERMISSION_ACCESS_MANAGE, AuthService
from core.db_manager import db
from models.device import SignedDeviceRequest

logger = logging.getLogger("device_service")


class DeviceService:
    """提供门禁设备身份和协议请求认证能力。"""

    @staticmethod
    def register_device(
        device_code: str,
        name: str,
        zone_id: int,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """注册设备并返回一次性配发的每设备派生密钥。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        code = DeviceService._validate_identifier(device_code, "设备编号")
        normalized_name = name.strip()
        if not 2 <= len(normalized_name) <= 100:
            raise ValueError("设备名称长度必须为 2 到 100 个字符")
        master_key = DeviceService._get_master_key()
        now = DeviceService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            zone = connection.execute(
                "SELECT id FROM access_zones WHERE id = ? AND active = 1", (zone_id,)
            ).fetchone()
            if not zone:
                raise ValueError("有效门禁区域不存在")
            cursor = connection.execute(
                "INSERT INTO access_devices "
                "(device_code, name, zone_id, status, protocol_version, key_version, created_at, updated_at) "
                "VALUES (?, ?, ?, 'active', 1, 1, ?, ?)",
                (code, normalized_name, zone_id, now, now),
            )
            device_id = int(cursor.lastrowid)
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username,
                    actor_role,
                    "access.device_register",
                    "access_device",
                    {"device_code": code, "zone_id": zone_id, "key_version": 1},
                    device_id,
                ),
            )
        key = DeviceService._derive_device_key(master_key, code, 1)
        return {
            "device_id": device_id,
            "device_code": code,
            "protocol_version": 1,
            "key_version": 1,
            "device_key": base64.b64encode(key).decode("ascii"),
        }

    @staticmethod
    def rotate_key(
        device_id: int, *, actor_role: str | None, actor_username: str | None
    ) -> Dict:
        """轮换活动设备密钥并返回新版本派生密钥。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        master_key = DeviceService._get_master_key()
        now = DeviceService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = connection.execute(
                "SELECT device_code, key_version FROM access_devices "
                "WHERE id = ? AND status = 'active'",
                (device_id,),
            ).fetchone()
            if not device:
                raise ValueError("活动设备不存在")
            new_version = device["key_version"] + 1
            connection.execute(
                "UPDATE access_devices SET key_version = ?, updated_at = ? WHERE id = ?",
                (new_version, now, device_id),
            )
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username,
                    actor_role,
                    "access.device_key_rotate",
                    "access_device",
                    {"old_key_version": device["key_version"], "new_key_version": new_version},
                    device_id,
                ),
            )
        key = DeviceService._derive_device_key(master_key, device["device_code"], new_version)
        return {"key_version": new_version, "device_key": base64.b64encode(key).decode("ascii")}

    @staticmethod
    def revoke_device(
        device_id: int, *, actor_role: str | None, actor_username: str | None
    ) -> None:
        """吊销设备身份，吊销后所有协议请求均被拒绝。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        now = DeviceService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                "UPDATE access_devices SET status = 'revoked', revoked_at = ?, updated_at = ? "
                "WHERE id = ? AND status = 'active'",
                (now, now, device_id),
            ).rowcount
            if updated != 1:
                raise ValueError("活动设备不存在")
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "access.device_revoke", "access_device", {}, device_id
                ),
            )

    @staticmethod
    def verify_request(request: SignedDeviceRequest, payload: Any) -> Dict:
        """验证设备签名、时钟窗口和版本，并原子登记防重放标识。"""
        payload_sha256 = DeviceService.payload_digest(payload)
        if not hmac.compare_digest(payload_sha256, request.payload_sha256):
            raise ValueError("设备请求载荷摘要不匹配")
        now_timestamp = int(time.time())
        if abs(now_timestamp - request.timestamp) > config.DEVICE_REQUEST_WINDOW_SECONDS:
            raise ValueError("设备请求时间戳超出允许窗口")
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = connection.execute(
                "SELECT id, device_code, status, protocol_version, key_version "
                "FROM access_devices WHERE device_code = ?",
                (request.device_code,),
            ).fetchone()
            if not device or device["status"] != "active":
                raise PermissionError("设备无效或已吊销")
            if request.protocol_version != device["protocol_version"]:
                raise ValueError("设备协议版本无效")
            if request.key_version != device["key_version"]:
                raise ValueError("设备密钥版本无效")
            expected = DeviceService.sign_request(request, DeviceService._derive_device_key(
                DeviceService._get_master_key(), request.device_code, request.key_version
            ))
            if not hmac.compare_digest(expected, request.signature):
                raise PermissionError("设备请求签名无效")
            try:
                connection.execute(
                    "INSERT INTO device_requests "
                    "(device_id, request_id, nonce, request_timestamp, payload_sha256, received_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (device["id"], request.request_id, request.nonce, request.timestamp,
                     request.payload_sha256, DeviceService._now()),
                )
            except sqlite3.IntegrityError as error:
                raise ValueError("设备请求已处理或随机数已使用") from error
        return {"device_id": device["id"], "authenticated": True}

    @staticmethod
    def record_heartbeat(device_id: int) -> str:
        """记录已通过协议认证设备的最近心跳时间。"""
        now = DeviceService._now()
        updated = db.execute_write(
            "UPDATE access_devices SET last_heartbeat_at = ?, updated_at = ? "
            "WHERE id = ? AND status = 'active'",
            (now, now, device_id),
        )
        if updated != 1:
            raise PermissionError("活动设备不存在")
        return now

    @staticmethod
    def list_devices(*, actor_role: str | None) -> List[Dict]:
        """列出设备及所属区域，不返回任何密钥材料。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        return db.execute_query(
            "SELECT d.id, d.device_code, d.name, d.status, d.protocol_version, "
            "d.key_version, d.last_heartbeat_at, d.created_at, z.code AS zone_code, "
            "z.name AS zone_name FROM access_devices d "
            "JOIN access_zones z ON z.id = d.zone_id ORDER BY d.id DESC"
        )

    @staticmethod
    def payload_digest(payload: Any) -> str:
        """计算规范 JSON 载荷的 SHA-256 摘要。"""
        encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def sign_request(request: SignedDeviceRequest, device_key: bytes) -> str:
        """计算设备请求的稳定 HMAC-SHA256 签名。"""
        fields = [request.device_code, str(request.protocol_version), str(request.key_version),
                  request.request_id, request.nonce, str(request.timestamp), request.payload_sha256]
        return hmac.new(device_key, "\n".join(fields).encode("utf-8"), hashlib.sha256).hexdigest()

    @staticmethod
    def _get_master_key() -> bytes:
        """读取并校验 256 位门禁设备主密钥。"""
        if not config.DEVICE_MASTER_KEY:
            raise RuntimeError("未配置 DEVICE_MASTER_KEY，无法执行设备安全操作")
        try:
            key = base64.b64decode(config.DEVICE_MASTER_KEY, validate=True)
        except (binascii.Error, ValueError) as error:
            raise RuntimeError("DEVICE_MASTER_KEY 必须是有效的标准 Base64") from error
        if len(key) != 32:
            raise RuntimeError("DEVICE_MASTER_KEY 解码后必须正好为 32 字节")
        return key

    @staticmethod
    def _derive_device_key(master_key: bytes, device_code: str, version: int) -> bytes:
        """从主密钥派生指定设备和版本的独立密钥。"""
        return hmac.new(master_key, f"access-device:{device_code}:{version}".encode("utf-8"), hashlib.sha256).digest()

    @staticmethod
    def _validate_identifier(value: str, label: str) -> str:
        """校验协议标识符，限制为安全 ASCII 字符。"""
        normalized = value.strip().upper()
        if not 3 <= len(normalized) <= 64 or not all(char.isalnum() or char in "-_" for char in normalized):
            raise ValueError(f"{label}必须为 3 到 64 位 ASCII 字母、数字、连字符或下划线")
        if not normalized.isascii():
            raise ValueError(f"{label}必须使用 ASCII 字符")
        return normalized

    @staticmethod
    def _now() -> str:
        """返回带时区的微秒级 ISO 时间。"""
        return datetime.now().astimezone().isoformat(timespec="microseconds")


device_service = DeviceService()
