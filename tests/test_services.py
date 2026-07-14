import sys

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))

from core.classroom_service import classroom_service
from core.score_service import score_service
from core.student_service import student_service


class TestStudentService:
    def test_add_and_delete(self):
        result = student_service.add_student(
            'SVCTEST001', '服务测试', '男', '2008-01-01', '服务测试班'
        )
        assert result['success'], result.get('error', '')
        sid = result['student_id']
        del_result = student_service.delete_student(sid)
        assert del_result['success']

    def test_validation_empty_no(self):
        result = student_service.add_student('', '张三')
        assert not result['success']

    def test_validation_empty_name(self):
        result = student_service.add_student('TEST001', '')
        assert not result['success']

    def test_get_students(self):
        result = student_service.get_students(page=1)
        assert 'students' in result
        assert 'total' in result


class TestClassroomService:
    def test_add_and_delete(self):
        result = classroom_service.add_classroom('测试班级X')
        assert result['success']
        cid = result['classroom_id']
        del_result = classroom_service.delete_classroom(cid)
        assert del_result['success']

    def test_get_all(self):
        classes = classroom_service.get_all_classrooms()
        assert isinstance(classes, list)


class TestScoreService:
    def test_add_invalid_score(self):
        result = score_service.add_score(1, 1, -5)
        assert not result['success']
