# app.py - SIMS Entry Point

import streamlit as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import config

st.set_page_config(
    page_title=config.PAGE_TITLE,
    page_icon=config.PAGE_ICON,
    layout=config.PAGE_LAYOUT,
    initial_sidebar_state="expanded"
)

with st.sidebar:
    st.markdown("**" + config.PAGE_ICON + " " + config.PAGE_TITLE + "**")
    st.markdown("---")
    st.markdown("### Navigation")

    page = st.radio(
        "",
        ["01", "02", "03", "04", "05", "06"],
        label_visibility="collapsed"
    )
    st.markdown("---")
    st.caption("V1.0 | SIMS")

# Route to pages
if page == "01":
    st.switch_page("pages/_🏠_首页.py")
if page == "02":
    st.switch_page("pages/_👨‍🎓_学生管理.py")
if page == "03":
    st.switch_page("pages/_📝_成绩管理.py")
if page == "04":
    st.switch_page("pages/_📊_统计分析.py")
if page == "05":
    st.switch_page("pages/_数据导入导出.py")
if page == "06":
    st.switch_page("pages/_⚙️_系统设置.py")
