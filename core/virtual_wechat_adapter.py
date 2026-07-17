"""微信支付虚拟沙箱适配器。"""

from core.payment_adapter import VirtualPaymentAdapter


class VirtualWechatAdapter(VirtualPaymentAdapter):
    """微信支付渠道虚拟实现。"""

    def __init__(self) -> None:
        """初始化微信支付沙箱。"""
        super().__init__("wechat")
