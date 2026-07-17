"""项目模块职责边界测试。"""

import ast
from pathlib import Path


def test_pages_do_not_import_database_or_models() -> None:
    """展示层不得直接导入数据库管理器或模型层。"""
    violations = []
    for page_file in Path("pages").glob("*.py"):
        syntax_tree = ast.parse(
            page_file.read_text(encoding="utf-8-sig"), filename=str(page_file)
        )
        for node in ast.walk(syntax_tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "core.db_manager" or node.module.startswith("models"):
                    violations.append(f"{page_file}:{node.lineno}:{node.module}")

    assert not violations, "页面越层导入: " + ", ".join(violations)
