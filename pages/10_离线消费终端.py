"""虚拟消费终端、离线钱包和补传清算操作页。"""

import base64
from datetime import datetime

import streamlit as st

import config
from core.account_service import account_service
from core.auth_service import PERMISSION_FINANCE_OPERATE, PERMISSION_TERMINAL_MANAGE, AuthService
from core.card_service import card_service
from core.consumption_terminal_service import consumption_terminal_service
from core.offline_transaction_service import offline_transaction_service
from core.offline_wallet_service import offline_wallet_service
from utils.money import yuan_to_cents

st.set_page_config(page_title=f"离线消费终端 - {config.PAGE_TITLE}", page_icon="💳", layout="wide")
if not st.session_state.get("logged_in", False):
    st.switch_page(config.LOGIN_PAGE)
    st.stop()

actor_role = st.session_state.get("role")
actor_username = st.session_state.get("username")
if not (
    AuthService.has_permission(actor_role, PERMISSION_TERMINAL_MANAGE)
    and AuthService.has_permission(actor_role, PERMISSION_FINANCE_OPERATE)
):
    st.error("权限不足：该操作台仅限同时具备终端管理和财务操作权限的管理员")
    st.stop()


def notify(message: str) -> None:
    """保存一次成功通知并重新渲染页面。"""
    st.session_state["offline_terminal_success"] = message
    st.rerun()


st.title("💳 离线消费终端")
message = st.session_state.pop("offline_terminal_success", None)
if message:
    st.success(message)

terminal_tab, allocation_tab, purchase_tab, settlement_tab = st.tabs(
    ["消费终端", "离线额度", "断网消费", "联网补传"]
)

with terminal_tab:
    left, right = st.columns([2, 3])
    with left:
        st.subheader("注册终端")
        with st.form("consumption_terminal_register_form"):
            terminal_code = st.text_input("终端编号", placeholder="例如 CANTEEN-001")
            terminal_name = st.text_input("终端名称", placeholder="例如 第一食堂一号终端")
            register_submitted = st.form_submit_button("注册终端", type="primary")
        if register_submitted:
            try:
                registration = consumption_terminal_service.register(
                    terminal_code, terminal_name, actor_role=actor_role, actor_username=actor_username
                )
                st.session_state["virtual_terminal_registration"] = registration
                notify("消费终端注册成功")
            except Exception as error:
                st.error(str(error))
        provisioned = st.session_state.get("virtual_terminal_registration")
        if provisioned:
            st.warning("终端密钥仅在当前会话可用")
            st.code(provisioned["terminal_key"], language=None)
    with right:
        st.subheader("终端列表")
        terminals = consumption_terminal_service.list_terminals(actor_role=actor_role)
        if terminals:
            st.dataframe(
                [{"编号": item["terminal_code"], "名称": item["name"], "状态": item["status"],
                  "密钥版本": item["key_version"], "创建时间": item["created_at"]}
                 for item in terminals],
                width="stretch", hide_index=True,
            )
        else:
            st.info("暂无消费终端")

with allocation_tab:
    st.subheader("下发离线额度")
    cards = [item for item in card_service.list_cards(actor_role=actor_role)
             if item["status"] == "active"]
    if cards:
        card_options = {
            f"{item['student_no']} - {item['student_name']} - {item['card_number_masked']}": item
            for item in cards
        }
        with st.form("offline_allocation_form"):
            selected_card = st.selectbox("校园卡", list(card_options))
            allocation_yuan = st.text_input("离线额度（元）", value="100.00")
            allocate_submitted = st.form_submit_button("下发签名额度", type="primary")
        if allocate_submitted:
            try:
                signed_wallet = offline_wallet_service.allocate(
                    card_options[selected_card]["id"], yuan_to_cents(allocation_yuan),
                    datetime.now().astimezone().date(), actor_role=actor_role,
                    actor_username=actor_username,
                )
                st.session_state["virtual_offline_wallet"] = signed_wallet
                st.session_state["virtual_offline_purchases"] = []
                notify("离线额度下发成功")
            except Exception as error:
                st.error(str(error))
    else:
        st.info("暂无可下发额度的活动校园卡")
    allocations = offline_wallet_service.list_allocations(actor_role=actor_role)
    if allocations:
        st.dataframe(
            [{"额度编号": item["allocation_no"], "学号": item["student_no"],
              "学生": item["student_name"], "卡号": item["card_number_masked"],
              "总额（元）": f"{item['total_cents']/100:.2f}",
              "剩余（元）": f"{item['remaining_cents']/100:.2f}",
              "计数器": item["last_counter"], "状态": item["status"]}
             for item in allocations],
            width="stretch", hide_index=True,
        )

with purchase_tab:
    st.subheader("断网消费")
    wallet = st.session_state.get("virtual_offline_wallet")
    terminal = st.session_state.get("virtual_terminal_registration")
    if wallet and terminal:
        metrics = st.columns(3)
        metrics[0].metric("卡内离线余额", f"{wallet.remaining_cents / 100:.2f} 元")
        metrics[1].metric("卡片计数器", wallet.last_counter)
        metrics[2].metric("自然日", wallet.business_date)
        with st.form("offline_purchase_form"):
            purchase_yuan = st.text_input("消费金额（元）", placeholder="单笔不超过 30.00")
            transaction_no = st.text_input(
                "终端流水号", value=f"OFFLINE-UI-{wallet.last_counter + 1:06d}"
            )
            purchase_submitted = st.form_submit_button("模拟离线扣款", type="primary")
        if purchase_submitted:
            try:
                updated_wallet, purchase = offline_wallet_service.create_offline_purchase(
                    wallet, yuan_to_cents(purchase_yuan), wallet.last_counter + 1,
                    terminal["terminal_code"], base64.b64decode(terminal["terminal_key"]),
                    datetime.now().astimezone(), transaction_no,
                )
                st.session_state["virtual_offline_wallet"] = updated_wallet
                st.session_state.setdefault("virtual_offline_purchases", []).append(purchase)
                notify("离线消费已写入虚拟安全卡")
            except Exception as error:
                st.error(str(error))
    else:
        st.info("请先在当前会话注册终端并下发离线额度")
    purchases = st.session_state.get("virtual_offline_purchases", [])
    if purchases:
        st.dataframe(
            [{"流水号": item.terminal_transaction_no, "金额（元）": f"{item.amount_cents/100:.2f}",
              "卡片计数器": item.card_counter, "发生时间": item.occurred_at}
             for item in purchases],
            width="stretch", hide_index=True,
        )

with settlement_tab:
    st.subheader("联网补传")
    purchases = st.session_state.get("virtual_offline_purchases", [])
    if purchases and st.button("补传全部待处理流水", type="primary"):
        results = []
        for purchase in purchases:
            try:
                results.append({"流水号": purchase.terminal_transaction_no,
                                **offline_transaction_service.upload_and_settle(purchase)})
            except Exception as error:
                results.append({"流水号": purchase.terminal_transaction_no,
                                "status": "rejected", "error": str(error)})
        st.session_state["offline_upload_results"] = results
        notify("离线流水补传处理完成")
    elif not purchases:
        st.info("暂无待补传离线流水")
    results = st.session_state.get("offline_upload_results", [])
    if results:
        st.dataframe(results, width="stretch", hide_index=True)
    allocations = [item for item in offline_wallet_service.list_allocations(actor_role=actor_role)
                   if item["status"] in {"active", "revoked"}]
    if allocations:
        allocation_options = {
            f"{item['allocation_no']} - 剩余 {item['remaining_cents']/100:.2f} 元": item
            for item in allocations
        }
        with st.form("offline_release_form"):
            selected_allocation = st.selectbox("待清算额度", list(allocation_options))
            sync_confirmed = st.checkbox("已确认相关终端全部流水补传完成")
            release_submitted = st.form_submit_button("释放未用额度")
        if release_submitted:
            try:
                released = offline_wallet_service.release_unused(
                    allocation_options[selected_allocation]["id"], actor_role=actor_role,
                    actor_username=actor_username, terminal_sync_confirmed=sync_confirmed,
                )
                st.session_state["virtual_offline_wallet"] = None
                notify(f"已释放未用额度 {released / 100:.2f} 元")
            except Exception as error:
                st.error(str(error))
    accounts = account_service.list_accounts(actor_role=actor_role)
    if accounts:
        st.dataframe(
            [{"账户": item["account_no"], "学号": item["student_no"],
              "学生": item["student_name"], "余额（元）": f"{item['balance_cents']/100:.2f}",
              "可用余额（元）": f"{item['available_balance_cents']/100:.2f}"}
             for item in accounts],
            width="stretch", hide_index=True,
        )
