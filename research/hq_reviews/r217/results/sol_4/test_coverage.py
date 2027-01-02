import json
from collections import Counter
from itertools import combinations, pairwise
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from api import _coverage, _gap_counts, _multiplicities, coverage, feed, study


def _example():
    width = 3
    months = 8
    ready = [1, 1, 1, 0, 1, 1, 1, 0]
    change = [401, 0, 0, 0, 0, 0, 0, -201]
    windows = range(months - width + 1)
    case = {
        "ready": [sum(ready[i:i + width]) for i in windows],
        "books": {name: {"log": [0 for i in windows]} for name in feed.BOOKS},
    }
    case["books"]["B"]["log"] = [sum(change[i:i + width]) for i in windows]
    return case


class CoverageTests(TestCase):
    def test_strict_calendar_counts(self):
        windows, transitions = _multiplicities(feed.MONTHS, feed.WIDTH)
        self.assertEqual(feed.N, 376_740)
        self.assertEqual((sum(windows), sum(transitions)), (8_288_280, 99_459_360))
        self.assertEqual((min(windows), max(windows), windows.count(0)), (0, 296_010, 105))
        self.assertEqual((min(transitions), max(transitions)), (296_010, 376_740))
        self.assertEqual(
            _gap_counts(feed.SIZE, feed.SLACK),
            {1: 23, 2: 1265, 3: 17710, 4: 88550, 5: 168245, 6: 100947},
        )

    def test_formula_against_all_small_selections(self):
        for months, width in ((4, 1), (6, 3), (8, 3), (5, 4)):
            with self.subTest(months=months, width=width):
                size, slack = divmod(months, width)
                starts = range(months - width + 1)
                windows = Counter()
                transitions = Counter()
                groups = Counter()
                for selected in combinations(starts, size):
                    if any(b - a < width for a, b in pairwise(selected)):
                        continue
                    covered = {t for i in selected for t in range(i, i + width)}
                    windows.update(selected)
                    transitions.update(covered)
                    groups[sum(t not in covered and t - 1 in covered for t in range(1, months))
                           + int(0 not in covered)] += 1
                self.assertEqual(
                    _multiplicities(months, width),
                    ([windows[i] for i in starts], [transitions[t] for t in range(months)]),
                )
                self.assertEqual(_gap_counts(size, slack), groups)

    def test_gap_and_edge_signs_with_equality(self):
        row = _coverage(_example(), 8, 3, (0, 3))
        self.assertEqual((row["status"], row["n"]), ("OK", 6))
        self.assertEqual(row["edge_counts"], {"both": 1, "first_only": 2, "last_only": 2, "neither": 1})
        self.assertEqual(row["full_ready_counts"], {"0": 2, "1": 3, "2": 1})
        pair = row["pairs"]["B-M"]
        self.assertEqual(pair["net"], {"negative": 2, "zero": 2, "positive": 2})
        self.assertEqual(
            pair["by_gaps"],
            {str(gaps): {"negative": 1, "zero": 1, "positive": 1} for gaps in (1, 2)},
        )
        self.assertEqual(pair["signs"], {"all_windows": 0, "weighted_windows": 0, "calendar": 1})
        self.assertEqual(pair["by_edges"], {"both": 0, "first_only": 1, "last_only": -1, "neither": 0})

    def test_published_primary_counts(self):
        output = Path(__file__).parent / "output" / "summary.json"
        report = json.loads(output.read_text(encoding="utf-8"))["result"]
        case = report["cases"]["STRICT"]
        self.assertEqual((case["status"], case["n"]), ("OK", 376_740))
        expected = {
            "B-M": {"negative": 376_740, "zero": 0, "positive": 0},
            "H-M": {"negative": 27, "zero": 0, "positive": 376_713},
        }
        self.assertEqual(report["summary"]["primary_sign_counts"], expected)
        for pair, totals in expected.items():
            row = case["pairs"][pair]
            self.assertEqual(row["net"], totals)
            self.assertEqual(
                {sign: sum(group[sign] for group in row["by_gaps"].values()) for sign in totals},
                totals,
            )

    def test_unknown_and_overlapping_selection(self):
        self.assertEqual(coverage({})["status"], "UNKNOWN")
        with patch.object(feed, "cases", side_effect=ValueError("STOP нет локального R217_DATA")):
            self.assertEqual(study()["cases"]["STRICT"]["status"], "UNKNOWN")
        with patch.object(feed, "selections", return_value=[(0, 1)]):
            row = _coverage(_example(), 8, 3, (0, 3))
        self.assertEqual(row, {"status": "STOP", "n": None, "reason": "OVERLAPPING_WINDOWS"})
