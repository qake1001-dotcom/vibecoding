"""虚拟离线门禁控制器协议适配器。"""

import hashlib
import hmac
import json
from datetime import datetime

from models.access import AccessDecision, AccessSnapshot


class VirtualAccessController:
    """使用最后一个有效签名快照模拟离线门禁判定。"""

    def __init__(self, device_code: str, device_id: int, device_key: bytes) -> None:
        """初始化虚拟控制器。"""
        self.device_code = device_code
        self.device_id = device_id
        self.device_key = device_key
        self.snapshot: AccessSnapshot | None = None

    def install_snapshot(self, snapshot: AccessSnapshot, now: datetime) -> None:
        """验证设备范围、摘要、签名和有效期后安装快照。"""
        if snapshot.device_code != self.device_code:
            raise ValueError("离线快照不属于当前设备")
        digest = hashlib.sha256(snapshot.payload_json.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(digest, snapshot.payload_sha256):
            raise ValueError("离线快照摘要无效")
        signature = hmac.new(self.device_key, digest.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, snapshot.signature):
            raise ValueError("离线快照签名无效")
        if now >= datetime.fromisoformat(snapshot.expires_at):
            raise ValueError("离线快照已过期")
        self.snapshot = snapshot

    def decide(
        self, card_public_id: str, occurred_at: datetime, *, secure_card_authenticated: bool
    ) -> AccessDecision:
        """使用已安装快照执行离线通行判定。"""
        if not self.snapshot:
            return AccessDecision(False, "snapshot_missing", self.device_id, card_public_id, True)
        if occurred_at >= datetime.fromisoformat(self.snapshot.expires_at):
            return AccessDecision(
                False, "snapshot_expired", self.device_id, card_public_id, True, self.snapshot.version
            )
        payload = json.loads(self.snapshot.payload_json)
        if payload["secure_auth_required"] and not secure_card_authenticated:
            return AccessDecision(
                False, "secure_auth_required", self.device_id, card_public_id, True, self.snapshot.version
            )
        weekday_bit = 1 << occurred_at.weekday()
        clock = occurred_at.strftime("%H:%M")
        timestamp = occurred_at.isoformat(timespec="microseconds")
        for grant in payload["grants"]:
            if grant["public_id"] != card_public_id:
                continue
            if grant["valid_from"] > timestamp or (grant["valid_until"] and grant["valid_until"] < timestamp):
                continue
            if grant["weekday_mask"] & weekday_bit and grant["start_time"] <= clock <= grant["end_time"]:
                return AccessDecision(
                    True, "granted", self.device_id, card_public_id, True, self.snapshot.version
                )
        return AccessDecision(
            False, "permission_denied", self.device_id, card_public_id, True, self.snapshot.version
        )
