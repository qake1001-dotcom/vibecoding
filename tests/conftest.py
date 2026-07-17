"""pytest 测试环境配置，确保测试与正式数据库完全隔离。"""

import hashlib
import base64
import os
import sys
import tempfile
from pathlib import Path

project_root = Path(__file__).parent.parent
production_db_path = project_root / "data" / "sims.db"
temporary_directory = tempfile.TemporaryDirectory(prefix="sims_tests_")
test_db_path = Path(temporary_directory.name) / "sims_test.db"


def _calculate_file_hash(file_path: Path) -> str | None:
    """计算文件 SHA-256 摘要，文件不存在时返回 None。"""
    if not file_path.exists():
        return None
    hash_calculator = hashlib.sha256()
    with file_path.open("rb") as file:
        for data_block in iter(lambda: file.read(64 * 1024), b""):
            hash_calculator.update(data_block)
    return hash_calculator.hexdigest()


initial_production_db_hash = _calculate_file_hash(production_db_path)

if "config" in sys.modules or "core.db_manager" in sys.modules:
    raise RuntimeError("测试数据库路径设置过晚：业务配置已在 pytest 隔离前加载")

os.environ["DB_PATH"] = str(test_db_path)
os.environ.setdefault("ADMIN_USERNAME", "admin")
os.environ.setdefault("ADMIN_PASSWORD", "TestAdmin_2026_Strong!")
os.environ.setdefault(
    "CARD_MASTER_KEY", base64.b64encode(bytes(range(32))).decode("ascii")
)
os.environ.setdefault(
    "DEVICE_MASTER_KEY", base64.b64encode(bytes(range(64, 96))).decode("ascii")
)
os.environ.setdefault(
    "PAYMENT_SANDBOX_MASTER_KEY",
    base64.b64encode(bytes(range(96, 128))).decode("ascii"),
)


def pytest_sessionfinish(session, exitstatus) -> None:
    """测试结束时确认正式数据库未被修改。"""
    del session, exitstatus
    final_production_db_hash = _calculate_file_hash(production_db_path)
    if final_production_db_hash != initial_production_db_hash:
        raise RuntimeError("测试期间正式数据库发生变化，已触发数据隔离保护")


def pytest_unconfigure(config) -> None:
    """pytest 完成退出流程后清理临时数据库目录。"""
    del config
    temporary_directory.cleanup()
