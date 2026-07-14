# core/score_service.py — 成绩业务逻辑层

"""
成绩业务逻辑。
提供成绩的录入、查询、统计等操作。
"""

import logging
from typing import Dict, List, Optional

from models.score import ScoreModel
from utils.validators import Validators

logger = logging.getLogger("score_service")


class ScoreService:
    """成绩业务服务。"""

    @staticmethod
    def add_score(
        student_id: int,
        subject_id: int,
        score: float,
        exam_date: str = "",
        exam_name: str = "",
        teacher: str = "",
    ) -> Dict:
        """
        录入成绩。

        Returns:
            {"success": True, "score_id": 1} 或 {"success": False, "error": "..."}
        """
        ok, msg = Validators.validate_score(score)
        if not ok:
            return {"success": False, "error": msg}

        try:
            sid = ScoreModel.create(
                student_id, subject_id, score, exam_date, exam_name, teacher
            )
            return {"success": True, "score_id": sid}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def update_score(score_id: int, **kwargs) -> Dict:
        """修改成绩。"""
        try:
            ok = ScoreModel.update(score_id, **kwargs)
            return {"success": ok}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def get_scores_by_student(student_id: int) -> List[Dict]:
        """查询某学生的所有成绩。"""
        return ScoreModel.get_by_student(student_id)

    @staticmethod
    def get_scores_by_class(
        class_id: int, subject_id: int, exam_name: str = ""
    ) -> List[Dict]:
        """查询某班级某科目的成绩。"""
        return ScoreModel.get_by_class(class_id, subject_id, exam_name)

    @staticmethod
    def get_student_statistics(student_id: int) -> Dict:
        """获取学生成绩统计。"""
        return ScoreModel.get_statistics(student_id)


# 全局实例
score_service = ScoreService()
