"""人民币元字符串精确转换为整数分测试。"""

import pytest

from utils.money import yuan_to_cents


@pytest.mark.parametrize(("text", "cents"), [("1", 100), ("0.01", 1), ("100.00", 10_000)])
def test_yuan_to_cents_uses_exact_decimal(text: str, cents: int) -> None:
    """合法元金额必须无浮点误差地转换为整数分。"""
    assert yuan_to_cents(text) == cents


@pytest.mark.parametrize("text", ["0", "-1", "1.001", "NaN", "Infinity", "abc"])
def test_yuan_to_cents_rejects_invalid_values(text: str) -> None:
    """非正数、超过两位小数和非有限值必须拒绝。"""
    with pytest.raises(ValueError):
        yuan_to_cents(text)
