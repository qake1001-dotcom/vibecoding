# utils/chart_renderer.py — 图表渲染封装

"""
图表渲染工具。
封装 pyecharts 和 matplotlib 的调用，统一返回 Streamlit 可用的 HTML 或图片。
"""

import logging
from pathlib import Path
from typing import Dict, List, Optional

import config

logger = logging.getLogger("chart_renderer")


class ChartRenderer:
    """图表渲染器。"""

    @staticmethod
    def create_bar_chart(
        title: str,
        x_data: List[str],
        y_data: List[float],
        y_title: str = "数值",
        width: int = 800,
        height: int = 450,
    ) -> str:
        """
        创建柱状图，返回 HTML 字符串。

        Args:
            title: 图表标题
            x_data: X 轴数据
            y_data: Y 轴数据
            y_title: Y 轴标题
            width: 图表宽度
            height: 图表高度

        Returns:
            HTML 字符串
        """
        from pyecharts import options as opts
        from pyecharts.charts import Bar

        bar = (
            Bar(
                init_opts=opts.InitOpts(
                    width=f"{width}px", height=f"{height}px", page_title=title
                )
            )
            .add_xaxis(x_data)
            .add_yaxis("", y_data, label_opts=opts.LabelOpts(is_show=True))
            .set_global_opts(
                title_opts=opts.TitleOpts(title=title),
                xaxis_opts=opts.AxisOpts(axislabel_opts=opts.LabelOpts(rotate=-15)),
                tooltip_opts=opts.TooltipOpts(trigger="axis"),
            )
        )
        html_path = Path(config.PROJECT_ROOT) / "data" / "charts" / f"{title}.html"
        html_path.parent.mkdir(parents=True, exist_ok=True)
        bar.render(str(html_path))
        logger.debug(f"柱状图已生成: {html_path}")
        return bar.render_embed()

    @staticmethod
    def create_pie_chart(title: str, data: List[Dict]) -> str:
        """
        创建饼图，返回 HTML 字符串。

        Args:
            title: 图表标题
            data: [{"name": "班级A", "value": 30}, ...]

        Returns:
            HTML 字符串
        """
        from pyecharts import options as opts
        from pyecharts.charts import Pie

        pie = (
            Pie(init_opts=opts.InitOpts(page_title=title))
            .add("", [[d["name"], d["value"]] for d in data])
            .set_global_opts(
                title_opts=opts.TitleOpts(title=title),
                legend_opts=opts.LegendOpts(
                    orient="vertical", pos_top="15%", pos_left="2%"
                ),
            )
            .set_series_opts(label_opts=opts.LabelOpts(formatter="{b}: {d}%"))
        )
        return pie.render_embed()

    @staticmethod
    def create_histogram(title: str, data: List[float], bins: int = 10) -> str:
        """
        创建成绩分布直方图（使用 matplotlib），返回 Base64 图片。

        Args:
            title: 图表标题
            data: 分数列表
            bins: 分段数

        Returns:
            Base64 编码的图片字符串（供 st.image 使用）
        """
        import matplotlib

        matplotlib.use("Agg")  # 非交互式后端
        # 配置中文字体
        matplotlib.rcParams['font.sans-serif'] = [
            'SimHei',
            'Microsoft YaHei',
            'WenQuanYi Micro Hei',
        ]
        matplotlib.rcParams['axes.unicode_minus'] = False
        import base64
        from io import BytesIO

        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(figsize=(10, 5))
        ax.hist(data, bins=bins, color="#1E88E5", edgecolor="white", alpha=0.7)
        ax.set_title(title, fontsize=14)
        ax.set_xlabel("分数")
        ax.set_ylabel("人数")
        ax.grid(axis="y", alpha=0.3)

        buf = BytesIO()
        fig.savefig(buf, format="png", dpi=100, bbox_inches="tight")
        plt.close(fig)
        buf.seek(0)
        img_base64 = base64.b64encode(buf.read()).decode("utf-8")
        logger.debug(f"直方图已生成: {title}")
        return img_base64
