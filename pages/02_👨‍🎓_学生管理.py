# pages/02_👨‍🎓_学生管理.py — 学生管理页面

"""
学生信息管理页面。
支持添加、编辑、删除、查询学生信息。
"""

import sys
from datetime import date
from pathlib import Path

import streamlit as st

# 添加项目根目录到路径
sys.path.insert(0, str(Path(__file__).parent.parent))

import config

# 登录检查
if not st.session_state.get("logged_in", False):
    st.switch_page(config.LOGIN_PAGE)
    st.stop()

from core.classroom_service import classroom_service
from core.student_service import student_service
from utils.validators import Validators

actor_role = st.session_state.get("role")
actor_username = st.session_state.get("username")

# ─────────────────────────────────────────────
# 页面配置
# ─────────────────────────────────────────────
st.set_page_config(
    page_title=f"{config.PAGE_TITLE} - 学生管理", page_icon="👨‍🎓", layout="wide"
)

st.title("👨‍🎓 学生管理")
st.markdown("---")

# ─────────────────────────────────────────────
# 侧边栏：搜索和筛选
# ─────────────────────────────────────────────
with st.sidebar:
    st.header("🔍 搜索与筛选")
    search_keyword = st.text_input("搜索学号或姓名", "")

    # 获取所有班级
    classrooms = classroom_service.get_all_classrooms()
    class_options = [("全部", None)] + [(c["name"], c["id"]) for c in classrooms]
    selected_class_name, selected_class_id = st.selectbox(
        "选择班级", class_options, format_func=lambda x: x[0]
    )

    st.divider()
    if actor_role == "admin":
        if st.button("➕ 添加新学生", type="primary", width="stretch"):
            st.session_state.show_add_form = True
    if st.button("🔄 刷新列表", width="stretch"):
        st.rerun()

# ─────────────────────────────────────────────
# 添加学生表单弹窗
# ─────────────────────────────────────────────
if st.session_state.get("show_add_form", False):
    with st.form("add_student_form"):
        st.subheader("➕ 添加新学生")

        col1, col2 = st.columns(2)
        with col1:
            student_no = st.text_input("学号 *", placeholder="请输入学号")
            name = st.text_input("姓名 *", placeholder="请输入姓名")
            gender = st.selectbox("性别", ["", "男", "女"])
        with col2:
            birthday = st.date_input("出生日期", format="YYYY-MM-DD")
            class_select = st.selectbox(
                "班级",
                [("请选择班级", None)] + [(c["name"], c["id"]) for c in classrooms],
                format_func=lambda x: x[0],
            )

        phone = st.text_input("联系电话", placeholder="选填")
        address = st.text_input("家庭住址", placeholder="选填")

        submitted = st.form_submit_button("✅ 保存", type="primary")

        if submitted:
            # 数据校验
            errors = []
            ok, msg = Validators.validate_student_no(student_no)
            if not ok:
                errors.append(msg)
            ok, msg = Validators.validate_name(name)
            if not ok:
                errors.append(msg)
            ok, msg = Validators.validate_gender(gender)
            if not ok:
                errors.append(msg)

            if birthday:
                ok, msg = Validators.validate_birthday(birthday.strftime("%Y-%m-%d"))
                if not ok:
                    errors.append(msg)

            ok, msg = Validators.validate_phone(phone)
            if not ok:
                errors.append(msg)

            if errors:
                for err in errors:
                    st.error(err)
            else:
                try:
                    birthday_str = birthday.strftime("%Y-%m-%d") if birthday else ""
                    result = student_service.add_student(
                        student_no=student_no.strip(),
                        name=name.strip(),
                        gender=gender,
                        birthday=birthday_str,
                        class_id=class_select[1] if class_select[1] else None,
                        phone=phone.strip(),
                        address=address.strip(),
                        actor_role=actor_role,
                        actor_username=actor_username,
                    )
                    if result["success"]:
                        st.success(f"学生 '{name}' 添加成功！")
                        st.session_state.show_add_form = False
                        st.rerun()
                    else:
                        st.error(result["error"])
                except Exception as e:
                    st.error(f"添加失败: {e}")

# ─────────────────────────────────────────────
# 学生列表
# ─────────────────────────────────────────────
st.subheader("📋 学生列表")

# 获取分页数据
page = st.session_state.get("student_page", 1)
page_size = config.DEFAULT_PAGE_SIZE

result = student_service.get_students(
    page=page,
    page_size=page_size,
    search=search_keyword,
    class_id=selected_class_id,
    actor_role=actor_role,
)

students = result["students"]
total = result["total"]

st.caption(f"共 {total} 名学生")

if not students:
    st.info("暂无学生数据，请添加或调整筛选条件。")
else:
    # 显示表格
    table_data = []
    for s in students:
        table_data.append(
            {
                "ID": s["id"],
                "学号": s["student_no"],
                "姓名": s["name"],
                "性别": s["gender"],
                "出生日期": s["birthday"],
                "班级": s["class_name"] or "未分配",
                "电话": s["phone"] or "-",
                "操作": " ",
            }
        )

    import pandas as pd
    import streamlit.components.v1 as components

    df = pd.DataFrame(table_data)
    st.dataframe(df, width="stretch", hide_index=True)

    if actor_role == "admin":
        st.subheader("学生编辑与停用")
        selected_student_id = st.selectbox(
            "选择学生",
            [student["id"] for student in students],
            format_func=lambda student_id: next(
                (
                    f"{student['student_no']} - {student['name']}"
                    for student in students
                    if student["id"] == student_id
                ),
                str(student_id),
            ),
        )
        selected_student = next(
            student for student in students if student["id"] == selected_student_id
        )

        with st.expander("编辑学生信息"):
            with st.form("edit_student_form"):
                edit_name = st.text_input("姓名", value=selected_student["name"])
                gender_options = ["", "男", "女"]
                edit_gender = st.selectbox(
                    "性别",
                    gender_options,
                    index=gender_options.index(selected_student["gender"] or ""),
                )
                edit_class = st.selectbox(
                    "班级",
                    [("未分配", None)]
                    + [
                        (classroom["name"], classroom["id"]) for classroom in classrooms
                    ],
                    index=next(
                        (
                            index
                            for index, option in enumerate(
                                [("未分配", None)]
                                + [
                                    (classroom["name"], classroom["id"])
                                    for classroom in classrooms
                                ]
                            )
                            if option[1] == selected_student["class_id"]
                        ),
                        0,
                    ),
                    format_func=lambda option: option[0],
                )
                edit_phone = st.text_input(
                    "联系电话", value=selected_student["phone"] or ""
                )
                edit_address = st.text_input(
                    "家庭住址", value=selected_student["address"] or ""
                )
                edit_submitted = st.form_submit_button("保存修改", type="primary")

                if edit_submitted:
                    update_result = student_service.update_student(
                        selected_student_id,
                        actor_role=actor_role,
                        actor_username=actor_username,
                        name=edit_name,
                        gender=edit_gender,
                        class_id=edit_class[1],
                        phone=edit_phone,
                        address=edit_address,
                    )
                    if update_result["success"]:
                        st.success("学生信息已更新")
                        st.rerun()
                    else:
                        st.error(update_result["error"])

        with st.expander("停用学生"):
            confirm_deactivation = st.checkbox("我确认停用该学生，历史成绩将继续保留")
            if st.button(
                "停用学生",
                disabled=not confirm_deactivation,
                type="secondary",
            ):
                delete_result = student_service.delete_student(
                    selected_student_id,
                    actor_role=actor_role,
                    actor_username=actor_username,
                )
                if delete_result["success"]:
                    st.success("学生已停用")
                    st.rerun()
                else:
                    st.error(delete_result["error"])

# ─────────────────────────────────────────────
# 分页控件
# ─────────────────────────────────────────────
if result["total_pages"] > 1:
    st.caption(f"第 {result['page']} / {result['total_pages']} 页")
    col_prev, col_next = st.columns(2)
    with col_prev:
        if st.button("◀ 上一页", disabled=page <= 1, width="stretch"):
            st.session_state.student_page = page - 1
            st.rerun()
    with col_next:
        if st.button(
            "下一页 ▶", disabled=page >= result["total_pages"], width="stretch"
        ):
            st.session_state.student_page = page + 1
            st.rerun()

st.markdown("---")
st.caption("学生停用后不再出现在活动列表中，历史记录仍会保留。")
