"""统计分析业务服务。"""

from typing import Dict, List

from core.db_manager import db


class StatisticsService:
    """提供成绩统计所需的结构化数据。"""

    @staticmethod
    def get_subject_averages() -> List[Dict]:
        """获取各科平均分和成绩记录数。"""
        return db.execute_query("""
            SELECT sub.name AS subject_name,
                   ROUND(AVG(s.score), 1) AS avg_score,
                   COUNT(s.id) AS record_count,
                   ROUND(100.0 * SUM(
                       CASE WHEN s.score >= sub.full_score * 0.6 THEN 1 ELSE 0 END
                   ) / COUNT(s.id), 1) AS pass_rate
            FROM scores s
            JOIN students st ON s.student_id = st.id
            JOIN subjects sub ON s.subject_id = sub.id
            WHERE s.status = 'active' AND st.status = 'active'
            GROUP BY sub.id, sub.name
            ORDER BY avg_score DESC
        """)

    @staticmethod
    def get_score_values() -> List[float]:
        """获取全部非空成绩值。"""
        rows = db.execute_query(
            "SELECT s.score FROM scores s "
            "JOIN students st ON st.id = s.student_id "
            "WHERE s.score IS NOT NULL AND s.status = 'active' "
            "AND st.status = 'active' ORDER BY s.id"
        )
        return [float(row["score"]) for row in rows]

    @staticmethod
    def get_student_profile_statistics() -> Dict:
        """获取活动学生性别、全部学籍状态和活动学生数据质量统计。"""
        gender_rows = db.execute_query(
            "SELECT COALESCE(NULLIF(gender, ''), '未填写') AS label, "
            "COUNT(*) AS count FROM students WHERE status = 'active' GROUP BY label"
        )
        status_rows = db.execute_query(
            "SELECT status AS label, COUNT(*) AS count FROM students GROUP BY status"
        )
        quality = db.execute_query(
            "SELECT COUNT(*) AS total, "
            "SUM(CASE WHEN phone IS NULL OR phone = '' THEN 1 ELSE 0 END) AS missing_phone, "
            "SUM(CASE WHEN address IS NULL OR address = '' THEN 1 ELSE 0 END) AS missing_address, "
            "SUM(CASE WHEN birthday IS NULL OR birthday = '' THEN 1 ELSE 0 END) AS missing_birthday, "
            "SUM(CASE WHEN class_id IS NULL THEN 1 ELSE 0 END) AS missing_class "
            "FROM students WHERE status = 'active'"
        )[0]
        return {"gender": gender_rows, "status": status_rows, "quality": quality}


statistics_service = StatisticsService()
