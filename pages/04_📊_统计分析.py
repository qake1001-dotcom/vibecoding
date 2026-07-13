# pages/04_📊_统计分析.py — 统计分析页面

"""
班级统计、成绩分布、科目对比等可视化分析。
"""

import streamlit as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import config
# 登录检查
if not st.session_state.get("logged_in", False):
    st.switch_page("pages/00_登录.py")
    st.stop()

from core.db_manager import db
from models.classroom import ClassroomModel
from utils.chart_renderer import ChartRenderer

# ─────────────────────────────────────────────
# 页面配置
# ─────────────────────────────────────────────
st.set_page_config(
    page_title=f"{config.PAGE_TITLE} - 统计分析",
    page_icon="📊",
    layout="wide"
)

st.title("📊 统计分析")
st.markdown("---")

# ─────────────────────────────────────────────
# 统计概览
# ─────────────────────────────────────────────
col1, col2, col3, col4 = st.columns(4)

try:
    student_count = db.get_table_count("students")
    classroom_count = db.get_table_count("classrooms")
    subject_count = db.get_table_count("subjects")
    score_count = db.get_table_count("scores")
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

# ─────────────────────────────────────────────
# 班级人数分布（饼图）
# ─────────────────────────────────────────────
st.subheader("📈 班级人数分布")

classrooms = ClassroomModel.get_all()
if classrooms:
    pie_data = [{"name": c["name"], "value": c["student_count"]} for c in classrooms]
    html = ChartRenderer.create_pie_chart("各班级人数分布", pie_data)
    st.components.v1.html(html, height=400)
else:
    st.info("暂无班级数据，请先在系统设置中添加班级。")

st.markdown("---")

# ─────────────────────────────────────────────
# 成绩统计（柱状图）
# ─────────────────────────────────────────────
st.subheader("📉 各科平均分统计")

try:
    subject_avg = db.execute_query("""
        SELECT sub.name as subject_name, 
               ROUND(AVG(s.score), 1) as avg_score,
               COUNT(s.id) as record_count
        FROM scores s
        JOIN subjects sub ON s.subject_id = sub.id
        GROUP BY sub.id
        ORDER BY avg_score DESC
    """)
    
    if subject_avg:
        names = [s["subject_name"] for s in subject_avg]
        avgs = [float(s["avg_score"]) for s in subject_avg]
        counts = [s["record_count"] for s in subject_avg]
        
        # 柱状图
        html = ChartRenderer.create_bar_chart(
            title="各科平均分统计",
            x_data=names,
            y_data=avgs,
            y_title="平均分"
        )
        st.components.v1.html(html, height=450)
        
        # 数据表格
        import pandas as pd
        df = pd.DataFrame({
            "科目": names,
            "平均分": avgs,
            "记录数": counts
        })
        st.dataframe(df, use_container_width=True, hide_index=True)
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
    all_scores = db.execute_query("SELECT score FROM scores WHERE score IS NOT NULL")
    if all_scores:
        score_values = [float(s["score"]) for s in all_scores]
        
        stats_col1, stats_col2, stats_col3, stats_col4 = st.columns(4)
        with stats_col1:
            st.metric("最高分", max(score_values))
        with stats_col2:
            st.metric("最低分", min(score_values))
        with stats_col3:
            st.metric("平均分", round(sum(score_values)/len(score_values), 1))
        with stats_col4:
            st.metric("总记录数", len(score_values))
        
        # 生成直方图
        import base64
        img_b64 = ChartRenderer.create_histogram("成绩分布直方图", score_values, bins=10)
        import streamlit.components.v1 as components
        st.image(f"data:image/png;base64,{img_b64}", use_container_width=True)
    else:
        st.info("暂无成绩数据，无法生成分布图。")
except Exception as e:
    st.warning(f"直方图生成失败: {e}")
