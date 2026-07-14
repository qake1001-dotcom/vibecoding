# pages/05_数据导入导出.py

import io
import sys
from datetime import datetime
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
from core.student_service import student_service
from utils.csv_handler import CSVHandler
from utils.excel_handler import ExcelHandler
from utils.validators import Validators

st.set_page_config(
    page_title=f"{config.PAGE_TITLE} - 导入导出", page_icon="\U0001f4e5", layout="wide"
)

st.title("\U0001f4e5 数据导入导出")
st.markdown("---")

tab1, tab2, tab3 = st.tabs(
    ["\U0001f4e5 导入学生", "\U0001f4e4 导出学生", "\U0001f4ca 导出成绩"]
)

# ===== 导入学生 =====
with tab1:
    st.subheader("批量导入学生数据")

    uploaded_file = st.file_uploader(
        "上传 Excel 或 CSV 文件",
        type=["xlsx", "xls", "csv"],
        help="文件格式：.xlsx, .xls, .csv；编码：UTF-8",
    )

    if uploaded_file is not None:
        st.success(
            f"已选择: {uploaded_file.name} ({round(uploaded_file.size / 1024, 1)} KB)"
        )

        if st.button("\U0001f50d\ufe0f 预览数据", type="primary"):
            try:
                ext = Path(uploaded_file.name).suffix.lower()
                uploaded_file.seek(0)
                if ext == ".csv":
                    df = CSVHandler.import_csv_from_buffer(uploaded_file)
                else:
                    df = ExcelHandler.import_excel_from_buffer(uploaded_file)

                st.caption(f"共 {len(df)} 行数据")
                st.dataframe(df.head(10), use_container_width=True)

                headers = list(df.columns)
                ok, errors, header_map = ExcelHandler.validate_student_headers(headers)

                if not ok:
                    for err in errors:
                        st.error(err)
                else:
                    st.success("\u2705 表头验证通过！")

                    if st.button("\U0001f680 开始导入", type="primary"):
                        success_count = 0
                        error_count = 0
                        error_details = []

                        for idx, row in df.iterrows():
                            row_num = idx + 2
                            student_no = str(
                                row.get(header_map.get("student_no", "学号"), "")
                            ).strip()
                            name = str(
                                row.get(header_map.get("name", "姓名"), "")
                            ).strip()
                            gender = (
                                str(row.get(header_map.get("gender", ""), "")).strip()
                                if "gender" in header_map
                                else ""
                            )
                            birthday = (
                                str(row.get(header_map.get("birthday", ""), "")).strip()
                                if "birthday" in header_map
                                else ""
                            )
                            class_name = (
                                str(
                                    row.get(header_map.get("class_name", ""), "")
                                ).strip()
                                if "class_name" in header_map
                                else ""
                            )
                            phone = (
                                str(row.get(header_map.get("phone", ""), "")).strip()
                                if "phone" in header_map
                                else ""
                            )
                            address = (
                                str(row.get(header_map.get("address", ""), "")).strip()
                                if "address" in header_map
                                else ""
                            )

                            if not student_no or not name:
                                error_count += 1
                                error_details.append(
                                    f"第 {row_num} 行: 学号和姓名为必填"
                                )
                                continue

                            all_errors = []
                            ok, msg = Validators.validate_student_no(student_no)
                            if not ok:
                                all_errors.append(msg)
                            ok, msg = Validators.validate_name(name)
                            if not ok:
                                all_errors.append(msg)
                            if gender:
                                ok, msg = Validators.validate_gender(gender)
                                if not ok:
                                    all_errors.append(msg)
                            if birthday:
                                ok, msg = Validators.validate_birthday(birthday)
                                if not ok:
                                    all_errors.append(msg)
                            if phone:
                                ok, msg = Validators.validate_phone(phone)
                                if not ok:
                                    all_errors.append(msg)

                            if all_errors:
                                error_count += 1
                                error_details.append(
                                    f"第 {row_num} 行 ({name}): {chr(59).join(all_errors)}"
                                )
                                continue

                            class_id = None
                            if class_name:
                                classrooms = classroom_service.get_all_classrooms()
                                matched = [
                                    c for c in classrooms if c["name"] == class_name
                                ]
                                if matched:
                                    class_id = matched[0]["id"]
                                else:
                                    try:
                                        class_id = classroom_service.add_classroom(
                                            class_name
                                        )
                                        st.info(f"自动创建班级: {class_name}")
                                    except Exception:
                                        pass

                            try:
                                student_service.add_student(
                                    student_no=student_no,
                                    name=name,
                                    gender=gender,
                                    birthday=birthday,
                                    class_id=class_id,
                                    phone=phone,
                                    address=address,
                                )
                                success_count += 1
                            except Exception as e:
                                error_count += 1
                                error_details.append(
                                    f"第 {row_num} 行 ({student_no}): {str(e)}"
                                )

                        if error_count > 0:
                            st.warning(
                                f"导入完成: {success_count} 成功, {error_count} 失败"
                            )
                            for detail in error_details[:20]:
                                st.error(detail)
                            if len(error_details) > 20:
                                st.caption(f"... 还有 {len(error_details) - 20} 条错误")
                        else:
                            st.success(f"\u2705 成功导入 {success_count} 条学生数据！")
                        st.rerun()
            except Exception as e:
                st.error(f"预览失败: {e}")

    st.markdown("---")
    with st.expander("\U0001f4cb 查看导入模板格式", expanded=False):
        st.markdown("""
        **学生数据导入模板要求：**
        
        | 学号 | 姓名 | 性别 | 出生日期 | 班级 | 电话 | 家庭住址 |
        |------|------|------|----------|------|------|----------|
        | 2024001 | 张三 | 男 | 2008-05-15 | 高三(1)班 | 13800138000 | XX村XX号 |
        
        - **必填字段**：学号、姓名
        - **可选字段**：性别、出生日期、班级、电话、家庭住址
        - **班级**：如果班级不存在会自动创建
        """)

# ===== 导出学生 =====
with tab2:
    st.subheader("导出学生数据")

    students_result = student_service.get_students()
    students = students_result["students"]

    if students:
        export_format = st.radio(
            "导出格式", ["Excel (.xlsx)", "CSV (.csv)"], horizontal=True
        )
        st.caption(f"共 {len(students)} 条记录")

        if st.button("\U0001f4e4 导出", type="primary"):
            try:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                if "Excel" in export_format:
                    buffer = io.BytesIO()
                    df = pd.DataFrame(students)
                    df.to_excel(buffer, index=False, engine="openpyxl")
                    buffer.seek(0)
                    st.download_button(
                        label="\u2b07\ufe0f 下载 Excel",
                        data=buffer,
                        file_name=f"学生名单_{timestamp}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                else:
                    buffer = io.BytesIO()
                    df = pd.DataFrame(students)
                    df.to_csv(buffer, index=False, encoding="utf-8-sig")
                    buffer.seek(0)
                    st.download_button(
                        label="\u2b07\ufe0f 下载 CSV",
                        data=buffer,
                        file_name=f"学生名单_{timestamp}.csv",
                        mime="text/csv",
                    )
                st.success("导出成功！")
            except Exception as e:
                st.error(f"导出失败: {e}")
    else:
        st.info("暂无学生数据可导出。")

# ===== 导出成绩 =====
with tab3:
    st.subheader("导出成绩数据")

    col1, col2 = st.columns(2)
    with col1:
        classrooms = classroom_service.get_all_classrooms()
        class_options = [("全部", None)] + [(c["name"], c["id"]) for c in classrooms]
        selected_class = st.selectbox(
            "选择班级", class_options, format_func=lambda x: x[0]
        )
    with col2:
        subjects = db.execute_query("SELECT * FROM subjects ORDER BY name")
        subject_options = [("全部", None)] + [(s["name"], s["id"]) for s in subjects]
        selected_subject = st.selectbox(
            "选择科目", subject_options, format_func=lambda x: x[0]
        )

    if st.button("\U0001f4e4 导出成绩", type="primary"):
        class_id = (
            selected_class[1] if isinstance(selected_class, tuple) else selected_class
        )
        subject_id = (
            selected_subject[1]
            if isinstance(selected_subject, tuple)
            else selected_subject
        )

        if class_id and subject_id:
            scores = db.execute_query(
                """
                SELECT s.*, st.name as student_name, st.student_no, sub.name as subject_name
                FROM scores s
                JOIN students st ON s.student_id = st.id
                JOIN subjects sub ON s.subject_id = sub.id
                WHERE st.class_id = ? AND s.subject_id = ?
                ORDER BY st.student_no
            """,
                (class_id, subject_id),
            )

            if scores:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                buffer = io.BytesIO()
                df = pd.DataFrame(scores)
                df.to_excel(buffer, index=False, engine="openpyxl")
                buffer.seek(0)
                st.download_button(
                    label="\u2b07\ufe0f 下载成绩 Excel",
                    data=buffer,
                    file_name=f"成绩_{timestamp}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
                st.success(f"导出 {len(scores)} 条成绩记录")
            else:
                st.info("该条件下暂无成绩数据。")
        else:
            st.warning("请先选择班级和科目。")

import pandas as pd
