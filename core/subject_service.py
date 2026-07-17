"""科目业务服务。"""

import logging
from typing import Dict, List

from core.auth_service import PERMISSION_SUBJECT_WRITE, AuthService
from core.audit_service import audit_service
from core.db_manager import db

logger = logging.getLogger("subject_service")


class SubjectService:
    """提供科目新增和查询能力。"""

    @staticmethod
    def add_subject(
        name: str,
        full_score: int,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """新增科目并返回结构化结果。"""
        try:
            AuthService.require_permission(actor_role, PERMISSION_SUBJECT_WRITE)
        except PermissionError as error:
            return {"success": False, "error": str(error)}

        normalized_name = name.strip()
        if not normalized_name:
            return {"success": False, "error": "科目名称不能为空"}
        if full_score <= 0:
            return {"success": False, "error": "科目满分必须大于 0"}
        try:
            audit = audit_service.build_entry(
                actor_username,
                actor_role,
                "subject.create",
                "subject",
                {"name": normalized_name, "full_score": full_score},
            )
            subject_id = db.execute_audited_insert(
                "INSERT INTO subjects (name, full_score) VALUES (?, ?)",
                (normalized_name, full_score),
                audit,
            )
            return {"success": True, "subject_id": subject_id}
        except Exception as error:
            logger.error("新增科目失败: %s", error)
            return {"success": False, "error": "科目新增失败，请检查名称是否重复"}

    @staticmethod
    def get_all_subjects() -> List[Dict]:
        """按名称获取全部科目。"""
        return db.execute_query("SELECT * FROM subjects ORDER BY name")

    @staticmethod
    def get_subject_by_id(subject_id: int) -> Dict | None:
        """根据 ID 获取科目。"""
        subjects = db.execute_query(
            "SELECT * FROM subjects WHERE id = ?", (subject_id,)
        )
        return subjects[0] if subjects else None


subject_service = SubjectService()
