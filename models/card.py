"""校园卡身份与虚拟安全卡数据结构。"""

from dataclasses import dataclass
from enum import Enum


class CardStatus(str, Enum):
    """校园卡生命周期状态。"""

    ACTIVE = "active"
    LOST = "lost"
    FROZEN = "frozen"
    REPLACED = "replaced"
    REVOKED = "revoked"


@dataclass(frozen=True)
class VirtualCardToken:
    """虚拟安全卡生成的一次性认证令牌。"""

    card_public_id: str
    credential_id: str
    credential_version: int
    counter: int
    challenge: str
    signature: str
