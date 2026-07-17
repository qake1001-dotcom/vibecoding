"""校园卡发行、状态管理与补卡页面。"""

import streamlit as st

import config
from core.auth_service import PERMISSION_CARD_MANAGE, AuthService
from core.card_service import card_service
from core.student_service import student_service

st.set_page_config(
    page_title=f"校园卡管理 - {config.PAGE_TITLE}",
    page_icon="💳",
    layout=config.PAGE_LAYOUT,
)

if not st.session_state.get("logged_in", False):
    st.switch_page(config.LOGIN_PAGE)
    st.stop()

actor_role = st.session_state.get("role")
actor_username = st.session_state.get("username")
if not AuthService.has_permission(actor_role, PERMISSION_CARD_MANAGE):
    st.error("权限不足：校园卡管理仅限系统管理员或发卡管理员")
    st.stop()

STATUS_LABELS = {
    "active": "正常",
    "lost": "已挂失",
    "frozen": "已冻结",
    "replaced": "已补换",
    "revoked": "已注销",
}

ACTION_TARGETS = {
    "挂失": "lost",
    "解挂": "active",
    "冻结": "frozen",
    "解冻": "active",
    "注销": "revoked",
}


def student_label(student: dict) -> str:
    """生成不包含敏感字段的学生选择标签。"""
    return f"{student['student_no']} - {student['name']}"


def card_label(card: dict) -> str:
    """生成卡片选择标签。"""
    student = card.get("student_name") or "未绑定"
    status = STATUS_LABELS.get(card["status"], card["status"])
    return f"{card['card_number_masked']} - {student} - {status}"


st.title("💳 校园卡管理")
st.caption("卡片身份与学生主档分离；本页面不读取或修改钱包、余额和门禁权限。")
card_success_message = st.session_state.pop("card_success_message", None)
if card_success_message:
    st.success(card_success_message)
st.divider()

list_tab, issue_tab, lifecycle_tab = st.tabs(
    ["卡片列表", "首次发卡", "状态与补卡"]
)

with list_tab:
    search = st.text_input(
        "搜索卡片",
        placeholder="输入脱敏卡号、学号或姓名",
    )
    cards = card_service.list_cards(actor_role=actor_role, search=search)
    if cards:
        display_rows = [
            {
                "卡片ID": item["id"],
                "脱敏卡号": item["card_number_masked"],
                "状态": STATUS_LABELS.get(item["status"], item["status"]),
                "学号": item.get("student_no") or "-",
                "学生": item.get("student_name") or "-",
                "凭证版本": item["credential_version"],
                "安全计数器": item["last_counter"],
                "发卡时间": item["issued_at"],
            }
            for item in cards
        ]
        st.dataframe(display_rows, width="stretch", hide_index=True)
    else:
        st.info("暂无符合条件的校园卡。")

students_result = student_service.get_students(
    page=1,
    page_size=config.MAX_PAGE_SIZE,
    actor_role=actor_role,
)
students = students_result["students"]

with issue_tab:
    st.subheader("首次免费发卡")
    if not students:
        st.info("暂无可发卡的活动学生。")
    else:
        student_by_label = {student_label(item): item for item in students}
        with st.form("initial_card_issue_form"):
            selected_student_label = st.selectbox(
                "选择学生", list(student_by_label), key="issue_student"
            )
            card_number = st.text_input(
                "新卡卡号",
                placeholder="8-32 位 ASCII 字母或数字",
                key="initial_card_number",
            )
            issue_submitted = st.form_submit_button("发行校园卡", type="primary")
        if issue_submitted:
            selected_student = student_by_label[selected_student_label]
            result = card_service.issue_card(
                selected_student["id"],
                card_number,
                actor_role=actor_role,
                actor_username=actor_username,
            )
            if result["success"]:
                st.session_state["card_success_message"] = (
                    f"发卡成功，首次费用 0 元，卡务订单：{result['order_no']}"
                )
                st.rerun()
            else:
                st.error(result["error"])

with lifecycle_tab:
    st.subheader("卡片生命周期操作")
    lifecycle_cards = card_service.list_cards(actor_role=actor_role)
    if not lifecycle_cards:
        st.info("暂无可管理的校园卡。")
    else:
        card_by_label = {card_label(item): item for item in lifecycle_cards}
        selected_card_label = st.selectbox(
            "选择卡片", list(card_by_label), key="lifecycle_card"
        )
        selected_card = card_by_label[selected_card_label]
        current_status = selected_card["status"]
        available_actions = {
            "active": ["挂失", "冻结", "注销", "补卡"],
            "lost": ["解挂", "冻结", "注销", "补卡"],
            "frozen": ["解冻", "挂失", "注销", "补卡"],
            "replaced": [],
            "revoked": [],
        }[current_status]
        if not available_actions:
            st.info("该卡片已终止，不允许继续变更状态。")
        else:
            with st.form("card_lifecycle_form"):
                action = st.selectbox("操作", available_actions)
                reason = st.text_input(
                    "操作原因", placeholder="请输入 2-200 个字符"
                )
                replacement_number = ""
                if "补卡" in available_actions:
                    replacement_number = st.text_input(
                        "补卡新卡号",
                        placeholder="仅在选择补卡时填写",
                    )
                lifecycle_submitted = st.form_submit_button(
                    "确认执行", type="primary"
                )
            if lifecycle_submitted:
                if action == "补卡":
                    if not selected_card.get("student_id"):
                        st.error("当前卡片没有有效学生绑定，不能补卡")
                    else:
                        result = card_service.replace_card(
                            selected_card["student_id"],
                            replacement_number,
                            reason,
                            actor_role=actor_role,
                            actor_username=actor_username,
                        )
                        if result["success"]:
                            st.session_state["card_success_message"] = (
                                "补卡成功，旧卡已失效；已创建 20 元待支付卡务订单："
                                f"{result['order_no']}"
                            )
                            st.rerun()
                        else:
                            st.error(result["error"])
                else:
                    result = card_service.change_status(
                        selected_card["id"],
                        ACTION_TARGETS[action],
                        reason,
                        actor_role=actor_role,
                        actor_username=actor_username,
                    )
                    if result["success"]:
                        st.session_state["card_success_message"] = f"{action}操作成功"
                        st.rerun()
                    else:
                        st.error(result["error"])
