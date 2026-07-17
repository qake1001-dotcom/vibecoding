"""用户认证与密码安全测试。"""

import config
from core.auth_service import AuthService
from core.db_manager import db
from utils.security import (
    LEGACY_ALGORITHM,
    PBKDF2_ALGORITHM,
    create_legacy_password_hash,
    create_password_record,
    verify_password,
)


class TestPasswordSecurity:
    """密码摘要安全原语测试。"""

    def test_random_salts_produce_different_hashes(self) -> None:
        first = create_password_record("TestPassword_2026!")
        second = create_password_record("TestPassword_2026!")

        assert first.salt != second.salt
        assert first.password_hash != second.password_hash

    def test_verify_pbkdf2_password(self) -> None:
        record = create_password_record("TestPassword_2026!")

        assert verify_password(
            "TestPassword_2026!",
            record.password_hash,
            record.algorithm,
            record.salt,
            record.iterations,
        )
        assert not verify_password(
            "wrong",
            record.password_hash,
            record.algorithm,
            record.salt,
            record.iterations,
        )


class TestAuthService:
    """认证服务登录和密码升级测试。"""

    def test_login_success(self) -> None:
        user = AuthService.login("admin", config.DEFAULT_ADMIN_PASSWORD)

        assert user is not None
        assert user["username"] == "admin"
        assert "password_hash" not in user

    def test_login_wrong_password(self) -> None:
        assert AuthService.login("admin", "wrong") is None

    def test_login_wrong_username(self) -> None:
        assert AuthService.login("nonexistent", config.DEFAULT_ADMIN_PASSWORD) is None

    def test_legacy_password_is_upgraded_after_login(self) -> None:
        username = "legacy_user"
        password = "LegacyPassword_2026!"
        db.execute_insert(
            "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
            (username, create_legacy_password_hash(password), "teacher"),
        )

        user = AuthService.login(username, password)
        stored_user = db.execute_query(
            "SELECT password_algorithm, password_salt, password_iterations "
            "FROM users WHERE username = ?",
            (username,),
        )[0]

        assert user is not None
        assert stored_user["password_algorithm"] == PBKDF2_ALGORITHM
        assert stored_user["password_salt"]
        assert stored_user["password_iterations"] >= 600_000
        db.execute_write("DELETE FROM users WHERE username = ?", (username,))

    def test_change_password_uses_pbkdf2_and_clears_force_flag(self) -> None:
        username = "password_change_user"
        old_password = "OldPassword_2026!"
        new_password = "NewPassword_2026!"
        record = create_password_record(old_password)
        db.execute_insert(
            "INSERT INTO users (username, password_hash, password_algorithm, "
            "password_salt, password_iterations, role) VALUES (?, ?, ?, ?, ?, ?)",
            (
                username,
                record.password_hash,
                record.algorithm,
                record.salt,
                record.iterations,
                "teacher",
            ),
        )

        assert AuthService.change_password(username, old_password, new_password)
        assert AuthService.login(username, old_password) is None
        assert AuthService.login(username, new_password) is not None
        stored_user = db.execute_query(
            "SELECT password_algorithm, must_change_password FROM users "
            "WHERE username = ?",
            (username,),
        )[0]
        assert stored_user["password_algorithm"] == PBKDF2_ALGORITHM
        assert stored_user["must_change_password"] == 0
        db.execute_write("DELETE FROM users WHERE username = ?", (username,))

    def test_change_password_rejects_short_password(self) -> None:
        assert not AuthService.change_password(
            "admin", config.DEFAULT_ADMIN_PASSWORD, "short"
        )

    def test_legacy_algorithm_constant_is_stable(self) -> None:
        assert LEGACY_ALGORITHM == "sha256_legacy"
