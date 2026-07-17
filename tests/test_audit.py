"""事务审计日志测试。"""

import sqlite3

from core.audit_service import audit_service
from core.classroom_service import classroom_service
from core.db_manager import db


def test_business_write_and_audit_commit_together() -> None:
    """业务数据和审计记录应在同一事务中提交。"""
    result = classroom_service.add_classroom(
        "审计原子提交班", actor_role="admin", actor_username="test_admin"
    )

    assert result["success"]
    logs = db.execute_query(
        "SELECT * FROM audit_logs WHERE entity_type = ? AND entity_id = ?",
        ("classroom", str(result["classroom_id"])),
    )
    assert len(logs) == 1
    assert logs[0]["actor_username"] == "test_admin"
    assert logs[0]["action"] == "classroom.create"
    assert audit_service.verify_chain()


def test_missing_actor_rejected_without_business_write() -> None:
    """缺少可识别操作者时不得写入业务数据。"""
    result = classroom_service.add_classroom(
        "缺少操作者班", actor_role="admin", actor_username=None
    )

    assert not result["success"]
    assert (
        db.execute_query("SELECT id FROM classrooms WHERE name = ?", ("缺少操作者班",))
        == []
    )


def test_failed_business_write_creates_no_audit_log() -> None:
    """业务约束失败时审计记录也必须回滚。"""
    first = classroom_service.add_classroom(
        "审计失败回滚班", actor_role="admin", actor_username="test_admin"
    )
    before = db.execute_query("SELECT COUNT(*) AS count FROM audit_logs")[0]["count"]
    duplicate = classroom_service.add_classroom(
        "审计失败回滚班", actor_role="admin", actor_username="test_admin"
    )
    after = db.execute_query("SELECT COUNT(*) AS count FROM audit_logs")[0]["count"]

    assert first["success"]
    assert not duplicate["success"]
    assert after == before


def test_tampering_breaks_hash_chain() -> None:
    """任意篡改审计内容都应被哈希链校验发现。"""
    result = classroom_service.add_classroom(
        "审计篡改检测班", actor_role="admin", actor_username="test_admin"
    )
    assert result["success"]
    assert audit_service.verify_chain()

    with sqlite3.connect(db.db_path) as connection:
        connection.execute(
            "UPDATE audit_logs SET action = ? WHERE entity_type = ? AND entity_id = ?",
            ("tampered", "classroom", str(result["classroom_id"])),
        )

    assert not audit_service.verify_chain()
    with sqlite3.connect(db.db_path) as connection:
        connection.execute(
            "UPDATE audit_logs SET action = ? WHERE entity_type = ? AND entity_id = ?",
            ("classroom.create", "classroom", str(result["classroom_id"])),
        )
    assert audit_service.verify_chain()
