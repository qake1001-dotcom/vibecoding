"""调账和钱包销户双人复核测试。"""

import pytest

import core.account_service as account_service_module
import core.financial_approval_service as approval_module
import core.ledger_service as ledger_service_module
from core.account_service import AccountService
from core.db_manager import DatabaseManager
from core.financial_approval_service import FinancialApprovalService
from core.ledger_service import LedgerService


def create_approval_environment(tmp_path, monkeypatch, balance: int = 0) -> tuple:
    """创建隔离钱包，并按需写入初始充值余额。"""
    database = DatabaseManager(str(tmp_path / "approval.db"))
    for module in (account_service_module, approval_module, ledger_service_module):
        monkeypatch.setattr(module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES ('S-APPROVAL-1', '审批学生', 'active')"
    )
    account = AccountService.open_account(
        student_id, actor_role="finance_operator", actor_username="operator_a"
    )
    if balance:
        LedgerService.post_recharge(
            account["account_id"], balance, "APPROVAL-INITIAL-BALANCE",
            actor_role="system", actor_username="payment_service",
        )
    return database, account["account_id"]


@pytest.mark.parametrize(("direction", "initial", "amount", "expected"), [
    ("increase", 0, 1_500, 1_500), ("decrease", 5_000, 2_000, 3_000)
])
def test_independent_review_executes_balanced_adjustment(
    tmp_path, monkeypatch, direction, initial, amount, expected
) -> None:
    """独立复核通过后调账应生成平衡分录并更新余额快照。"""
    database, wallet_id = create_approval_environment(tmp_path, monkeypatch, initial)
    task = FinancialApprovalService.request_adjustment(
        wallet_id, direction, amount, "账务差异调账", f"ADJUST-{direction}-001",
        actor_role="finance_operator", actor_username="operator_a",
    )

    result = FinancialApprovalService.approve_task(
        task["task_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )
    account = AccountService.get_account(wallet_id, actor_role="finance_operator")
    entries = database.execute_query(
        "SELECT side, amount_cents FROM ledger_entries WHERE transaction_id = ?",
        (result["ledger_transaction_id"],),
    )

    assert account["balance_cents"] == account["available_balance_cents"] == expected
    assert LedgerService.rebuild_balance(wallet_id) == expected
    assert sum(item["amount_cents"] for item in entries if item["side"] == "debit") == amount
    assert sum(item["amount_cents"] for item in entries if item["side"] == "credit") == amount


def test_requester_cannot_review_own_adjustment(tmp_path, monkeypatch) -> None:
    """调账发起人不能复核自己的任务。"""
    database, wallet_id = create_approval_environment(tmp_path, monkeypatch)
    task = FinancialApprovalService.request_adjustment(
        wallet_id, "increase", 1_000, "自审拒绝测试", "ADJUST-SELF-001",
        actor_role="finance_operator", actor_username="same_user",
    )

    with pytest.raises(PermissionError, match="不能复核"):
        FinancialApprovalService.approve_task(
            task["task_id"], actor_role="finance_reviewer", actor_username="same_user"
        )
    assert database.get_table_count("ledger_transactions") == 0
    assert database.execute_query(
        "SELECT status FROM financial_approval_tasks WHERE id = ?", (task["task_id"],)
    )[0]["status"] == "requested"


def test_insufficient_adjustment_rolls_back_task_and_money(tmp_path, monkeypatch) -> None:
    """减少调账余额不足时任务、余额、分录和审计均不得部分提交。"""
    database, wallet_id = create_approval_environment(tmp_path, monkeypatch, 1_000)
    task = FinancialApprovalService.request_adjustment(
        wallet_id, "decrease", 1_001, "余额不足调账", "ADJUST-LOW-001",
        actor_role="finance_operator", actor_username="operator_a",
    )
    audit_count = database.get_table_count("audit_logs")

    with pytest.raises(ValueError, match="余额不足"):
        FinancialApprovalService.approve_task(
            task["task_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
        )
    assert AccountService.get_account(
        wallet_id, actor_role="finance_operator"
    )["balance_cents"] == 1_000
    assert database.execute_query(
        "SELECT status FROM financial_approval_tasks WHERE id = ?", (task["task_id"],)
    )[0]["status"] == "requested"
    assert database.get_table_count("audit_logs") == audit_count


def test_zero_balance_account_close_requires_independent_review(tmp_path, monkeypatch) -> None:
    """零余额钱包经独立复核后才可销户。"""
    database, wallet_id = create_approval_environment(tmp_path, monkeypatch)
    task = FinancialApprovalService.request_account_close(
        wallet_id, "学生离校销户", "CLOSE-ACCOUNT-001",
        actor_role="finance_operator", actor_username="operator_a",
    )

    FinancialApprovalService.approve_task(
        task["task_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
    )

    stored = database.execute_query(
        "SELECT status, closed_at FROM wallet_accounts WHERE id = ?", (wallet_id,)
    )[0]
    assert stored["status"] == "closed"
    assert stored["closed_at"]


def test_nonzero_account_cannot_be_closed(tmp_path, monkeypatch) -> None:
    """总余额或可用余额非零的钱包不得销户。"""
    database, wallet_id = create_approval_environment(tmp_path, monkeypatch, 1_000)
    task = FinancialApprovalService.request_account_close(
        wallet_id, "余额未清销户", "CLOSE-ACCOUNT-002",
        actor_role="finance_operator", actor_username="operator_a",
    )

    with pytest.raises(ValueError, match="均为零"):
        FinancialApprovalService.approve_task(
            task["task_id"], actor_role="finance_reviewer", actor_username="reviewer_b"
        )
    assert database.execute_query(
        "SELECT status FROM wallet_accounts WHERE id = ?", (wallet_id,)
    )[0]["status"] == "active"


def test_approval_request_is_idempotent_and_conflict_is_rejected(tmp_path, monkeypatch) -> None:
    """相同审批请求只创建一次，同一幂等键不同请求必须拒绝。"""
    database, wallet_id = create_approval_environment(tmp_path, monkeypatch)
    first = FinancialApprovalService.request_adjustment(
        wallet_id, "increase", 500, "幂等调账申请", "ADJUST-IDEMPOTENT-001",
        actor_role="finance_operator", actor_username="operator_a",
    )
    retry = FinancialApprovalService.request_adjustment(
        wallet_id, "increase", 500, "幂等调账申请", "ADJUST-IDEMPOTENT-001",
        actor_role="finance_operator", actor_username="operator_a",
    )

    assert retry["duplicate"] and retry["task_id"] == first["task_id"]
    assert database.get_table_count("financial_approval_tasks") == 1
    with pytest.raises(ValueError, match="不同请求"):
        FinancialApprovalService.request_adjustment(
            wallet_id, "increase", 501, "幂等调账申请", "ADJUST-IDEMPOTENT-001",
            actor_role="finance_operator", actor_username="operator_a",
        )
