import sys

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))

from utils.pdf_exporter import PDFExporter


class TestPDFExporter:
    def test_export_students(self):
        students = [
            {
                'student_no': '001',
                'name': '张三',
                'gender': '男',
                'birthday': '2008-01-01',
                'class_name': '一班',
                'phone': '138',
            }
        ]
        buf = PDFExporter.export_students_to_pdf(students, '测试')
        buf.seek(0)
        data = buf.read()
        assert len(data) > 1000

    def test_export_scores(self):
        scores = [
            {
                'student_no': '001',
                'student_name': '张三',
                'subject_name': '数学',
                'score': 95,
                'exam_date': '2024-01-01',
                'exam_name': '期末',
                'teacher': '王老师',
            }
        ]
        buf = PDFExporter.export_scores_to_pdf(scores, '测试')
        buf.seek(0)
        data = buf.read()
        assert len(data) > 1000
