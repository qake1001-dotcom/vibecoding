"""密码哈希和签名相关的无状态安全工具。"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass

PBKDF2_ALGORITHM = "pbkdf2_sha256"
PBKDF2_ITERATIONS = 600_000
LEGACY_ALGORITHM = "sha256_legacy"
LEGACY_SALT = "sims_default_salt_2026"


@dataclass(frozen=True)
class PasswordRecord:
    """可持久化的密码摘要记录。"""

    password_hash: str
    salt: str
    iterations: int
    algorithm: str = PBKDF2_ALGORITHM


def create_password_record(
    password: str, iterations: int = PBKDF2_ITERATIONS
) -> PasswordRecord:
    """
    使用随机盐创建 PBKDF2-HMAC-SHA256 密码记录。

    Args:
        password: 原始密码
        iterations: PBKDF2 迭代次数

    Returns:
        密码摘要、盐值、迭代次数和算法信息
    """
    if not password:
        raise ValueError("密码不能为空")
    if iterations < PBKDF2_ITERATIONS:
        raise ValueError("PBKDF2 迭代次数低于系统安全基线")

    salt_bytes = secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt_bytes, iterations
    ).hex()
    return PasswordRecord(
        password_hash=password_hash,
        salt=salt_bytes.hex(),
        iterations=iterations,
    )


def create_legacy_password_hash(password: str) -> str:
    """创建仅用于兼容现有账户的旧版固定盐 SHA-256 摘要。"""
    return hashlib.sha256((password + LEGACY_SALT).encode("utf-8")).hexdigest()


def verify_password(
    password: str,
    password_hash: str,
    algorithm: str,
    salt: str | None = None,
    iterations: int | None = None,
) -> bool:
    """
    根据记录的算法参数验证密码。

    Args:
        password: 待验证的原始密码
        password_hash: 已保存的密码摘要
        algorithm: 摘要算法标识
        salt: PBKDF2 十六进制盐值
        iterations: PBKDF2 迭代次数

    Returns:
        密码是否匹配
    """
    if algorithm == LEGACY_ALGORITHM:
        candidate = create_legacy_password_hash(password)
    elif algorithm == PBKDF2_ALGORITHM and salt and iterations:
        try:
            salt_bytes = bytes.fromhex(salt)
        except ValueError:
            return False
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt_bytes, iterations
        ).hex()
    else:
        return False

    return hmac.compare_digest(candidate, password_hash)
