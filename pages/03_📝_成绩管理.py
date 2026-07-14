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
    st.switch_page("pages/00_登录.py")
    st.stop()

from core.db_manager import db
from models.classroom import ClassroomModel
from models.score import ScoreModel
from models.student import Student
from utils.validators import Validators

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

    classrooms = ClassroomModel.get_all()
    class_options = [("请选择班级", None)] + [(c["name"], c["id"]) for c in classrooms]
    selected_class_name, selected_class_id = st.selectbox(
        "班级", class_options, format_func=lambda x: x[0]
    )

    subjects = db.execute_query("SELECT * FROM subjects ORDER BY name")
    subject_options = [("请选择科目", None)] + [(s["name"], s["id"]) for s in subjects]
    selected_subject_name, selected_subject_id = st.selectbox(
        "科目", subject_options, format_func=lambda x: x[0]
    )

    exam_name = st.text_input("考试名称", placeholder="如：期中考试")

    st.divider()
    if st.button("🔄 刷新", use_container_width=True):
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
                all_students = Student.get_all()["students"]
                class_students = [
                    s for s in all_students if s.get("class_id") == selected_class_id
                ]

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
            else:
                ok, msg = Validators.validate_score(score_value)
                if not ok:
                    st.error(msg)
                else:
                    try:
                        ScoreModel.create(
                            student_id=student_select[1],
                            subject_id=selected_subject_id or 1,
                            score=score_value,
                            exam_date=(
                                exam_date.strftime("%Y-%m-%d") if exam_date else ""
                            ),
                            exam_name=exam_name or "",
                            teacher=teacher or "",
                        )
                        st.success("成绩录入成功！")
                        st.rerun()
                    except Exception as e:
                        st.error(f"录入失败: {e}")

# ─────────────────────────────────────────────
# 成绩列表
# ─────────────────────────────────────────────
st.subheader("📋 成绩列表")

if selected_class_id and selected_subject_id:
    scores = ScoreModel.get_by_class(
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
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info("暂无成绩数据，请先选择班级和科目。")
else:
    st.info("请选择班级和科目以查看成绩列表。")

st.markdown("---")
st.caption("💡 提示：成绩管理功能正在完善中，更多操作即将上线。")
