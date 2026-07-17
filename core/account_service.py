"""学生钱包账户生命周期服务。"""

import secrets
import sqlite3
from datetime import datetime
from typing import Dict, List

from core.audit_service import audit_service
from core.auth_service import PERMISSION_FINANCE_OPERATE, AuthService
from core.db_manager import db


class AccountService:
    """负责钱包账户开立、状态和余额只读查询。"""

    @staticmethod
    def open_account(
        student_id: int, *, actor_role: str | None, actor_username: str | None
    ) -> Dict:
        """为活动学生开立唯一的零余额钱包账户。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        now = datetime.now().astimezone().isoformat(timespec="microseconds")
        account_no = f"WALLET-{secrets.token_hex(12).upper()}"
        try:
            with db.get_connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                student = connection.execute(
                    "SELECT id FROM students WHERE id = ? AND status = 'active'", (student_id,)
                ).fetchone()
                if not student:
                    raise ValueError("活动学生不存在")
                cursor = connection.execute(
                    "INSERT INTO wallet_accounts "
                    "(account_no, student_id, status, balance_cents, available_balance_cents, "
                    "version, created_at, updated_at) VALUES (?, ?, 'active', 0, 0, 0, ?, ?)",
                    (account_no, student_id, now, now),
                )
                account_id = int(cursor.lastrowid)
                db._insert_audit_log(
                    connection,
                    audit_service.build_entry(
                        actor_username, actor_role, "wallet.open", "wallet_account",
                        {"student_id": student_id}, account_id,
                    ),
                )
            return {"success": True, "account_id": account_id, "account_no": account_no}
        except sqlite3.IntegrityError:
            return {"success": False, "error": "学生已有钱包账户"}
        except Exception as error:
            return {"success": False, "error": str(error)}

    @staticmethod
    def get_account(wallet_account_id: int, *, actor_role: str | None) -> Dict:
        """读取钱包账户当前余额和版本。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        accounts = db.execute_query(
            "SELECT id, account_no, student_id, status, balance_cents, "
            "available_balance_cents, version, created_at, updated_at "
            "FROM wallet_accounts WHERE id = ?",
            (wallet_account_id,),
        )
        if not accounts:
            raise ValueError("钱包账户不存在")
        return accounts[0]

    @staticmethod
    def list_accounts(*, actor_role: str | None) -> List[Dict]:
        """列出钱包账户及学生基本标识。"""
        AuthService.require_permission(actor_role, PERMISSION_FINANCE_OPERATE)
        return db.execute_query(
            "SELECT w.id, w.account_no, w.student_id, w.status, w.balance_cents, "
            "w.available_balance_cents, w.version, s.student_no, s.name AS student_name "
            "FROM wallet_accounts w JOIN students s ON s.id = w.student_id ORDER BY w.id DESC"
        )


account_service = AccountService()
