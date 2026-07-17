"""Phase 10 发布候选配置边界测试。"""

import os
from pathlib import Path
import subprocess
import sys

import pytest


def run_config_import(overrides: dict[str, str]) -> subprocess.CompletedProcess:
    """在独立解释器中加载配置并返回执行结果。"""
    environment = os.environ.copy()
    environment.update(overrides)
    return subprocess.run(
        [sys.executable, "-c", "import config"],
        cwd=Path.cwd(),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_pyinstaller_spec_uses_launcher_and_includes_runtime_assets() -> None:
    """候选包必须使用桌面启动器并包含 Streamlit 动态模块、页面和静态资源。"""
    source = Path("SIMS.spec").read_text(encoding="utf-8")

    assert "utils/desktop_launcher.py" in source
    assert "collect_data_files('streamlit')" in source
    assert "collect_submodules('streamlit')" in source
    assert "('pages', 'pages')" in source
    assert "('assets', 'assets')" in source
    assert "console=False" in source


def test_desktop_launcher_honors_configured_runtime_home() -> None:
    """数据库、备份、导入和日志目录必须统一创建在 SIMS_HOME。"""
    source = Path("utils/desktop_launcher.py").read_text(encoding="utf-8")

    assert "runtime_home = Path(os.environ.setdefault(\"SIMS_HOME\"" in source
    assert "runtime_home / relative_path" in source
    assert "executable_dir / relative_path" not in source


def test_database_logging_creates_fresh_runtime_log_directory() -> None:
    """全新 SIMS_HOME 中配置日志前必须先创建日志目录。"""
    source = Path("core/db_manager.py").read_text(encoding="utf-8")
    mkdir_position = source.index("config.LOG_DIR.mkdir")
    logging_position = source.index("logging.basicConfig")

    assert mkdir_position < logging_position


@pytest.mark.parametrize(
    "name",
    [
        "PAYMENT_PENDING_ALERT_MINUTES",
        "DEVICE_OFFLINE_ALERT_MINUTES",
        "OFFLINE_ALLOWANCE_EXPIRY_ALERT_MINUTES",
    ],
)
def test_monitoring_thresholds_reject_invalid_values(name: str) -> None:
    """告警阈值必须拒绝零值，防止启动后持续误报。"""
    result = run_config_import({name: "0"})

    assert result.returncode != 0
