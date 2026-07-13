# models/student.py — 学生数据模型

"""
学生数据模型。
定义学生表的结构和操作接口。
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional
import sys
sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))
from core.db_manager import db


@dataclass
class Student:
    """学生数据类。"""
    id: Optional[int] = None
    student_no: str = ""           # 学号
    name: str = ""                 # 姓名
    gender: str = ""               # 性别（男/女）
    birthday: Optional[date] = None # 出生日期
    class_id: Optional[int] = None  # 班级 ID
    phone: str = ""                # 联系电话
    address: str = ""              # 家庭住址
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    # ─────────────────────────────────────────────
    # 数据库操作
    # ─────────────────────────────────────────────

    @staticmethod
    def create(student_no: str, name: str, gender: str = "",
               birthday: str = "", class_id: int = None,
               phone: str = "", address: str = "") -> int:
        """
        创建新学生记录。

        Args:
            student_no: 学号
            name: 姓名
            gender: 性别
            birthday: 出生日期（YYYY-MM-DD）
            class_id: 班级 ID
            phone: 电话
            address: 地址

        Returns:
            新学生的 ID
        """
        sql = """
            INSERT INTO students (student_no, name, gender, birthday, class_id, phone, address)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """
        return db.execute_insert(sql, (student_no, name, gender, birthday, class_id, phone, address))

    @staticmethod
    def update(student_id: int, **kwargs) -> bool:
        """
        更新学生信息。

        Args:
            student_id: 学生 ID
            **kwargs: 要更新的字段（如 name="张三", phone="13800138000"）

        Returns:
            是否更新成功
        """
        allowed_fields = {"name", "gender", "birthday", "class_id", "phone", "address"}
        filtered = {k: v for k, v in kwargs.items() if k in allowed_fields and v is not None}
        if not filtered:
            return False

        set_clause = ", ".join(f"{k} = ?" for k in filtered)
        values = list(filtered.values()) + [student_id]

        sql = f"UPDATE students SET {set_clause}, updated_at = CURRENT_TIMESTAMP WHERE id = ?"
        return db.execute_write(sql, tuple(values)) > 0

    @staticmethod
    def delete(student_id: int) -> bool:
        """
        删除学生记录（级联删除成绩）。

        Args:
            student_id: 学生 ID

        Returns:
            是否删除成功
        """
        return db.execute_write("DELETE FROM students WHERE id = ?", (student_id,)) > 0

    @staticmethod
    def get_by_id(student_id: int) -> Optional[dict]:
        """
        根据 ID 查询学生。

        Args:
            student_id: 学生 ID

        Returns:
            学生字典，不存在则返回 None
        """
        results = db.execute_query(
            "SELECT * FROM students WHERE id = ?", (student_id,)
        )
        return results[0] if results else None

    @staticmethod
    def get_all(page: int = 1, page_size: int = None,
                search: str = "", class_id: int = None) -> dict:
        """
        分页查询学生列表，支持搜索和筛选。

        Args:
            page: 页码（从 1 开始）
            page_size: 每页条数
            search: 搜索关键词（匹配学号或姓名）
            class_id: 班级 ID 筛选

        Returns:
            {"students": [...], "total": int, "page": int, "page_size": int}
        """
        if page_size is None:
            import config
            page_size = config.DEFAULT_PAGE_SIZE

        # 构建查询条件
        conditions = []
        params = []

        if search:
            conditions.append("(s.student_no LIKE ? OR s.name LIKE ?)")
            params.extend([f"%{search}%", f"%{search}%"])

        if class_id:
            conditions.append("s.class_id = ?")
            params.append(class_id)

        where_clause = "".join(f" AND {c}" for c in conditions)
        offset = (page - 1) * page_size

        # 查询总数
        count_sql = f"SELECT COUNT(*) as total FROM students s WHERE 1=1 {where_clause}"
        total_result = db.execute_query(count_sql, tuple(params))
        total = total_result[0]["total"] if total_result else 0

        # 查询分页数据
        data_sql = f"""
            SELECT s.*, c.name as class_name
            FROM students s
            LEFT JOIN classrooms c ON s.class_id = c.id
            WHERE 1=1 {where_clause}
            ORDER BY s.id DESC
            LIMIT ? OFFSET ?
        """
        data_params = tuple(params) + (page_size, offset)
        students = db.execute_query(data_sql, data_params)

        return {
            "students": students,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": (total + page_size - 1) // page_size if page_size > 0 else 0
        }

    @staticmethod
    def get_by_class(class_id: int) -> list:
        """
        查询某个班级的所有学生。

        Args:
            class_id: 班级 ID

        Returns:
            学生列表
        """
        return db.execute_query(
            "SELECT * FROM students WHERE class_id = ? ORDER BY student_no",
            (class_id,)
        )

    @staticmethod
    def search(keyword: str) -> list:
        """
        根据学号或姓名搜索学生。

        Args:
            keyword: 搜索关键词

        Returns:
            匹配的学生列表
        """
        return db.execute_query(
            "SELECT s.*, c.name as class_name FROM students s "
            "LEFT JOIN classrooms c ON s.class_id = c.id "
            "WHERE s.student_no LIKE ? OR s.name LIKE ?",
            (f"%{keyword}%", f"%{keyword}%")
        )
