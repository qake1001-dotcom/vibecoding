import unittest
import sys
import os

root = r'D:\大模型\学生信息管理'
sys.path.insert(0, root)

from core.db_manager import db
from models.student import Student
from models.classroom import ClassroomModel
from utils.validators import Validators
from utils.excel_handler import ExcelHandler
from utils.chart_renderer import ChartRenderer

class TestValidators(unittest.TestCase):
    def test_valid_student_no(self):
        ok, msg = Validators.validate_student_no('2024001')
        self.assertTrue(ok)
    
    def test_empty_student_no(self):
        ok, msg = Validators.validate_student_no('')
        self.assertFalse(ok)
    
    def test_valid_name(self):
        ok, msg = Validators.validate_name('张三')
        self.assertTrue(ok)
    
    def test_invalid_score(self):
        ok, msg = Validators.validate_score(-5)
        self.assertFalse(ok)
    
    def test_valid_score(self):
        ok, msg = Validators.validate_score(95.5)
        self.assertTrue(ok)

class TestDatabase(unittest.TestCase):
    def test_table_exists(self):
        self.assertTrue(db.table_exists('students'))
    
    def test_get_table_count(self):
        count = db.get_table_count('students')
        self.assertIsInstance(count, int)

class TestCharts(unittest.TestCase):
    def test_bar_chart(self):
        html = ChartRenderer.create_bar_chart('Test', ['A'], [90])
        self.assertGreater(len(html), 100)
    
    def test_pie_chart(self):
        data = [{'name': 'A', 'value': 10}]
        html = ChartRenderer.create_pie_chart('Test', data)
        self.assertGreater(len(html), 100)

if __name__ == '__main__':
    unittest.main(verbosity=2)
