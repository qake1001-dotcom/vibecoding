# pages/03_📝_成绩管理.py — 成绩管理页面

"""
成绩录入、查询和修改。
"""

import sys
from datetime import date
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).parent.parent))

import config

# 登录检查
if not st.session_state.get("logged_in", False):
    st.switch_page(config.LOGIN_PAGE)
    st.stop()

from core.classroom_service import classroom_service
from core.score_service import score_service
from core.student_service import student_service
from core.subject_service import subject_service
from utils.validators import Validators

actor_role = st.session_state.get("role")
actor_username = st.session_state.get("username")

# ─────────────────────────────────────────────
# 页面配置
# ─────────────────────────────────────────────
st.set_page_config(
    page_title=f"{config.PAGE_TITLE} - 成绩管理", page_icon="📝", layout="wide"
)

st.title("📝 成绩管理")
st.markdown("---")

# ─────────────────────────────────────────────
# 侧边栏：筛选条件
# ─────────────────────────────────────────────
with st.sidebar:
    st.header("🔍 筛选条件")

    classrooms = classroom_service.get_all_classrooms()
    class_options = [("请选择班级", None)] + [(c["name"], c["id"]) for c in classrooms]
    selected_class_name, selected_class_id = st.selectbox(
        "班级", class_options, format_func=lambda x: x[0]
    )

    subjects = subject_service.get_all_subjects()
    subject_options = [("请选择科目", None)] + [(s["name"], s["id"]) for s in subjects]
    selected_subject_name, selected_subject_id = st.selectbox(
        "科目", subject_options, format_func=lambda x: x[0]
    )

    exam_name = st.text_input("考试名称", placeholder="如：期中考试")

    st.divider()
    if st.button("🔄 刷新", width="stretch"):
        st.rerun()

# ─────────────────────────────────────────────
# 录入成绩
# ─────────────────────────────────────────────
with st.expander("➕ 录入成绩", expanded=False):
    with st.form("add_score_form"):
        st.subheader("录入新成绩")

        col1, col2 = st.columns(2)
        with col1:
            # 先获取该班级的学生列表
            class_students = []
            if selected_class_id:
                class_students = student_service.get_students_by_class(
                    selected_class_id
                )

            student_options = [("请选择学生", None)] + [
                (s["student_no"] + " - " + s["name"], s["id"]) for s in class_students
            ]
            student_select = st.selectbox(
                "学生", student_options, format_func=lambda x: x[0]
            )
            score_value = st.number_input(
                "分数", min_value=0.0, max_value=200.0, step=0.5
            )
        with col2:
            exam_date = st.date_input("考试日期", format="YYYY-MM-DD")
            teacher = st.text_input("任课教师", placeholder="选填")

        submitted = st.form_submit_button("✅ 保存成绩", type="primary")

        if submitted:
            if not student_select or not student_select[1]:
                st.error("请选择学生")
            elif not selected_subject_id:
                st.error("请选择科目")
            else:
                ok, msg = Validators.validate_score(score_value)
                if not ok:
                    st.error(msg)
                else:
                    try:
                        result = score_service.add_score(
                            student_id=student_select[1],
                            subject_id=selected_subject_id,
                            score=score_value,
                            exam_date=(
                                exam_date.strftime("%Y-%m-%d") if exam_date else ""
                            ),
                            exam_name=exam_name or "",
                            teacher=teacher or "",
                            actor_role=actor_role,
                            actor_username=actor_username,
                        )
                        if result["success"]:
                            st.success("成绩录入成功！")
                            st.rerun()
                        else:
                            st.error(result["error"])
                    except Exception as e:
                        st.error(f"录入失败: {e}")

# ─────────────────────────────────────────────
# 成绩列表
# ─────────────────────────────────────────────
st.subheader("📋 成绩列表")

if selected_class_id and selected_subject_id:
    scores = score_service.get_scores_by_class(
        selected_class_id, selected_subject_id, exam_name or ""
    )

    if scores:
        table_data = []
        for s in scores:
            table_data.append(
                {
                    "学号": s["student_no"],
                    "姓名": s["student_name"],
                    "科目": s["subject_name"],
                    "分数": s["score"],
                    "考试日期": s["exam_date"],
                    "考试名称": s["exam_name"] or "-",
                    "教师": s["teacher"] or "-",
                }
            )

        import pandas as pd

        df = pd.DataFrame(table_data)
        st.dataframe(df, width="stretch", hide_index=True)

        st.subheader("成绩修改与撤销")
        selected_score_id = st.selectbox(
            "选择成绩记录",
            [score["id"] for score in scores],
            format_func=lambda score_id: next(
                (
                    f"{score['student_no']} - {score['student_name']} - {score['score']}分"
                    for score in scores
                    if score["id"] == score_id
                ),
                str(score_id),
            ),
        )
        selected_score = next(
            score for score in scores if score["id"] == selected_score_id
        )

        with st.expander("修改成绩"):
            with st.form("edit_score_form"):
                edited_score = st.number_input(
                    "新分数",
                    min_value=0.0,
                    max_value=float(
                        next(
                            subject["full_score"]
                            for subject in subjects
                            if subject["id"] == selected_subject_id
                        )
                    ),
                    value=float(selected_score["score"]),
                    step=0.5,
                )
                edit_score_submitted = st.form_submit_button("保存成绩", type="primary")
                if edit_score_submitted:
                    update_result = score_service.update_score(
                        selected_score_id,
                        score=edited_score,
                        actor_role=actor_role,
                        actor_username=actor_username,
                    )
                    if update_result["success"]:
                        st.success("成绩已修改")
                        st.rerun()
                    else:
                        st.error(update_result["error"])

        with st.expander("撤销成绩"):
            revoke_reason = st.text_input("撤销原因")
            if st.button("撤销成绩"):
                revoke_result = score_service.revoke_score(
                    selected_score_id,
                    revoke_reason,
                    actor_role=actor_role,
                    actor_username=actor_username,
                )
                if revoke_result["success"]:
                    st.success("成绩已撤销，历史记录已保留")
                    st.rerun()
                else:
                    st.error(revoke_result["error"])
    else:
        st.info("暂无成绩数据，请先选择班级和科目。")
else:
    st.info("请选择班级和科目以查看成绩列表。")

st.markdown("---")
st.caption("成绩撤销后不再参与查询和统计，历史记录仍会保留。")
