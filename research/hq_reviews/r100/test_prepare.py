"""Проверка оценок, денежного масштаба и привязки к архивным датам"""

import csv
import importlib.util
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("exit_hq", HERE / "prepare.py")
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)


class ExitTest(unittest.TestCase):
    def setUp(self):
        self.row = dict(
            cash_micro=500,
            rights_micro=15,
            sales_micro=9,
            stocks_micro=10_000_000_000,
            nav_micro=10_000_000_524,
            date="t",
        )

    def test_components(self):
        closed = p.mark(self.row, 10, 3)
        self.assertEqual(closed["gross_micro"], 9_990_000_000)
        self.assertEqual(closed["fee_micro"], 2_997_000)
        self.assertEqual(closed["value_micro"], 9_987_003_524)
        self.assertEqual(self.row["nav_micro"] - closed["value_micro"], 12_997_000)

    def test_small(self):
        r = dict(self.row, stocks_micro=1, nav_micro=525)
        self.assertEqual(p.mark(r, 10, 3)["net_micro"], Fraction(9987003, 10_000_000))

    def test_zero(self):
        r = dict(self.row, stocks_micro=0, nav_micro=524)
        self.assertEqual(p.mark(r, 500, 50)["value_micro"], 524)
        self.assertEqual(p.mark(self.row, 0, 0)["value_micro"], self.row["nav_micro"])

    def test_no_fill(self):
        for changes in (dict(rights_micro=""), dict(cash_micro=499), dict(stocks_micro=-1, nav_micro=523)):
            with self.assertRaises(ValueError):
                p.mark(dict(self.row, **changes), 5, 5)

    def test_scale(self):
        self.assertEqual(p.micro("1001/125"), 8_008_000)
        with self.assertRaises(ValueError):
            p.micro("0.0000001")
        with self.assertRaises(ValueError):
            p.mark(self.row, -10, 3)

    def test_keys(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "k.csv"
            f.write_text("model,value\nH,1\nH,2\n")
            with self.assertRaises(ValueError):
                p.table(f, "model")

    def test_books(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "out"
            p.main(path)
            last = p.table(path / "months.csv", "year model month")
            with (path / "end.csv").open() as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 270)
            for rec in rows:
                t = last[rec["year"], rec["model"], "12"]
                self.assertEqual(t["date"], rec["date"])
                v, s = int(t["nav_micro"]), int(t["stocks_micro"])
                b, f = int(rec["b"]), int(rec["f"])
                self.assertEqual((v - Fraction(rec["value_micro"])) * 10**8, s * ((b + f) * 10000 - b * f))
