"""服务层角色权限测试。"""

from core.auth_service import (
    PERMISSION_CARD_MANAGE,
    PERMISSION_DATA_TRANSFER,
    PERMISSION_SCORE_WRITE,
    PERMISSION_STUDENT_WRITE,
    PERMISSION_SYSTEM_BACKUP,
    AuthService,
)
from core.score_service import score_service
from core.student_service import student_service
from core.subject_service import subject_service
from core.system_service import system_service


def test_role_permission_matrix() -> None:
    """管理员拥有管理权限，教师只拥有成绩写入权限。"""
    assert AuthService.has_permission("admin", PERMISSION_STUDENT_WRITE)
    assert AuthService.has_permission("admin", PERMISSION_DATA_TRANSFER)
    assert AuthService.has_permission("teacher", PERMISSION_SCORE_WRITE)
    assert not AuthService.has_permission("teacher", PERMISSION_STUDENT_WRITE)
    assert not AuthService.has_permission(None, PERMISSION_SCORE_WRITE)


def test_teacher_cannot_create_student_or_subject() -> None:
    """教师不能维护学籍或科目。"""
    student_result = student_service.add_student(
        "UNAUTHORIZED001",
        "越权测试",
        actor_role="teacher",
        actor_username="test_teacher",
    )
    subject_result = subject_service.add_subject(
        "越权科目", 100, actor_role="teacher", actor_username="test_teacher"
    )

    assert not student_result["success"]
    assert "权限不足" in student_result["error"]
    assert not subject_result["success"]
    assert "权限不足" in subject_result["error"]


def test_anonymous_role_cannot_write_score() -> None:
    """缺少角色时不能录入成绩。"""
    result = score_service.add_score(1, 1, 80, actor_role=None, actor_username=None)

    assert not result["success"]
    assert "权限不足" in result["error"]


def test_teacher_cannot_backup_database() -> None:
    """教师不能触发数据库备份。"""
    try:
        system_service.backup_database(actor_role="teacher")
    except PermissionError as error:
        assert "权限不足" in str(error)
    else:
        raise AssertionError("教师备份操作未被拒绝")


def test_card_admin_only_has_card_management_permission() -> None:
    """发卡管理员具有卡片权限但不具有学籍和备份权限。"""
    assert AuthService.has_permission("card_admin", PERMISSION_CARD_MANAGE)
    assert not AuthService.has_permission("card_admin", PERMISSION_STUDENT_WRITE)
    assert not AuthService.has_permission("card_admin", PERMISSION_SYSTEM_BACKUP)


def test_teacher_cannot_export_full_student_records() -> None:
    """教师不能调用完整学生导出服务。"""
    try:
        student_service.get_students_for_export(actor_role="teacher")
    except PermissionError as error:
        assert "权限不足" in str(error)
    else:
        raise AssertionError("教师完整学生导出未被拒绝")
