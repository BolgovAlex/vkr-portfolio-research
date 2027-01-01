from itertools import combinations
from math import log, prod
import unittest
from unittest.mock import patch

import numpy as np

from api import CALENDAR, METRICS, MODES, drawdown, feed, paths, worst
from release import Support, public_result
from run import _hm, calculate, section


def product_dd(factors):
    nav = peak = 1.0
    dd = 0.0
    for factor in factors:
        nav *= factor
        peak = max(peak, nav)
        dd = max(dd, 1 - nav / peak)
    return dd


def synthetic_panel():
    returns = {"H": (0.8, 1.3, 1.05, 0.93), "M": (1.03, 0.83, 1.35, 1.03)}
    costs = {"H": (0.90, 0.99, 0.97, 0.99), "M": (0.99, 0.92, 0.99, 0.99)}
    rows = []
    for i, (day, end) in enumerate(CALENDAR):
        books = {}
        for book in feed.BOOKS:
            source = "M" if book == "M" else "H"
            g, hot = (returns[source][i], costs[source][i]) if i < 4 else (1.0, 1.0)
            points = {}
            for f, s in MODES:
                base = 0.99 if f == 10 and i < 4 else 1.0
                points[f, 0] = {"A": base, "z": 0.0}
                points[f, s] = {"A": base * hot, "z": log(hot)}
            books[book] = {"G": g, "points": points}
        rows.append({"day": day, "end": end, "books": books})
    return rows, returns, costs


class TestPaths(unittest.TestCase):
    def test_exact_worst_against_all_calendars(self):
        for base, hot in (
            ((0.8, 1.4, 0.9, 0.91), (0.72, 0.91, 0.89, 0.86)),
            ((1.1, 1.3, 1.05, 1.02), (1.04, 1.2, 1.01, 1.001)),
            ((1, 1, 1, 1), (0.96, 0.96, 0.96, 0.96)),
        ):
            a, b = tuple(map(log, base)), tuple(map(log, hot))
            for k in range(len(base) + 1):
                def chosen(dd_dates):
                    return tuple(hot[i] if i in dd_dates else v for i, v in enumerate(base))

                expected = max(product_dd(chosen(dates))
                               for size in range(k + 1)
                               for dates in combinations(range(len(base)), size))
                depth, witness = worst(a, b, k)
                self.assertLessEqual(len(witness), k)
                self.assertAlmostEqual(1 - np.exp(depth), expected, places=14)
                self.assertAlmostEqual(product_dd(chosen(witness)), expected, places=14)

    def test_initial_peak_and_no_fall(self):
        self.assertEqual(drawdown((log(0.8), log(1.3))), (log(0.8), 0, 1))
        self.assertEqual(worst((0.2, 0.1), (0.1, 0.01), 2), (0.0, ()))
        self.assertEqual(worst((0.0, 0.0), (-0.1, -0.1), 1), (-0.1, (0,)))

    def test_two_tariffs_and_single_calendar(self):
        rows, returns, costs = synthetic_panel()
        result = paths(iter(rows))
        self.assertEqual(set(result), {"3/10", "10/10"})
        self.assertAlmostEqual(result["3/10"]["M"]["dd_low"], 0.17)
        self.assertAlmostEqual(result["3/10"]["M"]["dd_worst"], 1 - 0.83 * 0.92)
        for f, s in MODES:
            books = result[f"{f}/{s}"]
            self.assertEqual(set(books), set("HBME"))
            for book, values in books.items():
                self.assertEqual(set(values), set(METRICS))
                source = "M" if book == "M" else "H"
                each = 0.99 if f == 10 else 1.0
                baseline = tuple(each * g for g in returns[source])
                # Для всех книг общий минимум H/M использует индексы 0 и 2
                common = tuple(g * costs[source][i] if i in (0, 2) else g
                               for i, g in enumerate(baseline))
                self.assertAlmostEqual(values["nav_base"], 100000 * prod(baseline), places=8)
                self.assertAlmostEqual(values["nav_low"], 100000 * prod(common), places=8)
                self.assertAlmostEqual(values["dd_base"], product_dd(baseline))
                self.assertAlmostEqual(values["dd_low"], product_dd(common))

    def test_calendar_gap_is_stop(self):
        rows, _, _ = synthetic_panel()
        with self.assertRaises(ValueError):
            paths(rows[:-1])
        with patch("run.feed.panel", return_value=rows[:-1]):
            released = calculate("TEST")
        self.assertEqual(released["status"], "STOP")
        self.assertTrue(all(v is None for mode in released["result"].values()
                            for book in mode.values() for v in book.values()))
        self.assertIn("UNKNOWN", section(released))


class TestRelease(unittest.TestCase):
    def test_linked_capitals_are_hidden_only_in_10_10_public_result(self):
        raw = {
            f"{f}/{s}": {
                b: {"nav_base": 100000 + 1000 * i, "nav_low": 10000 * f + 999 * i,
                    "dd_base": 0.2, "dd_low": 0.21, "dd_worst": 0.25}
                for i, b in enumerate(feed.BOOKS)
            }
            for f, s in MODES
        }
        traces = {
            mode: {b: {m: (0.01,) * 6 for m in METRICS} for b in feed.BOOKS}
            for mode in raw
        }
        blocked = (0.02,) * 6
        traces["10/10"]["E"]["nav_base"] = blocked
        with patch("release._r132"), patch("release.Support") as support:
            support.return_value.admit.side_effect = lambda vector: vector != blocked
            result = public_result(range(6), raw, traces)

        self.assertEqual(result["3/10"], raw["3/10"])
        self.assertGreater(raw["10/10"]["E"]["nav_base"], 0)
        self.assertIsNone(result["10/10"]["E"]["nav_base"])
        for book in feed.BOOKS:
            self.assertGreater(raw["10/10"][book]["nav_low"], 0)
            self.assertIsNone(result["10/10"][book]["nav_low"])
            self.assertEqual(result["10/10"][book]["dd_low"], 0.21)
        hm = _hm(result, raw, 6)
        self.assertIsNotNone(hm["3/10"]["low"]["relative_year_pct"])
        self.assertIsNone(hm["10/10"]["low"]["relative_year_pct"])
        self.assertEqual(hm["10/10"]["low"]["nav_order"], "UNKNOWN")
        self.assertEqual(hm["10/10"]["low"]["limit_5pp"], "PASS")
        report = section({"status": "UNKNOWN", "result": result, "hm": hm})
        published = [line.split("|")[4].strip() for line in report.splitlines()
                     if line.startswith("| 10 | ") and line.split("|")[2].strip() in feed.BOOKS]
        self.assertEqual(published, ["UNKNOWN"] * 4)

    def test_rare_combination_and_suppressed_differences(self):
        a = np.repeat(0.02, 16)
        b = np.linspace(-0.04, 0.06, len(a))
        rare = np.array([0.002] * 4 + [0.0] * 12)
        guard = Support(len(a))
        guard.anchor(a)
        self.assertTrue(guard.admit(b))
        self.assertFalse(guard.admit(a + rare))
        self.assertFalse(guard.admit(a + 2 * b + rare))
        self.assertTrue(guard.admit(a + 2 * b))
        h = {"nav_base": None, "nav_low": 102000, "dd_base": 0.40, "dd_low": None}
        m = {"nav_base": 100000, "nav_low": 101000, "dd_base": 0.35, "dd_low": 0.2}
        raw = {"3/10": {"H": {"dd_base": 0.40, "dd_low": 0.251},
                        "M": {"dd_base": 0.35, "dd_low": 0.20}}}
        report = _hm({"3/10": {"H": h, "M": m}}, raw, 270)["3/10"]
        self.assertEqual(report["base"]["nav_order"], "UNKNOWN")
        self.assertEqual(report["low"]["limit_5pp"], "FAIL")
        self.assertIsNone(report["low"]["dd_gap_pp"])
        self.assertEqual(report["base"]["limit_5pp"], "PASS")


if __name__ == "__main__":
    unittest.main()
