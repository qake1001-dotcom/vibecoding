"""敏感字段脱敏工具。"""


def mask_phone(phone: str | None) -> str:
    """脱敏手机号或联系电话。"""
    if not phone:
        return ""
    if len(phone) < 7:
        return phone[:1] + "***"
    return phone[:3] + "****" + phone[-4:]


def mask_address(address: str | None) -> str:
    """脱敏家庭住址，仅保留前三个字符。"""
    if not address:
        return ""
    return address[:3] + "***"
