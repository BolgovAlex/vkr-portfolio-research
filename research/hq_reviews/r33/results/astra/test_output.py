"""Проверка сохраненных таблиц отдельно от модуля расчета"""
import csv
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

OUT = Path(__file__).with_name("output")


def rows(name):
    with (OUT / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


class Published(unittest.TestCase):
    def test_components(self):
        result = json.loads((OUT / "result.json").read_bytes())
        self.assertEqual(result["status"], "PASS")
        for name, pin in result["sha256"].items():
            self.assertEqual(sha256((OUT / name).read_bytes()).hexdigest(), pin)
        data = rows("attribution.csv")
        self.assertEqual(len(data), 66)
        self.assertEqual(len({(r["model"], r["security_id"]) for r in data}), 66)
        for book in rows("books.csv"):
            start, end = Q(book["start_usd"]), Q(book["end_usd"])
            items = [r for r in data if r["model"] == book["model"]]
            self.assertEqual(len(items), 22)
            self.assertEqual(sum(int(r["new_events"]) for r in items), 7)
            for item in items:
                price = int(item["shares"]) * (Q(item["end_price_usd"])-Q(item["start_price_usd"]))
                self.assertEqual(price, Q(item["price_usd"]))
                self.assertEqual(price+Q(item["new_rights_usd"]), start*Q(item["total_return"]))
            self.assertEqual(sum(Q(r["total_usd"]) for r in items), end-start)
            self.assertEqual(sum(Q(r["total_return"]) for r in items), end/start-1)
        for case in rows("timing.csv"):
            self.assertEqual(Q(case["cash_delta_usd"]), -Q(case["open_rights_delta_usd"]))
            self.assertEqual(Q(case["nav_delta_usd"]), 0)

    def test_pairs(self):
        books = {r["model"]:r for r in rows("books.csv")}
        data = rows("pairs.csv")
        self.assertEqual(len(data), 69)
        for pair in ("B-H", "H-M", "B-M"):
            left, right = (books[k] for k in pair.split("-"))
            total, = [r for r in data if r["pair"] == pair and r["kind"] == "TOTAL"]
            parts = [r for r in data if r["pair"] == pair and r["kind"] == "ISSUE"]
            self.assertEqual(len(parts), 22)
            gap = Q(left["simple_return"]) - Q(right["simple_return"])
            self.assertEqual(sum(Q(r["price_gap"])+Q(r["rights_gap"]) for r in parts), gap)
            self.assertEqual(gap, Q(total["simple_gap"]))
            ranked = sorted(parts, key=lambda r:Q(r["issue_gap"]))
            self.assertEqual((ranked[0]["symbol"], ranked[-1]["symbol"]),
                             (total["top_negative"], total["top_positive"]))
            with localcontext() as ctx:
                ctx.prec = 90
                log = sum(sign*(Decimal(b["end_usd"]).ln()-Decimal(b["start_usd"]).ln())
                          for sign,b in ((1,left),(-1,right)))*10000
                self.assertLessEqual(abs(log-Decimal(total["log_gap_bp"])), Decimal("5e-13"))


if __name__ == "__main__":
    if len(sys.argv) == 2:
        OUT = Path(sys.argv.pop(1))
    unittest.main()
