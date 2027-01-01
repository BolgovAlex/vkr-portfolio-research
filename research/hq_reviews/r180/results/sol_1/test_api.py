from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r180 import feed
from r180.results.sol_1.api import limits, risk, study


class TestGuardrails(unittest.TestCase):
    def test_exact_touch_and_small_excess(self):
        epsilon_pp = Q(1, 10**20)
        for extra in (Q(0), epsilon_pp):
            with self.subTest(extra=extra):
                stats = {
                    "execution": {
                        "kelly": {
                            "maximum_daily_drawdown": (5 + extra) / 100,
                            "annualized_normalized_turnover": Q(1, 4),
                        },
                        "markowitz": {
                            "maximum_daily_drawdown": 0,
                            "annualized_normalized_turnover": 0,
                        },
                    },
                    "s01_observed_guardrail_references": {
                        "drawdown_excess_limit_pp": 5,
                        "annual_turnover_excess_limit_pp": 25,
                        "candidate_drawdown_excess_within_reference": extra == 0,
                        "candidate_annual_turnover_excess_within_reference": True,
                    },
                }
                result = limits(feed.Pair(None, None, stats))
                self.assertEqual(result["drawdown_diff_pp"], "5.00000000")
                self.assertEqual(result["turnover_slack_pp"], "0.00000000")
                self.assertEqual(result["observed_ok"], extra == 0)
                self.assertEqual(result["relaxation_exact_pp"]["drawdown"], feed.exact(extra))
                self.assertEqual(result["adaptive_var"], "UNKNOWN")

    def test_missing_history_and_observed_failure_are_distinct(self):
        absent = {"missing_held_history": ["ZZ"]}
        available = {"var": Q(1, 5), "var_upper_95": Q(1, 3)}
        decisions = {
            day: {
                "status": "no_supported_order_batch_reduce_only",
                "submitted_fraction": Q(0),
                "before_trade_risk": record,
                "after_trade": {
                    "execution_session": after,
                    "independent_risk": record,
                    "fixed_target_passed": False,
                },
            }
            for day, after, record in (
                ("2000-01-31", "2000-02-01", absent),
                ("2000-02-29", "2000-03-01", available),
            )
        }
        book = feed.Book("M3", (), decisions, {}, (), {}, {}, ())
        result = risk(book)
        self.assertEqual(result["missing_before"], 1)
        self.assertEqual(result["unverified_after"], 2)
        self.assertEqual(result["by_after_status"], {"PASS": 0, "UNKNOWN": 1, "FAIL": 1})
        first, second = [row["after_fixed_risk"] for row in result["rows"]]
        self.assertEqual(first["reason"], "missing_held_history")
        self.assertIsNone(first["var_pp"])
        self.assertEqual(second["var_pp"], "20.00000000")
        self.assertEqual(second["reason"], "fixed_target_check_failed")

    def test_archived_counts_and_limits(self):
        result = study()
        books = result["books"]
        self.assertEqual([x["signals"] for x in books.values()], [25, 25, 25, 25])
        self.assertEqual([x["reduce_only"] for x in books.values()], [7, 7, 19, 18])
        self.assertEqual([x["missing_before"] for x in books.values()], [1, 1, 18, 18])
        self.assertEqual([x["unverified_after"] for x in books.values()], [0, 0, 18, 18])
        cases = [row["result"] for row in result["cases"]]
        self.assertEqual([x["observed_ok"] for x in cases], [True, False, False])
        self.assertEqual(cases[1]["drawdown_relaxation_pp"], "4.92668748")
        self.assertEqual(cases[1]["turnover_relaxation_pp"], "429.08433068")
        self.assertTrue(all(x["adaptive_var"] == "UNKNOWN" for x in cases))
