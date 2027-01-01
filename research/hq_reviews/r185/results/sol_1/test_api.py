from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r185 import feed
from r185.results.sol_1.api import limits, study


class TestLimits(unittest.TestCase):
    def test_isolation_and_missing_confirmation(self):
        snapshots = (feed.plan("B"), feed.sold("B", "half"), feed.traded("B", "half"))
        with patch.object(feed, "_doc", side_effect=AssertionError("Файлы закрыты")):
            for available, state in enumerate(snapshots, 1):
                original = deepcopy(state)
                self.assertEqual(sum(r is not None for r in limits(state).values()), available)
                self.assertEqual(state, original)
        bad = deepcopy(snapshots[1])
        del bad["sales"]["sales"]["TEST_B"]
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            limits(bad)
        bad = deepcopy(snapshots[1])
        bad["sales"]["sales"]["TEST_B"]["qty"] = False
        with self.assertRaisesRegex(ValueError, "^STOP"):
            limits(bad)

    def test_half_sales_rounding_and_previous_cent(self):
        report = limits(feed.closed("H", "half"))
        sale, close = report["sales"], report["close"]
        self.assertEqual(sale["largest"], ["TEST_A", "TEST_B"])
        self.assertEqual(sale["breach10"], ["TEST_A", "TEST_B"])
        self.assertEqual(sale["margin10_x10"], -12_997)
        self.assertEqual(sale["rounded_margin10"], 0)
        self.assertEqual(sale["rounding_masks"], ["10"])
        self.assertEqual(sale["cash_to_limits"], 20_000)
        self.assertEqual(sale["cash_check"]["previous"]["margin10_x10"], -2_997)
        self.assertEqual(sale["cash_check"]["at"]["margin10_x10"], 7_003)
        self.assertEqual(close["before_repricing"]["breach10"], [])
        self.assertEqual(close["breach10"], ["TEST_A"])
        self.assertEqual(close["cash_to_limits"], 9_140_000)

    def test_two_limits_use_max_and_exact_equality_passes(self):
        book = feed.plan("M")["book"]
        marks = book["history"][-1]["marks"]
        names = sorted(marks)[:8]
        marks.update(dict.fromkeys(names, 1000))
        book.update(cash=19_989_000, old=dict.fromkeys(names, 1), claims={})
        report = limits({"book": book})["signal"]
        self.assertEqual(report["largest"], names)
        self.assertEqual(report["breach10"], names)
        self.assertTrue(report["breach80"])
        self.assertEqual(report["cash_to_limits"], 20_000)
        self.assertEqual(report["cash_check"]["previous"], {"margin10_x10": -1000, "margin80_x10": -8000})
        book["cash"] = 20_000_000
        exact = limits({"book": book})["signal"]
        self.assertEqual(exact["cash_to_limits"], 0)
        self.assertFalse(exact["breach80"])
        self.assertEqual(exact["breach10"], [])
        self.assertEqual((exact["margin10_x10"], exact["margin80_x10"]), (0, 0))

    def test_nine_recorded_paths(self):
        cases = study()["cases"]
        self.assertEqual(len(cases), 9)
        self.assertTrue(all(not r["breach80"] for case in cases for r in case["limits"].values()))
        self.assertEqual(sum(bool(case["limits"]["close"]["breach10"]) for case in cases), 8)
        full = {case["model"]: case for case in cases if case["mode"] == "full"}
        self.assertEqual(full["H"]["limits"]["close"]["cash_to_limits"], 11_350_000)
        self.assertEqual(full["B"]["limits"]["close"]["cash_to_limits"], 6_810_000)
        self.assertEqual(full["M"]["limits"]["close"]["cash_to_limits"], 0)
        self.assertEqual(full["B"]["timeline"]["recurring"], ["close"])
