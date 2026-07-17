"""学生信息管理系统应用入口。"""

import streamlit as st

import config

st.set_page_config(
    page_title=config.PAGE_TITLE,
    page_icon=config.PAGE_ICON,
    layout=config.PAGE_LAYOUT,
    initial_sidebar_state="expanded",
)

if not st.session_state.get("logged_in", False):
    st.switch_page(config.LOGIN_PAGE)
    st.stop()

with st.sidebar:
    st.markdown(f"**{config.PAGE_ICON} {config.PAGE_TITLE}**")
    st.divider()
    page_key = st.radio(
        "导航",
        list(config.PAGE_ROUTES),
        format_func={
            "home": "首页",
            "students": "学生管理",
            "scores": "成绩管理",
            "statistics": "统计分析",
            "data": "数据导入导出",
            "settings": "系统设置",
            "cards": "校园卡管理",
            "access": "门禁管理",
            "finance": "资金账务",
            "offline": "离线消费终端",
        }.get,
        label_visibility="collapsed",
    )
    st.divider()
    logout_clicked = st.button("退出登录", width="stretch")
    st.caption("V1.0 | SIMS")

if logout_clicked:
    from core.auth_service import AuthService

    AuthService.logout()
    st.switch_page(config.LOGIN_PAGE)
    st.stop()

st.switch_page(config.PAGE_ROUTES[page_key])
