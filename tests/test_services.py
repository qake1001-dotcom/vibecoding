import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent))

from core.classroom_service import classroom_service
from core.db_manager import db
from core.score_service import score_service
from core.student_service import student_service


class TestStudentService:
    def test_add_and_delete(self):
        classroom_result = classroom_service.add_classroom(
            "服务测试班", actor_role="admin", actor_username="test_admin"
        )
        assert classroom_result["success"]
        result = student_service.add_student(
            "SVCTEST001",
            "服务测试",
            "男",
            "2008-01-01",
            classroom_result["classroom_id"],
            actor_role="admin",
            actor_username="test_admin",
        )
        assert result["success"], result.get("error", "")
        sid = result["student_id"]
        del_result = student_service.delete_student(
            sid, actor_role="admin", actor_username="test_admin"
        )
        assert del_result["success"]
        classroom_service.delete_classroom(
            classroom_result["classroom_id"],
            actor_role="admin",
            actor_username="test_admin",
        )

    def test_rejects_missing_classroom(self):
        result = student_service.add_student(
            "SVCTEST002",
            "无效班级测试",
            class_id=999999,
            actor_role="admin",
            actor_username="test_admin",
        )

        assert not result["success"]
        assert "班级不存在" in result["error"]

    def test_validation_empty_no(self):
        result = student_service.add_student(
            "", "张三", actor_role="admin", actor_username="test_admin"
        )
        assert not result["success"]

    def test_validation_empty_name(self):
        result = student_service.add_student(
            "TEST001", "", actor_role="admin", actor_username="test_admin"
        )
        assert not result["success"]

    def test_get_students(self):
        result = student_service.get_students(page=1, actor_role="teacher")
        assert "students" in result
        assert "total" in result

    def test_teacher_sees_masked_contact_information(self):
        created = student_service.add_student(
            "MASKTEST001",
            "脱敏测试",
            phone="13800138000",
            address="测试省测试市测试县",
            actor_role="admin",
            actor_username="test_admin",
        )
        assert created["success"]

        teacher_view = student_service.get_student_by_id(
            created["student_id"], actor_role="teacher"
        )
        admin_view = student_service.get_student_by_id(
            created["student_id"], actor_role="admin"
        )

        assert teacher_view["phone"] == "138****8000"
        assert teacher_view["address"] == "测试省***"
        assert admin_view["phone"] == "13800138000"
        assert admin_view["address"] == "测试省测试市测试县"
        student_service.delete_student(
            created["student_id"], actor_role="admin", actor_username="test_admin"
        )

    def test_delete_student_keeps_inactive_history(self):
        created = student_service.add_student(
            "INACTIVETEST001",
            "停用测试",
            actor_role="admin",
            actor_username="test_admin",
        )
        assert created["success"]

        deleted = student_service.delete_student(
            created["student_id"], actor_role="admin", actor_username="test_admin"
        )
        stored = student_service.get_student_by_id(
            created["student_id"], actor_role="admin"
        )
        active_students = student_service.search_students(
            "INACTIVETEST001", actor_role="admin"
        )

        assert deleted["success"]
        assert stored["status"] == "inactive"
        assert stored["deactivated_at"]
        assert active_students == []
        db.execute_write("DELETE FROM students WHERE id = ?", (created["student_id"],))


class TestClassroomService:
    def test_add_and_delete(self):
        result = classroom_service.add_classroom(
            "测试班级X", actor_role="admin", actor_username="test_admin"
        )
        assert result["success"]
        cid = result["classroom_id"]
        del_result = classroom_service.delete_classroom(
            cid, actor_role="admin", actor_username="test_admin"
        )
        assert del_result["success"]

    def test_get_all(self):
        classes = classroom_service.get_all_classrooms()
        assert isinstance(classes, list)


class TestScoreService:
    def test_add_invalid_score(self):
        result = score_service.add_score(
            1, 1, -5, actor_role="teacher", actor_username="test_teacher"
        )
        assert not result["success"]

    def test_get_scores_by_student_filters_subject(self):
        student_result = student_service.add_student(
            "SCOREFILTER001",
            "科目筛选测试",
            actor_role="admin",
            actor_username="test_admin",
        )
        assert student_result["success"]
        student_id = student_result["student_id"]
        first_subject_id = db.execute_insert(
            "INSERT INTO subjects (name, full_score) VALUES (?, ?)",
            ("筛选科目甲", 100),
        )
        second_subject_id = db.execute_insert(
            "INSERT INTO subjects (name, full_score) VALUES (?, ?)",
            ("筛选科目乙", 100),
        )
        score_service.add_score(
            student_id,
            first_subject_id,
            80,
            actor_role="teacher",
            actor_username="test_teacher",
        )
        score_service.add_score(
            student_id,
            second_subject_id,
            90,
            actor_role="teacher",
            actor_username="test_teacher",
        )

        scores = score_service.get_scores_by_student(student_id, second_subject_id)

        assert len(scores) == 1
        assert scores[0]["subject_id"] == second_subject_id
        student_service.delete_student(
            student_id, actor_role="admin", actor_username="test_admin"
        )
        db.execute_write(
            "DELETE FROM subjects WHERE id IN (?, ?)",
            (first_subject_id, second_subject_id),
        )

    def test_score_full_score_duplicate_update_and_revoke(self):
        student = student_service.add_student(
            "SCORELIFECYCLE001",
            "成绩生命周期",
            actor_role="admin",
            actor_username="test_admin",
        )
        subject_id = db.execute_insert(
            "INSERT INTO subjects (name, full_score) VALUES (?, ?)",
            ("生命周期科目", 100),
        )

        over_limit = score_service.add_score(
            student["student_id"],
            subject_id,
            101,
            actor_role="teacher",
            actor_username="test_teacher",
        )
        created = score_service.add_score(
            student["student_id"],
            subject_id,
            80,
            actor_role="teacher",
            actor_username="test_teacher",
        )
        duplicate = score_service.add_score(
            student["student_id"],
            subject_id,
            85,
            actor_role="teacher",
            actor_username="test_teacher",
        )
        updated = score_service.update_score(
            created["score_id"],
            score=90,
            actor_role="teacher",
            actor_username="test_teacher",
        )
        missing_reason = score_service.revoke_score(
            created["score_id"], "", actor_role="teacher", actor_username="test_teacher"
        )
        revoked = score_service.revoke_score(
            created["score_id"],
            "录入对象错误",
            actor_role="teacher",
            actor_username="test_teacher",
        )
        stored = db.execute_query(
            "SELECT status, score, revoke_reason FROM scores WHERE id = ?",
            (created["score_id"],),
        )[0]

        assert not over_limit["success"]
        assert created["success"]
        assert not duplicate["success"]
        assert updated["success"]
        assert not missing_reason["success"]
        assert revoked["success"]
        assert stored == {
            "status": "revoked",
            "score": 90.0,
            "revoke_reason": "录入对象错误",
        }
        assert score_service.get_scores_by_student(student["student_id"]) == []
        db.execute_write("DELETE FROM students WHERE id = ?", (student["student_id"],))
        db.execute_write("DELETE FROM subjects WHERE id = ?", (subject_id,))
