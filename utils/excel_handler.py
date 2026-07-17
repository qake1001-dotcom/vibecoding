# utils/excel_handler.py — Excel 导入/导出工具

"""
Excel 文件处理工具。
支持 .xlsx 和 .xls 格式的导入导出。
"""

import io
import logging
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

logger = logging.getLogger("excel_handler")


class ExcelHandler:
    """Excel 文件处理器。"""

    @staticmethod
    def import_excel(file_path: str, sheet_name: str = 0) -> pd.DataFrame:
        """
        导入 Excel 文件。

        Args:
            file_path: Excel 文件路径
            sheet_name: 工作表名称或索引

        Returns:
            DataFrame 对象

        Raises:
            FileNotFoundError: 文件不存在
            ValueError: 文件格式不支持
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {file_path}")

        ext = path.suffix.lower()
        if ext not in (".xlsx", ".xls", ".csv"):
            raise ValueError(f"不支持的文件格式: {ext}，仅支持 .xlsx/.xls/.csv")

        try:
            if ext == ".csv":
                df = pd.read_csv(file_path, encoding="utf-8-sig")
            elif ext == ".xls":
                df = pd.read_excel(file_path, sheet_name=sheet_name, engine="xlrd")
            else:
                df = pd.read_excel(file_path, sheet_name=sheet_name, engine="openpyxl")
            logger.info(f"Excel 导入成功: {file_path}, 共 {len(df)} 行")
            return df
        except Exception as e:
            logger.error(f"Excel 导入失败: {e}")
            raise

    @staticmethod
    def export_students_to_excel(students: List[Dict], file_path: str):
        """
        将学生列表导出为 Excel 文件。

        Args:
            students: 学生字典列表
            file_path: 输出文件路径
        """
        df = pd.DataFrame(students)
        # 移除内部字段
        remove_cols = ["id", "created_at", "updated_at"]
        df = df.drop(
            columns=[c for c in remove_cols if c in df.columns], errors="ignore"
        )

        with pd.ExcelWriter(file_path, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="学生名单")
        logger.info(f"学生数据已导出: {file_path}, 共 {len(students)} 条")

    @staticmethod
    def export_scores_to_excel(scores: List[Dict], file_path: str):
        """
        将成绩列表导出为 Excel 文件。

        Args:
            scores: 成绩字典列表
            file_path: 输出文件路径
        """
        df = pd.DataFrame(scores)
        remove_cols = ["id", "created_at"]
        df = df.drop(
            columns=[c for c in remove_cols if c in df.columns], errors="ignore"
        )

        with pd.ExcelWriter(file_path, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="成绩表")
        logger.info(f"成绩数据已导出: {file_path}, 共 {len(scores)} 条")

    @staticmethod
    def validate_student_headers(headers: List[str]) -> tuple:
        """
        验证导入的学生数据表头是否正确。

        Args:
            headers: Excel 第一行的列名列表

        Returns:
            (是否通过, 错误信息列表)
        """
        required = {"学号", "姓名"}
        optional = {"性别", "出生日期", "班级", "电话", "家庭住址"}
        header_set = set(h.strip() for h in headers)

        missing = required - header_set
        errors = []

        if missing:
            errors.append(f"缺少必填字段: {', '.join(missing)}")

        # 映射表头（支持别名）
        header_map = {
            "学号": "student_no",
            "姓名": "name",
            "性别": "gender",
            "出生日期": "birthday",
            "班级": "class_name",
            "电话": "phone",
            "家庭住址": "address",
            "student_no": "student_no",
            "name": "name",
            "gender": "gender",
            "birthday": "birthday",
            "class_name": "class_name",
            "phone": "phone",
            "address": "address",
        }
        mapped = {}
        for h in header_set:
            if h in header_map:
                mapped[header_map[h]] = h

        return (len(errors) == 0, errors, mapped)

    @staticmethod
    def validate_score_headers(headers: List[str]) -> tuple:
        """
        验证导入的成绩数据表头是否正确。

        Args:
            headers: Excel 第一行的列名列表

        Returns:
            (是否通过, 错误信息列表)
        """
        required = {"学号", "科目", "分数"}
        header_set = set(h.strip() for h in headers)
        missing = required - header_set

        errors = []
        if missing:
            errors.append(f"缺少必填字段: {', '.join(missing)}")

        return (len(errors) == 0, errors)

    @staticmethod
    def import_excel_from_buffer(file_obj) -> pd.DataFrame:
        """
        从上传的文件 buffer 导入 Excel。

        Args:
            file_obj: Streamlit 上传的文件对象

        Returns:
            DataFrame 对象
        """
        try:
            extension = Path(getattr(file_obj, "name", "upload.xlsx")).suffix.lower()
            engine = "xlrd" if extension == ".xls" else "openpyxl"
            df = pd.read_excel(file_obj, engine=engine)
            logger.info(f"Excel buffer 导入成功, 共 {len(df)} 行")
            return df
        except Exception as e:
            logger.error(f"Excel buffer 导入失败: {e}")
            raise
