"""Phase 10 运维告警汇总与权限隔离测试。"""

from datetime import datetime, timezone

import pytest

import core.monitoring_service as monitoring_module
from core.db_manager import DatabaseManager
from core.monitoring_service import MonitoringService

NOW = datetime(2026, 7, 17, 12, 0, tzinfo=timezone.utc)
OLD = "2026-07-17T10:00:00+00:00"
RECENT = "2026-07-17T11:59:00+00:00"


def create_monitoring_database(tmp_path, monkeypatch) -> DatabaseManager:
    """创建包含四类告警事实的隔离数据库。"""
    database = DatabaseManager(str(tmp_path / "monitoring.db"))
    monkeypatch.setattr(monitoring_module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES ('S-MON-1', '告警学生', 'active')"
    )
    wallet_id = database.execute_insert(
        "INSERT INTO wallet_accounts "
        "(account_no, student_id, balance_cents, available_balance_cents, created_at, updated_at) "
        "VALUES ('WA-MON-1', ?, 10000, 0, ?, ?)", (student_id, OLD, OLD),
    )
    card_id = database.execute_insert(
        "INSERT INTO cards "
        "(public_id, card_number_digest, card_number_masked, credential_id, issued_at, updated_at) "
        "VALUES ('CARD-MON-1', ?, '****0001', 'CRED-MON-1', ?, ?)",
        ("a" * 64, OLD, OLD),
    )
    database.execute_insert(
        "INSERT INTO payment_orders "
        "(order_no, wallet_account_id, channel, amount_cents, status, idempotency_key, "
        "request_fingerprint, created_at, updated_at) "
        "VALUES ('PAY-MON-1', ?, 'wechat', 1000, 'pending', 'IDEM-MON-1', ?, ?, ?)",
        (wallet_id, "b" * 64, OLD, OLD),
    )
    zone_id = database.execute_insert(
        "INSERT INTO access_zones (code, name, created_at, updated_at) "
        "VALUES ('ZONE-MON', '告警区域', ?, ?)", (OLD, OLD),
    )
    database.execute_insert(
        "INSERT INTO access_devices "
        "(device_code, name, zone_id, last_heartbeat_at, created_at, updated_at) "
        "VALUES ('DOOR-MON', '门禁告警设备', ?, NULL, ?, ?)", (zone_id, OLD, OLD),
    )
    database.execute_insert(
        "INSERT INTO consumption_terminals "
        "(terminal_code, name, last_heartbeat_at, created_at, updated_at) "
        "VALUES ('TERM-MON', '消费告警终端', ?, ?, ?)", (OLD, OLD, OLD),
    )
    database.execute_insert(
        "INSERT INTO offline_wallet_allocations "
        "(allocation_no, wallet_account_id, card_id, business_date, total_cents, remaining_cents, "
        "credential_version, payload_sha256, signature, created_at, expires_at) "
        "VALUES ('OFF-MON-1', ?, ?, '2026-07-17', 10000, 2500, 1, ?, 'signature', ?, ?)",
        (wallet_id, card_id, "c" * 64, OLD, "2026-07-17T12:20:00+00:00"),
    )
    batch_id = database.execute_insert(
        "INSERT INTO reconciliation_batches "
        "(channel, business_date, file_sha256, status, record_count, imported_by, imported_at, "
        "reconciled_at) VALUES ('wechat', '2026-07-17', ?, 'reconciled', 1, 'reviewer', ?, ?)",
        ("d" * 64, OLD, OLD),
    )
    database.execute_insert(
        "INSERT INTO reconciliation_results (batch_id, category, created_at) "
        "VALUES (?, 'channel_only', ?)", (batch_id, OLD),
    )
    return database


def test_admin_receives_all_configured_alert_domains(tmp_path, monkeypatch) -> None:
    """管理员应获得交易、对账、设备和离线额度告警。"""
    create_monitoring_database(tmp_path, monkeypatch)

    alerts = MonitoringService.list_alerts(actor_role="admin", now=NOW)

    assert {alert.code for alert in alerts} == {
        "payment_unresolved", "reconciliation_difference", "device_offline",
        "offline_allowance_expiring",
    }
    assert len([alert for alert in alerts if alert.code == "device_offline"]) == 2
    assert alerts[0].severity == "critical"


@pytest.mark.parametrize(
    ("role", "expected_domains"),
    [("finance_reviewer", {"finance"}), ("access_admin", {"access"}),
     ("terminal_admin", {"terminal"})],
)
def test_alerts_are_filtered_by_service_layer_permissions(
    tmp_path, monkeypatch, role, expected_domains
) -> None:
    """各运维角色只能查看自身职责域告警。"""
    create_monitoring_database(tmp_path, monkeypatch)

    alerts = MonitoringService.list_alerts(actor_role=role, now=NOW)

    assert alerts and {alert.domain for alert in alerts} == expected_domains


def test_unauthorized_role_cannot_view_alerts(tmp_path, monkeypatch) -> None:
    """教师等无运维权限角色不得查看告警。"""
    create_monitoring_database(tmp_path, monkeypatch)

    with pytest.raises(PermissionError, match="权限不足"):
        MonitoringService.list_alerts(actor_role="teacher", now=NOW)


def test_recent_heartbeat_and_future_allowance_do_not_alert(tmp_path, monkeypatch) -> None:
    """正常心跳和阈值外额度不得产生误报。"""
    database = create_monitoring_database(tmp_path, monkeypatch)
    database.execute_write("UPDATE access_devices SET last_heartbeat_at = ?", (RECENT,))
    database.execute_write("UPDATE consumption_terminals SET last_heartbeat_at = ?", (RECENT,))
    database.execute_write(
        "UPDATE offline_wallet_allocations SET expires_at = '2026-07-17T13:00:00+00:00'"
    )

    alerts = MonitoringService.list_alerts(actor_role="admin", now=NOW)

    assert not any(alert.code == "device_offline" for alert in alerts)
    assert not any(alert.code.startswith("offline_allowance_") for alert in alerts)


def test_monitoring_is_read_only(tmp_path, monkeypatch) -> None:
    """重复读取告警不得改变任何业务表记录。"""
    database = create_monitoring_database(tmp_path, monkeypatch)
    tables = (
        "payment_orders", "reconciliation_results", "access_devices",
        "consumption_terminals", "offline_wallet_allocations", "audit_logs",
    )
    before = {table: database.get_table_count(table) for table in tables}

    MonitoringService.list_alerts(actor_role="admin", now=NOW)
    MonitoringService.list_alerts(actor_role="admin", now=NOW)

    assert {table: database.get_table_count(table) for table in tables} == before
