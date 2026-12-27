"""Авторские проверки чистого ценового интерфейса и точного округления"""

import csv
import importlib.util
import json
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from adapter import PHASES, process
from rounding import binary_price, binary_scale, rounding_analysis
from synthetic import double_scaling, edge_cases, example, request


class PriceContractTests(TestCase):
    def test_all_phases_share_transform_of_their_single_input_price(self):
        for phase in PHASES:
            with self.subTest(phase=phase):
                query = request(703, "27/25", phase)
                snapshot = deepcopy(query)
                result = process(query)
                self.assertEqual(result, {"status": "OK", "cents": 759, "shift_bp": "560000/703"})
                self.assertEqual(snapshot, query)
                self.assertEqual(json.loads(json.dumps(result)), result)

    def test_exact_ties_choose_even_on_both_sides_and_cannot_supply_zero(self):
        self.assertEqual(process(request(5, "1/2"))["cents"], 2)
        self.assertEqual(process(request(3, "1/2"))["cents"], 2)
        self.assertEqual(process(request(1, "1/2")),
                         {"status": "STOP", "reason": "ROUNDED_PRICE_NOT_POSITIVE"})
        self.assertEqual(process(request(1, "5001/10000"))["cents"], 1)

    def test_unknown_price_after_validation_and_zero_is_a_conflict(self):
        self.assertEqual(process(request(None, "2")),
                         {"status": "UNKNOWN", "reason": "SOURCE_PRICE_MISSING"})
        self.assertEqual(process(request(None, "0"))["status"], "STOP")
        for value in (0, -5, True, 5.0, "5"):
            with self.subTest(cents=value):
                self.assertEqual(process(request(value, "1"))["status"], "STOP")

    def test_rejects_bad_scale_datetime_regime_and_extra_fields(self):
        for value in ("0", "1/0", "-1/4", "0.5", "NaN", 1):
            with self.subTest(scale=value):
                self.assertEqual(process(request(5, value))["status"], "STOP")
        query = request(5, "1")
        for change in ({"regime": True}, {"regime": 3}, {"date": "2020-02-30"},
                       {"date": "20200102"}, {"phase": "quote"}, {"future_close": 120}):
            self.assertEqual(process({**query, **change})["status"], "STOP")

    def test_unit_scale_remains_exact_for_large_integers_and_multiple_regimes(self):
        huge = 10 ** 30 + 1
        for regime in (0, 1, 2):
            self.assertEqual(process({**request(huge, "11/11"), "regime": regime}),
                             {"status": "OK", "cents": huge, "shift_bp": "0"})

    def test_absolute_import_and_contract_example(self):
        module_file = Path(__file__).with_name("adapter.py").resolve()
        spec = importlib.util.spec_from_file_location("r71_price_from_absolute_path", module_file)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        item = json.loads(json.dumps(example()))
        self.assertEqual(module.process(item["request"]), item["response"])


class RoundingDiagnosticsTests(TestCase):
    def test_binary64_can_change_an_exact_half(self):
        raw, value = binary_price(5, binary_scale("0.7", "1", "1"))
        self.assertLess(Fraction(raw), Fraction(7, 2))
        self.assertEqual(value, 3)
        row = next(row for row in edge_cases() if row["case"] == "BINARY_NEAR_HALF")
        self.assertEqual(row["admitted_cents"], 4)
        self.assertEqual(row["binary64_rounded_cents"], 3)

    def test_double_scaling_changes_only_a_synthetic_limit_comparison(self):
        buy, sell = double_scaling()
        self.assertEqual((buy["scaled_once_cents"], buy["scaled_twice_cents"]), (1200, 1440))
        self.assertEqual((sell["scaled_once_cents"], sell["scaled_twice_cents"]), (150, 112))
        for row in (buy, sell):
            self.assertEqual(row["once_limit_condition"], "ELIGIBLE")
            self.assertEqual(row["twice_limit_condition"], "LIMIT_FAIL")
            self.assertEqual(row["actual_execution"], "UNKNOWN")

    def test_pinned_grid_budget_and_exact_rounding_bound(self):
        round_path = Path(__file__).resolve().parents[2]

        def read(relative):
            with (round_path / relative).open(newline="", encoding="utf-8") as stream:
                return list(csv.DictReader(stream))

        factors = read("factors/scale.csv")
        keys = {name: read(f"layout/{name}.csv") for name in ("windows", "sessions")}
        analysis = rounding_analysis(factors, keys)
        summary = analysis["summary"]
        self.assertEqual(summary["scale_rows"], 759)
        self.assertEqual(summary["synthetic_cases"], 6072)
        self.assertEqual(summary["unit_scale_cases"], 24)
        self.assertEqual(summary["exact_half_ties"], 0)
        self.assertEqual(summary["binary64_disagreements"], 0)
        self.assertEqual(summary["zero_stops"], [[0, "2020-11-18"], [0, "2020-11-19"]])
        self.assertLess(summary["max_abs_rounding_error_cents"], Fraction(1, 2))
