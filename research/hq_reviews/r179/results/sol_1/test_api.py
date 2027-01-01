from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r179 import feed
from r179.results.sol_1.api import plan, study


class TestPlan(unittest.TestCase):
    def test_exact_reserve_and_zero_line(self):
        day = "2020-06-12"
        positions = (
            feed.Decision("ZZ-S", 3, Q(50), "CELL", 0, -3, -2, Q(50)),
            feed.Decision("ZZ-Z", 2, Q(60), "HOLD", 2, 0, 0, None),
            feed.Decision("ZZ-A", 1, Q(40), "CELL", 3, 2, 1, Q(100)),
            feed.Decision("ZZ-G", 0, Q(20), "CELL", 1, 1, 0, None),
        )
        cash = Q("100.03")
        opening = feed.Balance(day, cash, Q(90), Q(2), Q(310), cash + 402)
        report = plan(feed.Snapshot("H", day, opening, positions))
        self.assertEqual(report["phase"], "PLAN_CLOSE_3")
        self.assertEqual(report["reserve_usd"], "100.030000")
        self.assertEqual(report["slack_usd"], "0.000000")
        self.assertEqual(report["submitted"], 2)
        self.assertEqual(report["removed_buy_mark_usd"], "60.000000")
        self.assertEqual(report["target_weight_bp"], feed.fmt(Q(2600000) / opening.nav, 8))
        self.assertEqual(report["largest_target"]["security"], "ZZ-A")
        self.assertEqual(
            report["composition_diff"],
            {"target_only": ["ZZ-G"], "after_sent_only": ["ZZ-S"]},
        )
        sale, hold, buy, cut = report["rows"]
        self.assertEqual((sale["retained"], sale["after_sent"], sale["unsent"]), (1, 1, -1))
        self.assertEqual((sale["reserve_usd"], buy["reserve_usd"]), ("0.000000", "100.030000"))
        self.assertEqual((buy["retained"], buy["after_sent"], buy["removed_buy"]), (1, 2, 1))
        self.assertEqual((hold["limit_usd"], cut["limit_usd"]), (None, None))
        self.assertEqual((hold["removed_buy"], cut["removed_buy"]), (0, 1))

    def test_no_submission_or_target(self):
        day = "2020-06-11"
        opening = feed.Balance(day, Q(12), Q(3), Q(1), Q(0), Q(16))
        position = feed.Decision("ZZ", 0, Q(8), "HOLD", 0, 0, 0, None)
        report = plan(feed.Snapshot("M", day, opening, (position,)))
        self.assertEqual(report["phase"], "MODEL")
        self.assertEqual(report["submitted"], 0)
        self.assertEqual(report["reserve_usd"], "0.000000")
        self.assertEqual(report["slack_usd"], "12.000000")
        self.assertEqual(report["target_weight_bp"], "0.00000000")
        self.assertIsNone(report["largest_target"])

    def test_study_uses_only_snapshots_and_matches_reported_submissions(self):
        with (
            patch.object(feed, "_load", side_effect=AssertionError("Исходы закрыты")),
            patch.object(feed, "_read", wraps=feed._read) as read,
        ):
            result = study()
        keys = [(signal, book) for signal in feed.SIGNALS for book in feed.BOOKS]
        self.assertEqual([(r["signal"], r["book"]) for r in result["cases"]], keys)
        self.assertEqual(
            [(c.args[0], c.args[1], c.args[3]) for c in read.call_args_list],
            [(book, name, signal) for signal, book in keys for name in ("daily", "signals")],
        )
        self.assertEqual(
            {book: stats["submitted"] for book, stats in result["annual"].items()},
            {"H": 143, "B": 138, "M": 150},
        )
        self.assertEqual(
            {book: stats["reduced_buy_signals"] for book, stats in result["annual"].items()},
            {"H": 6, "B": 9, "M": 6},
        )
        self.assertTrue(all(not r["composition_changes"] for r in result["annual"].values()))
        weakest = result["annual"]["B"]["min_slack"]
        self.assertEqual(weakest["signal"], "2020-04-30")
        self.assertEqual(weakest["slack_usd"], "226.748953")
        first = result["cases"][0]["result"]
        self.assertEqual(first["reserve_usd"], "83080.786761")
        self.assertEqual(first["target_weight_bp"], "7910.36600000")
        self.assertEqual(first["largest_target"]["weight_bp"], "998.27200000")
