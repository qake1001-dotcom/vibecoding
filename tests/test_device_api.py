"""Flask 门禁设备协议入口集成测试。"""

import base64
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import core.access_service as access_service_module
import core.card_service as card_service_module
import core.device_service as device_service_module
from core.access_service import AccessService
from core.api_server import create_api_app
from core.card_service import CardService
from core.db_manager import DatabaseManager
from core.device_service import DeviceService
from models.device import SignedDeviceRequest

UTC8 = timezone(timedelta(hours=8))


def create_api_environment(tmp_path, monkeypatch) -> dict:
    """创建隔离门禁环境和 Flask 测试客户端。"""
    database = DatabaseManager(str(tmp_path / "device-api.db"))
    monkeypatch.setattr(access_service_module, "db", database)
    monkeypatch.setattr(card_service_module, "db", database)
    monkeypatch.setattr(device_service_module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES ('S-API-001', '接口学生', 'active')"
    )
    card = CardService.issue_card(
        student_id, "APICARD00001", actor_role="card_admin", actor_username="card_operator"
    )
    zone_id = AccessService.create_zone(
        "API-ZONE", "接口测试区", actor_role="access_admin", actor_username="access_operator"
    )
    schedule_id = AccessService.create_schedule(
        "接口全时段", 127, "00:00", "23:59",
        actor_role="access_admin", actor_username="access_operator",
    )
    now = datetime.now().astimezone()
    AccessService.grant_permission(
        zone_id=zone_id, schedule_id=schedule_id, student_id=student_id,
        valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=30),
        actor_role="access_admin", actor_username="access_operator",
    )
    registration = DeviceService.register_device(
        "API-DOOR-001", "接口测试门", zone_id,
        actor_role="access_admin", actor_username="access_operator",
    )
    AccessService.generate_snapshot(
        registration["device_id"], actor_role="access_admin", actor_username="access_operator"
    )
    app = create_api_app()
    app.config.update(TESTING=True)
    return {
        "database": database,
        "client": app.test_client(),
        "registration": registration,
        "card_public_id": card["card_public_id"],
    }


def signed_headers(registration: dict, payload: dict, sequence: int) -> dict:
    """生成可由设备服务验证的协议请求头。"""
    signed = SignedDeviceRequest(
        device_code=registration["device_code"],
        protocol_version=registration["protocol_version"],
        key_version=registration["key_version"],
        request_id=f"API-REQ-{sequence}",
        nonce=f"API-NONCE-{sequence}",
        timestamp=int(time.time()),
        payload_sha256=DeviceService.payload_digest(payload),
        signature="",
    )
    signature = DeviceService.sign_request(
        signed, base64.b64decode(registration["device_key"])
    )
    signed = replace(signed, signature=signature)
    return {
        "X-Device-Code": signed.device_code,
        "X-Protocol-Version": str(signed.protocol_version),
        "X-Key-Version": str(signed.key_version),
        "X-Request-ID": signed.request_id,
        "X-Nonce": signed.nonce,
        "X-Timestamp": str(signed.timestamp),
        "X-Payload-SHA256": signed.payload_sha256,
        "X-Signature": signed.signature,
    }


def test_heartbeat_and_online_decision_use_signed_device_protocol(tmp_path, monkeypatch) -> None:
    """合法设备可提交心跳并调用核心在线门禁判定。"""
    env = create_api_environment(tmp_path, monkeypatch)
    heartbeat_payload = {}
    heartbeat = env["client"].post(
        "/api/v1/devices/heartbeat",
        json=heartbeat_payload,
        headers=signed_headers(env["registration"], heartbeat_payload, 1),
    )
    decision_payload = {
        "card_public_id": env["card_public_id"],
        "occurred_at": datetime.now().astimezone().isoformat(timespec="microseconds"),
        "secure_card_authenticated": True,
    }
    decision = env["client"].post(
        "/api/v1/access/decisions",
        json=decision_payload,
        headers=signed_headers(env["registration"], decision_payload, 2),
    )

    assert heartbeat.status_code == 200
    assert decision.status_code == 200
    assert decision.get_json()["decision"]["allowed"]
    stored = env["database"].execute_query(
        "SELECT last_heartbeat_at FROM access_devices WHERE id = ?",
        (env["registration"]["device_id"],),
    )[0]
    assert stored["last_heartbeat_at"]


def test_tampered_payload_and_replayed_request_are_rejected(tmp_path, monkeypatch) -> None:
    """载荷篡改和完整请求重放必须在路由业务调用前被拒绝。"""
    env = create_api_environment(tmp_path, monkeypatch)
    payload = {}
    headers = signed_headers(env["registration"], payload, 3)

    tampered = env["client"].post(
        "/api/v1/devices/heartbeat", json={"changed": True}, headers=headers
    )
    accepted = env["client"].post(
        "/api/v1/devices/heartbeat", json=payload, headers=headers
    )
    replayed = env["client"].post(
        "/api/v1/devices/heartbeat", json=payload, headers=headers
    )

    assert tampered.status_code == 400
    assert accepted.status_code == 200
    assert replayed.status_code == 400
    assert "已处理" in replayed.get_json()["error"]


def test_device_downloads_snapshot_and_uploads_event_idempotently(tmp_path, monkeypatch) -> None:
    """设备可下载预生成快照，重复补传事件不会重复写入。"""
    env = create_api_environment(tmp_path, monkeypatch)
    empty_payload = {}
    snapshot_response = env["client"].post(
        "/api/v1/access/snapshots/current",
        json=empty_payload,
        headers=signed_headers(env["registration"], empty_payload, 4),
    )
    event_payload = {
        "device_event_id": "API-EVENT-001",
        "event_type": "access_attempt",
        "occurred_at": datetime.now().astimezone().isoformat(timespec="microseconds"),
        "decision": "allow",
        "reason_code": "granted",
        "card_public_id": env["card_public_id"],
        "snapshot_version": 1,
        "offline": True,
        "details": {"door_state": "closed"},
    }
    first = env["client"].post(
        "/api/v1/access/events",
        json=event_payload,
        headers=signed_headers(env["registration"], event_payload, 5),
    )
    duplicate = env["client"].post(
        "/api/v1/access/events",
        json=event_payload,
        headers=signed_headers(env["registration"], event_payload, 6),
    )

    assert snapshot_response.status_code == 200
    assert snapshot_response.get_json()["snapshot"]["version"] == 1
    assert first.get_json()["duplicate"] is False
    assert duplicate.get_json()["duplicate"] is True
    assert env["database"].get_table_count("access_events") == 1


def test_missing_security_headers_and_invalid_json_are_rejected(tmp_path, monkeypatch) -> None:
    """缺少安全头或非对象 JSON 不得进入设备业务服务。"""
    env = create_api_environment(tmp_path, monkeypatch)

    missing_headers = env["client"].post("/api/v1/devices/heartbeat", json={})
    invalid_json = env["client"].post(
        "/api/v1/devices/heartbeat", data="not-json", content_type="application/json"
    )

    assert missing_headers.status_code == 400
    assert invalid_json.status_code == 400
    assert env["database"].get_table_count("device_requests") == 0
