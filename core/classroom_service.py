# core/classroom_service.py — 班级业务逻辑层

"""
班级业务逻辑。
提供班级的增删改查。
"""

import logging
from typing import Dict, List, Optional

from models.classroom import ClassroomModel

logger = logging.getLogger("classroom_service")


class ClassroomService:
    """班级业务服务。"""

    @staticmethod
    def add_classroom(name: str, description: str = "") -> Dict:
        """添加班级。"""
        try:
            cid = ClassroomModel.create(
                name.strip(), description.strip() if description else ""
            )
            return {"success": True, "classroom_id": cid}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def update_classroom(classroom_id: int, **kwargs) -> Dict:
        """更新班级。"""
        try:
            ok = ClassroomModel.update(classroom_id, **kwargs)
            return {"success": ok}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def delete_classroom(classroom_id: int) -> Dict:
        """删除班级。"""
        try:
            ok = ClassroomModel.delete(classroom_id)
            return {"success": ok}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def get_all_classrooms() -> List[Dict]:
        """获取所有班级（含学生数）。"""
        return ClassroomModel.get_all()

    @staticmethod
    def get_classroom_by_id(classroom_id: int) -> Optional[Dict]:
        """根据 ID 获取班级。"""
        return ClassroomModel.get_by_id(classroom_id)


# 全局实例
classroom_service = ClassroomService()
