# pages/06_⚙️_系统设置.py — 系统设置页面

"""
班级管理、科目管理、数据备份等系统设置功能。
"""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).parent.parent))

import config

# 登录检查
if not st.session_state.get("logged_in", False):
    st.switch_page("pages/00_登录.py")
    st.stop()

from core.classroom_service import classroom_service
from core.db_manager import db
from utils.validators import Validators

# ─────────────────────────────────────────────
# 页面配置
# ─────────────────────────────────────────────
st.set_page_config(
    page_title=f"{config.PAGE_TITLE} - 系统设置", page_icon="⚙️", layout="wide"
)

st.title("⚙️ 系统设置")
st.markdown("---")

# ══════════════════════════════════════════════
# 标签页
# ══════════════════════════════════════════════
tab1, tab2, tab3, tab4 = st.tabs(
    ["🏫 班级管理", "📚 科目管理", "💾 数据备份", "ℹ️ 关于系统"]
)

# ─────────────────────────────────────────────
# 班级管理
# ─────────────────────────────────────────────
with tab1:
    st.subheader("班级管理")

    with st.form("add_classroom_form"):
        col1, col2 = st.columns([3, 1])
        with col1:
            class_name = st.text_input("班级名称", placeholder="如：高三(1)班")
        with col2:
            submitted = st.form_submit_button("➕ 添加", type="primary")

        if submitted:
            if class_name.strip():
                try:
                    classroom_service.add_classroom(class_name.strip())
                    st.success(f"班级 '{class_name}' 添加成功！")
                    st.rerun()
                except Exception as e:
                    st.error(f"添加失败: {e}")
            else:
                st.error("班级名称不能为空")

    st.markdown("---")

    # 班级列表
    st.subheader("班级列表")
    classrooms = classroom_service.get_all_classrooms()

    if classrooms:
        import pandas as pd

        df = pd.DataFrame(
            [
                {
                    "ID": c["id"],
                    "班级名称": c["name"],
                    "描述": c["description"] or "-",
                    "学生人数": c["student_count"],
                }
                for c in classrooms
            ]
        )
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info("暂无班级数据。")

# ─────────────────────────────────────────────
# 科目管理
# ─────────────────────────────────────────────
with tab2:
    st.subheader("科目管理")

    with st.form("add_subject_form"):
        col1, col2, col3 = st.columns([3, 2, 1])
        with col1:
            subject_name = st.text_input("科目名称", placeholder="如：数学")
        with col2:
            full_score = st.number_input(
                "满分", min_value=1, max_value=1000, value=150, step=1
            )
        with col3:
            submitted = st.form_submit_button("➕ 添加", type="primary")

        if submitted:
            if subject_name.strip():
                try:
                    db.execute_insert(
                        "INSERT INTO subjects (name, full_score) VALUES (?, ?)",
                        (subject_name.strip(), full_score),
                    )
                    st.success(f"科目 '{subject_name}' 添加成功！")
                    st.rerun()
                except Exception as e:
                    st.error(f"添加失败: {e}")
            else:
                st.error("科目名称不能为空")

    st.markdown("---")

    # 科目列表
    st.subheader("科目列表")
    subjects = db.execute_query("SELECT * FROM subjects ORDER BY name")

    if subjects:
        import pandas as pd

        df = pd.DataFrame(
            [
                {"ID": s["id"], "科目名称": s["name"], "满分": s["full_score"]}
                for s in subjects
            ]
        )
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info("暂无科目数据。")

# ─────────────────────────────────────────────
# 数据备份
# ─────────────────────────────────────────────
with tab3:
    st.subheader("数据备份与恢复")

    col1, col2 = st.columns(2)

    with col1:
        st.info(f"当前数据库路径：{config.DB_PATH}")
        if st.button("💾 立即备份", type="primary"):
            try:
                backup_path = db.backup_database()
                st.success(f"备份成功！文件路径：{backup_path}")
            except Exception as e:
                st.error(f"备份失败: {e}")

    with col2:
        st.warning("⚠️ 恢复备份将覆盖当前数据，请谨慎操作！")
        st.info("恢复功能开发中...")

    st.markdown("---")

    # 备份文件列表
    st.subheader("备份文件")
    backup_files = list(Path(config.BACKUP_DIR).glob("sims_backup_*.db"))

    if backup_files:
        import pandas as pd

        df = pd.DataFrame(
            [
                {
                    "文件名": f.name,
                    "大小(KB)": round(f.stat().st_size / 1024, 1),
                    "修改时间": f.stat().st_mtime,
                }
                for f in sorted(backup_files, reverse=True)
            ]
        )
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info("暂无备份文件。")

# ─────────────────────────────────────────────
# 关于系统
# ─────────────────────────────────────────────
with tab4:
    st.subheader("关于系统")

    st.markdown("""
    ### 学生信息管理系统 (SIMS)
    
    - **版本**: V1.0
    - **技术栈**: Python + Streamlit + SQLite
    - **适用场景**: 偏远地区及农村学校学生信息管理
    - **开发团队**: 王硕 + Agnes-Flash
    
    ### 主要功能
    - 👨‍🎓 学生信息管理（增删改查）
    - 📝 成绩管理（录入、查询）
    - 📊 统计分析（图表展示）
    - 📥 数据导入导出（Excel/CSV）
    - 💾 数据备份与恢复
    
    ### 联系方式
    - 如有问题，请联系项目负责人。
    """)

    st.divider()

    st.subheader("系统环境信息")
    import platform
    import sqlite3

    env_col1, env_col2 = st.columns(2)
    with env_col1:
        st.code(f"操作系统: {platform.system()} {platform.release()}")
        st.code(f"Python 版本: {platform.python_version()}")
        st.code(f"SQLite 版本: {sqlite3.sqlite_version}")
    with env_col2:
        st.code(f"数据库路径: {config.DB_PATH}")
        st.code(f"项目根目录: {config.PROJECT_ROOT}")
