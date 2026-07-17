# core/student_service.py — 学生业务逻辑层

"""
学生业务逻辑。
提供学生信息的增删改查、搜索、分页等高级操作。
常规数据库操作通过模型执行；跨领域停用事务由服务层统一编排。
"""

import logging
from datetime import datetime
from typing import Dict, List, Optional

from core.auth_service import (
    PERMISSION_DATA_TRANSFER,
    PERMISSION_STUDENT_WRITE,
    AuthService,
)
from core.audit_service import audit_service
from core.access_service import AccessService
from core.db_manager import db
from models.classroom import ClassroomModel
from models.student import Student
from utils.masking import mask_address, mask_phone
from utils.validators import Validators

logger = logging.getLogger("student_service")


class StudentService:
    """学生业务服务。"""

    @staticmethod
    def add_student(
        student_no: str,
        name: str,
        gender: str = "",
        birthday: str = "",
        class_id: Optional[int] = None,
        phone: str = "",
        address: str = "",
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """
        添加学生（含完整校验）。

        Args:
            student_no: 学号
            name: 姓名
            gender: 性别
            birthday: 出生日期
            class_id: 班级 ID
            phone: 电话
            address: 地址

        Returns:
            {"success": True, "student_id": 1} 或 {"success": False, "error": "..."}
        """
        try:
            AuthService.require_permission(actor_role, PERMISSION_STUDENT_WRITE)
            audit = audit_service.build_entry(
                actor_username,
                actor_role,
                "student.create",
                "student",
                {"student_no": student_no.strip()},
            )
        except PermissionError as error:
            return {"success": False, "error": str(error)}

        # 校验所有字段
        errors = []
        ok, msg = Validators.validate_student_no(student_no)
        if not ok:
            errors.append(msg)
        ok, msg = Validators.validate_name(name)
        if not ok:
            errors.append(msg)
        ok, msg = Validators.validate_gender(gender)
        if not ok:
            errors.append(msg)
        if birthday:
            ok, msg = Validators.validate_birthday(birthday)
            if not ok:
                errors.append(msg)
        if phone:
            ok, msg = Validators.validate_phone(phone)
            if not ok:
                errors.append(msg)

        if errors:
            logger.warning("学生添加校验失败: %s", errors)
            return {"success": False, "error": "; ".join(errors)}

        if class_id is not None and not ClassroomModel.get_by_id(class_id):
            return {"success": False, "error": "所选班级不存在，请刷新后重试"}

        # 插入
        try:
            sid = Student.create(
                student_no=student_no.strip(),
                name=name.strip(),
                gender=gender or None,
                birthday=birthday or None,
                class_id=class_id,
                phone=phone.strip(),
                address=address.strip(),
                audit=audit,
            )
            logger.info("学生添加成功: %s (ID=%s)", name, sid)
            return {"success": True, "student_id": sid}
        except Exception as e:
            logger.error("学生添加数据库错误: %s", e)
            return {"success": False, "error": str(e)}

    @staticmethod
    def update_student(
        student_id: int,
        *,
        actor_role: str | None,
        actor_username: str | None,
        **kwargs,
    ) -> Dict:
        """
        更新学生信息。

        Returns:
            {"success": True} 或 {"success": False, "error": "..."}
        """
        try:
            AuthService.require_permission(actor_role, PERMISSION_STUDENT_WRITE)
            existing = Student.get_by_id(student_id)
            if not existing or existing.get("status") != "active":
                return {"success": False, "error": "有效学生记录不存在"}

            if "name" in kwargs:
                valid, message = Validators.validate_name(kwargs["name"])
                if not valid:
                    return {"success": False, "error": message}
                kwargs["name"] = kwargs["name"].strip()
            if "gender" in kwargs:
                valid, message = Validators.validate_gender(kwargs["gender"])
                if not valid:
                    return {"success": False, "error": message}
                kwargs["gender"] = kwargs["gender"] or None
            if "birthday" in kwargs and kwargs["birthday"]:
                valid, message = Validators.validate_birthday(kwargs["birthday"])
                if not valid:
                    return {"success": False, "error": message}
            if "phone" in kwargs:
                valid, message = Validators.validate_phone(kwargs["phone"])
                if not valid:
                    return {"success": False, "error": message}
                kwargs["phone"] = kwargs["phone"].strip()
            if "address" in kwargs:
                kwargs["address"] = kwargs["address"].strip()
            if kwargs.get("class_id") is not None and not ClassroomModel.get_by_id(
                kwargs["class_id"]
            ):
                return {"success": False, "error": "所选班级不存在"}

            audit = audit_service.build_entry(
                actor_username,
                actor_role,
                "student.update",
                "student",
                {"fields": sorted(kwargs)},
                student_id,
            )
            ok = Student.update(student_id, audit=audit, **kwargs)
            return {"success": ok, "error": "" if ok else "学生信息没有发生变化"}
        except Exception as e:
            logger.error("更新学生失败: %s", e)
            return {"success": False, "error": str(e)}

    @staticmethod
    def delete_student(
        student_id: int, *, actor_role: str | None, actor_username: str | None
    ) -> Dict:
        """
        删除学生。

        Returns:
            {"success": True} 或 {"success": False, "error": "..."}
        """
        try:
            AuthService.require_permission(actor_role, PERMISSION_STUDENT_WRITE)
            audit = audit_service.build_entry(
                actor_username,
                actor_role,
                "student.deactivate",
                "student",
                entity_id=student_id,
            )
            now = datetime.now().astimezone().isoformat(timespec="microseconds")
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                updated = connection.execute(
                    "UPDATE students SET status = 'inactive', deactivated_at = ?, updated_at = ? "
                    "WHERE id = ? AND status = 'active'",
                    (now, now, student_id),
                ).rowcount
                if updated:
                    AccessService.enqueue_revocation(
                        connection,
                        "student",
                        student_id,
                        "student_inactive",
                        now,
                    )
                    db._insert_audit_log(connection, audit)
            ok = updated == 1
            return {"success": ok, "error": "" if ok else "有效学生记录不存在"}
        except Exception as e:
            logger.error("停用学生失败: %s", e)
            return {"success": False, "error": str(e)}

    @staticmethod
    def get_students(
        page: int = 1,
        page_size: int = None,
        search: str = "",
        class_id: int = None,
        actor_role: str | None = None,
    ) -> Dict:
        """
        分页查询学生列表。

        Returns:
            {"students": [...], "total": int, "page": int, "page_size": int, "total_pages": int}
        """
        result = Student.get_all(
            page=page, page_size=page_size, search=search, class_id=class_id
        )
        if actor_role != "admin":
            result["students"] = [
                StudentService._mask_sensitive_fields(student)
                for student in result["students"]
            ]
        return result

    @staticmethod
    def get_student_by_id(
        student_id: int, actor_role: str | None = None
    ) -> Optional[Dict]:
        """根据 ID 获取学生详情。"""
        student = Student.get_by_id(student_id)
        if student and actor_role != "admin":
            return StudentService._mask_sensitive_fields(student)
        return student

    @staticmethod
    def get_students_by_class(class_id: int) -> List[Dict]:
        """获取指定班级的全部学生。"""
        return Student.get_by_class(class_id)

    @staticmethod
    def get_students_for_export(*, actor_role: str | None) -> List[Dict]:
        """获取包含班级名称的全部学生导出数据。"""
        AuthService.require_permission(actor_role, PERMISSION_DATA_TRANSFER)
        return Student.get_all_for_export()

    @staticmethod
    def search_students(keyword: str, actor_role: str | None = None) -> List[Dict]:
        """搜索学生（学号或姓名）。"""
        students = Student.search(keyword)
        if actor_role == "admin":
            return students
        return [StudentService._mask_sensitive_fields(student) for student in students]

    @staticmethod
    def _mask_sensitive_fields(student: Dict) -> Dict:
        """返回手机号和地址已脱敏的学生副本。"""
        masked_student = dict(student)
        masked_student["phone"] = mask_phone(student.get("phone"))
        masked_student["address"] = mask_address(student.get("address"))
        return masked_student


# 全局实例
student_service = StudentService()
