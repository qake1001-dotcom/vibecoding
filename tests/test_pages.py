"""Streamlit 页面路由与渲染测试。"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import config


@pytest.mark.parametrize("page_path", list(config.PAGE_ROUTES.values()))
def test_authenticated_page_renders_without_exception(page_path: str) -> None:
    """所有已配置业务页面必须能在登录状态下完成脚本执行。"""
    page_file = Path(page_path)
    assert page_file.is_file()

    app_test = AppTest.from_file(str(page_file))
    app_test.session_state["logged_in"] = True
    app_test.session_state["username"] = "page_test_admin"
    app_test.session_state["role"] = "admin"
    app_test.run(timeout=15)

    assert not app_test.exception


def test_data_transfer_page_uses_service_layer() -> None:
    """导入导出页面不得自行编排学生写入或直接访问数据库。"""
    page_path = Path("pages/05_数据导入导出.py")
    source = page_path.read_text(encoding="utf-8")

    assert "data_transfer_service.import_students" in source
    assert "data_transfer_service.import_scores" in source
    assert "data_transfer_service.export_students" in source
    assert "data_transfer_service.export_scores" in source
    assert "student_service.add_student" not in source
    assert "db.execute" not in source
