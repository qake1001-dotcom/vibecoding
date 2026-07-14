# utils/csv_handler.py — CSV 导入/导出工具

"""
CSV 文件处理工具。
支持 GBK/UTF-8 编码自动检测。
"""

import logging
from pathlib import Path
from typing import Dict, List

import pandas as pd

logger = logging.getLogger("csv_handler")


class CSVHandler:
    """CSV 文件处理器。"""

    ENCODINGS = ["utf-8-sig", "utf-8", "gbk", "gb2312", "gb18030"]

    @staticmethod
    def import_csv(file_path: str) -> pd.DataFrame:
        """
        导入 CSV 文件，自动尝试多种编码。

        Args:
            file_path: CSV 文件路径

        Returns:
            DataFrame 对象
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {file_path}")

        for encoding in CSVHandler.ENCODINGS:
            try:
                df = pd.read_csv(file_path, encoding=encoding)
                logger.info(f"CSV 导入成功 ({encoding}): {file_path}, 共 {len(df)} 行")
                return df
            except (UnicodeDecodeError, ValueError):
                continue

        raise ValueError(f"无法解析文件: {file_path}，尝试了所有支持的编码")

    @staticmethod
    def export_to_csv(data: List[Dict], file_path: str, encoding: str = "utf-8-sig"):
        """
        将数据导出为 CSV 文件。

        Args:
            data: 字典列表
            file_path: 输出文件路径
            encoding: 文件编码
        """
        df = pd.DataFrame(data)
        df.to_csv(file_path, index=False, encoding=encoding)
        logger.info(f"CSV 导出成功: {file_path}, 共 {len(data)} 条")

    @staticmethod
    def import_csv_from_buffer(file_obj) -> pd.DataFrame:
        """
        从上传的文件 buffer 导入 CSV。

        Args:
            file_obj: Streamlit 上传的文件对象

        Returns:
            DataFrame 对象
        """
        for encoding in CSVHandler.ENCODINGS:
            try:
                file_obj.seek(0)
                df = pd.read_csv(file_obj, encoding=encoding)
                logger.info(f"CSV buffer 导入成功, 共 {len(df)} 行")
                return df
            except (UnicodeDecodeError, ValueError):
                continue
        raise ValueError("无法解析 CSV 文件")
