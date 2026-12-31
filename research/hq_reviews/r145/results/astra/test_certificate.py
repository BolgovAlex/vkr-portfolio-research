"""Вымышленные проверки без вызова исторического потока"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r145 import feed
from r145.results.astra.api import certificate
from r145.results.astra.run import inspect


def sample(d, x=(), c=(), e=Q(0)) -> dict:
    # Последний капитал равен единице, заданный пик дает требуемый порог d
    return dict(history=(4 * d / 3, Q(1)), D=d, x=x, c=c, e=e)


def check(row) -> tuple:
    return inspect(row, feed.point(row, Q(1)), feed.protect(row, row["D"]))


class TestCertificate(unittest.TestCase):
    def test_strict_stop_and_exact_exit(self):
        tiny = Q(1, 10**18)
        net = 1 - Q(3, 10_000) * Q(1, 2)
        held: dict = dict(x=(Q(1, 20),), c=(Q(1, 5),), e=Q(3, 10))
        result, _, binding = check(sample(net, **held))
        self.assertEqual(result, dict(status="CUT", reason=None, reserve=net, liquidation=net))
        self.assertEqual(binding[1]["at_zero"], 1)
        for floor, reason in ((net + tiny, "EXIT_COST"), (Q(1), "EXIT_COST"),
                              (1 + tiny, "CAPITAL")):
            answer, _, active = check(sample(floor, **held))
            self.assertEqual(answer["status"], "STOP")
            self.assertEqual(answer["reason"], reason)
            self.assertIsNone(active)
        cash, signs, _ = check(sample(net, e=Q(1, 2)))
        self.assertEqual((cash["status"], signs["FULL"][0]), ("FULL", 0))

    def test_peak_and_expiry(self):
        row = dict(history=(Q(120),) + (Q(100),) * 11, D=Q(9, 10), e=Q(0),
                   x=(Q(2, 25),) * 3, c=(Q(0),) * 3)
        flat: dict = feed.protect(row, feed.KEEP)
        rolling: dict = feed.protect(row, row["D"])
        self.assertEqual(flat["status"], "FULL")
        self.assertEqual(flat["plan"]["cash"] * 100, Q("75.9928"))
        self.assertEqual(check(row)[2][0], "CASH")
        self.assertEqual(rolling["plan"]["stock"] * 100, Q(100000, 10003))
        now: dict = dict(row, history=(Q(100),) * 12, D=feed.KEEP)
        self.assertEqual(certificate(now)["status"], "FULL")
        with self.assertRaises(ValueError):
            certificate(dict(now, history=(Q(120),) + now["history"]))

    def test_next_start_before_exit_fee(self):
        cash, stock = Q(90), Q(410)
        new_floor = Q(3, 4) * (cash + stock)
        self.assertEqual(new_floor, 375)
        self.assertGreaterEqual(cash + Q(3, 4) * stock, new_floor)
        self.assertLess(cash + Q(69, 100) * stock, new_floor)
        self.assertLess(cash, new_floor)

    def test_touch_and_tiny_breach_at_name_cap(self):
        # Для двух равных покупок y = (1 - 2 f y) / 10
        y = Q(5000, 50003)
        point: dict = dict(x=(y, y), c=(Q(0), Q(0)))
        result, signs, _ = check(sample(feed.KEEP, **point))
        self.assertEqual((result["status"], signs["FULL"][1]), ("FULL", 0))
        breach: dict = dict(point, x=(y + Q(1, 10**18),) * 2)
        answer, margins, binding = check(sample(feed.KEEP, **breach))
        self.assertEqual((answer["status"], binding[0]), ("CUT", "NAME"))
        self.assertLess(margins["RAW"][1], 0)
        self.assertEqual(binding[1]["names"], 2)
        both = sample(8 * y, **breach)
        both["history"] = (both["history"][0],) + both["history"]
        _, _, contact = check(both)
        self.assertEqual((contact[0], contact[1]["starts"]), ("CASH+NAME", 2))

    def test_signal_fields_only(self):
        class Signal(dict):
            def __getitem__(self, key):
                if key not in ("history", "D", "x", "c", "e"):
                    raise AssertionError("Лишнее поле")
                return super().__getitem__(key)
        row = Signal(sample(feed.KEEP), history=(Q(1),))
        result = certificate(row)
        self.assertEqual(result["status"], "FULL")
        self.assertIsInstance(result["reserve"], Q)
        self.assertIsInstance(result["liquidation"], Q)
        with self.assertRaises(ValueError):
            certificate(dict(row, D=Q(1)))


if __name__ == "__main__":
    unittest.main()
