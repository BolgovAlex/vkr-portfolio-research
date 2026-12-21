"""Проверки архивного контроля R24. Только временные копии разрешенных таблиц"""
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import prepare as p


class Archive(unittest.TestCase):
    def damage(self,path,field,value):
        read = p.table
        def edit(src):
            rows = read(src)
            if str(src).endswith(path):
                if field=="drop":
                    rows.pop()
                else:
                    self.assertNotEqual(rows[0][field],value)
                    rows[0][field] = value
            return rows
        with tempfile.TemporaryDirectory() as work, patch.object(p,"table",edit):
            with self.assertRaises(ValueError):
                p.build(Path(work)/"out")

    def test_missing_order(self):
        self.damage("archive_orders.csv","drop","")

    def test_day(self):
        self.damage("full/fills.csv","execution","2019-12-31")

    def test_limit(self):
        self.damage("archive_orders.csv","order_limit_usd","0")

    def test_cost(self):
        self.damage("full/expected_cost.csv","commission_usd","0")

    def test_payment(self):
        self.damage("r23/cash.csv","payment_usd","1")

    def test_nav(self):
        self.damage("full/state.csv","nav_usd","1")


if __name__=="__main__":
    unittest.main()
