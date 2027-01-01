from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r184 import feed
from r184.results.sol_1.api import guard, study, target


class TestGuard(unittest.TestCase):
    def setUp(self):
        self.ctx = feed.snapshot(feed.initial())
        self.ex = feed.example()

    def test_manual_guard_and_fee_at_mark(self):
        result = study()
        full = result["manual"]["full"]["guard"]
        half = result["manual"]["half"]["guard"]
        zero = result["manual"]["zero"]["guard"]
        self.assertEqual(full["buys"], {"TEST_C": [33, 300]})
        self.assertEqual(full["status"], "FULL")
        self.assertEqual((full["reserve"], full["nav_floor"]), (99_029_700, 999_814_336))
        self.assertEqual((half["status"], half["margin10_x10"]), ("BREACH", -12_997))
        self.assertEqual((zero["status"], zero["margin10_x10"]), ("BREACH", -100_000_000))
        fee = result["fee_at_mark"]["guard"]
        self.assertEqual((fee["status"], fee["margin10_x10"]), ("BREACH", -6_000))
        self.assertEqual(fee["buys"], {})

    def test_prefix_stops_before_later_affordable_order(self):
        result = study()["partial_prefix"]
        self.assertEqual(result["requested_buys"]["TEST_C"], [34, 300])
        self.assertEqual(result["guard"]["status"], "CUT")
        self.assertEqual(result["guard"]["buys"], {"TEST_C": [33, 300]})
        self.assertEqual(result["guard"]["margin10_x10"], 9_814_336)
        self.assertLess(999_844_036 - 34 * 900 - 10 * 34 * 3_000_000, 0)
        skipped = dict(result["guard"]["buys"], TEST_D=result["requested_buys"]["TEST_D"])
        reserve = sum(q * p * (feed.CENT + feed.FEE_BP) for q, p in skipped.values())
        ticket = dict(self.ex["ticket"], buys=skipped, reserve=reserve)
        self.assertEqual(guard(self.ctx, ticket, self.ex["sales"])["status"], "FULL")

    def test_cash_boundary_and_empty_answers(self):
        ctx = deepcopy(self.ctx)
        ctx["cash"] = 6_001_800
        ctx["claims"]["71/D/TEST_B"] += self.ctx["cash"] - ctx["cash"]
        result = guard(ctx, self.ex["ticket"], self.ex["sales"])
        self.assertEqual(result["buys"], {"TEST_C": [2, 300]})
        self.assertEqual((result["status"], result["reserve"]), ("CUT", ctx["cash"]))
        safe = dict(ctx, old={}, nav=ctx["cash"] + sum(ctx["claims"].values()))
        empty = guard(safe, {"sells": {}, "buys": {}, "reserve": 0}, {})
        self.assertEqual((empty["status"], empty["buys"], empty["reserve"]), ("FULL", {}, 0))
        self.assertEqual(empty["margin10_x10"], safe["nav"])

    def test_rejects_missing_contradictory_and_boolean_sales(self):
        ticket = self.ex["ticket"]
        sales = deepcopy(self.ex["sales"])
        del sales["TEST_B"]
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            guard(self.ctx, ticket, sales)
        for field, value in (("qty", True), ("price", 998), ("fee", 0), ("net", 0)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "^STOP"):
                sales = deepcopy(self.ex["sales"])
                sales["TEST_A"][field] = value
                guard(self.ctx, ticket, sales)

    def test_target_keeps_zeros_on_different_eight_and_reads_no_outcomes(self):
        chosen = sorted(self.ctx["marks"], reverse=True)[:8]
        ctx = deepcopy(self.ctx)
        ctx["marks"][chosen[0]] = 20_000
        unchanged = deepcopy(ctx)
        with patch.object(feed, "read", side_effect=AssertionError("Файлы закрыты")):
            result = target(ctx, chosen)
        self.assertEqual(set(result), set(chosen))
        self.assertEqual(result[chosen[0]], 0)
        self.assertEqual(ctx, unchanged)
