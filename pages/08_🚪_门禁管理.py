"""门禁区域、时段、设备、授权、快照和事件管理页面。"""

from datetime import datetime, time

import streamlit as st

import config
from core.access_service import access_service
from core.auth_service import PERMISSION_ACCESS_MANAGE, AuthService
from core.card_service import card_service
from core.device_service import device_service
from core.student_service import student_service

st.set_page_config(
    page_title=f"门禁管理 - {config.PAGE_TITLE}", page_icon="🚪", layout="wide"
)

if not st.session_state.get("logged_in", False):
    st.switch_page(config.LOGIN_PAGE)
    st.stop()

actor_role = st.session_state.get("role")
actor_username = st.session_state.get("username")
if not AuthService.has_permission(actor_role, PERMISSION_ACCESS_MANAGE):
    st.error("权限不足：门禁管理仅限系统管理员或门禁管理员")
    st.stop()

WEEKDAYS = {"周一": 1, "周二": 2, "周三": 4, "周四": 8, "周五": 16, "周六": 32, "周日": 64}
RISK_LABELS = {"normal": "普通区域", "high": "高风险区域"}
STATUS_LABELS = {"active": "有效", "revoked": "已撤销"}


def notify_success(message: str) -> None:
    """保存跨重跑成功提示。"""
    st.session_state["access_success_message"] = message
    st.rerun()


st.title("🚪 门禁管理")
st.caption("通行只依据身份、卡片状态、学生状态、区域和时段授权，不读取任何财务状态。")
success_message = st.session_state.pop("access_success_message", None)
if success_message:
    st.success(success_message)

zone_tab, device_tab, permission_tab, snapshot_tab, event_tab = st.tabs(
    ["区域与时段", "设备", "通行授权", "离线快照", "事件记录"]
)

with zone_tab:
    zone_column, schedule_column = st.columns(2)
    with zone_column:
        st.subheader("门禁区域")
        with st.form("access_zone_form"):
            zone_code = st.text_input("区域编号", placeholder="例如 LIBRARY-EAST")
            zone_name = st.text_input("区域名称", placeholder="例如 图书馆东区")
            risk_label = st.selectbox("风险等级", list(RISK_LABELS.values()))
            zone_submitted = st.form_submit_button("新增区域", type="primary")
        if zone_submitted:
            try:
                risk_level = next(key for key, value in RISK_LABELS.items() if value == risk_label)
                access_service.create_zone(
                    zone_code, zone_name, risk_level,
                    actor_role=actor_role, actor_username=actor_username,
                )
                notify_success("门禁区域创建成功")
            except Exception as error:
                st.error(str(error))
        zones = access_service.list_zones(actor_role=actor_role)
        if zones:
            st.dataframe(
                [{"编号": item["code"], "名称": item["name"],
                  "风险": RISK_LABELS[item["risk_level"]],
                  "状态": "启用" if item["active"] else "停用"} for item in zones],
                width="stretch", hide_index=True,
            )
        else:
            st.info("暂无门禁区域")

    with schedule_column:
        st.subheader("通行时段")
        with st.form("access_schedule_form"):
            schedule_name = st.text_input("时段名称", placeholder="例如 工作日教学时段")
            selected_weekdays = st.multiselect("适用星期", list(WEEKDAYS), default=list(WEEKDAYS)[:5])
            start_time = st.time_input("开始时间", value=time(8, 0))
            end_time = st.time_input("结束时间", value=time(18, 0))
            schedule_submitted = st.form_submit_button("新增时段", type="primary")
        if schedule_submitted:
            try:
                weekday_mask = sum(WEEKDAYS[item] for item in selected_weekdays)
                access_service.create_schedule(
                    schedule_name, weekday_mask, start_time.strftime("%H:%M"), end_time.strftime("%H:%M"),
                    actor_role=actor_role, actor_username=actor_username,
                )
                notify_success("通行时段创建成功")
            except Exception as error:
                st.error(str(error))
        schedules = access_service.list_schedules(actor_role=actor_role)
        if schedules:
            st.dataframe(
                [{"名称": item["name"], "星期掩码": item["weekday_mask"],
                  "开始": item["start_time"], "结束": item["end_time"],
                  "状态": "启用" if item["active"] else "停用"} for item in schedules],
                width="stretch", hide_index=True,
            )
        else:
            st.info("暂无通行时段")

with device_tab:
    st.subheader("门禁设备")
    zones = access_service.list_zones(actor_role=actor_role)
    active_zones = [item for item in zones if item["active"]]
    if active_zones:
        zone_options = {f"{item['code']} - {item['name']}": item for item in active_zones}
        with st.form("access_device_form"):
            device_code = st.text_input("设备编号", placeholder="例如 DOOR-LIB-001")
            device_name = st.text_input("设备名称", placeholder="例如 图书馆东门控制器")
            selected_zone = st.selectbox("所属区域", list(zone_options))
            device_submitted = st.form_submit_button("注册设备", type="primary")
        if device_submitted:
            try:
                result = device_service.register_device(
                    device_code, device_name, zone_options[selected_zone]["id"],
                    actor_role=actor_role, actor_username=actor_username,
                )
                st.session_state["provisioned_device_key"] = result
                notify_success("设备注册成功，请立即保管一次性配发密钥")
            except Exception as error:
                st.error(str(error))
    else:
        st.info("请先创建有效门禁区域")
    provisioned = st.session_state.pop("provisioned_device_key", None)
    if provisioned:
        st.warning("设备密钥仅在本次页面显示，不会保存明文或再次展示。")
        st.code(provisioned["device_key"], language=None)
    devices = device_service.list_devices(actor_role=actor_role)
    if devices:
        st.dataframe(
            [{"编号": item["device_code"], "名称": item["name"], "区域": item["zone_name"],
              "状态": STATUS_LABELS[item["status"]], "密钥版本": item["key_version"],
              "最近心跳": item["last_heartbeat_at"] or "-"} for item in devices],
            width="stretch", hide_index=True,
        )
    else:
        st.info("暂无门禁设备")

with permission_tab:
    st.subheader("通行授权")
    zones = [item for item in access_service.list_zones(actor_role=actor_role) if item["active"]]
    schedules = [item for item in access_service.list_schedules(actor_role=actor_role) if item["active"]]
    students = student_service.get_students(page=1, page_size=config.MAX_PAGE_SIZE, actor_role=actor_role)["students"]
    if zones and schedules and students:
        zone_options = {f"{item['code']} - {item['name']}": item for item in zones}
        schedule_options = {item["name"]: item for item in schedules}
        student_options = {f"{item['student_no']} - {item['name']}": item for item in students}
        with st.form("access_permission_form"):
            selected_student = st.selectbox("授权学生", list(student_options))
            selected_zone = st.selectbox("授权区域", list(zone_options))
            selected_schedule = st.selectbox("通行时段", list(schedule_options))
            valid_from_date = st.date_input("生效日期")
            has_end_date = st.checkbox("设置失效日期", value=True)
            valid_until_date = st.date_input("失效日期") if has_end_date else None
            permission_submitted = st.form_submit_button("授予权限", type="primary")
        if permission_submitted:
            try:
                valid_from = datetime.combine(valid_from_date, time.min).astimezone()
                valid_until = (
                    datetime.combine(valid_until_date, time.max).astimezone() if valid_until_date else None
                )
                access_service.grant_permission(
                    zone_id=zone_options[selected_zone]["id"],
                    schedule_id=schedule_options[selected_schedule]["id"],
                    student_id=student_options[selected_student]["id"],
                    valid_from=valid_from, valid_until=valid_until,
                    actor_role=actor_role, actor_username=actor_username,
                )
                notify_success("门禁授权创建成功")
            except Exception as error:
                st.error(str(error))
    else:
        st.info("创建授权前需要有效区域、时段和活动学生")
    permissions = access_service.list_permissions(actor_role=actor_role)
    if permissions:
        st.dataframe(
            [{"ID": item["id"], "学生": item["student_name"] or "-",
              "卡片": item["card_number_masked"] or "按学生授权", "区域": item["zone_name"],
              "时段": item["schedule_name"], "状态": STATUS_LABELS[item["status"]],
              "生效": item["valid_from"], "失效": item["valid_until"] or "长期"} for item in permissions],
            width="stretch", hide_index=True,
        )
        active_permissions = [item for item in permissions if item["status"] == "active"]
        if active_permissions:
            permission_options = {
                f"#{item['id']} {item['student_name'] or item['card_number_masked']} - {item['zone_name']}": item
                for item in active_permissions
            }
            with st.form("access_permission_revoke_form"):
                revoke_label = st.selectbox("撤销授权", list(permission_options))
                revoke_reason = st.text_input("撤销原因")
                revoke_submitted = st.form_submit_button("确认撤销")
            if revoke_submitted:
                try:
                    access_service.revoke_permission(
                        permission_options[revoke_label]["id"], revoke_reason,
                        actor_role=actor_role, actor_username=actor_username,
                    )
                    notify_success("门禁授权已撤销并进入高优先级同步队列")
                except Exception as error:
                    st.error(str(error))
    else:
        st.info("暂无通行授权")

with snapshot_tab:
    st.subheader("离线授权快照")
    devices = [item for item in device_service.list_devices(actor_role=actor_role) if item["status"] == "active"]
    if devices:
        device_options = {f"{item['device_code']} - {item['name']}": item for item in devices}
        with st.form("access_snapshot_form"):
            selected_device = st.selectbox("目标设备", list(device_options))
            snapshot_submitted = st.form_submit_button("生成并签名快照", type="primary")
        if snapshot_submitted:
            try:
                snapshot = access_service.generate_snapshot(
                    device_options[selected_device]["id"],
                    actor_role=actor_role, actor_username=actor_username,
                )
                notify_success(f"离线快照 V{snapshot.version} 生成成功")
            except Exception as error:
                st.error(str(error))
    else:
        st.info("暂无可生成快照的活动设备")

with event_tab:
    st.subheader("最近门禁事件")
    events = access_service.list_events(actor_role=actor_role)
    if events:
        st.dataframe(
            [{"设备": item["device_code"], "事件号": item["device_event_id"],
              "类型": item["event_type"], "判定": item["decision"] or "-",
              "原因": item["reason_code"] or "-", "离线": "是" if item["offline"] else "否",
              "发生时间": item["occurred_at"], "接收时间": item["received_at"]} for item in events],
            width="stretch", hide_index=True,
        )
    else:
        st.info("暂无门禁事件")
