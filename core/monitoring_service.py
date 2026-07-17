"""基于现有业务事实源生成只读运维告警。"""

from datetime import datetime, timedelta
from typing import Iterable

import config
from core.auth_service import (
    PERMISSION_ACCESS_MANAGE,
    PERMISSION_FINANCE_REVIEW,
    PERMISSION_MONITOR_ALL,
    PERMISSION_TERMINAL_MANAGE,
    AuthService,
)
from core.db_manager import db
from models.monitoring import MonitoringAlert


class MonitoringService:
    """汇总交易、离线额度、设备离线和对账差异告警。"""

    @staticmethod
    def list_alerts(*, actor_role: str | None, now: datetime | None = None) -> list[MonitoringAlert]:
        """按调用者权限返回当前告警，不修改任何业务状态。"""
        scopes = MonitoringService._authorized_scopes(actor_role)
        current = now or datetime.now().astimezone()
        alerts: list[MonitoringAlert] = []
        if "finance" in scopes:
            alerts.extend(MonitoringService._payment_alerts(current))
            alerts.extend(MonitoringService._reconciliation_alerts())
        if "access" in scopes:
            alerts.extend(MonitoringService._device_alerts("access_devices", "access_device", current))
        if "terminal" in scopes:
            alerts.extend(MonitoringService._device_alerts(
                "consumption_terminals", "consumption_terminal", current
            ))
            alerts.extend(MonitoringService._offline_allowance_alerts(current))
        return sorted(alerts, key=MonitoringService._sort_key)

    @staticmethod
    def _authorized_scopes(actor_role: str | None) -> set[str]:
        """根据服务层权限计算可查看的告警域。"""
        if AuthService.has_permission(actor_role, PERMISSION_MONITOR_ALL):
            return {"finance", "access", "terminal"}
        scopes = set()
        if AuthService.has_permission(actor_role, PERMISSION_FINANCE_REVIEW):
            scopes.add("finance")
        if AuthService.has_permission(actor_role, PERMISSION_ACCESS_MANAGE):
            scopes.add("access")
        if AuthService.has_permission(actor_role, PERMISSION_TERMINAL_MANAGE):
            scopes.add("terminal")
        if not scopes:
            raise PermissionError("权限不足，无法查看运维告警")
        return scopes

    @staticmethod
    def _payment_alerts(now: datetime) -> Iterable[MonitoringAlert]:
        """生成超时未决支付和待处理资金异常告警。"""
        cutoff = (now - timedelta(minutes=config.PAYMENT_PENDING_ALERT_MINUTES)).isoformat()
        orders = db.execute_query(
            "SELECT id, order_no, status, updated_at FROM payment_orders "
            "WHERE (status IN ('created', 'pending') AND updated_at <= ?) "
            "OR status IN ('failed', 'timeout') ORDER BY id",
            (cutoff,),
        )
        for row in orders:
            yield MonitoringAlert(
                code="payment_unresolved",
                domain="finance",
                severity="critical" if row["status"] in {"failed", "timeout"} else "warning",
                title="支付订单需要处理",
                detail=f"订单 {row['order_no']} 当前状态为 {row['status']}",
                source_type="payment_order",
                source_id=row["id"],
                occurred_at=row["updated_at"],
            )
        exceptions = db.execute_query(
            "SELECT id, reason_code, created_at FROM financial_exception_queue "
            "WHERE status IN ('pending', 'processing') ORDER BY id"
        )
        for row in exceptions:
            yield MonitoringAlert(
                code="financial_exception_pending",
                domain="finance",
                severity="critical",
                title="资金异常队列存在待办",
                detail=f"异常原因码：{row['reason_code']}",
                source_type="financial_exception",
                source_id=row["id"],
                occurred_at=row["created_at"],
            )

    @staticmethod
    def _reconciliation_alerts() -> Iterable[MonitoringAlert]:
        """为每个含未匹配结果的已对账批次生成聚合告警。"""
        rows = db.execute_query(
            "SELECT b.id, b.channel, b.business_date, b.reconciled_at, COUNT(r.id) AS difference_count "
            "FROM reconciliation_batches b JOIN reconciliation_results r ON r.batch_id = b.id "
            "WHERE b.status = 'reconciled' AND r.category != 'matched' "
            "GROUP BY b.id, b.channel, b.business_date, b.reconciled_at ORDER BY b.id"
        )
        for row in rows:
            yield MonitoringAlert(
                code="reconciliation_difference",
                domain="finance",
                severity="critical",
                title="对账批次存在差异",
                detail=(f"{row['channel']} {row['business_date']} 存在 "
                        f"{row['difference_count']} 条未匹配结果"),
                source_type="reconciliation_batch",
                source_id=row["id"],
                occurred_at=row["reconciled_at"],
            )

    @staticmethod
    def _device_alerts(table: str, source_type: str, now: datetime) -> Iterable[MonitoringAlert]:
        """生成活动设备无心跳或心跳过期告警；表名仅允许固定白名单。"""
        if table not in {"access_devices", "consumption_terminals"}:
            raise ValueError("不支持的设备表")
        cutoff = (now - timedelta(minutes=config.DEVICE_OFFLINE_ALERT_MINUTES)).isoformat()
        rows = db.execute_query(
            f"SELECT id, name, last_heartbeat_at, created_at FROM {table} "
            "WHERE status = 'active' AND (last_heartbeat_at IS NULL OR last_heartbeat_at <= ?) ORDER BY id",
            (cutoff,),
        )
        for row in rows:
            yield MonitoringAlert(
                code="device_offline",
                domain="access" if table == "access_devices" else "terminal",
                severity="critical",
                title="设备离线",
                detail=f"设备 {row['name']} 未在告警时间窗内上报心跳",
                source_type=source_type,
                source_id=row["id"],
                occurred_at=row["last_heartbeat_at"] or row["created_at"],
            )

    @staticmethod
    def _offline_allowance_alerts(now: datetime) -> Iterable[MonitoringAlert]:
        """生成仍有冻结余额且即将过期或已过期的离线额度告警。"""
        deadline = (now + timedelta(minutes=config.OFFLINE_ALLOWANCE_EXPIRY_ALERT_MINUTES)).isoformat()
        rows = db.execute_query(
            "SELECT id, allocation_no, remaining_cents, expires_at FROM offline_wallet_allocations "
            "WHERE status = 'active' AND remaining_cents > 0 AND expires_at <= ? ORDER BY id",
            (deadline,),
        )
        current_text = now.isoformat()
        for row in rows:
            expired = row["expires_at"] <= current_text
            yield MonitoringAlert(
                code="offline_allowance_expired" if expired else "offline_allowance_expiring",
                domain="terminal",
                severity="critical" if expired else "warning",
                title="离线额度已过期" if expired else "离线额度即将过期",
                detail=f"额度 {row['allocation_no']} 尚冻结 {row['remaining_cents']} 分",
                source_type="offline_wallet_allocation",
                source_id=row["id"],
                occurred_at=row["expires_at"],
            )

    @staticmethod
    def _sort_key(alert: MonitoringAlert) -> tuple[int, str, str, int]:
        """按严重度、时间和稳定来源排序。"""
        return (0 if alert.severity == "critical" else 1, alert.occurred_at,
                alert.source_type, alert.source_id)


monitoring_service = MonitoringService()
