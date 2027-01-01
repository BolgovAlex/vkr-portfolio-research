from copy import deepcopy
from fractions import Fraction as Q
import unittest
from unittest.mock import patch

from api import feed, multipliers, outcomes, verified_trade
from app import EXAMPLE, _book, quote
from run import calculate


def signal(i, book, actual):
    return {
        "day": f"TEST_{i}", "end": f"TEST_{i+1}", "ready": True,
        "books": {k: dict(book, actual_loss=actual) for k in feed.BOOKS},
    }


class TestOutcomes(unittest.TestCase):
    def test_synthetic_gap_and_cash(self):
        _, _, book = _book(EXAMPLE)
        self.assertEqual(book["risk"]["MAX"], Q(1, 10))
        self.assertEqual(book["risk"]["ROBUST"], Q(139, 1200))
        self.assertEqual((book["k"]["MAX"], book["k"]["ROBUST"]), (4996, 4313))
        for arm in ("MAX", "ROBUST"):
            plan = verified_trade(book, arm)
            self.assertTrue(feed.fits(plan, book["risk"][arm]))
            self.assertFalse(feed.fits(feed.trade(book, book["k"][arm] + 1), book["risk"][arm]))
        report = quote(EXAMPLE)
        self.assertEqual(report["plans"]["MAX"]["scale_percent"], "49.96")
        self.assertEqual(report["plans"]["ROBUST"]["cash_after_settlement_percent"], "91.80167939")

    def test_fee_flip_and_tie_without_fee(self):
        _, _, book = _book(EXAMPLE)
        losing = signal(0, book, Q(1, 10**6))
        cash = {"day": "TEST_1", "end": "TEST_2", "ready": False}
        exact_tie = signal(2, book, Q(0))
        found = outcomes((losing, cash, exact_tie))["H"]
        self.assertEqual((found["active"], found["gap"], found["cut"]), (2, 2, 2))
        self.assertEqual((found["better"], found["same"], found["worse"]), (0, 0, 2))
        self.assertEqual(found["fee_flip"], 1)

    def test_loss_exactly_five_percent(self):
        _, _, book = _book(EXAMPLE)
        plan = verified_trade(book, "MAX")
        actual = (feed.BUDGET - plan["fee"]) / plan["alpha"]
        net, gross = multipliers(book, plan, actual)
        self.assertEqual(net, Q(19, 20))
        self.assertEqual(gross - net, plan["fee"])
        out = outcomes([signal(0, book, actual)])["M"]
        self.assertEqual(out["hits"]["MAX"], 1)
        self.assertEqual(out["hits"]["ROBUST"], 0)

    def test_incomplete_signal_cannot_read_the_close(self):
        class Locked(dict):
            def __getitem__(self, key):
                if key == "actual_loss":
                    raise AssertionError("Закрытие открыто до завершения сигнала")
                return super().__getitem__(key)

        _, _, book = _book(EXAMPLE)
        row = signal(0, book, Q(0))
        row["books"]["H"] = Locked(row["books"]["H"])
        row["books"]["M"]["k"] = dict(book["k"], MAX=-1)
        with self.assertRaises(ValueError):
            outcomes([row])
        broken = deepcopy(EXAMPLE)
        broken["losses"]["H"][0] = None
        with patch("api.feed.choose") as choose:
            with self.assertRaises(ValueError):
                quote(broken)
            choose.assert_not_called()
        with self.assertRaises(ValueError):
            quote(dict(EXAMPLE, actual_loss="0.05"))

    def test_public_stop_and_close_request(self):
        with patch("run.feed.panel", return_value=[]) as ref:
            result = calculate("TEST")
        self.assertTrue(ref.call_args.kwargs["with_close"])
        self.assertEqual(result["status"], "STOP")
        self.assertIsNone(result["result"])


if __name__ == "__main__":
    unittest.main()
