"""钱包、支付沙箱、退款复核和渠道对账管理页面。"""

from datetime import date

import streamlit as st

import config
from core.account_service import account_service
from core.auth_service import (
    PERMISSION_FINANCE_OPERATE,
    PERMISSION_FINANCE_REVIEW,
    AuthService,
)
from core.payment_service import payment_service
from core.financial_approval_service import financial_approval_service
from core.reconciliation_service import reconciliation_service
from core.refund_service import refund_service
from core.student_service import student_service
from core.virtual_alipay_adapter import VirtualAlipayAdapter
from core.virtual_bank_adapter import VirtualBankAdapter
from core.virtual_wechat_adapter import VirtualWechatAdapter
from utils.money import yuan_to_cents

st.set_page_config(page_title=f"资金账务 - {config.PAGE_TITLE}", page_icon="💰", layout="wide")
if not st.session_state.get("logged_in", False):
    st.switch_page(config.LOGIN_PAGE)
    st.stop()

actor_role = st.session_state.get("role")
actor_username = st.session_state.get("username")
can_operate = AuthService.has_permission(actor_role, PERMISSION_FINANCE_OPERATE)
can_review = AuthService.has_permission(actor_role, PERMISSION_FINANCE_REVIEW)
if not can_operate and not can_review:
    st.error("权限不足：资金账务仅限财务操作员、财务复核员或系统管理员")
    st.stop()

if "payment_sandboxes" not in st.session_state:
    st.session_state["payment_sandboxes"] = {
        "wechat": VirtualWechatAdapter(), "alipay": VirtualAlipayAdapter(), "bank": VirtualBankAdapter()
    }
adapters = st.session_state["payment_sandboxes"]
CHANNEL_LABELS = {"wechat": "微信支付", "alipay": "支付宝", "bank": "银行卡"}


def success(message: str) -> None:
    """保存跨重跑成功提示。"""
    st.session_state["finance_success"] = message
    st.rerun()


st.title("💰 资金账务")
st.caption("所有金额以整数分入库；渠道成功通知、复式分录、余额和审计原子提交。")
message = st.session_state.pop("finance_success", None)
if message:
    st.success(message)

wallet_tab, payment_tab, refund_tab, review_tab, approval_tab, reconciliation_tab = st.tabs(
    ["钱包账户", "充值沙箱", "退款申请", "退款复核", "调账与销户", "渠道对账"]
)

with wallet_tab:
    st.subheader("钱包账户")
    if can_operate:
        students = student_service.get_students(
            page=1, page_size=config.MAX_PAGE_SIZE, actor_role=actor_role
        )["students"]
        if students:
            options = {f"{item['student_no']} - {item['name']}": item for item in students}
            with st.form("wallet_open_form"):
                selected = st.selectbox("学生", list(options))
                submitted = st.form_submit_button("开立零余额钱包", type="primary")
            if submitted:
                result = account_service.open_account(
                    options[selected]["id"], actor_role=actor_role, actor_username=actor_username
                )
                if result["success"]:
                    success("钱包账户开立成功")
                else:
                    st.error(result["error"])
        accounts = account_service.list_accounts(actor_role=actor_role)
        if accounts:
            st.dataframe([
                {"账户": item["account_no"], "学号": item["student_no"], "学生": item["student_name"],
                 "状态": item["status"], "余额(元)": f"{item['balance_cents'] / 100:.2f}",
                 "可用(元)": f"{item['available_balance_cents'] / 100:.2f}", "版本": item["version"]}
                for item in accounts
            ], width="stretch", hide_index=True)
        else:
            st.info("暂无钱包账户")
    else:
        st.info("财务复核员不能开立或操作钱包账户")

with payment_tab:
    st.subheader("三渠道充值沙箱")
    if can_operate:
        accounts = account_service.list_accounts(actor_role=actor_role)
        if accounts:
            account_options = {
                f"{item['student_no']} - {item['student_name']} - {item['account_no']}": item
                for item in accounts if item["status"] == "active"
            }
            with st.form("payment_create_form"):
                selected_account = st.selectbox("充值钱包", list(account_options))
                selected_channel_label = st.selectbox("充值渠道", list(CHANNEL_LABELS.values()))
                amount_yuan = st.text_input("充值金额(元)", placeholder="例如 100.00")
                idempotency_key = st.text_input("请求幂等键", placeholder="至少 8 位 ASCII 字符")
                submitted = st.form_submit_button("创建沙箱充值", type="primary")
            if submitted:
                try:
                    channel = next(k for k, v in CHANNEL_LABELS.items() if v == selected_channel_label)
                    result = payment_service.create_recharge_order(
                        account_options[selected_account]["id"], channel, yuan_to_cents(amount_yuan),
                        idempotency_key, adapters[channel], actor_role=actor_role,
                        actor_username=actor_username,
                    )
                    success(f"充值订单已创建：{result['order_no']}")
                except Exception as error:
                    st.error(str(error))
        orders = payment_service.list_orders(actor_role=actor_role)
        if orders:
            st.dataframe([
                {"订单号": item["order_no"], "学生": item["student_name"],
                 "渠道": CHANNEL_LABELS[item["channel"]], "金额(元)": f"{item['amount_cents']/100:.2f}",
                 "状态": item["status"]} for item in orders
            ], width="stretch", hide_index=True)
            pending = [item for item in orders if item["status"] == "pending"]
            if pending:
                order_options = {f"{item['order_no']} - {CHANNEL_LABELS[item['channel']]}"
                                 : item for item in pending}
                with st.form("payment_simulate_form"):
                    selected_order = st.selectbox("待模拟订单", list(order_options))
                    simulated_status = st.selectbox("模拟结果", ["succeeded", "failed", "timeout"])
                    simulate = st.form_submit_button("提交签名渠道通知")
                if simulate:
                    item = order_options[selected_order]
                    payload, signature = adapters[item["channel"]].simulate_result(
                        item["channel_order_no"], simulated_status
                    )
                    payment_service.process_notification(adapters[item["channel"]], payload, signature)
                    success(f"支付通知处理完成：{simulated_status}")
    else:
        st.info("财务复核员不能创建充值订单")

with refund_tab:
    st.subheader("退款申请")
    if can_operate:
        orders = [item for item in payment_service.list_orders(actor_role=actor_role)
                  if item["status"] in {"succeeded", "partially_refunded"}]
        if orders:
            options = {f"{item['order_no']} - {item['student_name']} - {item['amount_cents']/100:.2f} 元": item
                       for item in orders}
            with st.form("refund_request_form"):
                selected = st.selectbox("原充值订单", list(options))
                amount = st.text_input("退款金额(元)")
                reason = st.text_input("退款原因")
                idem = st.text_input("退款幂等键")
                submitted = st.form_submit_button("提交退款申请", type="primary")
            if submitted:
                try:
                    refund_service.request_refund(
                        options[selected]["id"], yuan_to_cents(amount), reason, idem,
                        actor_role=actor_role, actor_username=actor_username,
                    )
                    success("退款申请已提交，等待独立复核")
                except Exception as error:
                    st.error(str(error))
        else:
            st.info("暂无可退款的成功充值订单")
        refunds = refund_service.list_refunds(actor_role=actor_role)
        if refunds:
            st.dataframe(refunds, width="stretch", hide_index=True)
    else:
        st.info("财务复核员不能发起退款")

with review_tab:
    st.subheader("独立退款复核")
    if can_review:
        refunds = refund_service.list_refunds(actor_role=actor_role)
        requested = [item for item in refunds if item["status"] == "requested"]
        if requested:
            options = {f"{item['refund_no']} - {item['amount_cents']/100:.2f} 元 - {item['requested_by']}": item
                       for item in requested}
            with st.form("refund_approve_form"):
                selected = st.selectbox("待复核退款", list(options))
                approve = st.form_submit_button("批准并预留资金", type="primary")
            if approve:
                try:
                    refund_service.approve_refund(
                        options[selected]["id"], actor_role=actor_role, actor_username=actor_username
                    )
                    success("退款已批准并预留资金")
                except Exception as error:
                    st.error(str(error))
        approved = [item for item in refunds if item["status"] in {"approved", "processing"}]
        if approved:
            options = {item["refund_no"]: item for item in approved}
            with st.form("refund_submit_form"):
                selected = st.selectbox("原渠道退款", list(options))
                channel_result = st.selectbox("沙箱渠道结果", ["succeeded", "failed", "timeout"])
                submit = st.form_submit_button("提交原渠道退款")
            if submit:
                item = options[selected]
                adapter = adapters[item["channel"]]
                adapter.set_next_refund_status(channel_result)
                refund_service.submit_approved_refund(item["id"], adapter)
                success(f"原渠道退款处理完成：{channel_result}")
        exceptions = refund_service.list_exceptions(actor_role=actor_role)
        if exceptions:
            st.dataframe(exceptions, width="stretch", hide_index=True)
    else:
        st.info("财务操作员不能复核退款")

with approval_tab:
    st.subheader("调账与销户双人复核")
    if can_operate:
        accounts = account_service.list_accounts(actor_role=actor_role)
        active_accounts = [item for item in accounts if item["status"] == "active"]
        if active_accounts:
            options = {f"{item['student_no']} - {item['account_no']}": item for item in active_accounts}
            with st.form("financial_task_request_form"):
                selected = st.selectbox("目标钱包", list(options))
                task_type = st.selectbox("任务类型", ["增加调账", "减少调账", "零余额销户"])
                task_amount = st.text_input("调账金额(元)", placeholder="销户时可留空")
                task_reason = st.text_input("申请原因")
                task_idempotency = st.text_input("审批幂等键")
                request_task = st.form_submit_button("提交审批任务", type="primary")
            if request_task:
                try:
                    wallet_id = options[selected]["id"]
                    if task_type == "零余额销户":
                        financial_approval_service.request_account_close(
                            wallet_id, task_reason, task_idempotency,
                            actor_role=actor_role, actor_username=actor_username,
                        )
                    else:
                        direction = "increase" if task_type == "增加调账" else "decrease"
                        financial_approval_service.request_adjustment(
                            wallet_id, direction, yuan_to_cents(task_amount), task_reason,
                            task_idempotency, actor_role=actor_role,
                            actor_username=actor_username,
                        )
                    success("财务审批任务已提交")
                except Exception as error:
                    st.error(str(error))
    tasks = financial_approval_service.list_tasks(actor_role=actor_role)
    if tasks:
        st.dataframe([
            {"任务号": item["task_no"], "类型": item["task_type"],
             "账户": item["account_no"], "金额(元)": f"{item['amount_cents']/100:.2f}",
             "状态": item["status"], "发起人": item["requested_by"],
             "复核人": item["reviewed_by"] or "-"} for item in tasks
        ], width="stretch", hide_index=True)
        pending_tasks = [item for item in tasks if item["status"] == "requested"]
        if can_review and pending_tasks:
            task_options = {f"{item['task_no']} - {item['task_type']} - {item['requested_by']}": item
                            for item in pending_tasks}
            with st.form("financial_task_approve_form"):
                selected_task = st.selectbox("待复核财务任务", list(task_options))
                approve_task = st.form_submit_button("批准并执行")
            if approve_task:
                try:
                    financial_approval_service.approve_task(
                        task_options[selected_task]["id"], actor_role=actor_role,
                        actor_username=actor_username,
                    )
                    success("财务任务已复核并执行")
                except Exception as error:
                    st.error(str(error))
    else:
        st.info("暂无调账或销户审批任务")

with reconciliation_tab:
    st.subheader("渠道对账")
    if can_review:
        with st.form("reconciliation_import_form"):
            channel_label = st.selectbox("对账渠道", list(CHANNEL_LABELS.values()))
            business_date = st.date_input("业务日期", value=date.today())
            uploaded = st.file_uploader("渠道 CSV", type=["csv"])
            import_submitted = st.form_submit_button("导入对账流水", type="primary")
        if import_submitted:
            if uploaded is None:
                st.error("请选择渠道 CSV 文件")
            else:
                try:
                    channel = next(k for k, v in CHANNEL_LABELS.items() if v == channel_label)
                    reconciliation_service.import_channel_csv(
                        channel, business_date, uploaded.getvalue(),
                        actor_role=actor_role, actor_username=actor_username,
                    )
                    success("渠道对账流水导入成功")
                except Exception as error:
                    st.error(str(error))
        batches = reconciliation_service.list_batches(actor_role=actor_role)
        if batches:
            st.dataframe(batches, width="stretch", hide_index=True)
            imported = [item for item in batches if item["status"] == "imported"]
            if imported:
                options = {f"#{item['id']} {item['channel']} {item['business_date']}": item
                           for item in imported}
                with st.form("reconciliation_run_form"):
                    selected = st.selectbox("待执行批次", list(options))
                    run = st.form_submit_button("执行自动对账")
                if run:
                    result = reconciliation_service.reconcile_batch(
                        options[selected]["id"], actor_role=actor_role,
                        actor_username=actor_username,
                    )
                    success(f"对账完成：{result['summary']}")
        if st.button("核对全部钱包余额"):
            results = reconciliation_service.verify_wallet_balances(actor_role=actor_role)
            st.dataframe(results, width="stretch", hide_index=True)
    else:
        st.info("财务操作员不能执行渠道对账")
