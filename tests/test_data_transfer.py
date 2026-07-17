"""数据导入导出服务测试。"""

import io

import pandas as pd

from core.audit_service import audit_service
from core.data_transfer_service import data_transfer_service
from core.db_manager import db
from utils.csv_handler import CSVHandler


def test_atomic_import_rejects_entire_batch() -> None:
    """整批模式存在错误行时不得写入任何学生。"""
    result = data_transfer_service.import_students(
        [
            {"学号": "IMPORT001", "姓名": "有效学生", "性别": "男"},
            {"学号": "", "姓名": "无效学生"},
        ],
        mode="atomic",
        actor_role="admin",
        actor_username="test_admin",
    )

    assert not result["success"]
    assert result["error_count"] == 1
    assert (
        db.execute_query("SELECT id FROM students WHERE student_no = ?", ("IMPORT001",))
        == []
    )


def test_valid_only_import_writes_valid_rows_and_audit() -> None:
    """仅有效行模式应跳过错误行并写入连续审计。"""
    result = data_transfer_service.import_students(
        [
            {
                "学号": "IMPORT002",
                "姓名": "导入学生",
                "性别": "女",
                "班级": "导入测试班",
            },
            {"学号": "", "姓名": "无效学生"},
        ],
        mode="valid_only",
        actor_role="admin",
        actor_username="test_admin",
    )

    assert result["success"]
    assert result["imported_count"] == 1
    assert result["skipped_count"] == 1
    assert db.execute_query(
        "SELECT id FROM students WHERE student_no = ?", ("IMPORT002",)
    )
    actions = db.execute_query(
        "SELECT action FROM audit_logs WHERE actor_username = ? ORDER BY id",
        ("test_admin",),
    )
    assert {row["action"] for row in actions} >= {
        "classroom.create",
        "student.create",
    }
    assert audit_service.verify_chain()


def test_import_rejects_duplicate_student_numbers() -> None:
    """文件内重复学号必须报告对应错误行。"""
    preview = data_transfer_service.preview_student_rows(
        [
            {"学号": "IMPORT003", "姓名": "学生甲"},
            {"学号": "IMPORT003", "姓名": "学生乙"},
        ]
    )

    assert preview["valid_count"] == 1
    assert preview["error_count"] == 1
    assert "文件内学号重复" in preview["rows"][1]["errors"]


def test_import_requires_identified_admin() -> None:
    """缺少操作者身份或权限时不得导入。"""
    result = data_transfer_service.import_students(
        [{"学号": "IMPORT004", "姓名": "无权限"}],
        mode="atomic",
        actor_role="admin",
        actor_username=None,
    )

    assert not result["success"]
    assert (
        db.execute_query("SELECT id FROM students WHERE student_no = ?", ("IMPORT004",))
        == []
    )


def test_student_export_defaults_to_masked_and_audited() -> None:
    """学生导出默认脱敏，并保存文件摘要审计。"""
    db.execute_insert(
        "INSERT INTO students (student_no, name, phone, address) VALUES (?, ?, ?, ?)",
        ("EXPORT001", "导出学生", "13800138000", "北京市海淀区测试路"),
    )

    result = data_transfer_service.export_students(
        "xlsx", actor_role="admin", actor_username="test_admin"
    )

    assert result["success"]
    dataframe = pd.read_excel(io.BytesIO(result["content"]))
    exported = dataframe[dataframe["学号"] == "EXPORT001"].iloc[0]
    assert exported["电话"] == "138****8000"
    assert exported["家庭住址"] == "北京市***"
    audit = db.execute_query(
        "SELECT details_json FROM audit_logs WHERE action = ? ORDER BY id DESC LIMIT 1",
        ("student.export",),
    )[0]
    assert result["sha256"] in audit["details_json"]
    assert audit_service.verify_chain()


def test_student_export_supports_csv_pdf_and_explicit_sensitive_data() -> None:
    """管理员明确选择时可导出原值，且 CSV、PDF 均可生成。"""
    csv_result = data_transfer_service.export_students(
        "csv",
        include_sensitive=True,
        actor_role="admin",
        actor_username="test_admin",
    )
    pdf_result = data_transfer_service.export_students(
        "pdf", actor_role="admin", actor_username="test_admin"
    )

    assert csv_result["success"]
    assert "13800138000" in csv_result["content"].decode("utf-8-sig")
    assert pdf_result["success"]
    assert pdf_result["content"].startswith(b"%PDF")


def test_teacher_cannot_export_students() -> None:
    """教师无论是否请求敏感字段都不能导出学生文件。"""
    result = data_transfer_service.export_students(
        "csv",
        include_sensitive=True,
        actor_role="teacher",
        actor_username="test_teacher",
    )

    assert not result["success"]


def test_score_export_supports_all_formats_and_audit() -> None:
    """成绩导出应支持三种格式并记录筛选条件和摘要。"""
    class_id = db.execute_insert(
        "INSERT INTO classrooms (name) VALUES (?)", ("成绩导出班",)
    )
    student_id = db.execute_insert(
        "INSERT INTO students (student_no, name, class_id) VALUES (?, ?, ?)",
        ("SCOREEXPORT001", "成绩导出学生", class_id),
    )
    subject_id = db.execute_insert(
        "INSERT INTO subjects (name, full_score) VALUES (?, ?)",
        ("成绩导出科目", 100),
    )
    db.execute_insert(
        "INSERT INTO scores (student_id, subject_id, score, exam_name) "
        "VALUES (?, ?, ?, ?)",
        (student_id, subject_id, 86, "期末"),
    )

    xlsx_result = data_transfer_service.export_scores(
        class_id,
        subject_id,
        "xlsx",
        actor_role="admin",
        actor_username="test_admin",
    )
    csv_result = data_transfer_service.export_scores(
        class_id,
        subject_id,
        "csv",
        actor_role="admin",
        actor_username="test_admin",
    )
    pdf_result = data_transfer_service.export_scores(
        class_id,
        subject_id,
        "pdf",
        actor_role="admin",
        actor_username="test_admin",
    )

    assert xlsx_result["success"] and xlsx_result["record_count"] == 1
    assert pd.read_excel(io.BytesIO(xlsx_result["content"])).iloc[0]["score"] == 86
    assert csv_result["success"] and "86.0" in csv_result["content"].decode("utf-8-sig")
    assert pdf_result["success"] and pdf_result["content"].startswith(b"%PDF")
    audit = db.execute_query(
        "SELECT details_json FROM audit_logs WHERE action = ? ORDER BY id DESC LIMIT 1",
        ("score.export",),
    )[0]
    assert str(class_id) in audit["details_json"]
    assert str(subject_id) in audit["details_json"]
    assert audit_service.verify_chain()


def test_csv_buffer_supports_common_chinese_encoding() -> None:
    """上传 CSV 应能识别常见 GB18030 中文编码。"""
    buffer = io.BytesIO("学号,姓名\nENCODING001,编码学生\n".encode("gb18030"))

    dataframe = CSVHandler.import_csv_from_buffer(buffer)

    assert dataframe.iloc[0]["学号"] == "ENCODING001"
    assert dataframe.iloc[0]["姓名"] == "编码学生"


def test_score_import_atomic_and_valid_only_modes() -> None:
    """成绩导入应支持整批回滚和仅有效行写入。"""
    class_id = db.execute_insert(
        "INSERT INTO classrooms (name) VALUES (?)", ("成绩导入班",)
    )
    student_id = db.execute_insert(
        "INSERT INTO students (student_no, name, class_id) VALUES (?, ?, ?)",
        ("SCOREIMPORT001", "成绩导入学生", class_id),
    )
    db.execute_insert(
        "INSERT INTO subjects (name, full_score) VALUES (?, ?)",
        ("成绩导入科目", 100),
    )
    rows = [
        {
            "学号": "SCOREIMPORT001",
            "科目": "成绩导入科目",
            "分数": 89,
            "考试日期": "2026-06-20",
            "考试名称": "期末",
            "教师": "测试教师",
        },
        {"学号": "不存在学号", "科目": "成绩导入科目", "分数": 150},
    ]

    atomic_result = data_transfer_service.import_scores(
        rows,
        mode="atomic",
        actor_role="admin",
        actor_username="test_admin",
    )
    assert not atomic_result["success"]
    assert (
        db.execute_query(
            "SELECT id FROM scores WHERE student_id = ? AND exam_name = ?",
            (student_id, "期末"),
        )
        == []
    )

    partial_result = data_transfer_service.import_scores(
        rows,
        mode="valid_only",
        actor_role="admin",
        actor_username="test_admin",
    )
    assert partial_result["success"]
    assert partial_result["imported_count"] == 1
    assert partial_result["skipped_count"] == 1
    stored = db.execute_query(
        "SELECT score, exam_date, exam_name, teacher FROM scores "
        "WHERE student_id = ? AND exam_name = ?",
        (student_id, "期末"),
    )[0]
    assert stored == {
        "score": 89.0,
        "exam_date": "2026-06-20",
        "exam_name": "期末",
        "teacher": "测试教师",
    }
    assert audit_service.verify_chain()


def test_score_import_reports_duplicate_and_relation_errors() -> None:
    """成绩预览应定位文件重复、学生和科目关联错误。"""
    preview = data_transfer_service.preview_score_rows(
        [
            {"学号": "UNKNOWN001", "科目": "未知科目", "分数": "错误"},
            {"学号": "UNKNOWN001", "科目": "未知科目", "分数": 80},
        ]
    )

    assert preview["error_count"] == 2
    assert "有效学生不存在" in preview["rows"][0]["errors"]
    assert "科目不存在" in preview["rows"][0]["errors"]
    assert "分数必须为数字" in preview["rows"][0]["errors"]
