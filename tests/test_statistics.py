"""统计服务数据库一致性测试。"""

from core.db_manager import db
from core.overview_service import overview_service
from core.statistics_service import statistics_service
from models.classroom import ClassroomModel


def test_statistics_exclude_inactive_students_and_revoked_scores() -> None:
    """当前教学统计不得包含停用学生和撤销成绩。"""
    class_id = db.execute_insert(
        "INSERT INTO classrooms (name) VALUES (?)", ("统计口径班",)
    )
    subject_id = db.execute_insert(
        "INSERT INTO subjects (name, full_score) VALUES (?, ?)", ("统计口径科目", 100)
    )
    active_student_id = db.execute_insert(
        "INSERT INTO students (student_no, name, class_id) VALUES (?, ?, ?)",
        ("STATACTIVE001", "活动学生", class_id),
    )
    inactive_student_id = db.execute_insert(
        "INSERT INTO students (student_no, name, class_id, status) VALUES (?, ?, ?, ?)",
        ("STATINACTIVE001", "停用学生", class_id, "inactive"),
    )
    db.execute_insert(
        "INSERT INTO scores (student_id, subject_id, score) VALUES (?, ?, ?)",
        (active_student_id, subject_id, 80),
    )
    db.execute_insert(
        "INSERT INTO scores (student_id, subject_id, score, status) VALUES (?, ?, ?, ?)",
        (active_student_id, subject_id, 99.5, "revoked"),
    )
    db.execute_insert(
        "INSERT INTO scores (student_id, subject_id, score) VALUES (?, ?, ?)",
        (inactive_student_id, subject_id, 59.5),
    )

    subject_rows = statistics_service.get_subject_averages()
    subject_stat = next(
        row for row in subject_rows if row["subject_name"] == "统计口径科目"
    )
    classroom = ClassroomModel.get_by_id(class_id)
    counts = overview_service.get_counts()

    assert subject_stat["avg_score"] == 80.0
    assert subject_stat["record_count"] == 1
    assert subject_stat["pass_rate"] == 100.0
    assert statistics_service.get_score_values().count(80.0) == 1
    assert 99.5 not in statistics_service.get_score_values()
    assert 59.5 not in statistics_service.get_score_values()
    assert classroom["student_count"] == 1
    assert (
        counts["students"]
        == db.execute_query(
            "SELECT COUNT(*) AS count FROM students WHERE status = 'active'"
        )[0]["count"]
    )
    assert (
        counts["scores"]
        == db.execute_query(
            "SELECT COUNT(*) AS count FROM scores s "
            "JOIN students st ON st.id = s.student_id "
            "WHERE s.status = 'active' AND st.status = 'active'"
        )[0]["count"]
    )


def test_student_profile_statistics_match_database() -> None:
    """学生结构和缺失字段统计应与数据库独立查询一致。"""
    profile = statistics_service.get_student_profile_statistics()

    assert (
        sum(row["count"] for row in profile["gender"])
        == db.execute_query(
            "SELECT COUNT(*) AS count FROM students WHERE status = 'active'"
        )[0]["count"]
    )
    assert sum(row["count"] for row in profile["status"]) == db.get_table_count(
        "students"
    )
    assert (
        profile["quality"]["missing_class"]
        == db.execute_query(
            "SELECT COUNT(*) AS count FROM students "
            "WHERE status = 'active' AND class_id IS NULL"
        )[0]["count"]
    )
