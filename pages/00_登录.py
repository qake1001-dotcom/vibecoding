# pages/00_登录.py — 登录页面

"""
用户登录页面。
所有未登录用户都会被重定向到这里。
"""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).parent.parent))

import config
from core.auth_service import AuthService

# 页面配置 — 登录页不需要 sidebar
st.set_page_config(
    page_title="登录 - " + config.PAGE_TITLE,
    page_icon=config.PAGE_ICON,
    layout="centered",
)

# 如果已经登录，直接跳到首页
if st.session_state.get("logged_in", False):
    st.switch_page("pages/01_" + chr(9742) + "_首页.py")
    st.stop()

# 居中卡片
st.markdown(
    "<h1 style='text-align:center'>"
    + config.PAGE_ICON
    + " "
    + config.PAGE_TITLE
    + "</h1>",
    unsafe_allow_html=True,
)
st.markdown("<h3 style='text-align:center'>请登录</h3>", unsafe_allow_html=True)
st.markdown("")

# 登录表单
with st.container():
    st.markdown("---")
    with st.form("login_form"):
        username = st.text_input("用户名", placeholder="请输入用户名")
        password = st.text_input("密码", type="password", placeholder="请输入密码")
        submitted = st.form_submit_button(
            "登 录", type="primary", use_container_width=True
        )

        if submitted:
            if not username or not password:
                st.error("请输入用户名和密码")
            else:
                user = AuthService.login(username, password)
                if user:
                    st.session_state["logged_in"] = True
                    st.session_state["username"] = user["username"]
                    st.session_state["role"] = user["role"]
                    st.success("登录成功！")
                    st.rerun()
                else:
                    st.error("用户名或密码错误")

    st.markdown("")
    st.caption(
        "默认账号: "
        + config.DEFAULT_ADMIN_USERNAME
        + " / "
        + config.DEFAULT_ADMIN_PASSWORD
    )
    st.caption("首次登录后请立即修改密码")
