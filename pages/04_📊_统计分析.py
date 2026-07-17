# pages/04_📊_统计分析.py — 统计分析页面

"""
班级统计、成绩分布、科目对比等可视化分析。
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

from core.classroom_service import classroom_service
from core.overview_service import overview_service
from core.statistics_service import statistics_service
from utils.chart_renderer import ChartRenderer

# ─────────────────────────────────────────────
# 页面配置
# ─────────────────────────────────────────────
st.set_page_config(
    page_title=f"{config.PAGE_TITLE} - 统计分析", page_icon="📊", layout="wide"
)

st.title("📊 统计分析")
st.markdown("---")

# ─────────────────────────────────────────────
# 统计概览
# ─────────────────────────────────────────────
col1, col2, col3, col4 = st.columns(4)

try:
    overview_counts = overview_service.get_counts()
    student_count = overview_counts["students"]
    classroom_count = overview_counts["classrooms"]
    subject_count = overview_counts["subjects"]
    score_count = overview_counts["scores"]
except Exception:
    student_count = classroom_count = subject_count = score_count = 0

with col1:
    st.metric("👨‍🎓 学生总数", student_count)
with col2:
    st.metric("🏫 班级数量", classroom_count)
with col3:
    st.metric("📚 科目数量", subject_count)
with col4:
    st.metric("📝 成绩记录", score_count)

st.markdown("---")

st.subheader("👥 学生结构与数据质量")
profile_statistics = statistics_service.get_student_profile_statistics()
profile_col1, profile_col2 = st.columns(2)
with profile_col1:
    st.caption("活动学生性别分布")
    st.dataframe(profile_statistics["gender"], hide_index=True, width="stretch")
with profile_col2:
    st.caption("学籍状态分布")
    st.dataframe(profile_statistics["status"], hide_index=True, width="stretch")
quality = profile_statistics["quality"]
quality_columns = st.columns(4)
quality_columns[0].metric("缺少电话", quality["missing_phone"] or 0)
quality_columns[1].metric("缺少地址", quality["missing_address"] or 0)
quality_columns[2].metric("缺少出生日期", quality["missing_birthday"] or 0)
quality_columns[3].metric("未分配班级", quality["missing_class"] or 0)

st.markdown("---")

# ─────────────────────────────────────────────
# 班级人数分布（饼图）
# ─────────────────────────────────────────────
st.subheader("📈 班级人数分布")

classrooms = classroom_service.get_all_classrooms()
if classrooms:
    pie_data = [{"name": c["name"], "value": c["student_count"]} for c in classrooms]
    html = ChartRenderer.create_pie_chart("各班级人数分布", pie_data)
    st.html(html, unsafe_allow_javascript=True, width="stretch")
else:
    st.info("暂无班级数据，请先在系统设置中添加班级。")

st.markdown("---")

# ─────────────────────────────────────────────
# 成绩统计（柱状图）
# ─────────────────────────────────────────────
st.subheader("📉 各科平均分统计")

try:
    subject_avg = statistics_service.get_subject_averages()

    if subject_avg:
        names = [s["subject_name"] for s in subject_avg]
        avgs = [float(s["avg_score"]) for s in subject_avg]
        counts = [s["record_count"] for s in subject_avg]
        pass_rates = [float(s["pass_rate"]) for s in subject_avg]

        # 柱状图
        html = ChartRenderer.create_bar_chart(
            title="各科平均分统计", x_data=names, y_data=avgs, y_title="平均分"
        )
        st.html(html, unsafe_allow_javascript=True, width="stretch")

        # 数据表格
        import pandas as pd

        df = pd.DataFrame(
            {
                "科目": names,
                "平均分": avgs,
                "及格率(%)": pass_rates,
                "记录数": counts,
            }
        )
        st.dataframe(df, width="stretch", hide_index=True)
    else:
        st.info("暂无成绩数据，无法生成统计图表。")
except Exception as e:
    st.warning(f"统计图表生成失败: {e}")

st.markdown("---")

# ─────────────────────────────────────────────
# 成绩分布直方图
# ─────────────────────────────────────────────
st.subheader("📊 成绩分布直方图")

try:
    score_values = statistics_service.get_score_values()
    if score_values:

        stats_col1, stats_col2, stats_col3, stats_col4 = st.columns(4)
        with stats_col1:
            st.metric("最高分", max(score_values))
        with stats_col2:
            st.metric("最低分", min(score_values))
        with stats_col3:
            st.metric("平均分", round(sum(score_values) / len(score_values), 1))
        with stats_col4:
            st.metric("总记录数", len(score_values))

        # 生成直方图
        import base64

        img_b64 = ChartRenderer.create_histogram(
            "成绩分布直方图", score_values, bins=10
        )
        import streamlit.components.v1 as components

        st.image(f"data:image/png;base64,{img_b64}", width="stretch")
    else:
        st.info("暂无成绩数据，无法生成分布图。")
except Exception as e:
    st.warning(f"直方图生成失败: {e}")
