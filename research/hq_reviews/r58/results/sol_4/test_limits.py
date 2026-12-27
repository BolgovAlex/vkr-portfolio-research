import unittest
from fractions import Fraction

from adapter import MarketIssue
from limits import limit_tables

SIGNAL = "2019-12-31"
EXECUTION = "2020-01-02"
NEXT_DAY = "2020-01-03"


def mark(price):
    return {
        "mark_usd": price, "nominal_mark_admitted": "1", "admission": "CONDITIONAL",
        "mark_status": "conditional_nominal_close", "strict_status": "UNKNOWN",
        "source_symbol": "TEST",
    }


def close(price):
    return {
        "source_rows": "1", "source_status": "conditional_nominal_vendor_close",
        "source_close_usd": price, "share_factor_from_anchor": "1.0", "cash_failure": "false",
        "basis_failure": "false", "unit": "USD", "unit_evidence": "nominal_close_candidate_usd",
        "admissible": "OK", "admissible_close_usd": price, "reason": "",
    }


def run_limits(issue_data):
    ids = list(issue_data)
    universe = {(SIGNAL, issue): {"active": "1" if case[0] else "0"} for issue, case in issue_data.items()}
    marks, closes, executions = {}, {}, {}
    for issue, (_, signal, valuation, execution) in issue_data.items():
        key = SIGNAL, EXECUTION, issue
        if signal is not None:
            marks[SIGNAL, issue] = mark(signal)
        if valuation is not None:
            closes[key] = close(valuation)
        if execution is not None:
            executions[key] = close(execution)
        closes[SIGNAL, NEXT_DAY, issue] = close("1.00")
    return limit_tables({SIGNAL: ([EXECUTION, NEXT_DAY], ids)}, universe, marks, closes, executions)


class LimitTests(unittest.TestCase):
    def test_limit_rounding_and_equality_on_both_sides(self):
        rows = run_limits({
            "X": (True, "1.01", "1.06", "1.06"),
            "Y": (True, "1.01", "0.96", "0.96"),
        })["limits.csv"]
        self.assertEqual(len(rows), 2)
        buy, sell = rows
        self.assertEqual((buy["buy_limit_cents"], sell["sell_limit_cents"]), (106, 96))
        self.assertEqual((buy["buy_margin_cents"], sell["sell_margin_cents"]), (0, 0))
        self.assertEqual((buy["buy_status"], sell["sell_status"]), ("PASS", "PASS"))

    def test_unavailable_execution_preserves_quote_gap_and_has_no_limit_outcome(self):
        tables = run_limits({
            "X": (True, "1.01", "1.07", "1.07"),
            "Y": (False, "1.01", "0.95", "0.95"),
            "Z": (False, "1.01", "1.10", None),
        })
        detail = {row["security_id"]: row for row in tables["limits.csv"]}
        missing = detail["Z"]
        self.assertEqual(missing["execution"], EXECUTION)
        self.assertEqual(missing["gap_cents"], 9)
        self.assertEqual(missing["gap_bp"], Fraction(90_000, 101))
        self.assertEqual((missing["buy_status"], missing["sell_status"]), ("UNKNOWN", "UNKNOWN"))
        self.assertTrue(missing["execution_issue"])
        all_year, old = (tables["limits_summary.csv"][i] for i in (-3, -1))
        self.assertEqual(all_year["limit_coverage"], Fraction(2, 3))
        self.assertEqual(all_year["buy_limit_fail_share"], Fraction(1, 2))
        self.assertEqual(all_year["sell_limit_fail_share"], Fraction(1, 2))
        self.assertEqual(all_year["gap_known"], 3)
        self.assertEqual(old["sell_limit_fail_share"], 1)

    def test_missing_mark_and_empty_cohort_keep_denominator_unknown(self):
        tables = run_limits({"X": (True, None, "1.06", "1.06")})
        row = tables["limits.csv"][0]
        self.assertEqual(row["close_cents"], 106)
        self.assertIsNone(row["buy_limit_cents"])
        self.assertEqual(row["status"], "UNKNOWN")
        all_year, old = (tables["limits_summary.csv"][i] for i in (-3, -1))
        self.assertEqual((all_year["keys"], all_year["limit_known"]), (1, 0))
        self.assertIsNone(all_year["buy_limit_fail_share"])
        self.assertIsNone(old["limit_coverage"])
        self.assertEqual(old["keys"], 0)

    def test_valuation_and_execution_prices_must_agree(self):
        with self.assertRaises(MarketIssue) as context:
            run_limits({"X": (True, "1.01", "1.02", "1.03")})
        self.assertEqual(context.exception.status, "STOP")
        self.assertEqual(context.exception.key, f"{SIGNAL}/{EXECUTION}/X")


if __name__ == "__main__":
    unittest.main()
