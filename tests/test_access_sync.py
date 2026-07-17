"""门禁撤权优先派发、重试状态机和事件幂等补传测试。"""

from datetime import datetime, timedelta, timezone

import pytest

import core.access_service as access_service_module
from core.access_service import AccessService
from core.db_manager import DatabaseManager
from models.access import AccessEventUpload

UTC8 = timezone(timedelta(hours=8))
BASE_TIME = datetime(2026, 7, 17, 10, 0, tzinfo=UTC8)


def create_sync_database(tmp_path, monkeypatch) -> tuple[DatabaseManager, int]:
    """创建隔离数据库和活动虚拟门禁设备。"""
    database = DatabaseManager(str(tmp_path / "access-sync.db"))
    monkeypatch.setattr(access_service_module, "db", database)
    timestamp = BASE_TIME.isoformat(timespec="microseconds")
    zone_id = database.execute_insert(
        "INSERT INTO access_zones (code, name, risk_level, active, created_at, updated_at) "
        "VALUES ('SYNC', '同步测试区', 'normal', 1, ?, ?)",
        (timestamp, timestamp),
    )
    device_id = database.execute_insert(
        "INSERT INTO access_devices "
        "(device_code, name, zone_id, status, protocol_version, key_version, created_at, updated_at) "
        "VALUES ('SYNC-DOOR', '同步测试门', ?, 'active', 1, 1, ?, ?)",
        (zone_id, timestamp, timestamp),
    )
    return database, device_id


def insert_outbox(database: DatabaseManager, priority: str, attempts: int = 0) -> int:
    """插入一条可立即领取的测试发件箱事件。"""
    timestamp = BASE_TIME.isoformat(timespec="microseconds")
    return database.execute_insert(
        "INSERT INTO integration_outbox "
        "(event_type, priority, aggregate_type, aggregate_id, payload_json, status, "
        "attempts, available_at, created_at) VALUES (?, ?, 'card', ?, '{}', 'pending', ?, ?, ?)",
        (f"test.{priority}", priority, f"{priority}-{attempts}", attempts, timestamp, timestamp),
    )


def test_high_priority_outbox_is_claimed_before_older_normal_event(tmp_path, monkeypatch) -> None:
    """恢复联网后必须先派发高优先级撤权，再处理普通事件。"""
    database, _ = create_sync_database(tmp_path, monkeypatch)
    normal_id = insert_outbox(database, "normal")
    high_id = insert_outbox(database, "high")

    first = AccessService.claim_next_outbox(BASE_TIME)
    AccessService.confirm_outbox(first["id"], BASE_TIME)
    second = AccessService.claim_next_outbox(BASE_TIME)

    assert first["id"] == high_id
    assert first["attempts"] == 1
    assert second["id"] == normal_id
    statuses = database.execute_query(
        "SELECT id, status FROM integration_outbox ORDER BY id"
    )
    assert statuses == [
        {"id": normal_id, "status": "processing"},
        {"id": high_id, "status": "confirmed"},
    ]


def test_failed_outbox_waits_then_retries_and_eventually_terminates(tmp_path, monkeypatch) -> None:
    """失败事件应延迟重试，达到最大尝试次数后终止。"""
    database, _ = create_sync_database(tmp_path, monkeypatch)
    retry_id = insert_outbox(database, "high")
    claimed = AccessService.claim_next_outbox(BASE_TIME)

    assert claimed["id"] == retry_id
    assert AccessService.fail_outbox(retry_id, BASE_TIME, retry_seconds=30) == "retry"
    assert AccessService.claim_next_outbox(BASE_TIME + timedelta(seconds=29)) is None
    assert AccessService.claim_next_outbox(BASE_TIME + timedelta(seconds=30))["id"] == retry_id

    database.execute_write(
        "UPDATE integration_outbox SET attempts = 5 WHERE id = ?", (retry_id,)
    )
    assert AccessService.fail_outbox(retry_id, BASE_TIME + timedelta(seconds=30)) == "terminated"
    assert AccessService.claim_next_outbox(BASE_TIME + timedelta(days=1)) is None


def test_outbox_invalid_transition_is_rejected(tmp_path, monkeypatch) -> None:
    """未领取事件不能直接确认或标记失败。"""
    database, _ = create_sync_database(tmp_path, monkeypatch)
    outbox_id = insert_outbox(database, "high")

    with pytest.raises(ValueError, match="处理中"):
        AccessService.confirm_outbox(outbox_id, BASE_TIME)
    with pytest.raises(ValueError, match="处理中"):
        AccessService.fail_outbox(outbox_id, BASE_TIME)


def test_duplicate_device_event_upload_is_idempotent(tmp_path, monkeypatch) -> None:
    """同一设备事件重复补传应返回相同记录且不得重复落库。"""
    database, device_id = create_sync_database(tmp_path, monkeypatch)
    event = AccessEventUpload(
        device_event_id="EVENT-001",
        event_type="access_attempt",
        decision="allow",
        reason_code="granted",
        card_public_id="public-card-id",
        snapshot_version=3,
        offline=True,
        occurred_at=BASE_TIME.isoformat(timespec="microseconds"),
        details={"door_state": "closed"},
    )

    first = AccessService.upload_event(device_id, event)
    duplicate = AccessService.upload_event(device_id, event)

    assert first["accepted"] and not first["duplicate"]
    assert duplicate == {"accepted": True, "duplicate": True, "event_id": first["event_id"]}
    assert database.get_table_count("access_events") == 1

    conflicting = AccessEventUpload(
        **{**event.__dict__, "decision": "deny"}
    )
    with pytest.raises(ValueError, match="内容不一致"):
        AccessService.upload_event(device_id, conflicting)
    assert database.get_table_count("access_events") == 1


def test_event_contract_rejects_invalid_decision_and_naive_time(tmp_path, monkeypatch) -> None:
    """事件类型、判定字段和时间时区不满足合同时必须拒绝。"""
    database, device_id = create_sync_database(tmp_path, monkeypatch)
    invalid_decision = AccessEventUpload(
        "EVENT-002", "forced_open", BASE_TIME.isoformat(), decision="allow"
    )
    naive_time = AccessEventUpload(
        "EVENT-003", "device_offline", "2026-07-17T10:00:00"
    )

    with pytest.raises(ValueError, match="不得包含"):
        AccessService.upload_event(device_id, invalid_decision)
    with pytest.raises(ValueError, match="时区"):
        AccessService.upload_event(device_id, naive_time)
    assert database.get_table_count("access_events") == 0
