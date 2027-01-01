from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r202 import feed
from r202.results.sol_4 import api


def _case(**changes):
    return {
        "shares": 2, "mid2": 2000, "d": 1,
        "lo": 0, "visible_hi": 0, "hi": 0, "q0": 0, "g0": 0,
        "tail_possible": False, "p0": 1000, "cap": 0, "blocks": [],
        "amount_lo_micros": 0, "amount_hi_micros": 0,
    } | changes


class DepthTest(unittest.TestCase):
    def test_exact_budget_and_no_mark_including_full_fill(self):
        row = _case()
        exact = api.depth(row, 2002)
        self.assertEqual((exact["lo_bp"], exact["hi_bp"], exact["status"]), ("10", "10", "PASS"))
        self.assertEqual(api.depth(row, 2003)["status"], "FAIL")

        with patch.object(feed, "cost", side_effect=AssertionError("нет будущей отметки")):
            full = row | {
                "lo": 2, "visible_hi": 2, "hi": 2, "q0": 2, "g0": 2000,
                "amount_lo_micros": 20_006_000, "amount_hi_micros": 20_006_000,
            }
            for candidate in (row, full):
                missing = api.depth(candidate, None)
                self.assertEqual(missing["panel"], "NO_MARK")
                self.assertIsNone(missing["status"])
                self.assertIsNone(missing["visible_lo_bp"])
                self.assertEqual(missing["amount_hi_micros"], candidate["amount_hi_micros"])

    def test_sell_endpoints_have_opposite_gross_order(self):
        row = _case(d=-1, visible_hi=1, hi=1, cap=3, blocks=[[2, 8, 1, 6]], amount_hi_micros=9_977_006)
        result = api.depth(row, 1994)
        self.assertEqual(result["witness"], [[1, 998], [1, 997]])
        self.assertEqual(Fraction(result["lo_bp"]), Fraction("26.4970"))
        self.assertEqual(Fraction(result["hi_bp"]), Fraction("31.4955"))

    def test_affine_tail_and_touching_delay_intervals(self):
        row = _case(
            shares=5, lo=1, visible_hi=1, hi=5, q10=1, g10=1001, edge=1,
            cap=3, tail_possible=True, blocks=[[1, 1, 1, 1]],
            amount_lo_micros=10_013_003, amount_hi_micros=50_145_039,
        )
        result = api.depth(row, 2008)
        brute = [feed.bp(row, feed.cost(row, q, gross, 2008)) for q in range(1, 6) for gross in feed.sections(row, q)]
        self.assertEqual((Fraction(result["lo_bp"]), Fraction(result["hi_bp"])), (min(brute), max(brute)))
        touch = api._delay_difference({"lo_bp": "3", "hi_bp": "5"}, {"lo_bp": "5", "hi_bp": "7"}, "")
        self.assertEqual(touch, {"order": "UNDETERMINED", "lo_bp": "0", "hi_bp": "4"})

    def test_published_counts_and_fixed_mark_example(self):
        result = api.study()
        self.assertEqual(len(result["cases"]), 864)
        summary = result["summary"]
        overall = summary["overall"]
        self.assertEqual((overall["paired"], overall["no_mark"], overall["wider_interval"]), (792, 72, 25))
        self.assertEqual(overall["with_tail"], {"PASS": 726, "FAIL": 44, "UNKNOWN": 22})
        self.assertEqual(overall["to_unknown"], {"PASS": 0, "FAIL": 11})
        self.assertEqual(summary["delay_vs_zero"]["100"]["with_tail"], {
            "WORSE": 6, "BETTER": 6, "EQUAL": 193, "UNDETERMINED": 59,
        })
        self.assertEqual(summary["delay_vs_zero"]["1000"]["with_tail"], {
            "WORSE": 31, "BETTER": 30, "EQUAL": 153, "UNDETERMINED": 50,
        })
        early, late = (summary["delay_examples"]["WORSE"][name] for name in ("early", "late"))
        self.assertEqual((early["q"], late["q"], early["next_mid2"], late["next_mid2"]), (100, 0, 44786, 44786))
        example = result["cases"]["AMZN-37800-BUY-2000-0"]
        self.assertEqual((example["visible_status"], example["status"]), ("FAIL", "UNKNOWN"))
        self.assertEqual((example["visible_witness"][0][0], example["witness"][0][0]), (1446, 2000))
