# pages/01_🏠_首页.py — 系统首页

"""
学生信息管理系统 — 首页仪表盘。
展示系统概览、快捷入口和最新数据。
"""

import sys
from pathlib import Path

import streamlit as st

# 添加项目根目录到路径
sys.path.insert(0, str(Path(__file__).parent.parent))

import config

# 登录检查
if not st.session_state.get("logged_in", False):
    st.switch_page("pages/00_登录.py")
    st.stop()

from core.db_manager import db

# ─────────────────────────────────────────────
# 页面配置
# ─────────────────────────────────────────────
st.set_page_config(
    page_title=config.PAGE_TITLE,
    page_icon=config.PAGE_ICON,
    layout=config.PAGE_LAYOUT,
    initial_sidebar_state="expanded",
)

# ─────────────────────────────────────────────
# 页面标题
# ─────────────────────────────────────────────
st.title(f"{config.PAGE_ICON} {config.PAGE_TITLE}")
st.markdown("---")

# ─────────────────────────────────────────────
# 数据概览卡片
# ─────────────────────────────────────────────
col1, col2, col3, col4 = st.columns(4)

try:
    student_count = db.get_table_count("students")
    classroom_count = db.get_table_count("classrooms")
    subject_count = db.get_table_count("subjects")
    score_count = db.get_table_count("scores")
except Exception:
    student_count = 0
    classroom_count = 0
    subject_count = 0
    score_count = 0

with col1:
    st.metric("👨‍🎓 学生总数", student_count)
with col2:
    st.metric("🏫 班级数量", classroom_count)
with col3:
    st.metric("📚 科目数量", subject_count)
with col4:
    st.metric("📝 成绩记录", score_count)

st.markdown("---")

# ─────────────────────────────────────────────
# 快捷操作入口
# ─────────────────────────────────────────────
st.subheader("⚡ 快捷操作")

col1, col2, col3, col4 = st.columns(4)

with col1:
    if st.button("📋 学生管理", use_container_width=True, type="primary"):
        st.switch_page("pages/02_👨‍🎓_学生管理.py")

with col2:
    if st.button("📝 成绩管理", use_container_width=True):
        st.switch_page("pages/03_📝_成绩管理.py")

with col3:
    if st.button("📊 统计分析", use_container_width=True):
        st.switch_page("pages/04_📊_统计分析.py")

with col4:
    if st.button("📥 导入导出", use_container_width=True):
        st.switch_page("pages/05_📥_数据导入导出.py")

st.markdown("---")

# ─────────────────────────────────────────────
# 系统信息
# ─────────────────────────────────────────────
st.subheader("ℹ️ 系统信息")

info_col1, info_col2 = st.columns(2)

with info_col1:
    st.info("**版本**: V1.0")
    st.info("**技术栈**: Streamlit + SQLite + pandas")
    st.info("**数据库**: " + config.DB_PATH)

with info_col2:
    st.info("**默认管理员**: " + config.DEFAULT_ADMIN_USERNAME)
    st.info("**默认密码**: 首次登录后请立即修改")
    st.warning("⚠️ 首次登录后请修改默认密码")

# ─────────────────────────────────────────────
# 欢迎语
# ─────────────────────────────────────────────
st.success("🎉 系统初始化完成！请使用左侧导航栏或快捷操作开始使用。")
