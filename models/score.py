# models/score.py — 成绩数据模型

"""
成绩数据模型。
定义成绩表的结构和操作接口。
"""

import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.db_manager import db


class ScoreModel:
    """成绩数据模型。"""

    @staticmethod
    def create(
        student_id: int,
        subject_id: int,
        score: float,
        exam_date: str = "",
        exam_name: str = "",
        teacher: str = "",
        audit: dict = None,
    ) -> int:
        """
        录入成绩。

        Args:
            student_id: 学生 ID
            subject_id: 科目 ID
            score: 分数
            exam_date: 考试日期
            exam_name: 考试名称
            teacher: 任课教师

        Returns:
            新记录 ID
        """
        sql = """
            INSERT INTO scores (student_id, subject_id, score, exam_date, exam_name, teacher)
            VALUES (?, ?, ?, ?, ?, ?)
        """
        params = (student_id, subject_id, score, exam_date, exam_name, teacher)
        if audit:
            return db.execute_audited_insert(sql, params, audit)
        return db.execute_insert(sql, params)

    @staticmethod
    def update(
        score_id: int,
        score: float = None,
        exam_name: str = None,
        exam_date: str = None,
        teacher: str = None,
        audit: dict = None,
    ) -> bool:
        """
        修改成绩。

        Args:
            score_id: 成绩记录 ID
            **kwargs: 要更新的字段

        Returns:
            是否更新成功
        """
        fields = []
        params = []
        if score is not None:
            fields.append("score = ?")
            params.append(score)
        if exam_name is not None:
            fields.append("exam_name = ?")
            params.append(exam_name)
        if exam_date is not None:
            fields.append("exam_date = ?")
            params.append(exam_date)
        if teacher is not None:
            fields.append("teacher = ?")
            params.append(teacher)

        if not fields:
            return False

        params.append(score_id)
        sql = (
            f"UPDATE scores SET {', '.join(fields)}, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND status = 'active'"
        )
        if audit:
            return db.execute_audited_write(sql, tuple(params), audit) > 0
        return db.execute_write(sql, tuple(params)) > 0

    @staticmethod
    def delete(score_id: int) -> bool:
        """撤销成绩记录并保留历史。"""
        return ScoreModel.revoke(score_id, "未提供撤销原因")

    @staticmethod
    def get_by_id(score_id: int) -> Optional[dict]:
        """根据 ID 获取成绩记录。"""
        results = db.execute_query("SELECT * FROM scores WHERE id = ?", (score_id,))
        return results[0] if results else None

    @staticmethod
    def revoke(score_id: int, reason: str, audit: dict = None) -> bool:
        """按原因撤销有效成绩。"""
        sql = (
            "UPDATE scores SET status = 'revoked', revoked_at = CURRENT_TIMESTAMP, "
            "revoke_reason = ? WHERE id = ? AND status = 'active'"
        )
        if audit:
            return db.execute_audited_write(sql, (reason, score_id), audit) > 0
        return db.execute_write(sql, (reason, score_id)) > 0

    @staticmethod
    def get_by_student(student_id: int, subject_id: int = None) -> list:
        """
        查询某学生的成绩。

        Args:
            student_id: 学生 ID
            subject_id: 可选，指定科目筛选

        Returns:
            成绩列表
        """
        if subject_id:
            return db.execute_query(
                "SELECT s.*, st.name as student_name, sub.name as subject_name "
                "FROM scores s "
                "JOIN students st ON s.student_id = st.id "
                "JOIN subjects sub ON s.subject_id = sub.id "
                "WHERE s.student_id = ? AND s.subject_id = ? AND s.status = 'active' "
                "ORDER BY s.exam_date DESC",
                (student_id, subject_id),
            )
        else:
            return db.execute_query(
                "SELECT s.*, st.name as student_name, sub.name as subject_name "
                "FROM scores s "
                "JOIN students st ON s.student_id = st.id "
                "JOIN subjects sub ON s.subject_id = sub.id "
                "WHERE s.student_id = ? AND s.status = 'active' "
                "ORDER BY s.exam_date DESC",
                (student_id,),
            )

    @staticmethod
    def get_by_class(class_id: int, subject_id: int, exam_name: str = "") -> list:
        """
        查询某班级某科目的成绩。

        Args:
            class_id: 班级 ID
            subject_id: 科目 ID
            exam_name: 可选，考试名称筛选

        Returns:
            成绩列表
        """
        sql = """
            SELECT s.*, st.name as student_name, st.student_no, sub.name as subject_name
            FROM scores s
            JOIN students st ON s.student_id = st.id
            JOIN subjects sub ON s.subject_id = sub.id
            WHERE st.class_id = ? AND s.subject_id = ? AND s.status = 'active'
        """
        params = [class_id, subject_id]
        if exam_name:
            sql += " AND s.exam_name = ?"
            params.append(exam_name)
        sql += " ORDER BY st.student_no"
        return db.execute_query(sql, tuple(params))

    @staticmethod
    def get_statistics(student_id: int) -> dict:
        """
        获取学生成绩统计。

        Args:
            student_id: 学生 ID

        Returns:
            统计字典
        """
        result = db.execute_query(
            "SELECT COUNT(*) as cnt, AVG(score) as avg_score, "
            "MIN(score) as min_score, MAX(score) as max_score "
            "FROM scores WHERE student_id = ? AND status = 'active'",
            (student_id,),
        )
        return result[0] if result else {}
