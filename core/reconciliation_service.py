"""支付渠道流水导入、自动对账和账务余额重建核对服务。"""

import hashlib
import io
import json
from datetime import date, datetime
from typing import Dict, List

import pandas as pd

import config
from core.audit_service import audit_service
from core.auth_service import PERMISSION_FINANCE_REVIEW, AuthService
from core.db_manager import db
from core.ledger_service import LedgerService

REQUIRED_COLUMNS = {
    "channel_transaction_no",
    "merchant_order_no",
    "amount_cents",
    "status",
    "occurred_at",
}


class ReconciliationService:
    """提供不可篡改渠道原始流水导入和可重复验证的对账能力。"""

    @staticmethod
    def import_channel_csv(
        channel: str,
        business_date: date,
        file_bytes: bytes,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> Dict:
        """解析并导入单渠道单日 CSV 流水。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_REVIEW)
        if channel not in {"wechat", "alipay", "bank"}:
            raise ValueError("对账渠道无效")
        if not actor_username:
            raise PermissionError("缺少可识别的对账导入人")
        if not file_bytes or len(file_bytes) > config.MAX_IMPORT_FILE_SIZE:
            raise ValueError("对账文件为空或超过上传大小上限")
        file_sha256 = hashlib.sha256(file_bytes).hexdigest()
        records = ReconciliationService._parse_csv(file_bytes, business_date)
        now = ReconciliationService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT id, status, record_count FROM reconciliation_batches "
                "WHERE channel = ? AND business_date = ? AND file_sha256 = ?",
                (channel, business_date.isoformat(), file_sha256),
            ).fetchone()
            if existing:
                return {"batch_id": existing["id"], "status": existing["status"],
                        "record_count": existing["record_count"], "duplicate": True}
            cursor = connection.execute(
                "INSERT INTO reconciliation_batches "
                "(channel, business_date, file_sha256, status, record_count, imported_by, imported_at) "
                "VALUES (?, ?, ?, 'imported', ?, ?, ?)",
                (channel, business_date.isoformat(), file_sha256, len(records), actor_username, now),
            )
            batch_id = int(cursor.lastrowid)
            connection.executemany(
                "INSERT INTO reconciliation_channel_records "
                "(batch_id, source_line_no, channel_transaction_no, merchant_order_no, "
                "amount_cents, status, occurred_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(batch_id, *record) for record in records],
            )
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "reconciliation.import", "reconciliation_batch",
                    {"channel": channel, "business_date": business_date.isoformat(),
                     "record_count": len(records), "file_sha256": file_sha256}, batch_id,
                ),
            )
        return {"batch_id": batch_id, "status": "imported",
                "record_count": len(records), "duplicate": False}

    @staticmethod
    def reconcile_batch(
        batch_id: int, *, actor_role: str | None, actor_username: str | None
    ) -> Dict:
        """将渠道原始流水与本地支付订单匹配并固化分类结果。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_REVIEW)
        if not actor_username:
            raise PermissionError("缺少可识别的对账执行人")
        now = ReconciliationService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            batch = connection.execute(
                "SELECT * FROM reconciliation_batches WHERE id = ?", (batch_id,)
            ).fetchone()
            if not batch:
                raise ValueError("对账批次不存在")
            if batch["status"] == "reconciled":
                return {"batch_id": batch_id,
                        "summary": ReconciliationService._summary(connection, batch_id),
                        "duplicate": True}
            channel_records = connection.execute(
                "SELECT * FROM reconciliation_channel_records WHERE batch_id = ? ORDER BY id",
                (batch_id,),
            ).fetchall()
            local_orders = connection.execute(
                "SELECT id, order_no, channel_transaction_no, amount_cents, status "
                "FROM payment_orders WHERE channel = ? AND substr(succeeded_at, 1, 10) = ? "
                "AND channel_transaction_no IS NOT NULL",
                (batch["channel"], batch["business_date"]),
            ).fetchall()
            local_by_transaction = {row["channel_transaction_no"]: row for row in local_orders}
            channel_counts: Dict[str, int] = {}
            for record in channel_records:
                channel_counts[record["channel_transaction_no"]] = (
                    channel_counts.get(record["channel_transaction_no"], 0) + 1
                )
            matched_local_ids = set()
            for record in channel_records:
                local = local_by_transaction.get(record["channel_transaction_no"])
                if channel_counts[record["channel_transaction_no"]] > 1:
                    category = "duplicate_channel"
                elif not local:
                    category = "channel_only"
                elif local["amount_cents"] != record["amount_cents"]:
                    category = "amount_mismatch"
                    matched_local_ids.add(local["id"])
                elif record["status"] != "succeeded":
                    category = "status_mismatch"
                    matched_local_ids.add(local["id"])
                else:
                    category = "matched"
                    matched_local_ids.add(local["id"])
                ReconciliationService._insert_result(
                    connection, batch_id, category, local["id"] if local else None,
                    record["id"], now,
                )
            for local in local_orders:
                if local["id"] not in matched_local_ids:
                    ReconciliationService._insert_result(
                        connection, batch_id, "local_only", local["id"], None, now
                    )
            connection.execute(
                "UPDATE reconciliation_batches SET status = 'reconciled', reconciled_at = ? "
                "WHERE id = ?", (now, batch_id),
            )
            db._insert_audit_log(
                connection,
                audit_service.build_entry(
                    actor_username, actor_role, "reconciliation.run", "reconciliation_batch",
                    ReconciliationService._summary(connection, batch_id), batch_id,
                ),
            )
            summary = ReconciliationService._summary(connection, batch_id)
        return {"batch_id": batch_id, "summary": summary, "duplicate": False}

    @staticmethod
    def verify_wallet_balances(*, actor_role: str | None) -> List[Dict]:
        """批量比较钱包当前余额、全部完成分录重建值和最新快照。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_REVIEW)
        accounts = db.execute_query(
            "SELECT id, account_no, balance_cents FROM wallet_accounts ORDER BY id"
        )
        results = []
        for account in accounts:
            rebuilt = LedgerService.rebuild_balance(account["id"])
            snapshots = db.execute_query(
                "SELECT balance_cents FROM wallet_balance_snapshots "
                "WHERE wallet_account_id = ? ORDER BY account_version DESC LIMIT 1",
                (account["id"],),
            )
            snapshot_balance = snapshots[0]["balance_cents"] if snapshots else 0
            results.append({
                "wallet_account_id": account["id"], "account_no": account["account_no"],
                "current_balance_cents": account["balance_cents"],
                "rebuilt_balance_cents": rebuilt, "snapshot_balance_cents": snapshot_balance,
                "matched": account["balance_cents"] == rebuilt == snapshot_balance,
            })
        return results

    @staticmethod
    def list_batches(*, actor_role: str | None) -> List[Dict]:
        """列出渠道对账批次。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_REVIEW)
        return db.execute_query(
            "SELECT id, channel, business_date, status, record_count, imported_by, "
            "imported_at, reconciled_at FROM reconciliation_batches ORDER BY id DESC"
        )

    @staticmethod
    def _parse_csv(file_bytes: bytes, business_date: date) -> list[tuple]:
        """使用 pandas 严格解析渠道 CSV 并保留源文件行号。"""
        try:
            frame = pd.read_csv(io.BytesIO(file_bytes), encoding="utf-8-sig", dtype=str)
        except Exception as error:
            raise ValueError("对账 CSV 无法解析") from error
        if set(frame.columns) != REQUIRED_COLUMNS:
            raise ValueError("对账 CSV 字段必须与模板完全一致")
        records = []
        for index, row in frame.iterrows():
            line_no = int(index) + 2
            try:
                amount_text = str(row["amount_cents"]).strip()
                if not amount_text.isascii() or not amount_text.isdigit():
                    raise ValueError("金额不是整数分")
                amount_cents = int(amount_text)
                occurred_at = datetime.fromisoformat(str(row["occurred_at"]).strip())
                if occurred_at.tzinfo is None or occurred_at.date() != business_date:
                    raise ValueError("时间缺少时区或不属于业务日期")
                status = str(row["status"]).strip()
                if status not in {"succeeded", "failed", "timeout"}:
                    raise ValueError("状态无效")
                channel_txn = str(row["channel_transaction_no"]).strip()
                merchant_no = str(row["merchant_order_no"]).strip()
                if not channel_txn or not merchant_no or not channel_txn.isascii() or not merchant_no.isascii():
                    raise ValueError("订单标识为空或不是 ASCII")
                if amount_cents <= 0:
                    raise ValueError("金额必须大于零")
            except Exception as error:
                raise ValueError(f"对账 CSV 第 {line_no} 行无效：{error}") from error
            records.append((line_no, channel_txn, merchant_no, amount_cents,
                            status, occurred_at.isoformat(timespec="microseconds")))
        return records

    @staticmethod
    def _insert_result(connection, batch_id, category, payment_id, record_id, now) -> None:
        """追加一条对账分类结果。"""
        connection.execute(
            "INSERT INTO reconciliation_results "
            "(batch_id, category, payment_order_id, channel_record_id, details_json, created_at) "
            "VALUES (?, ?, ?, ?, '{}', ?)",
            (batch_id, category, payment_id, record_id, now),
        )

    @staticmethod
    def _summary(connection, batch_id: int) -> Dict:
        """汇总对账分类数量。"""
        rows = connection.execute(
            "SELECT category, COUNT(*) AS count FROM reconciliation_results "
            "WHERE batch_id = ? GROUP BY category", (batch_id,),
        ).fetchall()
        return {row["category"]: row["count"] for row in rows}

    @staticmethod
    def _now() -> str:
        """返回带时区当前时间。"""
        return datetime.now().astimezone().isoformat(timespec="microseconds")


reconciliation_service = ReconciliationService()
