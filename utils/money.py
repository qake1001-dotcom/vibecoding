"""金额字符串与整数分之间的无状态转换工具。"""

from decimal import Decimal, InvalidOperation


def yuan_to_cents(value: str) -> int:
    """将最多两位小数的人民币元字符串精确转换为正整数分。"""
    try:
        amount = Decimal(value.strip())
    except (InvalidOperation, AttributeError) as error:
        raise ValueError("金额必须是有效数字") from error
    if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2:
        raise ValueError("金额必须大于 0 且最多保留两位小数")
    cents = amount * 100
    if cents != cents.to_integral_value():
        raise ValueError("金额必须精确到分")
    return int(cents)
