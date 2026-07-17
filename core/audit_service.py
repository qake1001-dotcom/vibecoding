"""事务审计信息构建与摘要链验证服务。"""

import hashlib
import json
from typing import Dict, List

from core.db_manager import db


class AuditService:
    """提供审计上下文构建、查询和完整性验证。"""

    @staticmethod
    def build_entry(
        actor_username: str | None,
        actor_role: str | None,
        action: str,
        entity_type: str,
        details: Dict | None = None,
        entity_id: int | str | None = None,
    ) -> Dict:
        """构建写入数据库所需的结构化审计信息。"""
        if not actor_username or not actor_role:
            raise PermissionError("缺少可识别的操作人，已拒绝执行敏感操作")
        return {
            "actor_username": actor_username,
            "actor_role": actor_role,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "details": details or {},
        }

    @staticmethod
    def get_recent_logs(limit: int = 100) -> List[Dict]:
        """按时间倒序获取最近审计日志。"""
        safe_limit = min(max(limit, 1), 500)
        return db.execute_query(
            "SELECT id, actor_username, actor_role, action, entity_type, entity_id, "
            "details_json, created_at, previous_hash, record_hash "
            "FROM audit_logs ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        )

    @staticmethod
    def verify_chain() -> bool:
        """验证全部审计记录的连续摘要。"""
        logs = db.execute_query("SELECT * FROM audit_logs ORDER BY id")
        expected_previous_hash = "0" * 64
        for log in logs:
            if log["previous_hash"] != expected_previous_hash:
                return False
            payload = {
                "actor_username": log["actor_username"],
                "actor_role": log["actor_role"],
                "action": log["action"],
                "entity_type": log["entity_type"],
                "entity_id": log["entity_id"] or "",
                "details_json": log["details_json"],
                "created_at": log["created_at"],
                "previous_hash": log["previous_hash"],
            }
            expected_hash = hashlib.sha256(
                json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            if log["record_hash"] != expected_hash:
                return False
            expected_previous_hash = log["record_hash"]
        return True


audit_service = AuditService()
