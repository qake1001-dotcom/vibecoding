"""系统备份、恢复与运行状态服务。"""

import base64
import binascii
import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Dict, List

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.base import CipherContext

import config
from core.audit_service import audit_service
from core.auth_service import PERMISSION_SYSTEM_BACKUP, AuthService
from core.db_manager import CURRENT_SCHEMA_VERSION, db


class SystemService:
    """提供加密、轮换、校验和审计的数据库备份恢复能力。"""

    BACKUP_MAGIC = b"SIMSBK1\x00"
    NONCE_SIZE = 12
    TAG_SIZE = 16
    BLOCK_SIZE = 1024 * 1024

    @staticmethod
    def backup_database(
        *, actor_role: str | None, actor_username: str | None = None
    ) -> str:
        """创建 AES-256-GCM 加密的一致性备份、元数据和审计记录。"""
        AuthService.require_permission(actor_role, PERMISSION_SYSTEM_BACKUP)
        audit_service.build_entry(
            actor_username, actor_role, "database.backup", "database_backup"
        )
        encryption_key = SystemService._get_encryption_key()
        plaintext_path = Path(db.backup_database())
        encrypted_path = plaintext_path.with_suffix(".simsbak")
        try:
            metadata = SystemService._inspect_database(plaintext_path)
            plaintext_sha256 = SystemService._file_hash(plaintext_path)
            SystemService._encrypt_file(plaintext_path, encrypted_path, encryption_key)
            metadata.update(
                {
                    "filename": encrypted_path.name,
                    "sha256": SystemService._file_hash(encrypted_path),
                    "plaintext_sha256": plaintext_sha256,
                    "encryption": {
                        "algorithm": "AES-256-GCM",
                        "format_version": 1,
                    },
                    "created_at": datetime.now().astimezone().isoformat(),
                }
            )
            SystemService._metadata_path(encrypted_path).write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            encrypted_path.unlink(missing_ok=True)
            SystemService._metadata_path(encrypted_path).unlink(missing_ok=True)
            raise
        finally:
            plaintext_path.unlink(missing_ok=True)
        try:
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                db._insert_audit_log(
                    connection,
                    audit_service.build_entry(
                        actor_username,
                        actor_role,
                        "database.backup",
                        "database_backup",
                        {
                            "filename": encrypted_path.name,
                            "sha256": metadata["sha256"],
                            "encryption": "AES-256-GCM",
                        },
                        metadata["sha256"][:16],
                    ),
                )
        except Exception:
            encrypted_path.unlink(missing_ok=True)
            SystemService._metadata_path(encrypted_path).unlink(missing_ok=True)
            raise
        SystemService._rotate_backups()
        return str(encrypted_path)

    @staticmethod
    def restore_database(
        filename: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """校验并恢复指定备份，失败时恢复操作前数据库。"""
        AuthService.require_permission(actor_role, PERMISSION_SYSTEM_BACKUP)
        audit_service.build_entry(
            actor_username, actor_role, "database.restore", "database_restore"
        )
        backup_path = SystemService._resolve_backup(filename)
        validation = SystemService.validate_backup(backup_path.name)
        if not validation["valid"]:
            raise ValueError(validation["error"])

        pre_restore_path = Path(
            SystemService.backup_database(
                actor_role=actor_role, actor_username=actor_username
            )
        )
        database_path = Path(db.db_path)
        replacement_path = database_path.with_suffix(".restore.tmp")
        try:
            SystemService._decrypt_file(
                backup_path, replacement_path, SystemService._get_encryption_key()
            )
            os.replace(replacement_path, database_path)
            SystemService._remove_wal_sidecars(database_path)
            restored = SystemService._inspect_database(database_path)
            if restored["integrity"] != "ok":
                raise RuntimeError("恢复后数据库完整性检查失败")
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                db._insert_audit_log(
                    connection,
                    audit_service.build_entry(
                        actor_username,
                        actor_role,
                        "database.restore",
                        "database_restore",
                        {
                            "source": backup_path.name,
                            "source_sha256": validation["sha256"],
                            "pre_restore_backup": pre_restore_path.name,
                        },
                        validation["sha256"][:16],
                    ),
                )
            return {
                "success": True,
                "source": backup_path.name,
                "pre_restore_backup": pre_restore_path.name,
                "schema_version": restored["schema_version"],
            }
        except Exception:
            replacement_path.unlink(missing_ok=True)
            SystemService._decrypt_file(
                pre_restore_path,
                replacement_path,
                SystemService._get_encryption_key(),
            )
            os.replace(replacement_path, database_path)
            SystemService._remove_wal_sidecars(database_path)
            raise

    @staticmethod
    def validate_backup(filename: str) -> Dict:
        """验证备份路径、密文摘要、GCM 标签、SQLite 完整性和迁移版本。"""
        decrypted_path: Path | None = None
        try:
            backup_path = SystemService._resolve_backup(filename)
            metadata_path = SystemService._metadata_path(backup_path)
            if not metadata_path.is_file():
                raise ValueError("备份元数据文件不存在")
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            if metadata.get("encryption", {}).get("algorithm") != "AES-256-GCM":
                raise ValueError("备份加密算法不受支持")
            file_hash = SystemService._file_hash(backup_path)
            if metadata.get("sha256") != file_hash:
                raise ValueError("备份密文摘要不一致")

            with tempfile.NamedTemporaryFile(
                prefix="sims_validate_",
                suffix=".db",
                dir=config.BACKUP_DIR,
                delete=False,
            ) as temporary_file:
                decrypted_path = Path(temporary_file.name)
            SystemService._decrypt_file(
                backup_path, decrypted_path, SystemService._get_encryption_key()
            )
            plaintext_hash = SystemService._file_hash(decrypted_path)
            if metadata.get("plaintext_sha256") != plaintext_hash:
                raise ValueError("备份明文摘要不一致")
            inspected = SystemService._inspect_database(decrypted_path)
            if inspected["integrity"] != "ok":
                raise ValueError("备份数据库完整性检查失败")
            if inspected["schema_version"] != CURRENT_SCHEMA_VERSION:
                raise ValueError("备份数据库版本与当前程序不一致")
            return {"valid": True, "sha256": file_hash, **inspected}
        except Exception as error:
            return {"valid": False, "error": str(error)}
        finally:
            if decrypted_path is not None:
                decrypted_path.unlink(missing_ok=True)

    @staticmethod
    def get_backup_files() -> List[Dict]:
        """获取备份文件元数据，不返回文件内容。"""
        backup_files = sorted(
            Path(config.BACKUP_DIR).glob("sims_backup_*.simsbak"), reverse=True
        )
        return [
            {
                "filename": file.name,
                "size_kb": round(file.stat().st_size / 1024, 1),
                "modified_at": file.stat().st_mtime,
                "has_metadata": SystemService._metadata_path(file).exists(),
            }
            for file in backup_files
        ]

    @staticmethod
    def _resolve_backup(filename: str) -> Path:
        """将文件名限制在配置的备份目录内。"""
        backup_dir = Path(config.BACKUP_DIR).resolve()
        backup_path = (backup_dir / Path(filename).name).resolve()
        if backup_path.parent != backup_dir or not backup_path.is_file():
            raise FileNotFoundError("指定备份文件不存在")
        return backup_path

    @staticmethod
    def _inspect_database(path: Path) -> Dict:
        """读取数据库完整性、迁移版本和核心表数量。"""
        with closing(sqlite3.connect(path)) as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            version_row = connection.execute(
                "SELECT MAX(version) FROM schema_migrations"
            ).fetchone()
            counts = {}
            for table in ("users", "classrooms", "subjects", "students", "scores"):
                counts[table] = connection.execute(
                    f"SELECT COUNT(*) FROM {table}"
                ).fetchone()[0]
        return {
            "integrity": integrity,
            "schema_version": int(version_row[0] or 0),
            "counts": counts,
        }

    @staticmethod
    def _file_hash(path: Path) -> str:
        """计算文件 SHA-256。"""
        calculator = hashlib.sha256()
        with path.open("rb") as file:
            for block in iter(lambda: file.read(64 * 1024), b""):
                calculator.update(block)
        return calculator.hexdigest()

    @staticmethod
    def _get_encryption_key() -> bytes:
        """读取并校验标准 Base64 编码的 256 位备份密钥。"""
        configured_key = config.BACKUP_ENCRYPTION_KEY
        if not configured_key:
            raise RuntimeError("未配置 BACKUP_ENCRYPTION_KEY，无法创建或恢复加密备份")
        try:
            key = base64.b64decode(configured_key, validate=True)
        except (binascii.Error, ValueError) as error:
            raise RuntimeError("BACKUP_ENCRYPTION_KEY 必须是有效的标准 Base64") from error
        if len(key) != 32:
            raise RuntimeError("BACKUP_ENCRYPTION_KEY 解码后必须正好为 32 字节")
        return key

    @staticmethod
    def _encrypt_file(source: Path, destination: Path, key: bytes) -> None:
        """使用流式 AES-256-GCM 加密文件。"""
        nonce = os.urandom(SystemService.NONCE_SIZE)
        encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
        encryptor.authenticate_additional_data(SystemService.BACKUP_MAGIC)
        try:
            with source.open("rb") as source_file, destination.open("wb") as output:
                output.write(SystemService.BACKUP_MAGIC)
                output.write(nonce)
                SystemService._transform_stream(source_file, output, encryptor)
                output.write(encryptor.tag)
        except Exception:
            destination.unlink(missing_ok=True)
            raise

    @staticmethod
    def _decrypt_file(source: Path, destination: Path, key: bytes) -> None:
        """校验 GCM 标签并流式解密备份文件。"""
        minimum_size = (
            len(SystemService.BACKUP_MAGIC)
            + SystemService.NONCE_SIZE
            + SystemService.TAG_SIZE
        )
        if source.stat().st_size < minimum_size:
            raise ValueError("加密备份文件格式无效")
        try:
            with source.open("rb") as source_file:
                magic = source_file.read(len(SystemService.BACKUP_MAGIC))
                if magic != SystemService.BACKUP_MAGIC:
                    raise ValueError("加密备份文件格式无效")
                nonce = source_file.read(SystemService.NONCE_SIZE)
                source_file.seek(-SystemService.TAG_SIZE, os.SEEK_END)
                tag = source_file.read(SystemService.TAG_SIZE)
                ciphertext_size = source.stat().st_size - minimum_size
                source_file.seek(
                    len(SystemService.BACKUP_MAGIC) + SystemService.NONCE_SIZE
                )
                decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
                decryptor.authenticate_additional_data(SystemService.BACKUP_MAGIC)
                with destination.open("wb") as output:
                    SystemService._transform_stream(
                        source_file, output, decryptor, ciphertext_size
                    )
        except InvalidTag as error:
            destination.unlink(missing_ok=True)
            raise ValueError("备份认证失败，文件可能被篡改或加密密钥不正确") from error
        except Exception:
            destination.unlink(missing_ok=True)
            raise

    @staticmethod
    def _transform_stream(
        source: BinaryIO,
        destination: BinaryIO,
        transformor: CipherContext,
        remaining: int | None = None,
    ) -> None:
        """分块执行加密或解密转换并完成认证。"""
        while remaining is None or remaining > 0:
            read_size = SystemService.BLOCK_SIZE
            if remaining is not None:
                read_size = min(read_size, remaining)
            block = source.read(read_size)
            if not block:
                break
            destination.write(transformor.update(block))
            if remaining is not None:
                remaining -= len(block)
        if remaining not in (None, 0):
            raise ValueError("加密备份文件长度无效")
        destination.write(transformor.finalize())

    @staticmethod
    def _metadata_path(backup_path: Path) -> Path:
        """返回备份元数据文件路径。"""
        return backup_path.with_suffix(".json")

    @staticmethod
    def _rotate_backups() -> None:
        """删除超过配置数量的最旧自动备份及其元数据。"""
        files = sorted(
            Path(config.BACKUP_DIR).glob("sims_backup_*.simsbak"), reverse=True
        )
        for backup_path in files[config.BACKUP_MAX_COUNT :]:
            SystemService._metadata_path(backup_path).unlink(missing_ok=True)
            backup_path.unlink(missing_ok=True)

    @staticmethod
    def _remove_wal_sidecars(database_path: Path) -> None:
        """替换数据库后清理旧 WAL 旁路文件。"""
        Path(f"{database_path}-wal").unlink(missing_ok=True)
        Path(f"{database_path}-shm").unlink(missing_ok=True)


system_service = SystemService()
