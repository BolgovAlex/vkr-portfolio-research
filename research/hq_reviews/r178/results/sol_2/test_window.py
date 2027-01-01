from dataclasses import replace
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r178 import feed
from r178.results.sol_2.api import _five_years, study, window


def synthetic_years(first_ratio=Q(1)):
    result = []
    left_capital, right_capital = Q(100), Q(200)
    for year in range(2030, 2036):
        growth = first_ratio if year == 2030 else Q(1)
        start, end = f"{year - 1}-12-31", f"{year}-12-31"
        left = feed.Leg("H", start, end, 12, left_capital, left_capital * 2 * growth,
                        12, 12, 0, Q(0), Q(0), "STRICT")
        right = feed.Leg("M", start, end, 12, right_capital, right_capital * 2,
                         12, 12, 0, Q(0), Q(0), "STRICT")
        result.append(feed.Period(left, right))
        left_capital, right_capital = left.closing, right.closing
    return tuple(result)


class WindowTests(unittest.TestCase):
    def test_requested_window_uses_published_incoming_capitals(self):
        series = feed.series("H-M", 270)
        original = tuple(series)
        value = window(series, 2003, 2007)
        first = next(p for p in series if p.year == 2003)
        last = next(p for p in series if p.year == 2007)
        self.assertEqual(value["months"], 60)
        self.assertEqual((value["start"], value["end"]), (first.left.start, last.left.end))
        for key in ("left", "right"):
            self.assertEqual(Q(value[key]["opening_usd"]), getattr(first, key).opening)
            self.assertEqual(Q(value[key]["closing_usd"]), getattr(last, key).closing)
            self.assertNotEqual(Q(value[key]["opening_usd"]), Q(100000))
        exact = (last.left.closing * first.right.opening) / (first.left.opening * last.right.closing)
        self.assertEqual(Q(*value["ratio"]), exact)
        self.assertEqual(value["bp"], "-201.95464741")
        self.assertEqual(value["mean_bp"], feed.log_bp(exact, 60))
        self.assertEqual([r["year"] for r in value["rows"]], list(range(2003, 2008)))
        self.assertEqual(series, original)

    def test_half_year_and_missing_2019(self):
        main = feed.series("H-M", 270)
        with self.assertRaises(ValueError):
            window(feed.series("H-M", 264), 2018, 2019)
        half = window(main, 2019, 2019)
        self.assertEqual((half["months"], half["start"], half["end"], half["phase"]),
                         (6, "2018-12-31", "2019-06-28", "STRICT"))
        for key in ("left", "right"):
            expected = getattr(main[-1], key).factor ** 2 - 1
            self.assertLess(abs(Q(half[key]["cagr"]) - expected), Q(1, 10**57))
        full = window(feed.series("H-M", 300), 2019, 2019)
        self.assertEqual((full["months"], full["phase"]), (12, "FLAT"))
        self.assertEqual(full["start"], half["start"])
        self.assertNotEqual(full["end"], half["end"])

    def test_calendar_rejects_gap_duplicate_and_discontinuous_capital(self):
        periods = synthetic_years()
        for damaged in (periods[:2] + periods[3:], periods[:2] + periods[1:]):
            with self.assertRaises(ValueError):
                window(damaged, 2030, 2035)
        broken = replace(periods[1], left=replace(periods[1].left, opening=Q(1)))
        with self.assertRaisesRegex(ValueError, "переноса"):
            window((periods[0], broken, *periods[2:]), 2030, 2035)
        with self.assertRaises(ValueError):
            window(periods, 2032, 2031)

    def test_exact_tie_and_positive_window_below_display_precision(self):
        neutral = synthetic_years()
        flat_year = window(neutral, 2030, 2030)
        self.assertEqual((flat_year["ratio"], flat_year["bp"]), ((1, 1), "0.00000000"))
        self.assertEqual(Q(flat_year["left"]["cagr"]), 1)
        self.assertEqual(Q(flat_year["right"]["cagr"]), 1)
        all_tied = _five_years(neutral)
        self.assertEqual((all_tied["positive"], all_tied["zero"], all_tied["negative"]), (0, 2, 0))
        self.assertEqual(all_tied["best"], all_tied["worst"])
        self.assertEqual(all_tied["best"]["first"], 2030)

        slightly_positive = _five_years(synthetic_years(1 + Q(1, 10**18)))
        self.assertEqual((slightly_positive["positive"], slightly_positive["zero"]), (1, 1))
        self.assertEqual(slightly_positive["best"]["bp"], "0.00000000")
        self.assertGreater(Q(*slightly_positive["best"]["ratio"]), 1)
        self.assertEqual(slightly_positive["worst"]["first"], 2031)

    def test_all_pairs_and_rolling_horizons(self):
        r = study()
        keys = [(pair, n) for n in feed.HORIZONS for pair in feed.PAIRS]
        self.assertEqual([(x["pair"], x["horizon"]) for x in r["cases"]], keys)
        self.assertEqual([(x["pair"], x["horizon"]) for x in r["five_years"]], keys)
        summaries = {(x["pair"], x["horizon"]): x["result"] for x in r["five_years"]}
        for pair in feed.PAIRS:
            self.assertEqual(summaries[pair, 270], summaries[pair, 264])
            self.assertEqual(summaries[pair, 270]["windows"], 18)
            self.assertEqual(summaries[pair, 300]["windows"], 21)
            self.assertEqual(summaries[pair, 300]["phase"], "FLAT")
        main = summaries["H-M", 270]
        self.assertEqual((main["positive"], main["zero"], main["negative"]), (12, 0, 6))
        self.assertEqual(main["shares"], {"positive": (2, 3), "zero": (0, 1), "negative": (1, 3)})
        self.assertEqual((main["best"]["first"], main["best"]["last"], main["best"]["bp"]),
                         (2009, 2013, "514.51675177"))
