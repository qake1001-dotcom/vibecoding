"""PyInstaller Windows 桌面启动器。"""

import os
import sys
from pathlib import Path


def main() -> None:
    """从打包资源启动 Streamlit，并将运行数据保存在程序目录。"""
    bundle_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).parent.parent))
    executable_dir = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else bundle_dir
    )
    runtime_home = Path(os.environ.setdefault("SIMS_HOME", str(executable_dir))).resolve()
    for relative_path in ("data", "data/backups", "data/imports", "logs"):
        (runtime_home / relative_path).mkdir(parents=True, exist_ok=True)
    os.chdir(bundle_dir)

    from streamlit.web import cli as streamlit_cli

    sys.argv = [
        "streamlit",
        "run",
        str(bundle_dir / "app.py"),
        "--server.headless=false",
        "--global.developmentMode=false",
        "--browser.gatherUsageStats=false",
    ]
    raise SystemExit(streamlit_cli.main())


if __name__ == "__main__":
    main()
