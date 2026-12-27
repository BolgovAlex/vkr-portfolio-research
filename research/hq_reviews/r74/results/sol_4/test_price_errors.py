"""Авторские проверки диагностики повторного масштаба и исходной цены."""

import csv
import json
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from price_errors import price_errors


def row(phase="signal", source=5, prices=(2, 8, 5), **changes):
    return {
        "phase": phase,
        "signal": "2020-01-02",
        "date": "2020-01-02",
        "security_id": "SYNTHETIC.ONE",
        "status": "OK",
        "source_cents": str(source),
        **{f"m{regime}_cents": str(price) for regime, price in enumerate(prices)},
        **changes,
    }


def scales(*values):
    return [{"regime": str(regime), "date": "2020-01-02", "scale": value}
            for regime, value in enumerate(values)]


class PriceErrorTests(TestCase):
    def test_exact_errors_using_projected_price_as_denominator(self):
        result = price_errors([row()], scales("1/2", "3/2", "1"))
        summary = result["summary"]["regimes"]
        self.assertEqual(summary["0"]["repeat_min_bp"], "-5000")
        self.assertEqual(summary["0"]["nominal_min_bp"], "15000")
        self.assertEqual(summary["1"]["repeat_max_bp"], "5000")
        self.assertEqual(summary["1"]["nominal_min_bp"], "-3750")
        self.assertEqual(summary["2"]["repeat_unchanged_fraction"], "1")
        self.assertEqual(summary["2"]["nominal_unchanged_fraction"], "1")

    def test_nonunit_rounding_can_hide_both_errors(self):
        result = price_errors([row(source=2, prices=(2, 2, 2))], scales("3/4", "1", "1"))
        summary = result["summary"]
        self.assertEqual(summary["regimes"]["0"]["unit_scale_count"], 0)
        self.assertEqual(summary["regimes"]["0"]["repeat_same_nonunit"], 1)
        self.assertEqual(summary["regimes"]["0"]["nominal_same_nonunit"], 1)
        same = summary["examples"]["unchanged_nonunit"]
        self.assertEqual((same["nominal_cents"], same["correct_cents"], same["repeated_cents"]), (2, 2, 2))

    def test_repeat_and_nominal_unchanged_are_distinct(self):
        result = price_errors([row(source=2, prices=(1, 2, 2))], scales("3/5", "3/4", "1"))
        regime = result["summary"]["regimes"]["0"]
        self.assertEqual(regime["repeat_same_nonunit"], 1)
        self.assertEqual(regime["nominal_same_nonunit"], 0)
        self.assertEqual(regime["nominal_max_bp"], "10000")

    def test_repeated_rounding_applies_nearest_even_to_the_already_rounded_price(self):
        result = price_errors([row(source=3, prices=(3, 5, 3))], scales("1", "5/3", "1"))
        witness = result["summary"]["examples"]["repeat_max_abs"]
        self.assertEqual((witness["correct_cents"], witness["repeated_cents"]), (5, 8))
        self.assertEqual(witness["error_bp"], "6000")
        tie = price_errors([row(source=3, prices=(3, 4, 3))], scales("1", "11/8", "1"))
        signal = next(item for item in tie["rows"]["price_errors.csv"]
                      if (item["regime"], item["phase"]) == ("1", "signal"))
        self.assertEqual(signal["repeat_max_bp"], "5000")

    def test_unknown_and_conditional_are_excluded_without_mutation(self):
        missing = row(status="UNKNOWN", source_cents="", m0_cents="", m1_cents="", m2_cents="")
        outside = {"phase": "conditional_close", "signal": "2020-01-02",
                   "date": "2020-01-02", "security_id": "SYNTHETIC.PAIR"}
        prices = [missing, outside]
        before = deepcopy(prices)
        result = price_errors(prices, [])
        self.assertEqual(prices, before)
        self.assertEqual(result["summary"]["known_price_rows"], 0)
        self.assertEqual(result["summary"]["unknown_price_rows"], 1)
        self.assertEqual(result["summary"]["excluded_conditional_rows"], 1)
        self.assertIsNone(result["summary"]["regimes"]["0"]["repeat_unchanged_fraction"])
        self.assertEqual(result["rows"]["price_error_examples.csv"], [])
        self.assertEqual(result, json.loads(json.dumps(result)))

    def test_projection_mismatch_or_missing_factor_fails(self):
        with self.assertRaisesRegex(ValueError, "однократной"):
            price_errors([row(m0_cents="3")], scales("1/2", "3/2", "1"))
        with self.assertRaisesRegex(ValueError, "Отсутствует шкала"):
            price_errors([row()], scales("1/2", "3/2"))
        with self.assertRaisesRegex(ValueError, "неизвестной строке"):
            price_errors([row(status="UNKNOWN")], [])

    def test_duplicates_and_nonpositive_scales_fail(self):
        price_row = row()
        factors = scales("1/2", "3/2", "1")
        with self.assertRaisesRegex(ValueError, "ключ обычной цены"):
            price_errors([price_row, price_row], factors)
        with self.assertRaisesRegex(ValueError, "ключ шкалы"):
            price_errors([price_row], factors + factors[:1])
        with self.assertRaisesRegex(ValueError, "Неположительная шкала"):
            price_errors([price_row], scales("0", "3/2", "1"))
        with self.assertRaisesRegex(ValueError, "Недопустимая дробь"):
            price_errors([price_row], scales("1/0", "3/2", "1"))

    def test_published_input_counts_and_global_witnesses(self):
        root = Path(__file__).resolve().parents[5]
        reviews = root / "research/hq_reviews"
        with (reviews / "r72/prices/prices.csv").open(newline="", encoding="utf-8") as file:
            prices = list(csv.DictReader(file))
        with (reviews / "r71/factors/scale.csv").open(newline="", encoding="utf-8") as file:
            factors = list(csv.DictReader(file))
        result = price_errors(prices, factors)
        summary = result["summary"]
        self.assertEqual(summary["known_price_rows"], 11254)
        self.assertEqual(summary["unknown_price_rows"], 45)
        self.assertEqual(summary["excluded_conditional_rows"], 3)
        self.assertEqual(summary["known_regime_selections"], 33762)
        for kind in ("repeat", "nominal"):
            self.assertEqual([summary["regimes"][str(mode)][f"{kind}_unchanged"] for mode in range(3)],
                             [16, 20, 16])
        examples = summary["examples"]
        self.assertEqual(Fraction(examples["repeat_max_abs"]["error_bp"]), Fraction(56090000, 9689))
        self.assertEqual(Fraction(examples["nominal_max_abs"]["error_bp"]), Fraction(3020000, 269))
        self.assertEqual(examples["unchanged_nonunit"]["regime"], "1")
