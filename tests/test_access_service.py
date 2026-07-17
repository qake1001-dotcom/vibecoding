"""门禁授权、在线判定和签名离线快照测试。"""

import base64
import inspect
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

import core.access_service as access_service_module
import core.card_service as card_service_module
import core.device_service as device_service_module
import core.account_service as account_service_module
import core.ledger_service as ledger_service_module
from core.account_service import AccountService
from core.access_adapter import VirtualAccessController
from core.access_service import AccessService
from core.card_service import CardService
from core.db_manager import DatabaseManager
from core.device_service import DeviceService
from core.ledger_service import LedgerService

UTC8 = timezone(timedelta(hours=8))
MONDAY = datetime(2026, 7, 20, 9, 0, tzinfo=UTC8)


def create_access_environment(tmp_path, monkeypatch, risk_level: str = "normal") -> dict:
    """创建隔离学生、卡片、区域、时段、设备和授权。"""
    database = DatabaseManager(str(tmp_path / f"access-{risk_level}.db"))
    monkeypatch.setattr(access_service_module, "db", database)
    monkeypatch.setattr(card_service_module, "db", database)
    monkeypatch.setattr(device_service_module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES (?, ?, 'active')",
        (f"S-{risk_level}", "门禁测试学生"),
    )
    card_result = CardService.issue_card(
        student_id, f"CARD{risk_level.upper()}001",
        actor_role="card_admin", actor_username="card_operator",
    )
    zone_id = AccessService.create_zone(
        f"ZONE-{risk_level}", f"{risk_level}区域", risk_level,
        actor_role="access_admin", actor_username="access_operator",
    )
    schedule_id = AccessService.create_schedule(
        "工作日白天", 31, "08:00", "18:00",
        actor_role="access_admin", actor_username="access_operator",
    )
    AccessService.grant_permission(
        zone_id=zone_id, schedule_id=schedule_id, student_id=student_id,
        valid_from=MONDAY - timedelta(days=1), valid_until=MONDAY + timedelta(days=30),
        actor_role="access_admin", actor_username="access_operator",
    )
    registration = DeviceService.register_device(
        f"DOOR-{risk_level}", f"{risk_level}门禁", zone_id,
        actor_role="access_admin", actor_username="access_operator",
    )
    return {
        "database": database, "student_id": student_id, "card_id": card_result["card_id"],
        "card_public_id": card_result["card_public_id"], "registration": registration,
    }


def test_online_decision_checks_status_schedule_and_not_finance(tmp_path, monkeypatch) -> None:
    """在线判定应命中有效授权，并拒绝非时段及失效学生。"""
    env = create_access_environment(tmp_path, monkeypatch)

    granted = AccessService.decide_access(
        env["registration"]["device_code"], env["card_public_id"], MONDAY,
        secure_card_authenticated=True,
    )
    outside_schedule = AccessService.decide_access(
        env["registration"]["device_code"], env["card_public_id"],
        MONDAY.replace(hour=20), secure_card_authenticated=True,
    )
    env["database"].execute_write(
        "UPDATE students SET status = 'inactive' WHERE id = ?", (env["student_id"],)
    )
    inactive = AccessService.decide_access(
        env["registration"]["device_code"], env["card_public_id"], MONDAY,
        secure_card_authenticated=True,
    )

    assert granted.allowed
    assert outside_schedule.reason_code == "permission_denied"
    assert inactive.reason_code == "card_or_student_inactive"


def test_wallet_balance_changes_do_not_change_access_decision(tmp_path, monkeypatch) -> None:
    """钱包从有余额消费到零前后，同一有效门禁授权必须保持放行。"""
    env = create_access_environment(tmp_path, monkeypatch)
    monkeypatch.setattr(account_service_module, "db", env["database"])
    monkeypatch.setattr(ledger_service_module, "db", env["database"])
    account = AccountService.open_account(
        env["student_id"], actor_role="finance_operator", actor_username="operator_a"
    )
    LedgerService.post_recharge(
        account["account_id"], 1_000, "ACCESS-FINANCE-RECHARGE",
        actor_role="system", actor_username="payment_service",
    )
    before = AccessService.decide_access(
        env["registration"]["device_code"], env["card_public_id"], MONDAY,
        secure_card_authenticated=True,
    )
    LedgerService.post_consumption(
        account["account_id"], 1_000, "ACCESS-FINANCE-CONSUME",
        actor_role="system", actor_username="consumption_service",
    )
    after = AccessService.decide_access(
        env["registration"]["device_code"], env["card_public_id"], MONDAY,
        secure_card_authenticated=True,
    )

    wallet = AccountService.get_account(account["account_id"], actor_role="finance_operator")
    assert wallet["balance_cents"] == wallet["available_balance_cents"] == 0
    assert before.allowed and after.allowed
    assert before.reason_code == after.reason_code == "granted"


def test_high_risk_zone_requires_secure_auth_online_and_offline(tmp_path, monkeypatch) -> None:
    """高风险区域在线和离线均不得仅凭普通卡标识放行。"""
    env = create_access_environment(tmp_path, monkeypatch, "high")
    registration = env["registration"]

    online = AccessService.decide_access(
        registration["device_code"], env["card_public_id"], MONDAY,
        secure_card_authenticated=False,
    )
    snapshot = AccessService.generate_snapshot(
        registration["device_id"], actor_role="access_admin", actor_username="access_operator"
    )
    controller = VirtualAccessController(
        registration["device_code"], registration["device_id"],
        base64.b64decode(registration["device_key"]),
    )
    controller.install_snapshot(snapshot, datetime.now().astimezone())
    offline_denied = controller.decide(
        env["card_public_id"], datetime.now().astimezone(), secure_card_authenticated=False
    )

    assert online.reason_code == "secure_auth_required"
    assert offline_denied.reason_code == "secure_auth_required"


def test_snapshot_is_device_scoped_versioned_and_tamper_evident(tmp_path, monkeypatch) -> None:
    """快照必须按设备签名、递增版本且篡改后不可安装。"""
    env = create_access_environment(tmp_path, monkeypatch)
    registration = env["registration"]
    first = AccessService.generate_snapshot(
        registration["device_id"], actor_role="access_admin", actor_username="access_operator"
    )
    second = AccessService.generate_snapshot(
        registration["device_id"], actor_role="access_admin", actor_username="access_operator"
    )
    controller = VirtualAccessController(
        registration["device_code"], registration["device_id"],
        base64.b64decode(registration["device_key"]),
    )

    assert second.version == first.version + 1
    with pytest.raises(ValueError, match="摘要"):
        controller.install_snapshot(
            replace(second, payload_json=second.payload_json + " "),
            datetime.now().astimezone(),
        )
    snapshot_statuses = env["database"].execute_query(
        "SELECT version, status FROM access_snapshots ORDER BY version"
    )
    assert snapshot_statuses == [
        {"version": 1, "status": "superseded"}, {"version": 2, "status": "active"}
    ]


def test_snapshot_excludes_lost_cards(tmp_path, monkeypatch) -> None:
    """挂失卡不得进入新生成的离线授权快照。"""
    env = create_access_environment(tmp_path, monkeypatch)
    CardService.change_status(
        env["card_id"], "lost", "测试挂失",
        actor_role="card_admin", actor_username="card_operator",
    )
    snapshot = AccessService.generate_snapshot(
        env["registration"]["device_id"],
        actor_role="access_admin", actor_username="access_operator",
    )

    assert env["card_public_id"] not in snapshot.payload_json


@pytest.mark.parametrize("invalid_status", ["lost", "frozen", "revoked"])
def test_online_access_rejects_invalid_card_statuses(
    tmp_path, monkeypatch, invalid_status: str
) -> None:
    """挂失、冻结和注销卡均不得通过在线门禁判定。"""
    env = create_access_environment(tmp_path, monkeypatch)
    result = CardService.change_status(
        env["card_id"], invalid_status, f"测试{invalid_status}拒绝",
        actor_role="card_admin", actor_username="card_operator",
    )

    decision = AccessService.decide_access(
        env["registration"]["device_code"], env["card_public_id"], MONDAY,
        secure_card_authenticated=True,
    )

    assert result["success"]
    assert not decision.allowed
    assert decision.reason_code == "card_or_student_inactive"


def test_online_access_rejects_expired_permission(tmp_path, monkeypatch) -> None:
    """超过授权有效期后必须拒绝在线通行。"""
    env = create_access_environment(tmp_path, monkeypatch)
    env["database"].execute_write(
        "UPDATE access_permissions SET valid_until = ?",
        ((MONDAY - timedelta(seconds=1)).isoformat(timespec="microseconds"),),
    )

    decision = AccessService.decide_access(
        env["registration"]["device_code"], env["card_public_id"], MONDAY,
        secure_card_authenticated=True,
    )

    assert not decision.allowed
    assert decision.reason_code == "permission_denied"


def test_access_owner_does_not_reference_financial_domains() -> None:
    """门禁判定 owner 不得读取余额、充值、消费、退款或卡务订单。"""
    source = inspect.getsource(access_service_module)
    forbidden = ("account_balance", "wallet", "ledger", "payment", "refund", "card_orders")

    assert all(name not in source for name in forbidden)
