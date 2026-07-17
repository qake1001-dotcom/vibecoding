"""校园卡和学生状态变更的原子门禁撤权测试。"""

import core.card_service as card_service_module
import core.student_service as student_service_module
from core.access_service import AccessService
from core.card_service import CardService
from core.db_manager import DatabaseManager
from core.student_service import StudentService


def create_revocation_database(tmp_path, monkeypatch) -> tuple[DatabaseManager, int, int]:
    """创建隔离数据库、活动学生和有效校园卡。"""
    database = DatabaseManager(str(tmp_path / "revocation.db"))
    monkeypatch.setattr(card_service_module, "db", database)
    monkeypatch.setattr(student_service_module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES (?, ?, 'active')",
        ("S-REVOKE-001", "撤权测试学生"),
    )
    card = CardService.issue_card(
        student_id,
        "REVOKE000001",
        actor_role="card_admin",
        actor_username="card_operator",
    )
    assert card["success"]
    return database, student_id, card["card_id"]


def test_card_invalidation_enqueues_high_priority_revocation(tmp_path, monkeypatch) -> None:
    """挂失应与卡片状态一起提交高优先级撤权，解挂不应增加撤权。"""
    database, _, card_id = create_revocation_database(tmp_path, monkeypatch)

    lost = CardService.change_status(
        card_id, "lost", "学生报告遗失",
        actor_role="card_admin", actor_username="card_operator",
    )
    restored = CardService.change_status(
        card_id, "active", "学生找回卡片",
        actor_role="card_admin", actor_username="card_operator",
    )
    events = database.execute_query(
        "SELECT event_type, priority, aggregate_type, aggregate_id, status "
        "FROM integration_outbox ORDER BY id"
    )

    assert lost["success"] and restored["success"]
    assert events == [{
        "event_type": "access.card_revoked",
        "priority": "high",
        "aggregate_type": "card",
        "aggregate_id": str(card_id),
        "status": "pending",
    }]


def test_replacement_enqueues_old_card_revocation(tmp_path, monkeypatch) -> None:
    """补卡事务应为旧卡生成高优先级撤权事件。"""
    database, student_id, old_card_id = create_revocation_database(tmp_path, monkeypatch)

    result = CardService.replace_card(
        student_id, "REVOKE000002", "原卡损坏补办",
        actor_role="card_admin", actor_username="card_operator",
    )
    event = database.execute_query(
        "SELECT aggregate_id, priority, status FROM integration_outbox"
    )

    assert result["success"]
    assert event == [{
        "aggregate_id": str(old_card_id), "priority": "high", "status": "pending"
    }]


def test_student_deactivation_enqueues_revocation_in_same_transaction(tmp_path, monkeypatch) -> None:
    """学生停用、撤权发件箱和审计必须在同一事务提交。"""
    database, student_id, _ = create_revocation_database(tmp_path, monkeypatch)

    result = StudentService.delete_student(
        student_id, actor_role="admin", actor_username="test_admin"
    )
    student = database.execute_query(
        "SELECT status FROM students WHERE id = ?", (student_id,)
    )[0]
    event = database.execute_query(
        "SELECT event_type, priority, aggregate_id FROM integration_outbox"
    )
    audit = database.execute_query(
        "SELECT action FROM audit_logs WHERE entity_type = 'student' AND entity_id = ?",
        (str(student_id),),
    )

    assert result["success"]
    assert student["status"] == "inactive"
    assert event == [{
        "event_type": "access.student_revoked",
        "priority": "high",
        "aggregate_id": str(student_id),
    }]
    assert audit[-1]["action"] == "student.deactivate"


def test_outbox_failure_rolls_back_card_and_student_changes(tmp_path, monkeypatch) -> None:
    """撤权写入失败时不得留下部分状态或审计修改。"""
    database, student_id, card_id = create_revocation_database(tmp_path, monkeypatch)
    audit_count = database.get_table_count("audit_logs")

    def fail_revocation(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("模拟撤权发件箱失败")

    monkeypatch.setattr(AccessService, "enqueue_revocation", fail_revocation)
    card_result = CardService.change_status(
        card_id, "lost", "触发事务回滚",
        actor_role="card_admin", actor_username="card_operator",
    )
    student_result = StudentService.delete_student(
        student_id, actor_role="admin", actor_username="test_admin"
    )

    assert not card_result["success"]
    assert not student_result["success"]
    assert database.execute_query("SELECT status FROM cards WHERE id = ?", (card_id,))[0]["status"] == "active"
    assert database.execute_query("SELECT status FROM students WHERE id = ?", (student_id,))[0]["status"] == "active"
    assert database.get_table_count("integration_outbox") == 0
    assert database.get_table_count("audit_logs") == audit_count
