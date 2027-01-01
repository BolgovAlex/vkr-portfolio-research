import sys
import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import path


DATES = (
    "2017-03-31", "2017-04-03", "2017-04-04",
    "2017-04-05", "2017-04-06", "2017-04-07",
)


def example(capitals):
    return {
        "nav": {day: Decimal(capital) if capital is not None else None
                for day, capital in zip(DATES, capitals, strict=True)},
        "signals": [
            {"signal": DATES[k - 1], "execution": DATES[k], "fills": {}}
            for k in (1, 3, 5)
        ],
    }


class PathTests(unittest.TestCase):
    def test_calendar_execution_even_without_fills_and_cancelled_moves(self):
        left = example((100, 200, 400, 200, 100, 100))
        right = example((100,) * len(DATES))
        before = deepcopy((left, right))
        result = path(left, right)
        self.assertEqual((left, right), before)
        self.assertEqual(result["status"], "PASS")
        one = Decimal(2).ln() * 10000
        self.assertAlmostEqual(result["initial_bp"], one)
        self.assertAlmostEqual(result["total_bp"], -one)
        self.assertAlmostEqual(result["execution_bp"], -one)
        self.assertEqual(result["other_bp"], 0)
        self.assertEqual(result["end_bp"], 0)
        self.assertEqual(result["end_gap_usd"], 0)
        self.assertAlmostEqual(result["daily_abs_bp"], 3 * one)
        self.assertAlmostEqual(result["monthly_abs_bp"], one)
        self.assertAlmostEqual(result["daily_cancellation"], Decimal(2) / 3)
        self.assertEqual(result["monthly_cancellation"], 0)
        self.assertEqual([x["date"] for x in result["daily"] if x["execution"]], [DATES[3], DATES[5]])
        self.assertEqual(result["daily_extremes"]["high"]["date"], DATES[2])
        self.assertEqual(result["monthly_extremes"]["low"]["end"], DATES[5])

    def test_peak_first_reciprocal_tie_and_lag_ends_on_equality(self):
        left = example((100, 200, 50, 50, 100, 50))
        right = example((100,) * len(DATES))
        result = path(left, right)
        self.assertEqual(result["peak_date"], DATES[1])
        self.assertGreater(result["peak_bp"], 0)
        self.assertEqual(result["longest_lag"], {
            "days": 2, "start": DATES[2], "end": DATES[3], "continues_at_end": False,
        })

    def test_zero_gross_has_no_cancellation_ratio(self):
        left = example((100,) * len(DATES))
        result = path(left, left)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual((result["daily_abs_bp"], result["monthly_abs_bp"]), (0, 0))
        self.assertIsNone(result["daily_cancellation"])
        self.assertIsNone(result["monthly_cancellation"])
        self.assertEqual(result["peak_date"], DATES[0])

    def test_missing_daily_mark_keeps_interval_endpoints(self):
        left = example((100, 200, None, 200, 100, 100))
        right = example((100,) * len(DATES))
        result = path(left, right)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIsNone(result["daily_abs_bp"])
        self.assertIsNone(result["peak_date"])
        self.assertEqual(result["rows"][0]["net_bp"], 0)
        self.assertEqual(result["monthly_cancellation"], 0)

    def test_stops_on_conflicting_calendar_or_invalid_mark(self):
        left = example((100,) * len(DATES))
        right = deepcopy(left)
        right["signals"][1]["execution"] = DATES[4]
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            path(left, right)
        right = deepcopy(left)
        right["nav"][DATES[0]] = Decimal("sNaN")
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            path(left, right)


if __name__ == "__main__":
    unittest.main()
