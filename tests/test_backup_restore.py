"""数据库加密备份恢复与轮换测试。"""

import base64

from pathlib import Path

import config
import core.system_service as system_service_module
from core.db_manager import DatabaseManager
from core.system_service import SystemService


TEST_BACKUP_KEY = base64.b64encode(bytes(range(32))).decode("ascii")


def configure_backup(monkeypatch, backup_dir: Path) -> None:
    """配置隔离备份目录和测试专用加密密钥。"""
    monkeypatch.setattr(config, "BACKUP_DIR", backup_dir)
    monkeypatch.setattr(config, "BACKUP_ENCRYPTION_KEY", TEST_BACKUP_KEY)


def test_backup_restore_round_trip(tmp_path, monkeypatch) -> None:
    """独立数据库应能备份、修改、恢复并保留恢复审计。"""
    database = DatabaseManager(str(tmp_path / "source.db"))
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(system_service_module, "db", database)
    configure_backup(monkeypatch, backup_dir)
    monkeypatch.setattr(config, "BACKUP_MAX_COUNT", 10)
    database.execute_insert("INSERT INTO classrooms (name) VALUES (?)", ("恢复前班级",))

    backup_path = Path(
        SystemService.backup_database(
            actor_role="admin", actor_username="restore_admin"
        )
    )
    assert backup_path.suffix == ".simsbak"
    assert not backup_path.with_suffix(".db").exists()
    assert backup_path.read_bytes()[:8] == SystemService.BACKUP_MAGIC
    database.execute_write(
        "UPDATE classrooms SET name = ? WHERE name = ?",
        ("恢复后修改", "恢复前班级"),
    )
    result = SystemService.restore_database(
        backup_path.name,
        actor_role="admin",
        actor_username="restore_admin",
    )

    assert result["success"]
    assert database.execute_query(
        "SELECT name FROM classrooms WHERE name = ?", ("恢复前班级",)
    ) == [{"name": "恢复前班级"}]
    assert database.execute_query(
        "SELECT action FROM audit_logs WHERE action = ?", ("database.restore",)
    ) == [{"action": "database.restore"}]


def test_tampered_backup_is_rejected(tmp_path, monkeypatch) -> None:
    """备份文件摘要变化后必须拒绝恢复。"""
    database = DatabaseManager(str(tmp_path / "tamper_source.db"))
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(system_service_module, "db", database)
    configure_backup(monkeypatch, backup_dir)
    backup_path = Path(
        SystemService.backup_database(
            actor_role="admin", actor_username="restore_admin"
        )
    )
    with backup_path.open("ab") as file:
        file.write(b"tampered")

    validation = SystemService.validate_backup(backup_path.name)

    assert not validation["valid"]
    assert "摘要" in validation["error"] or "完整性" in validation["error"]


def test_backup_rotation_removes_oldest_files(tmp_path, monkeypatch) -> None:
    """自动备份数量超过上限时应删除最旧文件及元数据。"""
    database = DatabaseManager(str(tmp_path / "rotation_source.db"))
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(system_service_module, "db", database)
    configure_backup(monkeypatch, backup_dir)
    monkeypatch.setattr(config, "BACKUP_MAX_COUNT", 2)

    for index in range(3):
        database.execute_insert(
            "INSERT INTO classrooms (name) VALUES (?)", (f"轮换班级{index}",)
        )
        SystemService.backup_database(
            actor_role="admin", actor_username="restore_admin"
        )

    backups = list(backup_dir.glob("sims_backup_*.simsbak"))
    metadata = list(backup_dir.glob("sims_backup_*.json"))
    assert len(backups) == 2
    assert len(metadata) == 2


def test_wrong_encryption_key_is_rejected(tmp_path, monkeypatch) -> None:
    """使用错误密钥时必须拒绝验证且不残留解密文件。"""
    database = DatabaseManager(str(tmp_path / "wrong_key_source.db"))
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(system_service_module, "db", database)
    configure_backup(monkeypatch, backup_dir)
    backup_path = Path(
        SystemService.backup_database(
            actor_role="admin", actor_username="restore_admin"
        )
    )
    monkeypatch.setattr(
        config,
        "BACKUP_ENCRYPTION_KEY",
        base64.b64encode(bytes(reversed(range(32)))).decode("ascii"),
    )

    validation = SystemService.validate_backup(backup_path.name)

    assert not validation["valid"]
    assert "密钥" in validation["error"] or "篡改" in validation["error"]
    assert not list(backup_dir.glob("sims_validate_*.db"))


def test_missing_encryption_key_prevents_plaintext_backup(tmp_path, monkeypatch) -> None:
    """缺少密钥时不得创建明文或伪加密备份。"""
    database = DatabaseManager(str(tmp_path / "missing_key_source.db"))
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(system_service_module, "db", database)
    monkeypatch.setattr(config, "BACKUP_DIR", backup_dir)
    monkeypatch.setattr(config, "BACKUP_ENCRYPTION_KEY", None)

    try:
        SystemService.backup_database(
            actor_role="admin", actor_username="restore_admin"
        )
    except RuntimeError as error:
        assert "BACKUP_ENCRYPTION_KEY" in str(error)
    else:
        raise AssertionError("缺少加密密钥时备份未被拒绝")
    assert not list(backup_dir.glob("sims_backup_*"))


def test_restore_failure_rolls_back_from_encrypted_pre_restore_backup(
    tmp_path, monkeypatch
) -> None:
    """恢复替换数据库后发生异常时应从加密预备份回滚。"""
    database = DatabaseManager(str(tmp_path / "rollback_source.db"))
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(system_service_module, "db", database)
    configure_backup(monkeypatch, backup_dir)
    database.execute_insert("INSERT INTO classrooms (name) VALUES (?)", ("备份状态",))
    source_backup = Path(
        SystemService.backup_database(
            actor_role="admin", actor_username="restore_admin"
        )
    )
    database.execute_write(
        "UPDATE classrooms SET name = ? WHERE name = ?",
        ("恢复前当前状态", "备份状态"),
    )
    original_insert_audit = database._insert_audit_log

    def fail_restore_audit(connection, audit) -> None:
        """仅在恢复审计阶段模拟故障。"""
        if audit["action"] == "database.restore":
            raise RuntimeError("模拟恢复审计失败")
        original_insert_audit(connection, audit)

    monkeypatch.setattr(database, "_insert_audit_log", fail_restore_audit)

    try:
        SystemService.restore_database(
            source_backup.name,
            actor_role="admin",
            actor_username="restore_admin",
        )
    except RuntimeError as error:
        assert "模拟恢复审计失败" in str(error)
    else:
        raise AssertionError("恢复审计故障未触发回滚")

    assert database.execute_query(
        "SELECT name FROM classrooms WHERE name = ?", ("恢复前当前状态",)
    ) == [{"name": "恢复前当前状态"}]
    assert not Path(database.db_path).with_suffix(".restore.tmp").exists()
