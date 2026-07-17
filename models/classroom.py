# models/classroom.py — 班级数据模型

"""
班级数据模型。
定义班级表的结构和操作接口。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.db_manager import db


class ClassroomModel:
    """班级数据模型。"""

    @staticmethod
    def create(name: str, description: str = "", audit: dict = None) -> int:
        """
        创建班级。

        Args:
            name: 班级名称
            description: 班级描述

        Returns:
            新班级 ID
        """
        sql = "INSERT INTO classrooms (name, description) VALUES (?, ?)"
        if audit:
            return db.execute_audited_insert(sql, (name, description), audit)
        return db.execute_insert(sql, (name, description))

    @staticmethod
    def update(
        classroom_id: int,
        name: str = None,
        description: str = None,
        audit: dict = None,
    ) -> bool:
        """更新班级信息。"""
        fields = []
        params = []
        if name is not None:
            fields.append("name = ?")
            params.append(name)
        if description is not None:
            fields.append("description = ?")
            params.append(description)

        if not fields:
            return False

        params.append(classroom_id)
        sql = f"UPDATE classrooms SET {', '.join(fields)} WHERE id = ?"
        if audit:
            return db.execute_audited_write(sql, tuple(params), audit) > 0
        return db.execute_write(sql, tuple(params)) > 0

    @staticmethod
    def delete(classroom_id: int, audit: dict = None) -> bool:
        """
        删除班级（关联学生设为 null）。

        Args:
            classroom_id: 班级 ID

        Returns:
            是否删除成功
        """
        sql = "DELETE FROM classrooms WHERE id = ?"
        if audit:
            return db.execute_audited_write(sql, (classroom_id,), audit) > 0
        return db.execute_write(sql, (classroom_id,)) > 0

    @staticmethod
    def get_all() -> list:
        """获取所有班级列表。"""
        return db.execute_query(
            "SELECT c.*, COUNT(s.id) as student_count "
            "FROM classrooms c "
            "LEFT JOIN students s ON c.id = s.class_id AND s.status = 'active' "
            "GROUP BY c.id ORDER BY c.name"
        )

    @staticmethod
    def get_by_id(classroom_id: int) -> dict:
        """根据 ID 查询班级。"""
        results = db.execute_query(
            "SELECT c.*, COUNT(s.id) as student_count "
            "FROM classrooms c "
            "LEFT JOIN students s ON c.id = s.class_id AND s.status = 'active' "
            "WHERE c.id = ? GROUP BY c.id",
            (classroom_id,),
        )
        return results[0] if results else None

    @staticmethod
    def search(keyword: str) -> list:
        """搜索班级。"""
        return db.execute_query(
            "SELECT * FROM classrooms WHERE name LIKE ? OR description LIKE ?",
            (f"%{keyword}%", f"%{keyword}%"),
        )
