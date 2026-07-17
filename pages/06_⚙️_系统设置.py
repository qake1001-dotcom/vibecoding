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
    st.switch_page(config.LOGIN_PAGE)
    st.stop()

from core.auth_service import PERMISSION_SUBJECT_WRITE, AuthService
from core.classroom_service import classroom_service
from core.monitoring_service import monitoring_service
from core.subject_service import subject_service
from core.system_service import system_service

actor_role = st.session_state.get("role")
actor_username = st.session_state.get("username")
if not AuthService.has_permission(actor_role, PERMISSION_SUBJECT_WRITE):
    st.error("权限不足：系统设置仅限管理员")
    st.stop()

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
tab1, tab2, tab3, tab4, tab5 = st.tabs(
    ["🏫 班级管理", "📚 科目管理", "💾 数据备份", "运维告警", "ℹ️ 关于系统"]
)

# ─────────────────────────────────────────────
# 班级管理
# ─────────────────────────────────────────────
with tab1:
    st.subheader("班级管理")

    with st.form("add_classroom_form"):
        class_name = st.text_input("班级名称", placeholder="如：高三(1)班")
        submitted = st.form_submit_button(
            "➕ 添加班级", type="primary", width="stretch"
        )

        if submitted:
            if class_name.strip():
                result = classroom_service.add_classroom(
                    class_name.strip(),
                    actor_role=actor_role,
                    actor_username=actor_username,
                )
                if result["success"]:
                    st.success(f"班级 '{class_name}' 添加成功！")
                    st.rerun()
                else:
                    st.error(result["error"])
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
        st.dataframe(df, width="stretch", hide_index=True)
    else:
        st.info("暂无班级数据。")

# ─────────────────────────────────────────────
# 科目管理
# ─────────────────────────────────────────────
with tab2:
    st.subheader("科目管理")

    with st.form("add_subject_form"):
        subject_name = st.text_input("科目名称", placeholder="如：数学")
        full_score = st.number_input(
            "满分", min_value=1, max_value=1000, value=150, step=1
        )
        submitted = st.form_submit_button(
            "➕ 添加科目", type="primary", width="stretch"
        )

        if submitted:
            if subject_name.strip():
                result = subject_service.add_subject(
                    subject_name,
                    full_score,
                    actor_role=actor_role,
                    actor_username=actor_username,
                )
                if result["success"]:
                    st.success(f"科目 '{subject_name}' 添加成功！")
                    st.rerun()
                else:
                    st.error(result["error"])
            else:
                st.error("科目名称不能为空")

    st.markdown("---")

    # 科目列表
    st.subheader("科目列表")
    subjects = subject_service.get_all_subjects()

    if subjects:
        import pandas as pd

        df = pd.DataFrame(
            [
                {"ID": s["id"], "科目名称": s["name"], "满分": s["full_score"]}
                for s in subjects
            ]
        )
        st.dataframe(df, width="stretch", hide_index=True)
    else:
        st.info("暂无科目数据。")

# ─────────────────────────────────────────────
# 数据备份
# ─────────────────────────────────────────────
with tab3:
    st.subheader("数据备份与恢复")
    restore_success_message = st.session_state.pop("restore_success_message", None)
    if restore_success_message:
        st.success(restore_success_message)

    col1, col2 = st.columns(2)

    with col1:
        st.info("当前数据库已连接")
        if st.button("💾 立即备份", type="primary"):
            try:
                backup_path = system_service.backup_database(
                    actor_role=actor_role, actor_username=actor_username
                )
                st.success(f"备份成功！文件路径：{backup_path}")
            except Exception as e:
                st.error(f"备份失败: {e}")

    with col2:
        st.warning("⚠️ 恢复备份将覆盖当前数据，请谨慎操作！")
        restore_files = system_service.get_backup_files()
        selected_backup = st.selectbox(
            "选择恢复文件",
            ["请选择"] + [item["filename"] for item in restore_files],
        )
        restore_confirmed = st.checkbox("我确认恢复并覆盖当前数据库")
        if st.button(
            "恢复数据库",
            disabled=selected_backup == "请选择" or not restore_confirmed,
        ):
            try:
                restore_result = system_service.restore_database(
                    selected_backup,
                    actor_role=actor_role,
                    actor_username=actor_username,
                )
                st.session_state["restore_success_message"] = (
                    f"恢复成功，操作前备份：{restore_result['pre_restore_backup']}"
                )
                st.rerun()
            except Exception as error:
                st.error(f"恢复失败：{error}")

    st.markdown("---")

    # 备份文件列表
    st.subheader("备份文件")
    backup_files = system_service.get_backup_files()

    if backup_files:
        import pandas as pd

        df = pd.DataFrame(
            [
                {
                    "文件名": file["filename"],
                    "大小(KB)": file["size_kb"],
                    "修改时间": file["modified_at"],
                }
                for file in backup_files
            ]
        )
        st.dataframe(df, width="stretch", hide_index=True)
    else:
        st.info("暂无备份文件。")

# ─────────────────────────────────────────────
# 运维告警
# ─────────────────────────────────────────────
with tab4:
    st.subheader("运维告警")
    st.caption(
        f"支付未决 {config.PAYMENT_PENDING_ALERT_MINUTES} 分钟；"
        f"设备心跳 {config.DEVICE_OFFLINE_ALERT_MINUTES} 分钟；"
        f"离线额度到期前 {config.OFFLINE_ALLOWANCE_EXPIRY_ALERT_MINUTES} 分钟"
    )
    alerts = monitoring_service.list_alerts(actor_role=actor_role)
    if alerts:
        import pandas as pd

        severity_names = {"critical": "严重", "warning": "警告"}
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "级别": severity_names[alert.severity],
                        "领域": alert.domain,
                        "告警": alert.title,
                        "详情": alert.detail,
                        "时间": alert.occurred_at,
                        "来源": f"{alert.source_type}#{alert.source_id}",
                    }
                    for alert in alerts
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.success("当前没有达到阈值的运维告警。")

# ─────────────────────────────────────────────
# 关于系统
# ─────────────────────────────────────────────
with tab5:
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
        st.code("数据库状态: 已连接")
        st.code(f"项目根目录: {config.PROJECT_ROOT}")
