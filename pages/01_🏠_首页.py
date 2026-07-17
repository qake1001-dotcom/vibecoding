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
    st.switch_page(config.LOGIN_PAGE)
    st.stop()

from core.overview_service import overview_service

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
    overview_counts = overview_service.get_counts()
    student_count = overview_counts["students"]
    classroom_count = overview_counts["classrooms"]
    subject_count = overview_counts["subjects"]
    score_count = overview_counts["scores"]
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
    if st.button("📋 学生管理", width="stretch", type="primary"):
        st.switch_page(config.PAGE_ROUTES["students"])

with col2:
    if st.button("📝 成绩管理", width="stretch"):
        st.switch_page(config.PAGE_ROUTES["scores"])

with col3:
    if st.button("📊 统计分析", width="stretch"):
        st.switch_page(config.PAGE_ROUTES["statistics"])

with col4:
    if st.button("📥 导入导出", width="stretch"):
        st.switch_page(config.PAGE_ROUTES["data"])

st.markdown("---")

# ─────────────────────────────────────────────
# 系统信息
# ─────────────────────────────────────────────
st.subheader("ℹ️ 系统信息")

info_col1, info_col2 = st.columns(2)
with info_col1:
    st.info("**版本**: V1.0")
with info_col2:
    st.info("**技术栈**: Streamlit + SQLite + pandas")

# ─────────────────────────────────────────────
# 欢迎语
# ─────────────────────────────────────────────
st.success("🎉 系统初始化完成！请使用左侧导航栏或快捷操作开始使用。")
