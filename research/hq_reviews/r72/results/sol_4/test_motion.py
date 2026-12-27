"""Авторские проверки смежных переходов и точного разложения ошибки"""

from csv import DictReader
from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from motion import motion_analysis


SIGNAL = "2020-01-02"
FIRST = "2020-01-03"
SECOND = "2020-01-06"
THIRD = "2020-01-07"


def window(signal, days, known=1):
    return {"signal": signal, "execution": days[0], "end": days[-1], "sessions": str(len(days)), "known": str(known)}


def grid(*windows):
    return {
        "windows": [window(signal, days, known) for signal, days, known in windows],
        "sessions": [{"signal": signal, "date": day} for signal, days, _ in windows for day in days],
    }


def scales(days, factor="1"):
    return [{"regime": regime, "date": day, "scale": factor} for regime in "012" for day in days]


def price(signal, day, cents, issue="A", factor="1", phase=None):
    if cents is None:
        selected = ""
    else:
        selected = str(round(cents * Fraction(factor)))
    return {
        "phase": phase or ("signal" if day == signal else "close"),
        "signal": signal,
        "date": day,
        "security_id": issue,
        "status": "UNKNOWN" if cents is None else "OK",
        "source_cents": "" if cents is None else str(cents),
        "m0_cents": selected,
        "m1_cents": selected,
        "m2_cents": selected,
    }


def run(prices, *, factor="1", days=(FIRST,), known=1):
    return motion_analysis(prices, scales((SIGNAL, *days), factor), grid((SIGNAL, days, known)))


class MovementRoundingTests(TestCase):
    def test_exact_ratio_and_two_signed_endpoint_effects(self):
        factor = "3/2"
        rows = [price(SIGNAL, SIGNAL, 101, factor=factor), price(SIGNAL, FIRST, 99, factor=factor)]
        example = run(rows, factor=factor)["summary"]["overall_example"]
        self.assertEqual((example["first_selected_cents"], example["last_selected_cents"]), (152, 148))
        self.assertEqual(example["rounded_change_bp"], -Fraction(10_000, 38))
        self.assertEqual(example["smooth_change_bp"], -Fraction(20_000, 101))
        self.assertEqual(example["error_bp"], -Fraction(125_000, 1919))
        self.assertEqual(example["end_component_bp"], -Fraction(5000, 152))
        self.assertEqual(example["start_component_bp"] + example["end_component_bp"], example["error_bp"])

    def test_total_can_cancel_when_both_prices_have_rounding_error(self):
        factor = "3/2"
        rows = [price(SIGNAL, day, 101, factor=factor) for day in (SIGNAL, FIRST)]
        result = run(rows, factor=factor)["summary"]
        example = result["overall_example"]
        self.assertEqual(example["error_bp"], 0)
        self.assertEqual(example["start_component_bp"], -example["end_component_bp"])
        first = next(row for row in result["annual_bins"] if row["regime"] == "0" and row["band_usd"] == "<50")
        self.assertEqual(first["observations"], 1)
        self.assertEqual(first["max_abs_error_bp"], 0)
        self.assertGreater(first["max_sum_abs_components_bp"], 0)

    def test_price_bands_use_source_at_start_including_50_and_100(self):
        cents_by_issue = {"A": 4999, "B": 5000, "C": 9999, "D": 10000}
        factor = "1/2"
        rows = [price(SIGNAL, day, cents, issue, factor)
                for day in (SIGNAL, FIRST) for issue, cents in cents_by_issue.items()]
        result = run(rows, factor=factor, known=len(cents_by_issue))["summary"]
        bands = [row for row in result["annual_bins"] if row["regime"] == "0"]
        self.assertEqual(
            {row["band_usd"]: row["observations"] for row in bands},
            {"<50": 1, "50-<100": 2, ">=100": 1},
        )

    def test_unknown_and_missing_endpoints_block_adjacent_pairs(self):
        rows = [price(SIGNAL, SIGNAL, 100), price(SIGNAL, FIRST, None), price(SIGNAL, SECOND, 110),
                price(SIGNAL, FIRST, 105, phase="execution"),
                price(SIGNAL, FIRST, 105, phase="conditional_close")]
        result = run(rows, days=(FIRST, SECOND, THIRD))
        summary = result["summary"]
        self.assertEqual(summary["calendar_transitions"], 3)
        self.assertEqual(summary["complete_key_pairs"], 0)
        self.assertEqual(summary["unknown_endpoint_key_pairs"], 2)
        self.assertEqual(summary["absent_endpoint_key_pairs"], 1)
        self.assertIsNone(summary["overall_example"])
        self.assertEqual([row["reason"] for row in result["rows"]["movement_gaps.csv"]],
                         ["UNKNOWN_ENDPOINT", "UNKNOWN_ENDPOINT", "MISSING_ENDPOINT"])

    def test_each_window_uses_its_own_signal_mark_at_the_boundary(self):
        rows = [price(SIGNAL, SIGNAL, 12000), price(SIGNAL, FIRST, 12000),
                price(FIRST, FIRST, 3000), price(FIRST, SECOND, 3000)]
        result = motion_analysis(rows, scales((SIGNAL, FIRST, SECOND)),
                                 grid((SIGNAL, (FIRST,), 1), (FIRST, (SECOND,), 1)))
        year = [row for row in result["summary"]["annual_bins"] if row["regime"] == "source"]
        self.assertEqual(result["summary"]["complete_key_pairs"], 2)
        self.assertEqual({row["band_usd"]: row["observations"] for row in year},
                         {"<50": 1, "50-<100": 0, ">=100": 1})
        self.assertTrue(all(row["max_abs_error_bp"] == 0 for row in year if row["observations"]))

    def test_inconsistent_price_and_populated_unknown_stop_the_calculation(self):
        first = price(SIGNAL, SIGNAL, 101, factor="3/2")
        wrong = {**price(SIGNAL, FIRST, 99, factor="3/2"), "m0_cents": "149"}
        with self.assertRaisesRegex(ValueError, "округление"):
            run([first, wrong], factor="3/2")
        populated = {**price(SIGNAL, FIRST, None), "source_cents": "99"}
        with self.assertRaisesRegex(ValueError, "статус"):
            run([first, populated], factor="3/2")
        with self.assertRaisesRegex(ValueError, "ключ ценового ряда"):
            run([first, first], factor="3/2")


class PinnedMovementTests(TestCase):
    def test_pinned_calendar_counts_and_exact_maximum_key(self):
        hq = Path(__file__).resolve().parents[3]

        def read(relative):
            with (hq / relative).open(newline="", encoding="utf-8") as file:
                return list(DictReader(file))

        layout = {name: read(f"r71/layout/{name}.csv") for name in ("windows", "sessions")}
        summary = motion_analysis(read("r72/prices/prices.csv"), read("r71/factors/scale.csv"), layout)["summary"]
        self.assertEqual(summary["calendar_transitions"], 252)
        self.assertEqual(summary["expected_key_pairs"], 10_319)
        self.assertEqual(summary["complete_key_pairs"], 10_263)
        self.assertEqual(summary["unknown_endpoint_key_pairs"], 56)
        self.assertEqual(summary["absent_endpoint_key_pairs"], 0)
        year = [row for row in summary["annual_bins"] if row["regime"] == "0"]
        self.assertEqual([row["observations"] for row in year], [1338, 5128, 3797])
        self.assertGreater(year[0]["median_abs_error_bp"], year[-1]["median_abs_error_bp"])
        maximum = summary["overall_example"]
        self.assertEqual(
            (maximum["regime"], maximum["first_date"], maximum["last_date"], maximum["security_id"]),
            ("0", "2020-12-09", "2020-12-10", "CUSIP.65473P105"),
        )
        self.assertEqual(maximum["start_component_bp"] + maximum["end_component_bp"], maximum["error_bp"])
