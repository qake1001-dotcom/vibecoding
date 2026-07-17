"""银行卡支付虚拟沙箱适配器。"""

from core.payment_adapter import VirtualPaymentAdapter


class VirtualBankAdapter(VirtualPaymentAdapter):
    """银行卡渠道虚拟实现。"""

    def __init__(self) -> None:
        """初始化银行卡支付沙箱。"""
        super().__init__("bank")
