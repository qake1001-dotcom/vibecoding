"""门禁设备身份和签名请求数据结构。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class SignedDeviceRequest:
    """设备提交的 HMAC-SHA256 签名请求。"""

    device_code: str
    protocol_version: int
    key_version: int
    request_id: str
    nonce: str
    timestamp: int
    payload_sha256: str
    signature: str
