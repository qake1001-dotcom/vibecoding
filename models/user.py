# models/user.py — 用户数据模型

"""
用户数据模型。
定义用户表的结构和操作接口。
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from core.db_manager import db


class UserModel:
    """用户数据模型。"""

    @staticmethod
    def create(username: str, password_hash: str, role: str = "teacher") -> int:
        """
        创建新用户。

        Args:
            username: 用户名
            password_hash: 加密后的密码
            role: 角色（admin/teacher）

        Returns:
            新用户 ID
        """
        return db.execute_insert(
            "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
            (username, password_hash, role)
        )

    @staticmethod
    def authenticate(username: str, password_hash: str) -> dict:
        """
        验证用户登录。

        Args:
            username: 用户名
            password_hash: 加密后的密码

        Returns:
            用户字典，验证失败返回 None
        """
        results = db.execute_query(
            "SELECT * FROM users WHERE username = ? AND password_hash = ?",
            (username, password_hash)
        )
        return results[0] if results else None

    @staticmethod
    def get_by_username(username: str) -> dict:
        """根据用户名查询用户。"""
        results = db.execute_query(
            "SELECT id, username, role, created_at FROM users WHERE username = ?",
            (username,)
        )
        return results[0] if results else None

    @staticmethod
    def get_all_users() -> list:
        """获取所有用户列表（不含密码）。"""
        return db.execute_query(
            "SELECT id, username, role, created_at FROM users ORDER BY id"
        )

    @staticmethod
    def update_role(user_id: int, role: str) -> bool:
        """
        更新用户角色。

        Args:
            user_id: 用户 ID
            role: 新角色

        Returns:
            是否更新成功
        """
        return db.execute_write(
            "UPDATE users SET role = ? WHERE id = ?",
            (role, user_id)
        ) > 0

    @staticmethod
    def delete(user_id: int) -> bool:
        """
        删除用户。

        Args:
            user_id: 用户 ID

        Returns:
            是否删除成功
        """
        return db.execute_write(
            "DELETE FROM users WHERE id = ?",
            (user_id,)
        ) > 0
