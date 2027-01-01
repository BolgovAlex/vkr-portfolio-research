"""Авторские проверки масштаба, знаменателя и направления выхода"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r183.results.sol_3.api import _exact_exposure, _summary, exposure, study


def example(members, exits, missing, missing_exit):
    return dict(
        signal=dict(members=members, exited=0),
        after=dict(exits=exits, known=members - missing, missing=missing, missing_exit=missing_exit),
    )


class ExposureTests(unittest.TestCase):
    def test_published_selection_weights_and_reduction_limit(self):
        r = study()
        all_rows = r["scopes"]["ALL"]
        self.assertEqual(all_rows["months_with_denominator"], 300)
        self.assertEqual(all_rows["counts"], dict(
            members=150401, exits=646, unknown=17877, exit_unknown=568, stay_unknown=17309,
        ))
        mean, pooled = all_rows["equal_months"], all_rows["weighted_by_rows"]
        self.assertEqual(mean["unknown_usd"], "9532.601262")
        self.assertEqual(pooled["unknown_usd"], "9508.979329")
        self.assertEqual(mean["exit_unknown_usd"], "302.383830")
        self.assertEqual(mean["stay_unknown_usd"], "9230.217432")
        self.assertEqual(all_rows["exit_majority_months"], 82)
        self.assertEqual(all_rows["months_without_stay_gaps"], 67)
        self.assertEqual(all_rows["months_newly_clear_if_exits_resolved"], 52)
        self.assertEqual(tuple(v["months"] for v in r["scopes"].values()), (300, 235, 65, 270))
        self.assertEqual(len(r["years"]), 25)
        self.assertTrue(all(y["months"] == 12 for y in r["years"]))
        self.assertEqual(r["extremes"]["months"]["unknown_usd"]["maximum"]["end"], "2000-08-31")
        self.assertEqual(r["extremes"]["years"]["unknown_usd"]["maximum"]["year"], 2000)

    def test_exits_are_defined_at_the_end_of_the_interval(self):
        r = example(10, 2, 4, 1)
        result = exposure(r)
        self.assertEqual(result["exits"], 2)
        self.assertEqual(result["unknown_usd"], "32000.000000")
        self.assertEqual(result["exit_unknown_usd"], "8000.000000")
        self.assertEqual(result["stay_unknown_usd"], "24000.000000")
        self.assertEqual(result["known_usd"], "48000.000000")
        with self.assertRaises(ValueError):
            exposure(example(10, 0, 4, 1))

    def test_no_gaps_and_no_exits_keep_known_zeros(self):
        no_gaps = _exact_exposure(example(10, 1, 0, 0))
        no_exits = _exact_exposure(example(10, 0, 3, 0))
        self.assertEqual(no_gaps["unknown_usd"], Q(0))
        self.assertEqual(no_gaps["known_usd"], Q(80_000))
        self.assertEqual(no_exits["exit_unknown_usd"], Q(0))
        self.assertEqual(no_exits["stay_unknown_usd"], Q(24_000))
        r, _ = _summary([no_gaps])
        self.assertIsNone(r["equal_months"]["exit_share_of_unknown_pct"])
        self.assertEqual(r["months_newly_clear_if_exits_resolved"], 0)

    def test_no_members_is_unknown_and_excluded_from_the_month_average(self):
        absent = _exact_exposure(example(0, 0, 0, 0))
        observed = _exact_exposure(example(10, 0, 3, 0))
        self.assertEqual((absent["status"], absent["reason"]), ("UNKNOWN", "NO_MEMBERS"))
        self.assertIsNone(absent["known_usd"])
        self.assertIsNone(absent["unknown_usd"])
        r, mean = _summary([absent, observed])
        self.assertEqual((r["months_with_denominator"], r["months_without_denominator"]), (1, 1))
        self.assertEqual(mean["unknown_usd"], observed["unknown_usd"])
        empty, _ = _summary([absent])
        self.assertIsNone(empty["equal_months"]["unknown_usd"])
        self.assertIsNone(empty["weighted_by_rows"]["unknown_usd"])
        self.assertIsNone(empty["exit_majority_pct_of_months"])


if __name__ == "__main__":
    unittest.main()
