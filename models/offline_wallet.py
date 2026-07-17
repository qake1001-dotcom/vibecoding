"""签名离线钱包数据结构。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class SignedOfflineWallet:
    """下发给虚拟安全卡的单日离线钱包。"""

    allocation_id: int
    allocation_no: str
    card_public_id: str
    business_date: str
    total_cents: int
    remaining_cents: int
    last_counter: int
    credential_version: int
    expires_at: str
    payload_sha256: str
    signature: str


@dataclass(frozen=True)
class OfflinePurchase:
    """虚拟安全卡与消费终端共同签名的离线消费流水。"""

    allocation_no: str
    card_public_id: str
    terminal_code: str
    terminal_transaction_no: str
    card_counter: int
    amount_cents: int
    remaining_cents: int
    occurred_at: str
    payload_sha256: str
    card_signature: str
    terminal_signature: str


@dataclass(frozen=True)
class SignedTerminalRequest:
    """消费终端提交的 HMAC-SHA256 协议请求。"""

    terminal_code: str
    protocol_version: int
    key_version: int
    request_id: str
    nonce: str
    timestamp: int
    payload_sha256: str
    signature: str
