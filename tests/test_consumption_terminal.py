"""虚拟消费终端身份、独立密钥、轮换和吊销测试。"""

import base64

import pytest

import config
import core.consumption_terminal_service as terminal_module
from core.consumption_terminal_service import ConsumptionTerminalService
from core.db_manager import DatabaseManager


def test_terminal_registration_derives_distinct_keys_and_requires_permission(
    tmp_path, monkeypatch
) -> None:
    """每台终端应获得不同派生密钥，且未授权角色不能注册。"""
    database = DatabaseManager(str(tmp_path / "terminal.db"))
    monkeypatch.setattr(terminal_module, "db", database)

    with pytest.raises(PermissionError):
        ConsumptionTerminalService.register(
            "TERM-001", "第一食堂", actor_role="viewer", actor_username="viewer_a"
        )
    first = ConsumptionTerminalService.register(
        "TERM-001", "第一食堂", actor_role="terminal_admin", actor_username="terminal_a"
    )
    second = ConsumptionTerminalService.register(
        "TERM-002", "第二食堂", actor_role="admin", actor_username="admin"
    )

    first_key = base64.b64decode(first["terminal_key"])
    second_key = base64.b64decode(second["terminal_key"])
    assert len(first_key) == len(second_key) == 32
    assert first_key != second_key
    assert first_key != base64.b64decode(config.DEVICE_MASTER_KEY)


def test_terminal_key_rotation_and_revocation_are_audited(tmp_path, monkeypatch) -> None:
    """轮换应产生新版本密钥，吊销后终端不再允许继续轮换。"""
    database = DatabaseManager(str(tmp_path / "terminal-lifecycle.db"))
    monkeypatch.setattr(terminal_module, "db", database)
    terminal = ConsumptionTerminalService.register(
        "TERM-003", "校内超市", actor_role="terminal_admin", actor_username="terminal_a"
    )
    rotated = ConsumptionTerminalService.rotate_key(
        terminal["terminal_id"], actor_role="terminal_admin", actor_username="terminal_a"
    )
    ConsumptionTerminalService.revoke(
        terminal["terminal_id"], actor_role="terminal_admin", actor_username="terminal_a"
    )

    assert rotated["key_version"] == 2
    assert rotated["terminal_key"] != terminal["terminal_key"]
    assert ConsumptionTerminalService.list_terminals(actor_role="terminal_admin")[0]["status"] == "revoked"
    with pytest.raises(ValueError):
        ConsumptionTerminalService.rotate_key(
            terminal["terminal_id"], actor_role="terminal_admin", actor_username="terminal_a"
        )
    assert database.execute_query(
        "SELECT action FROM audit_logs WHERE entity_type = 'consumption_terminal' ORDER BY id"
    ) == [
        {"action": "terminal.register"},
        {"action": "terminal.key_rotate"},
        {"action": "terminal.revoke"},
    ]
