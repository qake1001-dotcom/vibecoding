# utils/pdf_exporter.py

import logging
from datetime import datetime
from io import BytesIO
from typing import Dict, List

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

logger = logging.getLogger("pdf_exporter")

pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))


class PDFExporter:
    @staticmethod
    def export_students_to_pdf(
        students: List[Dict], title: str = "学生名单"
    ) -> BytesIO:
        buffer = BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=2 * cm,
            leftMargin=2 * cm,
            topMargin=2 * cm,
            bottomMargin=2 * cm,
        )
        styles = getSampleStyleSheet()
        story = []
        fmt = "%Y-%m-%d %H:%M:%S"
        now_str = datetime.now().strftime(fmt)
        title_style = ParagraphStyle(
            "CustomTitle",
            parent=styles["Heading1"],
            fontName="STSong-Light",
            fontSize=18,
            spaceAfter=20,
        )
        story.append(Paragraph(title, title_style))
        story.append(Spacer(1, 0.5 * cm))
        story.append(Paragraph("生成时间: " + now_str, styles["Normal"]))
        story.append(Paragraph("总人数: " + str(len(students)), styles["Normal"]))
        story.append(Spacer(1, 1 * cm))
        headers = ["序号", "学号", "姓名", "性别", "出生日期", "班级", "电话"]
        data = [headers]
        for idx, s in enumerate(students, 1):
            data.append(
                [
                    str(idx),
                    s.get("student_no", ""),
                    s.get("name", ""),
                    s.get("gender", ""),
                    s.get("birthday", ""),
                    s.get("class_name", "未分配"),
                    s.get("phone", "-"),
                ]
            )
        col_widths = [1.2 * cm, 3 * cm, 2.5 * cm, 1.5 * cm, 2.5 * cm, 3 * cm, 3 * cm]
        t = Table(data, colWidths=col_widths)
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E88E5")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "STSong-Light"),
                    ("FONTSIZE", (0, 0), (-1, 0), 10),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("FONTNAME", (0, 1), (-1, -1), "STSong-Light"),
                    ("FONTSIZE", (0, 1), (-1, -1), 9),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.white, colors.HexColor("#F5F5F5")],
                    ),
                ]
            )
        )
        story.append(t)
        doc.build(story)
        buffer.seek(0)
        logger.info("PDF 导出成功: %s (%d 条记录)", title, len(students))
        return buffer

    @staticmethod
    def export_scores_to_pdf(scores: List[Dict], title: str = "成绩表") -> BytesIO:
        buffer = BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=2 * cm,
            leftMargin=2 * cm,
            topMargin=2 * cm,
            bottomMargin=2 * cm,
        )
        styles = getSampleStyleSheet()
        story = []
        fmt = "%Y-%m-%d %H:%M:%S"
        now_str = datetime.now().strftime(fmt)
        title_style = ParagraphStyle(
            "CustomTitle",
            parent=styles["Heading1"],
            fontName="STSong-Light",
            fontSize=18,
            spaceAfter=20,
        )
        story.append(Paragraph(title, title_style))
        story.append(Spacer(1, 0.5 * cm))
        story.append(Paragraph("生成时间: " + now_str, styles["Normal"]))
        story.append(Paragraph("总记录: " + str(len(scores)), styles["Normal"]))
        story.append(Spacer(1, 1 * cm))
        headers = [
            "序号",
            "学号",
            "姓名",
            "科目",
            "分数",
            "考试日期",
            "考试名称",
            "教师",
        ]
        data = [headers]
        for idx, s in enumerate(scores, 1):
            data.append(
                [
                    str(idx),
                    s.get("student_no", ""),
                    s.get("student_name", ""),
                    s.get("subject_name", ""),
                    str(s.get("score", "")),
                    s.get("exam_date", ""),
                    s.get("exam_name", ""),
                    s.get("teacher", ""),
                ]
            )
        col_widths = [
            1.2 * cm,
            2.5 * cm,
            2.5 * cm,
            2.5 * cm,
            2 * cm,
            2.5 * cm,
            3 * cm,
            3 * cm,
        ]
        t = Table(data, colWidths=col_widths)
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#43A047")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "STSong-Light"),
                    ("FONTSIZE", (0, 0), (-1, 0), 10),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("FONTNAME", (0, 1), (-1, -1), "STSong-Light"),
                    ("FONTSIZE", (0, 1), (-1, -1), 9),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.white, colors.HexColor("#F5F5F5")],
                    ),
                ]
            )
        )
        story.append(t)
        doc.build(story)
        buffer.seek(0)
        logger.info("PDF 导出成功: %s (%d 条记录)", title, len(scores))
        return buffer


pdf_exporter = PDFExporter()
