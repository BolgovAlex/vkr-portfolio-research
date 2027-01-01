from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r183 import feed
from r183.results.sol_1.api import funnel, study


class TestFunnel(unittest.TestCase):
    def test_empty_vs_training_only_and_signal_isolation(self):
        cash = {
            "members": 20, "core": 10, "full": 9, "candidates": 9,
            "size": 0, "common": 0, "good": 50, "hm": False, "ready": False,
            "reason": "J16_ONLY", "entered": 0, "incomplete_entries": 0,
        }
        training_only = dict(cash, size=8, common=36, good=35, hm=True, reason="B_ONLY")
        with patch.object(feed, "cases", side_effect=AssertionError("Исходы закрыты")):
            first = funnel(cash)
            second = funnel(training_only)
        self.assertEqual((first["capacity"], first["hm_slots"], first["active_slots"]), (9, 0, 0))
        self.assertIsNone(first["entries"]["incomplete_of_entered_pct"])
        self.assertIsNone(first["entries"]["incomplete_per_j16_slot_pct"])
        self.assertEqual(first["entries"]["undefined_denominators"], ["size", "entered"])
        self.assertEqual((second["hm_slots"], second["active_slots"]), (8, 0))
        self.assertTrue(second["hm"])
        self.assertFalse(second["ready"])

    def test_overlap_with_positive_lower_bound_and_empty_candidates(self):
        s = {
            "members": 10, "core": 9, "full": 8, "candidates": 8,
            "size": 8, "common": 36, "good": 36, "hm": True, "ready": True,
            "reason": "READY", "entered": 5, "incomplete_entries": 3,
        }
        e = funnel(s)["entries"]
        self.assertEqual(e["entered_candidates"], [3, 5])
        self.assertEqual(e["incomplete_candidates"], [1, 3])
        self.assertEqual(e["entered_of_candidates_pct"], ["37.500000", "62.500000"])
        zero = funnel(dict(s, core=0, full=0, candidates=0, size=0, common=0,
                           hm=False, ready=False, reason="J16_ONLY"))["entries"]
        self.assertEqual(zero["entered_candidates"], [0, 0])
        self.assertIsNone(zero["entered_of_candidates_pct"])

    def test_published_losses_annual_totals_and_outcome_exit_key(self):
        result = study()
        r = result["overall"]
        self.assertEqual(r["months"], 300)
        self.assertEqual((r["hm"], r["ready"]), (237, 235))
        self.assertEqual(r["losses"]["capacity_to_size"]["count"], 780)
        self.assertEqual(r["j16"]["empty_with_candidates"], 51)
        self.assertEqual(r["entries"]["entered_candidates"], [0, 617])
        self.assertEqual(r["entries"]["incomplete_candidates"], [0, 191])
        self.assertEqual(r["after"]["exits"], 646)
        self.assertEqual(result["rows"][0]["after"]["exits"], 5)
        self.assertEqual(result["rows"][-1]["after"], {"end": "2021-12-31", "exits": 4})
        self.assertEqual([x["year"] for x in result["years"]], list(range(1997, 2022)))
        self.assertTrue(all(x["months"] == 12 for x in result["years"]))
        for stage, total in r["stages"].items():
            self.assertEqual(sum(x["stages"][stage] for x in result["years"]), total)
