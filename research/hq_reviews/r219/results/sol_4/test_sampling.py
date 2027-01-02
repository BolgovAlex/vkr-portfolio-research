import json
from itertools import product
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from api import _below_peak, _book, _bounds, _compare, feed, sampling, study


def _independent_count(levels):
    return sum(level < max(levels[:i]) for i, level in enumerate(levels) if i)


class SamplingTests(TestCase):
    def test_bounds_attained_with_and_without_hidden_peak(self):
        for marks, fixed in (
            ((0, 3), (3, 3)),
            ((0, 3), (3, 2)),
            ((0, 3), (2, 4)),
            ((0, 1, 4), (2, 4, 4)),
            ((0, 1, 2), (3, 2, 3)),
        ):
            with self.subTest(marks=marks, fixed=fixed):
                missing = [i for i in range(marks[-1] + 1) if i not in marks]
                fixed_points = dict(zip(marks, fixed))
                counts = []
                for hidden in product(range(1, max(fixed) + 2), repeat=len(missing)):
                    points = fixed_points | dict(zip(missing, hidden))
                    levels = [points[i] for i in range(marks[-1] + 1)]
                    counts.append(_independent_count(levels))
                self.assertEqual(_bounds(marks, _below_peak(fixed)), (min(counts), max(counts)))

    def test_six_month_tail_and_equality(self):
        marks = (0, 12, 18)
        values = [10] * 19
        values[13] = 9
        self.assertEqual(_book(values, marks), {
            "below": 1, "true_at_marks": 0, "sparse_below": 0, "missed_at_marks": 0,
            "hidden_intervals": 1, "lower": 0, "upper": 17,
        })
        values[13] = 11
        self.assertEqual(_book(values, marks), {
            "below": 5, "true_at_marks": 1, "sparse_below": 0, "missed_at_marks": 1,
            "hidden_intervals": 0, "lower": 0, "upper": 17,
        })
        values[18] = 11
        row = _book(values, marks)
        self.assertEqual((row["below"], row["true_at_marks"], row["hidden_intervals"]), (4, 0, 1))

    def test_pair_sign_from_disjoint_or_touching_bounds(self):
        left = {"lower": 2, "upper": 5, "below": 4}
        right = {"lower": 6, "upper": 9, "below": 8}
        self.assertEqual(_compare(left, right), {"below_sign": -1, "bounds_status": "KNOWN"})
        right["lower"] = 5
        self.assertEqual(_compare(left, right), {"below_sign": -1, "bounds_status": "UNKNOWN"})
        tie = {"lower": 5, "upper": 5, "below": 5}
        self.assertEqual(_compare(tie, tie), {"below_sign": 0, "bounds_status": "KNOWN"})

    def test_full_calendar_marks_and_invalid_tail(self):
        case = {
            "id": "STRICT",
            "months": feed.MONTHS,
            "marks": feed.MARKS,
            "net": {book: (0,) * (feed.MONTHS + 1) for book in feed.BOOKS},
        }
        row = sampling(case)
        self.assertEqual((row["status"], row["n"]), ("OK", 270))
        self.assertEqual(len(feed.MARKS), 24)
        self.assertEqual(feed.MARKS[-1] - feed.MARKS[-2], 6)
        self.assertEqual(row["books"]["H"], {
            "below": 0, "true_at_marks": 0, "sparse_below": 0, "missed_at_marks": 0,
            "hidden_intervals": 0, "lower": 0, "upper": 269,
        })
        case["marks"] = feed.MARKS[:-1]
        self.assertEqual(sampling(case)["status"], "STOP")

    def test_published_primary_equality(self):
        path = Path(__file__).parent / "output" / "summary.json"
        report = json.loads(path.read_text(encoding="utf-8"))["result"]
        case = report["cases"]["STRICT"]
        self.assertEqual((case["status"], case["n"]), ("OK", 270))
        self.assertEqual(report["summary"]["below_H_M"], {"H": 198, "M": 198})
        self.assertEqual(case["pairs"]["H-M"], {"below_sign": 0, "bounds_status": "UNKNOWN"})
        for book, sparse, missed in (("H", 12, 4), ("M", 11, 5)):
            self.assertEqual(case["books"][book], {
                "below": 198, "true_at_marks": 16, "sparse_below": sparse,
                "missed_at_marks": missed, "hidden_intervals": 2, "lower": sparse, "upper": 269,
            })

    def test_missing_input_is_unknown(self):
        self.assertEqual(sampling({})["status"], "UNKNOWN")
        with patch.object(feed, "cases", side_effect=ValueError("STOP нет локального входа R219_DATA")):
            result = study()
        self.assertEqual(result["cases"]["STRICT"]["status"], "UNKNOWN")
