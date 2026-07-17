"""门禁设备身份、密钥生命周期和协议防重放测试。"""

import base64
import time
from dataclasses import replace

import pytest

import core.device_service as device_service_module
from core.db_manager import DatabaseManager
from core.device_service import DeviceService
from models.device import SignedDeviceRequest


def create_device_database(tmp_path, monkeypatch) -> tuple[DatabaseManager, int]:
    """创建隔离数据库和有效门禁区域并接线设备服务。"""
    database = DatabaseManager(str(tmp_path / "devices.db"))
    monkeypatch.setattr(device_service_module, "db", database)
    zone_id = database.execute_insert(
        "INSERT INTO access_zones (code, name, risk_level, active, created_at, updated_at) "
        "VALUES (?, ?, 'normal', 1, ?, ?)",
        ("LIBRARY", "图书馆", "2026-07-17T08:00:00+08:00", "2026-07-17T08:00:00+08:00"),
    )
    return database, zone_id


def register_test_device(zone_id: int) -> dict:
    """以门禁管理员身份注册虚拟设备。"""
    return DeviceService.register_device(
        "DOOR-001", "图书馆东门", zone_id,
        actor_role="access_admin", actor_username="access_operator",
    )


def signed_request(registration: dict, payload: dict, **overrides) -> SignedDeviceRequest:
    """构造使用配发密钥签名的测试请求。"""
    request = SignedDeviceRequest(
        device_code=registration["device_code"],
        protocol_version=registration["protocol_version"],
        key_version=registration["key_version"],
        request_id=overrides.get("request_id", "REQ-001"),
        nonce=overrides.get("nonce", "NONCE-001"),
        timestamp=overrides.get("timestamp", int(time.time())),
        payload_sha256=DeviceService.payload_digest(payload),
        signature="",
    )
    signature = DeviceService.sign_request(request, base64.b64decode(registration["device_key"]))
    return replace(request, signature=signature)


def test_device_registration_requires_permission_and_returns_derived_key(tmp_path, monkeypatch) -> None:
    """注册设备应受独立权限控制，且只配发每设备派生密钥。"""
    database, zone_id = create_device_database(tmp_path, monkeypatch)

    with pytest.raises(PermissionError):
        DeviceService.register_device(
            "DOOR-001", "图书馆东门", zone_id,
            actor_role="card_admin", actor_username="card_operator",
        )
    result = register_test_device(zone_id)

    assert len(base64.b64decode(result["device_key"])) == 32
    assert result["device_key"] != device_service_module.config.DEVICE_MASTER_KEY
    assert database.get_table_count("access_devices") == 1


def test_signed_request_is_accepted_once_and_replay_is_rejected(tmp_path, monkeypatch) -> None:
    """合法签名只可登记一次，重复 request_id 或 nonce 必须拒绝。"""
    database, zone_id = create_device_database(tmp_path, monkeypatch)
    registration = register_test_device(zone_id)
    payload = {"event": "heartbeat", "sequence": 1}
    request = signed_request(registration, payload)

    assert DeviceService.verify_request(request, payload)["authenticated"]
    with pytest.raises(ValueError, match="已处理|已使用"):
        DeviceService.verify_request(request, payload)
    assert database.get_table_count("device_requests") == 1


def test_payload_tampering_and_expired_timestamp_are_rejected(tmp_path, monkeypatch) -> None:
    """载荷篡改和超出时钟窗口的请求不得登记。"""
    database, zone_id = create_device_database(tmp_path, monkeypatch)
    registration = register_test_device(zone_id)
    payload = {"event": "heartbeat"}

    with pytest.raises(ValueError, match="摘要"):
        DeviceService.verify_request(signed_request(registration, payload), {"event": "open"})
    expired = signed_request(
        registration, payload, request_id="REQ-OLD", nonce="NONCE-OLD",
        timestamp=int(time.time()) - 301,
    )
    with pytest.raises(ValueError, match="时间戳"):
        DeviceService.verify_request(expired, payload)
    assert database.get_table_count("device_requests") == 0


def test_key_rotation_invalidates_old_key_and_revocation_blocks_device(tmp_path, monkeypatch) -> None:
    """轮换后旧版本请求失效，吊销后新版本请求也必须被拒绝。"""
    _, zone_id = create_device_database(tmp_path, monkeypatch)
    registration = register_test_device(zone_id)
    payload = {"event": "heartbeat"}
    old_request = signed_request(registration, payload)

    rotated = DeviceService.rotate_key(
        registration["device_id"], actor_role="access_admin", actor_username="access_operator"
    )
    with pytest.raises(ValueError, match="密钥版本"):
        DeviceService.verify_request(old_request, payload)

    new_registration = {**registration, **rotated}
    new_request = signed_request(new_registration, payload, request_id="REQ-NEW", nonce="NONCE-NEW")
    DeviceService.revoke_device(
        registration["device_id"], actor_role="access_admin", actor_username="access_operator"
    )
    with pytest.raises(PermissionError, match="吊销"):
        DeviceService.verify_request(new_request, payload)
