"""Авторские проверки ширины, знаменателей и вложенности R183"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r183 import feed
from r183.results.sol_4.api import _cohorts, _group_summary, breadth, study


def _row(broad, p60, strict, quoted, strict60, quoted60):
    return dict(
        signal=dict(broad=broad, p60=p60),
        after=dict(strict=strict, quoted=quoted, strict60=strict60, quoted60=quoted60),
    )


class TestBreadth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = study()

    def test_exact_published_counts_and_complement(self):
        overall = self.result["overall"]
        self.assertEqual(overall["months"], 300)
        expected = {
            "broad": (968556, 957984, 4171, 6401),
            "p60": (624104, 619959, 690, 3455),
            "complement": (344452, 338025, 3481, 2946),
        }
        for g, counts in expected.items():
            found = overall["groups"][g]["counts"]
            self.assertEqual(tuple(found[k] for k in ("eligible", "strict", "added", "unresolved")), counts)
            self.assertEqual(found["quoted"], found["strict"] + found["added"])
        self.assertEqual(overall["prehistory"]["excluded_row_pct"], "35.56345735")
        self.assertEqual(overall["groups"]["p60"]["row_pct"]["recovered_strict_gaps"], "16.64656212")
        self.assertEqual(overall["groups"]["complement"]["row_pct"]["recovered_strict_gaps"], "54.16212852")

    def test_full_coverage_and_empty_group_have_different_denominators(self):
        row = _row(5, 0, 5, 5, 0, 0)
        before = deepcopy(row)
        counts = _cohorts(breadth(row))
        broad = _group_summary([counts["broad"]])
        empty = _group_summary([counts["p60"]])
        self.assertEqual(row, before)
        self.assertEqual(broad["row_pct"]["strict"], "100.00000000")
        self.assertEqual(broad["row_pct"]["strict_missing"], "0.00000000")
        self.assertIsNone(broad["row_pct"]["recovered_strict_gaps"])
        self.assertEqual(broad["recovery_status"], "NO_STRICT_GAPS")
        self.assertEqual(empty["coverage_status"], "NO_DENOMINATOR")
        self.assertTrue(all(v is None for v in empty["row_pct"].values()))
        self.assertTrue(all(v is None for v in empty["mean_monthly_pct"].values()))

    def test_rejects_non_nested_outcome_classes(self):
        for row in (_row(9, 4, 5, 5, 2, 3), _row(8, 4, 6, 8, 2, 3)):
            with self.subTest(row=row), self.assertRaises(ValueError):
                breadth(row)

    def test_calendar_extrema_and_matched_months(self):
        annual = self.result["annual"]
        self.assertEqual([x["year"] for x in annual], list(range(1997, 2022)))
        self.assertTrue(all(x["months"] == 12 for x in annual))
        self.assertEqual(self.result["monthly"][0]["day"], "1996-12-31")
        self.assertEqual(self.result["monthly"][0]["end"][:4], "1997")
        extreme = self.result["annual_extremes"]["p60"]["strict_missing"]
        self.assertEqual((extreme["minimum"]["year"], extreme["maximum"]["year"]), (2014, 1999))
        compared = self.result["p60_minus"]["complement"]["strict_missing"]
        self.assertEqual((compared["row_pp"], compared["mean_monthly_pp"]), ("-1.20171017", "-0.99517194"))
        self.assertEqual((compared["comparable_months"], compared["lower"]), (300, 286))

    def test_interval_exits_are_counted_on_the_outcome_calendar(self):
        rows = feed.cases()
        actual = self.result["index_calendar"]["exits_between_signal_and_close"]
        self.assertEqual(actual, sum(r["after"]["exits"] for r in rows))
        self.assertNotEqual(actual, sum(r["signal"]["exited"] for r in rows))
        self.assertEqual(self.result["index_calendar"]["first_conditional_close"], "2019-07-31")


if __name__ == "__main__":
    unittest.main()
