# core/auth_service.py — 认证服务

"""
用户认证与权限管理。
负责登录、登出、权限校验。
"""

import config
from core.db_manager import db
from utils.security import (
    LEGACY_ALGORITHM,
    create_password_record,
    verify_password,
)

PERMISSION_STUDENT_WRITE = "student.write"
PERMISSION_CLASSROOM_WRITE = "classroom.write"
PERMISSION_SUBJECT_WRITE = "subject.write"
PERMISSION_SCORE_WRITE = "score.write"
PERMISSION_SYSTEM_BACKUP = "system.backup"
PERMISSION_DATA_TRANSFER = "data.transfer"
PERMISSION_CARD_MANAGE = "card.manage"
PERMISSION_ACCESS_MANAGE = "access.manage"
PERMISSION_FINANCE_OPERATE = "finance.operate"
PERMISSION_LEDGER_POST = "ledger.post"
PERMISSION_FINANCE_REVIEW = "finance.review"
PERMISSION_TERMINAL_MANAGE = "terminal.manage"
PERMISSION_MONITOR_ALL = "monitor.all"

ROLE_PERMISSIONS = {
    "admin": {
        PERMISSION_STUDENT_WRITE,
        PERMISSION_CLASSROOM_WRITE,
        PERMISSION_SUBJECT_WRITE,
        PERMISSION_SCORE_WRITE,
        PERMISSION_SYSTEM_BACKUP,
        PERMISSION_DATA_TRANSFER,
        PERMISSION_CARD_MANAGE,
        PERMISSION_ACCESS_MANAGE,
        PERMISSION_FINANCE_OPERATE,
        PERMISSION_FINANCE_REVIEW,
        PERMISSION_TERMINAL_MANAGE,
        PERMISSION_MONITOR_ALL,
    },
    "teacher": {PERMISSION_SCORE_WRITE},
    "card_admin": {PERMISSION_CARD_MANAGE},
    "access_admin": {PERMISSION_ACCESS_MANAGE},
    "finance_operator": {PERMISSION_FINANCE_OPERATE},
    "finance_reviewer": {PERMISSION_FINANCE_REVIEW},
    "system": {PERMISSION_LEDGER_POST},
    "terminal_admin": {PERMISSION_TERMINAL_MANAGE},
}


class AuthService:
    """认证服务类。"""

    @staticmethod
    def has_permission(role: str | None, permission: str) -> bool:
        """判断角色是否具有指定权限。"""
        return permission in ROLE_PERMISSIONS.get(role or "", set())

    @staticmethod
    def require_permission(role: str | None, permission: str) -> None:
        """校验角色权限，无权限时抛出友好异常。"""
        if not AuthService.has_permission(role, permission):
            raise PermissionError("权限不足，无法执行此操作")

    @staticmethod
    def login(username: str, password: str) -> dict | None:
        """
        用户登录。

        Args:
            username: 用户名
            password: 原始密码

        Returns:
            成功返回用户信息字典，失败返回 None
        """
        users = db.execute_query(
            "SELECT id, username, role, created_at, password_hash, "
            "password_algorithm, password_salt, password_iterations, "
            "must_change_password FROM users WHERE username = ?",
            (username,),
        )
        if not users:
            return None

        user = users[0]
        if not verify_password(
            password=password,
            password_hash=user["password_hash"],
            algorithm=user["password_algorithm"],
            salt=user["password_salt"],
            iterations=user["password_iterations"],
        ):
            return None

        if user["password_algorithm"] == LEGACY_ALGORITHM:
            AuthService._upgrade_legacy_password(user["id"], password)

        return {
            "id": user["id"],
            "username": user["username"],
            "role": user["role"],
            "created_at": user["created_at"],
            "must_change_password": bool(user["must_change_password"]),
        }

    @staticmethod
    def _upgrade_legacy_password(user_id: int, password: str) -> None:
        """旧密码验证成功后立即升级为 PBKDF2 记录。"""
        password_record = create_password_record(password)
        db.execute_write(
            "UPDATE users SET password_hash = ?, password_algorithm = ?, "
            "password_salt = ?, password_iterations = ? WHERE id = ?",
            (
                password_record.password_hash,
                password_record.algorithm,
                password_record.salt,
                password_record.iterations,
                user_id,
            ),
        )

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
        if len(new_password) < 12:
            return False

        users = db.execute_query(
            "SELECT id, password_hash, password_algorithm, password_salt, "
            "password_iterations FROM users WHERE username = ?",
            (username,),
        )
        if not users:
            return False

        user = users[0]
        if not verify_password(
            password=old_password,
            password_hash=user["password_hash"],
            algorithm=user["password_algorithm"],
            salt=user["password_salt"],
            iterations=user["password_iterations"],
        ):
            return False

        password_record = create_password_record(new_password)
        db.execute_write(
            "UPDATE users SET password_hash = ?, password_algorithm = ?, "
            "password_salt = ?, password_iterations = ?, must_change_password = 0 "
            "WHERE id = ?",
            (
                password_record.password_hash,
                password_record.algorithm,
                password_record.salt,
                password_record.iterations,
                user["id"],
            ),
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
                st.switch_page(config.LOGIN_PAGE)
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
                st.switch_page(config.LOGIN_PAGE)
                return
            if st.session_state.get("role") != "admin":
                st.error("权限不足：需要管理员权限")
                st.stop()
            return func(*args, **kwargs)

        return wrapper


# 全局实例
auth = AuthService()
