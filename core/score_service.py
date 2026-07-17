# core/score_service.py — 成绩业务逻辑层

"""
成绩业务逻辑。
提供成绩的录入、查询、统计等操作。
"""

import logging
from typing import Dict, List, Optional

from core.auth_service import PERMISSION_SCORE_WRITE, AuthService
from core.audit_service import audit_service
from core.subject_service import subject_service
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
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """
        录入成绩。

        Returns:
            {"success": True, "score_id": 1} 或 {"success": False, "error": "..."}
        """
        try:
            AuthService.require_permission(actor_role, PERMISSION_SCORE_WRITE)
        except PermissionError as error:
            return {"success": False, "error": str(error)}

        ok, msg = Validators.validate_score(score)
        if not ok:
            return {"success": False, "error": msg}

        subject = subject_service.get_subject_by_id(subject_id)
        if not subject:
            return {"success": False, "error": "所选科目不存在"}
        if float(score) > float(subject["full_score"]):
            return {
                "success": False,
                "error": f"成绩不能超过科目满分 {subject['full_score']} 分",
            }

        try:
            audit = audit_service.build_entry(
                actor_username,
                actor_role,
                "score.create",
                "score",
                {"student_id": student_id, "subject_id": subject_id},
            )
            sid = ScoreModel.create(
                student_id,
                subject_id,
                score,
                exam_date,
                exam_name,
                teacher,
                audit=audit,
            )
            return {"success": True, "score_id": sid}
        except Exception as error:
            logger.error("成绩录入失败: %s", error)
            return {"success": False, "error": "成绩录入失败，请检查是否重复录入"}

    @staticmethod
    def update_score(
        score_id: int,
        *,
        actor_role: str | None,
        actor_username: str | None,
        **kwargs,
    ) -> Dict:
        """修改成绩。"""
        try:
            AuthService.require_permission(actor_role, PERMISSION_SCORE_WRITE)
            existing = ScoreModel.get_by_id(score_id)
            if not existing or existing["status"] != "active":
                return {"success": False, "error": "有效成绩记录不存在"}
            if "score" in kwargs:
                ok, message = Validators.validate_score(kwargs["score"])
                if not ok:
                    return {"success": False, "error": message}
                subject = subject_service.get_subject_by_id(existing["subject_id"])
                if not subject or float(kwargs["score"]) > float(subject["full_score"]):
                    return {"success": False, "error": "成绩不能超过科目满分"}
            audit = audit_service.build_entry(
                actor_username,
                actor_role,
                "score.update",
                "score",
                {"fields": sorted(kwargs)},
                score_id,
            )
            ok = ScoreModel.update(score_id, audit=audit, **kwargs)
            return {"success": ok}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def revoke_score(
        score_id: int,
        reason: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """按原因撤销有效成绩并保留历史记录。"""
        try:
            AuthService.require_permission(actor_role, PERMISSION_SCORE_WRITE)
            normalized_reason = reason.strip()
            if not normalized_reason:
                return {"success": False, "error": "撤销原因不能为空"}
            audit = audit_service.build_entry(
                actor_username,
                actor_role,
                "score.revoke",
                "score",
                {"reason": normalized_reason},
                score_id,
            )
            revoked = ScoreModel.revoke(score_id, normalized_reason, audit=audit)
            if not revoked:
                return {"success": False, "error": "有效成绩记录不存在"}
            return {"success": True}
        except Exception as error:
            logger.error("撤销成绩失败: %s", error)
            return {"success": False, "error": str(error)}

    @staticmethod
    def get_scores_by_student(
        student_id: int, subject_id: Optional[int] = None
    ) -> List[Dict]:
        """查询某学生的成绩，可按科目筛选。"""
        return ScoreModel.get_by_student(student_id, subject_id)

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
