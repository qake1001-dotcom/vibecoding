"""钱包和复式账务结果数据结构。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class LedgerResult:
    """一次已完成或幂等命中的账务交易结果。"""

    transaction_id: int
    transaction_no: str
    wallet_account_id: int
    balance_cents: int
    available_balance_cents: int
    amount_cents: int
    duplicate: bool = False
