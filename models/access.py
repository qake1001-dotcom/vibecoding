"""门禁授权、判定和离线快照数据结构。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class AccessDecision:
    """门禁在线或离线判定结果。"""

    allowed: bool
    reason_code: str
    device_id: int
    card_public_id: str
    offline: bool = False
    snapshot_version: int | None = None


@dataclass(frozen=True)
class AccessSnapshot:
    """下发给单台门禁设备的签名离线授权快照。"""

    device_code: str
    version: int
    key_version: int
    generated_at: str
    expires_at: str
    payload_json: str
    payload_sha256: str
    signature: str


@dataclass(frozen=True)
class AccessEventUpload:
    """设备补传的单条门禁事件。"""

    device_event_id: str
    event_type: str
    occurred_at: str
    decision: str | None = None
    reason_code: str | None = None
    card_public_id: str | None = None
    snapshot_version: int | None = None
    offline: bool = False
    details: dict | None = None
