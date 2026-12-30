import csv
import importlib.util
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from analysis import DECISION, OUTCOME, analyze, cause, endpoint_candidate, load_months
from api import checked_cell, split
from run import CYCLE, run


def _row(price, ret, q, n):
    return {"end_price": price, "end_ret": ret, "q": str(q), "n": str(n)}


def _read(name):
    with (ROOT / CYCLE / "shared" / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


class CodeTests(unittest.TestCase):
    def test_api_import_and_weighted_partition(self):
        spec = importlib.util.spec_from_file_location("r119_split_test", HERE / "api.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sample = [
            _row("positive", "numeric", 1, 5), _row("quote", "numeric", 1, 2),
            _row("absent", "absent", 0, 4), _row("positive", "numeric", 0, 3),
            _row("blank", "letter", 0, 1),
        ]
        self.assertEqual(module.split(sample), {
            "total": 15, "q_inside": 5, "q_end": 2, "residual": 8, "absent": 4,
        })
        self.assertEqual(module.split([]), dict.fromkeys(("total", "q_inside", "q_end", "residual", "absent"), 0))

    def test_impossible_codes_and_weights_fail_closed(self):
        failures = [
            _row("zero", "numeric", 1, 3), _row("blank", "numeric", 1, 3),
            _row("quote", "blank", 1, 3), _row("positive", "letter", 1, 3),
            _row("positive", "special", 1, 3), _row("positive", "absent", 0, 3),
            _row("absent", "numeric", 0, 3), _row("quote", "numeric", 2, 3),
            _row("quote", "numeric", 0, 0), _row("quote", "numeric", 0, -3),
            _row("quote", "numeric", 0, "0.5"), _row("quote", "0", 0, 3),
            _row("quote", "numeric", 0, 3) | {"q": True}, {},
        ]
        for row in failures:
            with self.subTest(row=row), self.assertRaises(ValueError):
                split([row])

    def test_endpoint_upper_and_numeric_ret_zero_are_not_missing(self):
        checks = (
            ("quote", "numeric", 1, True), ("quote", "numeric", 0, False),
            ("blank", "numeric", 0, True), ("zero", "numeric", 0, True),
            ("zero", "blank", 0, False), ("blank", "letter", 0, False),
            ("absent", "absent", 0, False), ("positive", "numeric", 0, False),
        )
        for price, ret, q, expected in checks:
            with self.subTest(price=price, ret=ret, q=q):
                key, number = checked_cell(_row(price, ret, q, 1))
                self.assertEqual(number, 1)
                self.assertIs(endpoint_candidate(key), expected)
        self.assertEqual(cause(("positive", "numeric", False)), "INTERIOR_BREAK_UNRESOLVED")
        self.assertEqual(cause(("positive", "special", False)), "POSITIVE_END_NONNUMERIC_RET")
        self.assertEqual(cause(("quote", "numeric", False)), "END_QUOTE_OTHER_BREAK")


class PublishedCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = analyze(ROOT / CYCLE / "shared")
        cls.windows = {(row["years"], row["measure"]): row for row in cls.data["windows"]}

    def test_actual_split_on_selected_training_rows(self):
        rows = [r for r in _read("gaps") if "1991-12" <= r["month"] <= "2021-10" and r["band"] in ("9", "60")]
        self.assertEqual(split(rows), {
            "total": 12739, "q_inside": 5371, "q_end": 385, "residual": 6983, "absent": 6134,
        })

    def test_separate_candidate_and_incomplete_denominators(self):
        main = self.windows[25, "train_pairs"]
        repeat = self.windows[25, "train_uses"]
        current = self.windows[25, "current"]
        self.assertEqual((main["candidates"], repeat["candidates"], current["candidates"]), (1109947, 57270997, 624104))
        self.assertEqual((main["q_gain"], repeat["q_gain"], current["q_gain"]), (5756, 297034, 690))
        self.assertEqual(repeat["gaps"], 677168)
        self.assertEqual(main["q_gain_share_candidates"], Fraction(5756, 1109947))
        self.assertEqual(main["q_gain_share_gaps"], Fraction(5756, 12739))
        self.assertEqual(repeat["q_inside"], 276626)
        self.assertEqual((current["q_inside"], current["q_end"], current["residual"]), (645, 45, 3455))
        self.assertEqual((main["residual_outcome_dates"], main["residual_decision_dates"]), (359, 300))
        self.assertEqual((current["residual_outcome_dates"], current["residual_decision_dates"]), (300, 300))

    def test_all_window_edges_and_earliest_available_history(self):
        for years, first_use, first_current, first_common, use_dates in (
            (25, "1991-12", "1997-01", "1997-01", 359),
            (35, "1981-12", "1987-01", "1987-01", 479),
            (40, "1976-12", "1982-01", "1982-01", 539),
            (50, "1972-10", "1977-01", "1977-11", 589),
        ):
            with self.subTest(years=years):
                use = self.windows[years, "train_uses"]
                self.assertEqual((use["first_outcome"], use["last_outcome"], use["outcome_dates"]),
                                 (first_use, "2021-10", use_dates))
                self.assertEqual(self.windows[years, "current"]["first_decision"], first_current)
                self.assertEqual(self.windows[years, "common"]["first_decision"], first_common)
        self.assertEqual(self.windows[50, "current"]["decision_dates"], 540)
        self.assertEqual(self.windows[50, "common"]["decision_dates"], 530)
        self.assertEqual(self.windows[50, "common"]["residual_outcome_dates"], 516)

    def test_upper_not_just_any_nonpositive_end_with_numeric_ret(self):
        main = self.windows[25, "train_pairs"]
        self.assertEqual(main["numeric_ret_nonpositive_end"], 386)
        self.assertEqual(main["last_price_upper"], 385)
        self.assertEqual(main["excluded_numeric_quote_q0"], 1)
        self.assertEqual(self.windows[25, "train_uses"]["last_price_upper"], 20408)
        self.assertEqual(self.windows[25, "current"]["last_price_upper"], 45)
        self.assertEqual(self.windows[50, "common"]["last_price_upper"], 91)

    def test_cause_buckets_partition_and_annual_axes_preserve_sums(self):
        for key, window in self.windows.items():
            groups = [row for row in self.data["causes"] if (row["years"], row["measure"]) == key]
            self.assertEqual(sum(row["n"] for row in groups), window["gaps"])
            self.assertEqual(sum(row["possible_last_price_only"] for row in groups), window["last_price_upper"])
            axes = (OUTCOME, DECISION) if key[1] == "train_uses" else (OUTCOME,)
            for axis in axes:
                annual = [
                    row for row in self.data["annual"]
                    if (row["years"], row["measure"], row["calendar_axis"]) == (*key, axis)
                ]
                self.assertEqual(sum(row["gaps"] for row in annual), window["gaps"])
                self.assertEqual(sum(row["q_gain"] for row in annual), window["q_gain"])
                self.assertEqual(sum(row["candidates"] for row in annual), window["candidates"])
        picks = {
            (row["measure"], row["calendar_axis"]): (row["minimum_years"], row["maximum_years"])
            for row in self.data["year_extrema"]
            if row["years"] == 25 and row["metric"] == "q_gain" and row["year_scope"] == "FULL_CALENDAR_YEARS"
        }
        self.assertEqual(picks["train_pairs", OUTCOME], ("2020", "1998"))
        self.assertEqual(picks["train_uses", DECISION], ("2021", "2001"))
        self.assertEqual(picks["current", OUTCOME], ("2020", "2001"))

    def test_group_before_availability_and_bad_control_totals_stop(self):
        months, gaps = _read("months"), _read("gaps")
        cases = (
            (months, [gaps[0] | {"band": "60"}, *gaps[1:]], "предыстории"),
            (months, gaps[1:], "знаменателя"),
            (months, [*gaps, gaps[0]], "повтор"),
            ([months[0] | {"p9": "0", "strict9": "0", "quoted9": "0"}, *months[1:]], gaps, "порога"),
        )
        for calendar, flags, reason in cases:
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as temp:
                folder = Path(temp)
                for name, rows in (("months", calendar), ("gaps", flags)):
                    with (folder / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
                        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                        writer.writeheader()
                        writer.writerows(rows)
                with self.assertRaisesRegex(ValueError, reason):
                    load_months(folder)

    def test_byte_repeat_and_zero_code_not_misrepresented(self):
        with tempfile.TemporaryDirectory() as temp:
            first = Path(temp) / "first"
            second = Path(temp) / "second"
            run(ROOT, first)
            run(ROOT, second)
            self.assertEqual(len(list(first.iterdir())), 7)
            for file in first.iterdir():
                self.assertEqual(file.read_bytes(), (second / file.name).read_bytes())
            with (first / "end_codes.csv").open(newline="", encoding="utf-8") as file:
                zero = [row for row in csv.DictReader(file) if row["end_price"] == "zero"]
            self.assertTrue(zero)
            self.assertTrue(all(row["n"] == "0" for row in zero))


if __name__ == "__main__":
    unittest.main()
