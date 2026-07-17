"""运维告警的数据结构。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class MonitoringAlert:
    """表示一条由当前事实源计算出的只读告警。"""

    code: str
    domain: str
    severity: str
    title: str
    detail: str
    source_type: str
    source_id: int
    occurred_at: str
