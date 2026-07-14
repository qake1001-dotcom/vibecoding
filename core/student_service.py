# core/student_service.py — 学生业务逻辑层

"""
学生业务逻辑。
提供学生信息的增删改查、搜索、分页等高级操作。
所有数据库操作通过 models/student.py 间接进行。
"""

import logging
from typing import Dict, List, Optional

from models.classroom import ClassroomModel
from models.student import Student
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
        class_name: str = None,
        phone: str = "",
        address: str = "",
    ) -> Dict:
        """
        添加学生（含完整校验）。

        Args:
            student_no: 学号
            name: 姓名
            gender: 性别
            birthday: 出生日期
            class_name: 班级名称（不存在则自动创建）
            phone: 电话
            address: 地址

        Returns:
            {"success": True, "student_id": 1} 或 {"success": False, "error": "..."}
        """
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

        # 处理班级
        class_id = None
        if class_name:
            classrooms = ClassroomModel.get_all()
            matched = [c for c in classrooms if c["name"] == class_name]
            if matched:
                class_id = matched[0]["id"]
            else:
                try:
                    class_id = ClassroomModel.create(class_name)
                    logger.info("自动创建班级: %s (ID=%s)", class_name, class_id)
                except Exception as e:
                    logger.error("创建班级失败: %s", e)
                    return {"success": False, "error": "班级创建失败: " + str(e)}

        # 插入
        try:
            sid = Student.create(
                student_no=student_no.strip(),
                name=name.strip(),
                gender=gender,
                birthday=birthday,
                class_id=class_id,
                phone=phone.strip(),
                address=address.strip(),
            )
            logger.info("学生添加成功: %s (ID=%s)", name, sid)
            return {"success": True, "student_id": sid}
        except Exception as e:
            logger.error("学生添加数据库错误: %s", e)
            return {"success": False, "error": str(e)}

    @staticmethod
    def update_student(student_id: int, **kwargs) -> Dict:
        """
        更新学生信息。

        Returns:
            {"success": True} 或 {"success": False, "error": "..."}
        """
        try:
            ok = Student.update(student_id, **kwargs)
            return {"success": ok}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def delete_student(student_id: int) -> Dict:
        """
        删除学生。

        Returns:
            {"success": True} 或 {"success": False, "error": "..."}
        """
        try:
            ok = Student.delete(student_id)
            return {"success": ok}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def get_students(
        page: int = 1, page_size: int = None, search: str = "", class_id: int = None
    ) -> Dict:
        """
        分页查询学生列表。

        Returns:
            {"students": [...], "total": int, "page": int, "page_size": int, "total_pages": int}
        """
        return Student.get_all(
            page=page, page_size=page_size, search=search, class_id=class_id
        )

    @staticmethod
    def get_student_by_id(student_id: int) -> Optional[Dict]:
        """根据 ID 获取学生详情。"""
        return Student.get_by_id(student_id)

    @staticmethod
    def search_students(keyword: str) -> List[Dict]:
        """搜索学生（学号或姓名）。"""
        return Student.search(keyword)


# 全局实例
student_service = StudentService()
