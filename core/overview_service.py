"""系统首页与统计页面使用的概览服务。"""

from typing import Dict

from core.db_manager import db


class OverviewService:
    """提供系统核心数据数量概览。"""

    @staticmethod
    def get_counts() -> Dict[str, int]:
        """获取学生、班级、科目和成绩记录数量。"""
        return {
            "students": db.execute_query(
                "SELECT COUNT(*) AS count FROM students WHERE status = 'active'"
            )[0]["count"],
            "classrooms": db.get_table_count("classrooms"),
            "subjects": db.get_table_count("subjects"),
            "scores": db.execute_query(
                "SELECT COUNT(*) AS count FROM scores s "
                "JOIN students st ON st.id = s.student_id "
                "WHERE s.status = 'active' AND st.status = 'active'"
            )[0]["count"],
        }


overview_service = OverviewService()
