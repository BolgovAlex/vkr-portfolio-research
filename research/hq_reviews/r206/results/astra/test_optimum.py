"""Проверка всех пакетов без отделения бесплатных строк в контрольном расчете"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r206 import feed
from r206.results.astra import api


def control(c):
    # Не используем feed.item и не фиксируем заранее ни одну исполненную строку
    items = []
    for r in feed.lines(c):
        if r["q"]:
            s, p, m = r["sent"], r["price"], r["m"]
            risk = max(0, 10000 * s * (p - m) + 3 * abs(s) * p)
            items.append((r["security"], risk, 10000 * abs(r["q"]) * m))

    def search(i, left):
        if i == len(items):
            return 0, 0, []
        k, cost, weight = items[i]
        skip = search(i + 1, left)
        if cost > left:
            return skip
        volume, used, names = search(i + 1, left - cost)
        return min(skip, (volume - weight, used + cost, [k] + names))

    return search(0, c["start"] // 400)


def partial_case() -> dict:
    # X получает только пять акций из десяти, у Y благоприятная цена, Z без исполнения
    orders = {
        "X": dict(sent=10, m=10000, limit=10100),
        "Y": dict(sent=-10, m=10000, limit=9700),
        "Z": dict(sent=1, m=1, limit=1),
    }
    fills = {
        "X": dict(q=5, price=10096, fee=151440),
        "Y": dict(q=-10, price=10100, fee=303000),
        "Z": dict(q=0, price=None, fee=0),
    }
    reserve = sum(feed.reserve(o, o["limit"]) for o in orders.values())
    return dict(signal="1", execution="2", orders=orders, fills=fills,
                start=2000000000, budget=5000000, reserve=reserve, slack=0)


class Optimum(unittest.TestCase):
    def test_books_and_all_sets(self):
        data = api.study()
        expected = {
            "H": (518643250000, 607665700000, 366326270000),
            "B": (790258390000, 890003990000, 605332820000),
            "M": (539303400000, 632991350000, 387407690000),
        }
        self.assertEqual(data["summary"]["status"], "FAIL")
        for book, triple in expected.items():
            r = data["summary"]["by_book"][book]
            self.assertEqual((r["compatible"], r["weight"], r["common_compatible"]), triple)
            self.assertLess(20 * r["compatible"], 19 * r["weight"])
            self.assertEqual((r["before_scenario"]["status"], r["scenario"]["status"]),
                             ("FAIL", "FAIL"))
        for c in feed.cases():
            r = data["cases"][c["id"]]
            self.assertEqual((-r["compatible"], r["used"], r["selected"]), control(c))
            self.assertEqual(set(r["bounds"]), set(c["orders"]))
            for row in feed.lines(c):
                k = row["security"]
                price = row["price"] if k in r["selected"] else feed.cap(row, 0)
                self.assertEqual(r["bounds"][k], price)

    def test_competing_rows(self):
        c = next(c for c in feed.cases() if c["id"] == "B/2020-10-30")
        for row in feed.lines(c):
            item = feed.item(row)
            self.assertTrue(item is not None and item["u"] <= c["budget"])
        r = api.optimum(c)
        self.assertEqual(r["excluded"], ["CUSIP.00206R102", "CUSIP.58933Y105", "CUSIP.94106L109"])
        self.assertEqual((r["used"], r["compatible"]), (254282795, 54049680000))

    def test_partial_and_zero_risk(self):
        c = partial_case()
        r = api.optimum(c)
        self.assertEqual((r["selected"], r["used"]), (["Y"], 0))
        self.assertEqual((r["rejected"], r["weight"], r["compatible"]), (1, 1500000000, 1000000000))
        self.assertIsNone(r["bounds"]["Z"])
        c.update(start=9902880 * 400, budget=9902880)
        self.assertEqual(api.optimum(c)["selected"], ["X", "Y"])
        c.update(start=9902880 * 400 - 1, budget=9902879)
        self.assertEqual(api.optimum(c)["selected"], ["Y"])

    def test_ties_and_empty(self):
        items = {"Z": {"u": 3, "v": 8}, "B": {"u": 3, "v": 8},
                 "A": {"u": 4, "v": 8}, "C": {"u": 0, "v": 1}}
        self.assertEqual(api._best(items, 4), (9, 3, ["B", "C"]))
        c = partial_case()
        c["fills"] = {k: dict(q=0, price=None, fee=0) for k in c["orders"]}
        self.assertIsNone(api.optimum(c)["share"])
        c["fills"].pop("X")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.optimum(c)
