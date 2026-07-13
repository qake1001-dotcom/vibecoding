# app.py - SIMS Entry Point

import streamlit as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import config

# 登录检查：未登录则跳转登录页
if not st.session_state.get("logged_in", False):
    st.switch_page("pages/00_登录.py")
    st.stop()

# 页面配置
st.set_page_config(
    page_title=config.PAGE_TITLE,
    page_icon=config.PAGE_ICON,
    layout=config.PAGE_LAYOUT,
    initial_sidebar_state="expanded"
)

# 侧边栏
with st.sidebar:
    st.markdown("**" + config.PAGE_ICON + " " + config.PAGE_TITLE + "**")
    st.markdown("---")
    st.markdown("### Navigation")

    page = st.radio(
        "",
        ["01", "02", "03", "04", "05", "06", "logout"],
        label_visibility="collapsed"
    )
    st.markdown("---")
    st.caption("V1.0 | SIMS")

# 登出
if page == "logout":
    from core.auth_service import AuthService
    AuthService.logout()
    st.toast("已退出登录")
    st.rerun()

# 路由到页面
if page == "01":
    st.switch_page("pages/01_首页.py")
elif page == "02":
    st.switch_page("pages/02_学生管理.py")
elif page == "03":
    st.switch_page("pages/03_成绩管理.py")
elif page == "04":
    st.switch_page("pages/04_统计分析.py")
elif page == "05":
    st.switch_page("pages/05_数据导入导出.py")
elif page == "06":
    st.switch_page("pages/06_系统设置.py")
