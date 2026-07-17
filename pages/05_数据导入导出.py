"""学生与成绩数据导入导出页面。"""

import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).parent.parent))

import config

if not st.session_state.get("logged_in", False):
    st.switch_page(config.LOGIN_PAGE)
    st.stop()

from core.auth_service import PERMISSION_DATA_TRANSFER, AuthService
from core.classroom_service import classroom_service
from core.data_transfer_service import data_transfer_service
from core.subject_service import subject_service
from utils.csv_handler import CSVHandler
from utils.excel_handler import ExcelHandler

actor_role = st.session_state.get("role")
actor_username = st.session_state.get("username")
if not AuthService.has_permission(actor_role, PERMISSION_DATA_TRANSFER):
    st.error("权限不足：数据导入导出仅限管理员")
    st.stop()

st.set_page_config(
    page_title=f"{config.PAGE_TITLE} - 导入导出", page_icon="📥", layout="wide"
)
st.title("📥 数据导入导出")
st.markdown("---")

student_import_tab, score_import_tab, student_export_tab, score_export_tab = st.tabs(
    ["📥 导入学生", "📝 导入成绩", "📤 导出学生", "📊 导出成绩"]
)


def _read_uploaded_students(uploaded_file) -> pd.DataFrame:
    """按扩展名读取上传文件并返回学生数据表。"""
    if uploaded_file.size > config.MAX_IMPORT_FILE_SIZE:
        raise ValueError(
            f"文件不得超过 {config.MAX_IMPORT_FILE_SIZE // 1024 // 1024} MB"
        )
    extension = Path(uploaded_file.name).suffix.lower()
    uploaded_file.seek(0)
    if extension == ".csv":
        return CSVHandler.import_csv_from_buffer(uploaded_file)
    if extension in {".xlsx", ".xls"}:
        return ExcelHandler.import_excel_from_buffer(uploaded_file)
    raise ValueError("仅支持 .xlsx、.xls 和 .csv 文件")


with student_import_tab:
    st.subheader("批量导入学生数据")
    uploaded_file = st.file_uploader(
        "上传 Excel 或 CSV 文件",
        type=["xlsx", "xls", "csv"],
        help="单个文件最大 10 MB，首行为字段名称。",
    )

    if uploaded_file is not None:
        file_signature = f"{uploaded_file.name}:{uploaded_file.size}"
        if st.session_state.get("student_import_signature") != file_signature:
            st.session_state.pop("student_import_rows", None)
            st.session_state.pop("student_import_preview", None)
            st.session_state.student_import_signature = file_signature

        st.caption(
            f"已选择 {uploaded_file.name}，大小 {uploaded_file.size / 1024:.1f} KB"
        )
        if st.button("🔍 解析并校验", type="primary", width="stretch"):
            try:
                dataframe = _read_uploaded_students(uploaded_file)
                rows = dataframe.to_dict(orient="records")
                preview = data_transfer_service.preview_student_rows(rows)
                st.session_state.student_import_rows = rows
                st.session_state.student_import_preview = preview
            except Exception as error:
                st.session_state.pop("student_import_rows", None)
                st.session_state.pop("student_import_preview", None)
                st.error(f"文件解析失败：{error}")

    preview = st.session_state.get("student_import_preview")
    rows = st.session_state.get("student_import_rows")
    if preview and rows is not None:
        metric_columns = st.columns(3)
        metric_columns[0].metric("总行数", preview["total_count"])
        metric_columns[1].metric("有效行", preview["valid_count"])
        metric_columns[2].metric("错误行", preview["error_count"])

        preview_table = []
        for item in preview["rows"]:
            preview_table.append(
                {
                    "Excel 行号": item["row_number"],
                    "学号": item["data"]["student_no"],
                    "姓名": item["data"]["name"],
                    "班级": item["data"]["class_name"],
                    "状态": "有效" if item["valid"] else "错误",
                    "问题": "；".join(item["errors"]),
                }
            )
        st.dataframe(preview_table, hide_index=True, width="stretch")

        import_mode_label = st.radio(
            "导入策略",
            ["整批原子导入", "仅导入有效行"],
            help="整批模式遇到任意错误时不会写入数据。",
        )
        if st.button("🚀 执行导入", type="primary", width="stretch"):
            mode = "atomic" if import_mode_label == "整批原子导入" else "valid_only"
            result = data_transfer_service.import_students(
                rows,
                mode=mode,
                actor_role=actor_role,
                actor_username=actor_username,
            )
            if result["success"]:
                st.success(
                    f"导入完成：成功 {result['imported_count']} 行，"
                    f"跳过 {result['skipped_count']} 行。"
                )
                st.session_state.pop("student_import_rows", None)
                st.session_state.pop("student_import_preview", None)
            else:
                st.error(result["error"])

    with st.expander("查看学生导入模板"):
        st.dataframe(
            [
                {
                    "学号": "2026001",
                    "姓名": "张三",
                    "性别": "男",
                    "出生日期": "2010-05-15",
                    "班级": "六年级一班",
                    "电话": "13800138000",
                    "家庭住址": "示例地址",
                }
            ],
            hide_index=True,
            width="stretch",
        )


with score_import_tab:
    st.subheader("批量导入成绩数据")
    score_file = st.file_uploader(
        "上传成绩 Excel 或 CSV 文件",
        type=["xlsx", "xls", "csv"],
        help="必填字段为学号、科目和分数。",
        key="score_import_file",
    )
    if score_file is not None:
        score_signature = f"{score_file.name}:{score_file.size}"
        if st.session_state.get("score_import_signature") != score_signature:
            st.session_state.pop("score_import_rows", None)
            st.session_state.pop("score_import_preview", None)
            st.session_state.score_import_signature = score_signature
        if st.button("解析并校验成绩", type="primary", width="stretch"):
            try:
                score_dataframe = _read_uploaded_students(score_file)
                score_rows = score_dataframe.to_dict(orient="records")
                score_preview = data_transfer_service.preview_score_rows(score_rows)
                st.session_state.score_import_rows = score_rows
                st.session_state.score_import_preview = score_preview
            except Exception as error:
                st.error(f"成绩文件解析失败：{error}")

    score_preview = st.session_state.get("score_import_preview")
    score_rows = st.session_state.get("score_import_rows")
    if score_preview and score_rows is not None:
        score_metrics = st.columns(3)
        score_metrics[0].metric("总行数", score_preview["total_count"])
        score_metrics[1].metric("有效行", score_preview["valid_count"])
        score_metrics[2].metric("错误行", score_preview["error_count"])
        st.dataframe(
            [
                {
                    "Excel 行号": item["row_number"],
                    "学号": item["data"]["student_no"],
                    "科目": item["data"]["subject_name"],
                    "分数": item["data"]["score"],
                    "状态": "有效" if item["valid"] else "错误",
                    "问题": "；".join(item["errors"]),
                }
                for item in score_preview["rows"]
            ],
            hide_index=True,
            width="stretch",
        )
        score_mode_label = st.radio(
            "成绩导入策略",
            ["整批原子导入", "仅导入有效行"],
            help="整批模式遇到任意错误时不会写入成绩。",
        )
        if st.button("执行成绩导入", type="primary", width="stretch"):
            score_mode = (
                "atomic" if score_mode_label == "整批原子导入" else "valid_only"
            )
            score_result = data_transfer_service.import_scores(
                score_rows,
                mode=score_mode,
                actor_role=actor_role,
                actor_username=actor_username,
            )
            if score_result["success"]:
                st.success(
                    f"成绩导入完成：成功 {score_result['imported_count']} 行，"
                    f"跳过 {score_result['skipped_count']} 行。"
                )
                st.session_state.pop("score_import_rows", None)
                st.session_state.pop("score_import_preview", None)
            else:
                st.error(score_result["error"])

    with st.expander("查看成绩导入模板"):
        st.dataframe(
            [
                {
                    "学号": "2026001",
                    "科目": "语文",
                    "分数": 88,
                    "考试日期": "2026-06-20",
                    "考试名称": "期末",
                    "教师": "李老师",
                }
            ],
            hide_index=True,
            width="stretch",
        )


with student_export_tab:
    st.subheader("导出学生数据")
    export_format_label = st.segmented_control(
        "文件格式", ["Excel", "CSV", "PDF"], default="Excel"
    )
    include_sensitive = st.checkbox(
        "包含未脱敏的电话和家庭住址",
        help="仅在业务确有需要时选择；系统会记录本次敏感数据导出。",
    )
    if st.button("生成学生文件", type="primary", width="stretch"):
        format_map = {"Excel": "xlsx", "CSV": "csv", "PDF": "pdf"}
        result = data_transfer_service.export_students(
            format_map[export_format_label],
            include_sensitive=include_sensitive,
            actor_role=actor_role,
            actor_username=actor_username,
        )
        if result["success"]:
            st.session_state.student_export_result = result
        else:
            st.error(result["error"])

    export_result = st.session_state.get("student_export_result")
    if export_result:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        st.download_button(
            "下载学生文件",
            data=export_result["content"],
            file_name=f"学生名单_{timestamp}.{export_result['extension']}",
            mime=export_result["mime_type"],
            width="stretch",
        )
        st.caption(
            f"共 {export_result['record_count']} 条；文件摘要 "
            f"{export_result['sha256'][:16]}…"
        )


with score_export_tab:
    st.subheader("导出成绩数据")
    classrooms = classroom_service.get_all_classrooms()
    subjects = subject_service.get_all_subjects()
    selected_class = st.selectbox(
        "选择班级",
        [("请选择班级", None)] + [(item["name"], item["id"]) for item in classrooms],
        format_func=lambda item: item[0],
    )
    selected_subject = st.selectbox(
        "选择科目",
        [("请选择科目", None)] + [(item["name"], item["id"]) for item in subjects],
        format_func=lambda item: item[0],
    )
    score_format_label = st.segmented_control(
        "成绩文件格式", ["Excel", "CSV", "PDF"], default="Excel"
    )
    if st.button("生成成绩文件", type="primary", width="stretch"):
        if not selected_class[1] or not selected_subject[1]:
            st.warning("请先选择班级和科目。")
        else:
            format_map = {"Excel": "xlsx", "CSV": "csv", "PDF": "pdf"}
            result = data_transfer_service.export_scores(
                selected_class[1],
                selected_subject[1],
                format_map[score_format_label],
                actor_role=actor_role,
                actor_username=actor_username,
            )
            if result["success"]:
                st.session_state.score_export_result = result
            else:
                st.error(result["error"])

    score_export_result = st.session_state.get("score_export_result")
    if score_export_result:
        st.download_button(
            "下载成绩文件",
            data=score_export_result["content"],
            file_name=(
                f"成绩_{datetime.now():%Y%m%d_%H%M%S}."
                f"{score_export_result['extension']}"
            ),
            mime=score_export_result["mime_type"],
            width="stretch",
        )
        st.caption(
            f"共 {score_export_result['record_count']} 条；文件摘要 "
            f"{score_export_result['sha256'][:16]}…"
        )
