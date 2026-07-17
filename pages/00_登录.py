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
    st.switch_page(config.PAGE_ROUTES["home"])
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
password_change_username = st.session_state.get("password_change_username")
navigate_home = False
rerun_login = False
page_subtitle = "首次登录，请修改密码" if password_change_username else "请登录"
st.markdown(
    f"<h3 style='text-align:center'>{page_subtitle}</h3>",
    unsafe_allow_html=True,
)
st.markdown("")

with st.container():
    st.markdown("---")
    if password_change_username:
        with st.form("forced_password_change_form"):
            st.text_input("用户名", value=password_change_username, disabled=True)
            current_password = st.text_input("当前密码", type="password")
            new_password = st.text_input("新密码", type="password")
            confirm_password = st.text_input("确认新密码", type="password")
            change_submitted = st.form_submit_button(
                "修改密码", type="primary", width="stretch"
            )

            if change_submitted:
                if not current_password or not new_password or not confirm_password:
                    st.error("请完整填写密码信息")
                elif new_password != confirm_password:
                    st.error("两次输入的新密码不一致")
                elif len(new_password) < 12:
                    st.error("新密码不得少于 12 位")
                elif AuthService.change_password(
                    password_change_username, current_password, new_password
                ):
                    del st.session_state["password_change_username"]
                    st.success("密码修改成功，请使用新密码登录")
                    rerun_login = True
                else:
                    st.error("当前密码错误，修改失败")
    else:
        with st.form("login_form"):
            username = st.text_input("用户名", placeholder="请输入用户名")
            password = st.text_input("密码", type="password", placeholder="请输入密码")
            submitted = st.form_submit_button("登 录", type="primary", width="stretch")

            if submitted:
                if not username or not password:
                    st.error("请输入用户名和密码")
                else:
                    user = AuthService.login(username, password)
                    if not user:
                        st.error("用户名或密码错误")
                    elif user["must_change_password"]:
                        st.session_state["password_change_username"] = user["username"]
                        rerun_login = True
                    else:
                        st.session_state["logged_in"] = True
                        st.session_state["username"] = user["username"]
                        st.session_state["role"] = user["role"]
                        st.success("登录成功！")
                        navigate_home = True

    st.markdown("")
    st.caption("登录凭据由系统管理员提供")

if rerun_login:
    st.rerun()
if navigate_home:
    st.switch_page(config.PAGE_ROUTES["home"])
