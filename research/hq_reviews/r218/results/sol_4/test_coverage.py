import json
from math import gcd
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from api import MONTHS, coverage, feed, study


def _example(name):
    n, copies = feed.SCHEMES[name]
    base = [10**30 + i for i in range(feed.WINDOWS)]
    offsets = {"H": feed.TOL + 1, "B": -feed.TOL, "M": 0, "E": 0}
    return {
        "id": name,
        "n": n,
        "copies": copies,
        "sets": feed.design(name),
        "ready": [feed.WIDTH - 1] + [feed.WIDTH] * (feed.WINDOWS - 1),
        "books": {
            book: {"log": [value + offset for value in base]}
            for book, offset in offsets.items()
        },
    }


class CoverageTests(TestCase):
    def test_calendar_bound_and_exact_month_counts(self):
        size, slack = divmod(MONTHS, feed.WIDTH)
        self.assertEqual((size, slack), (22, 6))
        self.assertEqual(feed.WINDOWS - size * (slack + 1), 105)
        self.assertEqual(feed.WINDOWS // gcd(feed.WINDOWS, feed.SIZE), 37)
        expected = {
            "EVEN": (37, 777, 9324, 3, 36),
            "RUN": (259, 5439, 65268, 21, 252),
        }
        for name, (n, windows, months, copies, peak) in expected.items():
            with self.subTest(scheme=name):
                row = coverage(_example(name))
                self.assertEqual((row["status"], row["n"]), ("OK", n))
                self.assertEqual(row["calendar"], {
                    "window_total": windows, "month_total": months,
                    "window_min": copies, "window_max": copies,
                    "month_min": copies, "month_max": peak,
                })
                self.assertEqual(
                    row["full_ready_counts"],
                    {str(i): {20: copies, 21: n - copies}.get(i, 0) for i in range(22)},
                )

    def test_run_wrap_stays_inside_history(self):
        case = _example("RUN")
        wrapped = case["sets"][-1]
        covered = {month for start in wrapped for month in range(start, start + feed.WIDTH)}
        self.assertEqual(len(covered), 252)
        self.assertGreaterEqual(min(covered), 0)
        self.assertEqual(max(covered), MONTHS - 1)

        first = wrapped[0]
        bad = (first, first + feed.WIDTH - 1, *wrapped[2:])
        case["sets"] = (*case["sets"][:-1], bad)
        self.assertEqual(coverage(case)["status"], "STOP")

    def test_signed_means_at_exact_tolerance(self):
        with patch.object(feed, "cases", return_value=[_example(name) for name in feed.SCHEMES]):
            report = study()
        for case in report["cases"].values():
            self.assertEqual(case["pairs"]["H-M"], {"mean_sign": 1, "pooled_sign": 1})
            self.assertEqual(case["pairs"]["B-M"], {"mean_sign": 0, "pooled_sign": 0})
        self.assertEqual(report["panel"]["rows"][:2], [
            ["B-M", "0", "0", "0", "0"], ["H-M", "+", "+", "+", "+"],
        ])

    def test_month_weights_can_reverse_the_sign(self):
        differences = (600, -900, 600)
        windows = [sum(differences[i:i + 2]) for i in range(2)]
        counts = (1, 2, 1)
        self.assertEqual(sum(windows), sum(d * count for d, count in zip(differences, counts)))
        self.assertEqual(feed.sign(2 * sum(differences), 3), 1)
        self.assertEqual(feed.sign(sum(windows), 2), -1)

    def test_published_signs_and_readiness(self):
        path = Path(__file__).parent / "output" / "summary.json"
        report = json.loads(path.read_text(encoding="utf-8"))["result"]
        self.assertEqual(report["summary"]["minimum_sets_with_equal_coverage"], 37)
        for name, readiness in {"EVEN": {14: 27, 15: 10}, "RUN": {14: 189, 15: 70}}.items():
            case = report["cases"][name]
            self.assertEqual(case["full_ready_counts"], {
                str(years): readiness.get(years, 0) for years in range(22)
            })
            for pair, sign in {"B-M": -1, "H-M": 1}.items():
                self.assertEqual(case["pairs"][pair], {"mean_sign": sign, "pooled_sign": sign})

    def test_missing_series_and_input_are_unknown(self):
        case = _example("EVEN")
        del case["books"]["B"]["log"]
        self.assertEqual(coverage(case)["status"], "UNKNOWN")
        with patch.object(feed, "cases", side_effect=ValueError("STOP нет локального R217_DATA")):
            report = study()
        self.assertTrue(all(case["status"] == "UNKNOWN" for case in report["cases"].values()))
