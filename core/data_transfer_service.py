"""数据导入导出业务编排服务。"""

import logging
import math
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from typing import Dict, List

import pandas as pd

from core.audit_service import audit_service
from core.auth_service import PERMISSION_DATA_TRANSFER, AuthService
from core.db_manager import db
from models.score import ScoreModel
from models.student import Student
from utils.masking import mask_address, mask_phone
from utils.pdf_exporter import PDFExporter
from utils.validators import Validators

logger = logging.getLogger("data_transfer_service")


class DataTransferService:
    """提供可校验、可回滚且可审计的批量数据传输能力。"""

    FIELD_ALIASES = {
        "学号": "student_no",
        "student_no": "student_no",
        "姓名": "name",
        "name": "name",
        "性别": "gender",
        "gender": "gender",
        "出生日期": "birthday",
        "birthday": "birthday",
        "班级": "class_name",
        "class_name": "class_name",
        "电话": "phone",
        "phone": "phone",
        "家庭住址": "address",
        "address": "address",
    }

    STUDENT_EXPORT_COLUMNS = {
        "student_no": "学号",
        "name": "姓名",
        "gender": "性别",
        "birthday": "出生日期",
        "class_name": "班级",
        "phone": "电话",
        "address": "家庭住址",
    }

    SCORE_FIELD_ALIASES = {
        "学号": "student_no",
        "student_no": "student_no",
        "科目": "subject_name",
        "subject_name": "subject_name",
        "分数": "score",
        "score": "score",
        "考试日期": "exam_date",
        "exam_date": "exam_date",
        "考试名称": "exam_name",
        "exam_name": "exam_name",
        "教师": "teacher",
        "teacher": "teacher",
    }

    @staticmethod
    def preview_student_rows(rows: List[Dict]) -> Dict:
        """规范化并校验学生导入行，不写入数据库。"""
        normalized_rows = []
        seen_student_numbers = set()
        existing_numbers = {
            row["student_no"]
            for row in db.execute_query("SELECT student_no FROM students")
        }

        for index, source_row in enumerate(rows, start=2):
            row = DataTransferService._normalize_student_row(source_row)
            errors = DataTransferService._validate_student_row(row)
            student_no = row["student_no"]
            if student_no in seen_student_numbers:
                errors.append("文件内学号重复")
            elif student_no:
                seen_student_numbers.add(student_no)
            if student_no in existing_numbers:
                errors.append("学号已存在")
            normalized_rows.append(
                {
                    "row_number": index,
                    "data": row,
                    "valid": not errors,
                    "errors": errors,
                }
            )

        return {
            "rows": normalized_rows,
            "total_count": len(normalized_rows),
            "valid_count": sum(item["valid"] for item in normalized_rows),
            "error_count": sum(not item["valid"] for item in normalized_rows),
        }

    @staticmethod
    def import_students(
        rows: List[Dict],
        *,
        mode: str,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """按整批原子或仅有效行模式导入学生。"""
        try:
            AuthService.require_permission(actor_role, PERMISSION_DATA_TRANSFER)
            if mode not in {"atomic", "valid_only"}:
                raise ValueError("导入模式必须为 atomic 或 valid_only")
            audit_service.build_entry(
                actor_username, actor_role, "student.import", "student_import"
            )
        except (PermissionError, ValueError) as error:
            return {"success": False, "error": str(error), "rows": []}

        preview = DataTransferService.preview_student_rows(rows)
        if mode == "atomic" and preview["error_count"]:
            return {
                "success": False,
                "error": "整批导入校验失败，未写入任何数据",
                **preview,
            }

        valid_rows = [item for item in preview["rows"] if item["valid"]]
        try:
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                classrooms = {
                    row["name"]: row["id"]
                    for row in connection.execute(
                        "SELECT id, name FROM classrooms"
                    ).fetchall()
                }
                for item in valid_rows:
                    data = item["data"]
                    class_id = None
                    class_name = data["class_name"]
                    if class_name:
                        class_id = classrooms.get(class_name)
                        if class_id is None:
                            cursor = connection.execute(
                                "INSERT INTO classrooms (name) VALUES (?)",
                                (class_name,),
                            )
                            class_id = cursor.lastrowid
                            classrooms[class_name] = class_id
                            db._insert_audit_log(
                                connection,
                                audit_service.build_entry(
                                    actor_username,
                                    actor_role,
                                    "classroom.create",
                                    "classroom",
                                    {"source": "student.import", "name": class_name},
                                    class_id,
                                ),
                            )

                    cursor = connection.execute(
                        "INSERT INTO students "
                        "(student_no, name, gender, birthday, class_id, phone, address) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            data["student_no"],
                            data["name"],
                            data["gender"] or None,
                            data["birthday"] or None,
                            class_id,
                            data["phone"],
                            data["address"],
                        ),
                    )
                    db._insert_audit_log(
                        connection,
                        audit_service.build_entry(
                            actor_username,
                            actor_role,
                            "student.create",
                            "student",
                            {
                                "source": "student.import",
                                "row_number": item["row_number"],
                                "student_no": data["student_no"],
                            },
                            cursor.lastrowid,
                        ),
                    )
                    item["student_id"] = cursor.lastrowid
        except Exception as error:
            logger.error("批量导入学生失败: %s", error)
            return {"success": False, "error": "批量导入失败，事务已回滚", **preview}

        return {
            "success": True,
            "imported_count": len(valid_rows),
            "skipped_count": preview["error_count"],
            **preview,
        }

    @staticmethod
    def export_students(
        export_format: str,
        *,
        include_sensitive: bool = False,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """生成脱敏学生文件并记录格式、数量和文件摘要审计。"""
        try:
            AuthService.require_permission(actor_role, PERMISSION_DATA_TRANSFER)
            if export_format not in {"xlsx", "csv", "pdf"}:
                raise ValueError("导出格式仅支持 xlsx、csv 或 pdf")
            audit_service.build_entry(
                actor_username, actor_role, "student.export", "student_export"
            )
        except (PermissionError, ValueError) as error:
            return {"success": False, "error": str(error)}

        students = Student.get_all_for_export()
        export_rows = []
        for student in students:
            row = {
                key: student.get(key, "")
                for key in DataTransferService.STUDENT_EXPORT_COLUMNS
            }
            if not include_sensitive:
                row["phone"] = mask_phone(row["phone"])
                row["address"] = mask_address(row["address"])
            export_rows.append(row)

        try:
            content, mime_type = DataTransferService._render_student_export(
                export_rows, export_format
            )
            file_hash = sha256(content).hexdigest()
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                db._insert_audit_log(
                    connection,
                    audit_service.build_entry(
                        actor_username,
                        actor_role,
                        "student.export",
                        "student_export",
                        {
                            "format": export_format,
                            "record_count": len(export_rows),
                            "include_sensitive": include_sensitive,
                            "sha256": file_hash,
                        },
                        file_hash[:16],
                    ),
                )
            return {
                "success": True,
                "content": content,
                "mime_type": mime_type,
                "record_count": len(export_rows),
                "sha256": file_hash,
                "extension": export_format,
            }
        except Exception as error:
            logger.error("学生数据导出失败: %s", error)
            return {"success": False, "error": "学生数据导出失败"}

    @staticmethod
    def preview_score_rows(rows: List[Dict]) -> Dict:
        """规范化并校验成绩导入行，不写入数据库。"""
        students = {
            row["student_no"]: row["id"]
            for row in db.execute_query(
                "SELECT id, student_no FROM students WHERE status = 'active'"
            )
        }
        subjects = {
            row["name"]: row
            for row in db.execute_query("SELECT id, name, full_score FROM subjects")
        }
        existing_keys = {
            (
                row["student_id"],
                row["subject_id"],
                row["exam_name"] or "",
                row["exam_date"] or "",
            )
            for row in db.execute_query(
                "SELECT student_id, subject_id, exam_name, exam_date FROM scores "
                "WHERE status = 'active'"
            )
        }
        seen_keys = set()
        normalized_rows = []
        for index, source_row in enumerate(rows, start=2):
            row = DataTransferService._normalize_score_row(source_row)
            errors = []
            student_id = students.get(row["student_no"])
            subject = subjects.get(row["subject_name"])
            if not row["student_no"]:
                errors.append("学号不能为空")
            elif student_id is None:
                errors.append("有效学生不存在")
            if not row["subject_name"]:
                errors.append("科目不能为空")
            elif subject is None:
                errors.append("科目不存在")
            try:
                score_value = float(row["score"])
                valid, message = Validators.validate_score(score_value)
                if not valid:
                    errors.append(message)
                elif subject and score_value > float(subject["full_score"]):
                    errors.append(f"分数不能超过科目满分 {subject['full_score']}")
            except (TypeError, ValueError):
                score_value = None
                errors.append("分数必须为数字")
            if row["exam_date"]:
                try:
                    datetime.strptime(row["exam_date"], "%Y-%m-%d")
                except ValueError:
                    errors.append("考试日期格式应为 YYYY-MM-DD")

            key = None
            if student_id and subject:
                key = (
                    student_id,
                    subject["id"],
                    row["exam_name"],
                    row["exam_date"],
                )
                if key in existing_keys:
                    errors.append("该考试成绩已存在")
                if key in seen_keys:
                    errors.append("文件内考试成绩重复")
                seen_keys.add(key)
            normalized_rows.append(
                {
                    "row_number": index,
                    "data": row,
                    "student_id": student_id,
                    "subject_id": subject["id"] if subject else None,
                    "score_value": score_value,
                    "valid": not errors,
                    "errors": errors,
                }
            )
        return {
            "rows": normalized_rows,
            "total_count": len(normalized_rows),
            "valid_count": sum(item["valid"] for item in normalized_rows),
            "error_count": sum(not item["valid"] for item in normalized_rows),
        }

    @staticmethod
    def import_scores(
        rows: List[Dict],
        *,
        mode: str,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """按整批原子或仅有效行模式导入成绩。"""
        try:
            AuthService.require_permission(actor_role, PERMISSION_DATA_TRANSFER)
            if mode not in {"atomic", "valid_only"}:
                raise ValueError("导入模式必须为 atomic 或 valid_only")
            audit_service.build_entry(
                actor_username, actor_role, "score.import", "score_import"
            )
        except (PermissionError, ValueError) as error:
            return {"success": False, "error": str(error), "rows": []}

        preview = DataTransferService.preview_score_rows(rows)
        if mode == "atomic" and preview["error_count"]:
            return {
                "success": False,
                "error": "整批导入校验失败，未写入任何数据",
                **preview,
            }
        valid_rows = [item for item in preview["rows"] if item["valid"]]
        try:
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                for item in valid_rows:
                    data = item["data"]
                    cursor = connection.execute(
                        "INSERT INTO scores "
                        "(student_id, subject_id, score, exam_date, exam_name, teacher) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            item["student_id"],
                            item["subject_id"],
                            item["score_value"],
                            data["exam_date"],
                            data["exam_name"],
                            data["teacher"],
                        ),
                    )
                    db._insert_audit_log(
                        connection,
                        audit_service.build_entry(
                            actor_username,
                            actor_role,
                            "score.create",
                            "score",
                            {
                                "source": "score.import",
                                "row_number": item["row_number"],
                                "student_no": data["student_no"],
                                "subject_name": data["subject_name"],
                            },
                            cursor.lastrowid,
                        ),
                    )
        except Exception as error:
            logger.error("批量导入成绩失败: %s", error)
            return {"success": False, "error": "批量导入失败，事务已回滚", **preview}
        return {
            "success": True,
            "imported_count": len(valid_rows),
            "skipped_count": preview["error_count"],
            **preview,
        }

    @staticmethod
    def _render_student_export(rows: List[Dict], export_format: str) -> tuple:
        """将规范化学生行渲染为指定内存文件。"""
        if export_format == "pdf":
            buffer = PDFExporter.export_students_to_pdf(rows, "学生名单")
            return buffer.getvalue(), "application/pdf"

        dataframe = pd.DataFrame(rows).rename(
            columns=DataTransferService.STUDENT_EXPORT_COLUMNS
        )
        buffer = BytesIO()
        if export_format == "xlsx":
            dataframe.to_excel(buffer, index=False, engine="openpyxl")
            mime_type = (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
        else:
            buffer.write(dataframe.to_csv(index=False).encode("utf-8-sig"))
            mime_type = "text/csv"
        return buffer.getvalue(), mime_type

    @staticmethod
    def export_scores(
        class_id: int,
        subject_id: int,
        export_format: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """生成指定班级和科目的有效成绩文件并记录审计。"""
        try:
            AuthService.require_permission(actor_role, PERMISSION_DATA_TRANSFER)
            if export_format not in {"xlsx", "csv", "pdf"}:
                raise ValueError("导出格式仅支持 xlsx、csv 或 pdf")
            if not class_id or not subject_id:
                raise ValueError("班级和科目不能为空")
            audit_service.build_entry(
                actor_username, actor_role, "score.export", "score_export"
            )
        except (PermissionError, ValueError) as error:
            return {"success": False, "error": str(error)}

        scores = ScoreModel.get_by_class(class_id, subject_id)
        try:
            content, mime_type = DataTransferService._render_score_export(
                scores, export_format
            )
            file_hash = sha256(content).hexdigest()
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                db._insert_audit_log(
                    connection,
                    audit_service.build_entry(
                        actor_username,
                        actor_role,
                        "score.export",
                        "score_export",
                        {
                            "class_id": class_id,
                            "subject_id": subject_id,
                            "format": export_format,
                            "record_count": len(scores),
                            "sha256": file_hash,
                        },
                        file_hash[:16],
                    ),
                )
            return {
                "success": True,
                "content": content,
                "mime_type": mime_type,
                "record_count": len(scores),
                "sha256": file_hash,
                "extension": export_format,
            }
        except Exception as error:
            logger.error("成绩数据导出失败: %s", error)
            return {"success": False, "error": "成绩数据导出失败"}

    @staticmethod
    def _render_score_export(rows: List[Dict], export_format: str) -> tuple:
        """将成绩行渲染为指定内存文件。"""
        if export_format == "pdf":
            buffer = PDFExporter.export_scores_to_pdf(rows, "成绩表")
            return buffer.getvalue(), "application/pdf"

        dataframe = pd.DataFrame(rows)
        buffer = BytesIO()
        if export_format == "xlsx":
            dataframe.to_excel(buffer, index=False, engine="openpyxl")
            mime_type = (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
        else:
            buffer.write(dataframe.to_csv(index=False).encode("utf-8-sig"))
            mime_type = "text/csv"
        return buffer.getvalue(), mime_type

    @staticmethod
    def _normalize_student_row(source_row: Dict) -> Dict:
        """将中英文表头和空值转换为统一学生字段。"""
        normalized = {
            "student_no": "",
            "name": "",
            "gender": "",
            "birthday": "",
            "class_name": "",
            "phone": "",
            "address": "",
        }
        for source_key, value in source_row.items():
            target_key = DataTransferService.FIELD_ALIASES.get(str(source_key).strip())
            if target_key:
                normalized[target_key] = DataTransferService._clean_value(value)
        return normalized

    @staticmethod
    def _normalize_score_row(source_row: Dict) -> Dict:
        """将中英文表头和空值转换为统一成绩字段。"""
        normalized = {
            "student_no": "",
            "subject_name": "",
            "score": "",
            "exam_date": "",
            "exam_name": "",
            "teacher": "",
        }
        for source_key, value in source_row.items():
            target_key = DataTransferService.SCORE_FIELD_ALIASES.get(
                str(source_key).strip()
            )
            if target_key:
                normalized[target_key] = DataTransferService._clean_value(value)
        return normalized

    @staticmethod
    def _clean_value(value) -> str:
        """将 pandas 空值和普通单元格安全转换为文本。"""
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return ""
        if hasattr(value, "strftime") and not isinstance(value, str):
            return value.strftime("%Y-%m-%d")
        return str(value).strip()

    @staticmethod
    def _validate_student_row(row: Dict) -> List[str]:
        """返回单行学生数据的全部校验错误。"""
        errors = []
        validators = [
            Validators.validate_student_no(row["student_no"]),
            Validators.validate_name(row["name"]),
            Validators.validate_gender(row["gender"]),
        ]
        if row["birthday"]:
            validators.append(Validators.validate_birthday(row["birthday"]))
        if row["phone"]:
            validators.append(Validators.validate_phone(row["phone"]))
        for valid, message in validators:
            if not valid:
                errors.append(message)
        return errors


data_transfer_service = DataTransferService()
