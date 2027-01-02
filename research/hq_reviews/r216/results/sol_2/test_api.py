import unittest
from copy import deepcopy
from fractions import Fraction

from api import _comparison, _distribution, calendar, feed


class CalendarTest(unittest.TestCase):
    def test_comparison_uses_own_annual_opening_and_relative_shift(self):
        year = {
            "start": "2019-12-31", "end": "2020-12-31", "scope": "FLAT",
            "books": {
                name: {"open": opened, "close": closed, "ready": 12, "substitutions": 0}
                for name, opened, closed in (("B", "50", "75"), ("H", "110", "132"), ("M", "100", "120"))
            },
        }
        factors = {pair: feed.factor(year, pair) for pair in feed.PAIRS}
        snapshot = {pair: {"status": "OK", "ratio": "6/5"} for pair in feed.PAIRS}
        result = _comparison(year, factors, snapshot)
        b_m = result["pairs"]["B-M"]
        self.assertEqual(b_m["r133"]["ratio"], "5/4")
        self.assertEqual(b_m["r133"]["excess_bp"], "2500")
        self.assertEqual(b_m["r67_minus_r133_bp"], "-500")
        self.assertEqual(b_m["relative_shift_r67_to_r133_bp"], "1250/3")
        self.assertEqual(b_m["closing_only"]["ratio"], "5/8")
        self.assertEqual(b_m["closing_only"]["minus_normalized_bp"], "-6250")
        self.assertTrue(b_m["closing_only"]["sign_changed"])
        self.assertEqual(result["pairs"]["H-M"]["r133"]["sign"], 0)

    def test_threshold_equality_and_tied_position(self):
        history = (("1997", Fraction(0)), ("1998", Fraction(50)),
                   ("1999", Fraction(100)), ("2000", Fraction(-100)))
        result = _distribution(history, Fraction(50))
        self.assertEqual((result["positive"], result["zero"], result["negative"]), (2, 1, 1))
        self.assertEqual(result["above_50_bp"], 1)
        self.assertEqual(result["share_above_50_bp"], "1/4")
        self.assertEqual(result["median_bp"], "25")
        self.assertEqual(result["position_2020"]["rank_from_top"], {"low": 2, "high": 3})
        self.assertEqual(_distribution((), Fraction(0))["status"], "UNKNOWN")

    def test_final_source_has_two_distinct_dates_and_two_sign_reversals(self):
        source = next(c for c in feed.cases() if c["id"] == feed.FINAL)
        original = deepcopy(source)
        result = calendar(source)
        self.assertEqual(source, original)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["end"], "2020-12-30")
        self.assertEqual(result["phase"], "PLAN_CLOSE_3")
        self.assertEqual(Fraction(result["pairs"]["B-M"]["delta_usd"]), Fraction("4088.865711"))
        history = result["history"]
        comparison = history["comparison_2020"]
        self.assertEqual(comparison["end"], "2020-12-31")
        self.assertEqual(comparison["scope"], "FLAT")
        b_m = comparison["pairs"]["B-M"]
        self.assertTrue(Fraction("261.7") < Fraction(b_m["r133"]["excess_bp"]) < Fraction("261.8"))
        self.assertTrue(b_m["same_sign"])
        self.assertEqual([pair for pair, row in comparison["pairs"].items() if row["closing_only"]["sign_changed"]],
                         ["B-M", "B-H"])
        base = history["reference"]["pairs"]["B-M"]
        self.assertEqual((base["all_years"]["n_years"], base["full_ready"]["n_years"]), (22, 15))
        self.assertEqual(base["cumulative"]["sign"], -1)

    def test_zero_annual_base_stops_calendar_and_keeps_snapshot(self):
        source = deepcopy(next(c for c in feed.cases() if c["id"] == feed.FINAL))
        source["history"]["2020"]["books"]["B"]["open"] = "0"
        result = calendar(source)
        self.assertEqual(result["history"]["status"], "STOP")
        self.assertEqual(result["pairs"]["B-M"]["status"], "OK")

    def test_missing_annual_base_keeps_snapshot(self):
        source = deepcopy(next(c for c in feed.cases() if c["id"] == feed.FINAL))
        del source["history"]["2020"]
        result = calendar(source)
        self.assertEqual(result["history"]["status"], "UNKNOWN")
        self.assertEqual(result["pairs"]["B-M"]["status"], "OK")

    def test_phase_and_no_invented_last_day(self):
        source = next(c for c in feed.cases() if c["id"] == feed.CUT)
        self.assertEqual(calendar(source)["phase"], "MODEL")
        self.assertNotIn("history", calendar(source))
        self.assertEqual(calendar(dict(source, phase="PLAN_CLOSE_3"))["status"], "STOP")
        self.assertEqual(calendar(dict(source, id="2020-12-31"))["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
