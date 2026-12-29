"""R99. Граничные случаи и независимый проход по акциям"""

import csv
import importlib.util
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("r99_hq", HERE / "prepare.py")
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)


def direct(orders, rooms, x, y):
    # Другое представление для проверки формулы и верхней границы последнего уровня
    fees = [0] * 36
    for o in orders:
        sign = 1 if o.qty > 0 else -1
        k = (x if sign > 0 else y) * 100 // o.price
        if not k:
            return False
        for num in range(abs(o.qty)):
            delta = (num // k) * ((o.price + 9999) // 10000)
            price = o.price + sign * delta
            if price <= 0 or (price - o.limit) * sign > 0:
                return False
            fees[o.pos] += delta * 10000 + (price - o.price) * 3
    for i, room in enumerate(rooms):
        if sum(fees[i // 12 * 12 : i]) > room:
            return False
    return True


def permitted(front, x, y):
    ((status, limit),) = [(s, d) for lo, hi, s, d in front if lo <= x <= hi]
    return status == "PASS" and y >= limit


class DepthTest(unittest.TestCase):
    def test_limit_touch(self):
        for s in (1, -1):
            o = p.Order(0, 7 * s, 10001, 10001 + 4 * s)
            self.assertEqual(o.step, 2)
            self.assertEqual(o.minimum(), 301)
            self.assertEqual(o.expense(301), 10 * (10000 + 3 * s))
            self.assertEqual(o.expense(701), 0)

    def test_same_price(self):
        o = p.Order(0, -5, 125, 125)
        self.assertEqual(o.minimum(), 7)
        self.assertEqual(o.expense(7), 0)
        self.assertRaises(ValueError, o.expense, 1)

    def test_equal_jumps(self):
        a, b = p.Order(0, 4, 100, 103), p.Order(12, 4, 100, 103)
        states = p.stairs([a, b])
        self.assertEqual(states[0].totals, (60018, 60018, 0))
        self.assertEqual(states[0].prior[0:2], (0, 60018))
        self.assertEqual(states[0].prior[12:14], (0, 60018))
        self.assertEqual(list(p.costs(states, 3)), [(3, 10003, 10003, 0), (4, 0, 0, 0)])

    def test_unknown(self):
        b = p.stairs([p.Order(0, 2, 100, 101)])
        s = p.stairs([p.Order(0, -2, 100, 99)])
        rooms = [0, None] + [1000000] * 34
        front = p.border(b, s, rooms, 4)
        self.assertEqual(front, [(0, 0, "FAIL", None), (1, 4, "UNKNOWN", None)])
        self.assertNotIn("EQUAL", p.cases(front, 4))
        rooms[13] = -1
        self.assertEqual(p.border(b, s, rooms, 4), [(0, 4, "FAIL", None)])

    def test_prior_only(self):
        b = p.stairs([p.Order(11, 10, 100, 110)])
        front = p.border(b, p.stairs([]), [0] * 36, 10)
        self.assertTrue(permitted(front, 1, 0))
        self.assertEqual(p.cases(front, 10)["EQUAL"], (1, 1))

    def test_exact_plane(self):
        buys = [p.Order(0, 7, 130, 135), p.Order(13, 11, 45, 46), p.Order(25, 4, 202, 205)]
        sales = [p.Order(0, -9, 115, 111), p.Order(24, -6, 57, 51)]
        rooms = [55000] * 36
        rooms[1] = 10003 * 2 + 9997 * 3
        front = p.border(p.stairs(buys), p.stairs(sales), rooms, 16)
        for x in range(17):
            for y in range(17):
                self.assertEqual(permitted(front, x, y), direct(buys + sales, rooms, x, y), (x, y))

    def test_annual_boundaries(self):
        def read(name):
            with (p.BASE / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
                return list(csv.DictReader(stream))

        for year in p.YEARS:
            orders, rooms = p.group(
                *([r for r in read(n) if int(r["year"]) == year] for n in ("orders", "packets"))
            )
            buys = p.stairs([o for o in orders if o.qty > 0])
            sells = p.stairs([o for o in orders if o.qty < 0])
            u = max(10000, max((o.price * abs(o.qty) + 99) // 100 for o in orders))
            front = p.border(buys, sells, rooms, u)
            pts = p.cases(front, u)
            for x, y in pts.values():
                self.assertEqual(permitted(front, x, y), direct(orders, rooms, x, y), (year, x, y))
            self.assertTrue(direct(orders, rooms, *pts["EQUAL"]))
            self.assertFalse(direct(orders, rooms, *pts["BELOW"]))
            for end in ("LEFT", "BOTTOM"):
                x, y = pts[end]
                self.assertTrue(direct(orders, rooms, x, y))
                self.assertFalse(direct(orders, rooms, x - 1, y))
                self.assertFalse(direct(orders, rooms, x, y - 1))
