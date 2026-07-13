# core/auth_service.py — 认证服务

"""
用户认证与权限管理。
负责登录、登出、权限校验。
"""

import hashlib
import config
from core.db_manager import db


class AuthService:
    """认证服务类。"""

    @staticmethod
    def hash_password(password: str, salt: str = "sims_default_salt_2026") -> str:
        """
        对密码进行 SHA256 加盐哈希。

        Args:
            password: 原始密码
            salt: 盐值

        Returns:
            哈希后的密码字符串
        """
        return hashlib.sha256((password + salt).encode("utf-8")).hexdigest()

    @staticmethod
    def login(username: str, password: str) -> dict:
        """
        用户登录。

        Args:
            username: 用户名
            password: 原始密码

        Returns:
            成功返回用户信息字典，失败返回 None
        """
        password_hash = AuthService.hash_password(password)
        user = db.execute_query(
            "SELECT id, username, role, created_at FROM users WHERE username = ? AND password_hash = ?",
            (username, password_hash)
        )
        return user[0] if user else None

    @staticmethod
    def change_password(username: str, old_password: str, new_password: str) -> bool:
        """
        修改密码。

        Args:
            username: 用户名
            old_password: 旧密码
            new_password: 新密码

        Returns:
            是否修改成功
        """
        # 验证旧密码
        old_hash = AuthService.hash_password(old_password)
        user = db.execute_query(
            "SELECT id FROM users WHERE username = ? AND password_hash = ?",
            (username, old_hash)
        )
        if not user:
            return False

        # 更新为新密码
        new_hash = AuthService.hash_password(new_password)
        db.execute_write(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (new_hash, user[0]["id"])
        )
        return True

    @staticmethod
    def check_login() -> bool:
        """
        检查当前 session 是否已登录。

        Returns:
            已登录返回 True
        """
        import streamlit as st
        return st.session_state.get("logged_in", False)

    @staticmethod
    def logout():
        """清除登录状态。"""
        import streamlit as st
        st.session_state["logged_in"] = False
        st.session_state["username"] = None
        st.session_state["role"] = None

    @staticmethod
    def require_login(func):
        """
        登录装饰器。
        如果未登录，重定向到登录页面。
        """
        import streamlit as st

        def wrapper(*args, **kwargs):
            if not AuthService.check_login():
                st.switch_page("pages/00_登录.py")
                return
            return func(*args, **kwargs)
        return wrapper

    @staticmethod
    def require_admin(func):
        """
        管理员权限装饰器。
        """
        import streamlit as st

        def wrapper(*args, **kwargs):
            if not AuthService.check_login():
                st.switch_page("pages/00_登录.py")
                return
            if st.session_state.get("role") != "admin":
                st.error("权限不足：需要管理员权限")
                st.stop()
            return func(*args, **kwargs)
        return wrapper


# 全局实例
auth = AuthService()
