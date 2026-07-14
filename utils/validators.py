# utils/validators.py — 数据校验工具

"""
数据校验工具函数。
所有函数都是无状态的纯函数。
"""

import logging
import re
from datetime import datetime
from typing import List, Tuple

logger = logging.getLogger("validators")


class Validators:
    """数据校验器。"""

    @staticmethod
    def validate_student_no(student_no: str) -> Tuple[bool, str]:
        """
        校验学号格式。

        Args:
            student_no: 学号字符串

        Returns:
            (是否合法, 错误信息)
        """
        if not student_no or not student_no.strip():
            return False, "学号不能为空"
        if len(student_no) < 3 or len(student_no) > 20:
            return False, "学号长度应在 3-20 位之间"
        if not re.match(r"^[0-9a-zA-Z\u4e00-\u9fa5]+$", student_no):
            return False, "学号只能包含字母、数字和汉字"
        return True, ""

    @staticmethod
    def validate_name(name: str) -> Tuple[bool, str]:
        """
        校验姓名格式。

        Args:
            name: 姓名字符串

        Returns:
            (是否合法, 错误信息)
        """
        if not name or not name.strip():
            return False, "姓名不能为空"
        if len(name) < 2 or len(name) > 20:
            return False, "姓名长度应在 2-20 个字符之间"
        if not re.match(r"^[\u4e00-\u9fa5a-zA-Z··]{2,20}$", name):
            return False, "姓名格式不正确"
        return True, ""

    @staticmethod
    def validate_gender(gender: str) -> Tuple[bool, str]:
        """
        校验性别。

        Args:
            gender: 性别字符串

        Returns:
            (是否合法, 错误信息)
        """
        if gender and gender not in ("男", "女"):
            return False, "性别只能是'男'或'女'"
        return True, ""

    @staticmethod
    def validate_birthday(birthday: str) -> Tuple[bool, str]:
        """
        校验出生日期格式。

        Args:
            birthday: 日期字符串（YYYY-MM-DD）

        Returns:
            (是否合法, 错误信息)
        """
        if not birthday or not birthday.strip():
            return True, ""  # 出生日期可选

        try:
            date_obj = datetime.strptime(birthday, "%Y-%m-%d")
            # 检查是否合理（不能是未来日期）
            if date_obj.date() > datetime.now().date():
                return False, "出生日期不能晚于今天"
            return True, ""
        except ValueError:
            return False, "出生日期格式应为 YYYY-MM-DD"

    @staticmethod
    def validate_phone(phone: str) -> Tuple[bool, str]:
        """
        校验手机号码格式。

        Args:
            phone: 电话号码

        Returns:
            (是否合法, 错误信息)
        """
        if not phone or not phone.strip():
            return True, ""  # 电话可选

        phone = phone.strip()
        if not re.match(r"^1[3-9]\d{9}$", phone):
            return False, "手机号码格式不正确"
        return True, ""

    @staticmethod
    def validate_score(score) -> tuple[bool, str]:
        """
        校验成绩数值。

        Args:
            score: 成绩数值

        Returns:
            (是否合法, 错误信息)
        """
        if score is None:
            return False, "成绩不能为空"
        try:
            score_val = float(score)
            if score_val < 0:
                return False, "成绩不能为负数"
            return True, ""
        except (ValueError, TypeError):
            return False, "成绩必须是数字"

    @staticmethod
    def validate_all_student(data: dict) -> tuple[bool, list[str]]:
        """
        批量校验学生数据所有字段。

        Args:
            data: 学生数据字典

        Returns:
            (是否全部通过, 错误信息列表)
        """
        errors = []

        ok, msg = Validators.validate_student_no(data.get("student_no", ""))
        if not ok:
            errors.append(f"学号: {msg}")

        ok, msg = Validators.validate_name(data.get("name", ""))
        if not ok:
            errors.append(f"姓名: {msg}")

        ok, msg = Validators.validate_gender(data.get("gender", ""))
        if not ok:
            errors.append(f"性别: {msg}")

        ok, msg = Validators.validate_birthday(data.get("birthday", ""))
        if not ok:
            errors.append(f"出生日期: {msg}")

        ok, msg = Validators.validate_phone(data.get("phone", ""))
        if not ok:
            errors.append(f"电话: {msg}")

        return (len(errors) == 0, errors)
