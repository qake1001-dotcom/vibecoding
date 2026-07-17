"""支付宝虚拟沙箱适配器。"""

from core.payment_adapter import VirtualPaymentAdapter


class VirtualAlipayAdapter(VirtualPaymentAdapter):
    """支付宝渠道虚拟实现。"""

    def __init__(self) -> None:
        """初始化支付宝沙箱。"""
        super().__init__("alipay")
