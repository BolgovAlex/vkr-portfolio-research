"""Авторские проверки чистого ценового ядра и двух фиксированных сборок"""

import importlib.util
import json
from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from adapter import process
from legacy_audit import fill_request, legacy_audit


class FillTests(TestCase):
    def test_limit_equality_and_better_price_use_actual_nominal(self):
        for bp in (3, 10):
            for sent, limit, price in ((10, 10_500, 10_500), (10, 10_500, 10_499),
                                       (-10, 9500, 9500), (-10, 9500, 9501)):
                with self.subTest(bp=bp, sent=sent, price=price):
                    query = fill_request(bp, sent, limit, price)
                    snapshot = deepcopy(query)
                    nominal = 10 * price
                    answer = process(query)
                    self.assertEqual(answer, {"status": "OK", "filled": sent,
                                              "gross_micro": nominal * 10_000, "fee_micro": nominal * bp})
                    self.assertEqual(snapshot, query)
                    self.assertEqual(json.loads(json.dumps(answer)), answer)

    def test_worse_by_one_cent_and_absent_order_have_zero_cost(self):
        for bp in (3, 10):
            for sent, limit, price in ((10, 10_500, 10_501), (-10, 9500, 9499), (0, 9500, 10_500)):
                self.assertEqual(process(fill_request(bp, sent, limit, price)),
                                 {"status": "OK", "filled": 0, "gross_micro": 0, "fee_micro": 0})

    def test_missing_price_and_missing_quantity_are_unknown(self):
        request = fill_request(10, 10, 10_500, 10_000)
        for key in ("sent", "price_cents", "limit_cents", "bp"):
            absent = {**request, key: None}
            self.assertEqual(process(absent), {"status": "UNKNOWN", "reason": "FILL_INPUT_MISSING"})
        self.assertEqual(process({k: v for k, v in request.items() if k != "price_cents"})["status"], "UNKNOWN")

    def test_invalid_fees_prices_and_boolean_fields_are_stopped(self):
        base = fill_request(10, 10, 10_500, 10_000)
        for changes in ({"bp": True}, {"bp": 3.0}, {"bp": 7}, {"sent": True}, {"sent": 1.0},
                        {"limit_cents": False}, {"price_cents": 0}, {"price_cents": "10000"},
                        {"limit_cents": -1}, {"held": 10}):
            with self.subTest(changes=changes):
                result = process({**base, **changes})
                self.assertEqual(result["status"], "STOP")
                self.assertTrue(result["reason"])
                self.assertNotIn("filled", result)

    def test_absolute_import_preserves_contract(self):
        spec = importlib.util.spec_from_file_location(
            "r73_sol4_fill_absolute", Path(__file__).with_name("adapter.py").resolve()
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sample = fill_request(10, 10, 10_500, 10_000)
        self.assertEqual(module.process(sample), process(sample))


class LegacyTests(TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[5]
        cls.result = legacy_audit(root)
        cls.rows = {(row["bp"], row["case"]): row for row in cls.result["rows"]["fills.csv"]}

    def test_both_assemblies_keep_price_rules_and_separate_fees(self):
        proof = self.result["provenance"]
        self.assertNotEqual(proof["3"]["sha256"], proof["10"]["sha256"])
        self.assertEqual(proof["3"]["verified_files"], 28)
        self.assertEqual(proof["10"]["verified_files"], 28)
        self.assertEqual(self.result["summary"]["compared_fills"], 28)
        buy3 = self.rows[3, "BUY_AT_LIMIT"]
        buy10 = self.rows[10, "BUY_AT_LIMIT"]
        self.assertEqual((buy3["limit_cents"], buy10["limit_cents"]), (10_500, 10_500))
        self.assertEqual((buy3["fee_micro"], buy10["fee_micro"]), (315_000, 1_050_000))

    def test_submission_stop_precedes_price_and_unfunded_sale_does_not_create_fill(self):
        a = self.rows[3, "COMMON_RESERVE_MINUS_MICRO_WORSE_TICK"]
        b = self.rows[10, "COMMON_RESERVE_MINUS_MICRO_WORSE_TICK"]
        self.assertEqual((a["stage"], a["filled"]), ("LIMIT_REFUSAL", 0))
        self.assertEqual((b["stage"], b["filled"]), ("BEFORE_FILL", None))
        self.assertEqual(b["legacy_reason"], "INSUFFICIENT_SIGNAL_CASH")
        self.assertEqual(self.rows[10, "RIGHT_AVAILABLE"]["cash_minus_reserve_micro"], 0)
        for bp in (3, 10):
            self.assertIsNone(self.rows[bp, "SELL_WITHOUT_HOLDING"]["filled"])
            self.assertEqual(self.rows[bp, "OWN_RESERVE_MINUS_MICRO"]["legacy_status"], "STOP")
            self.assertEqual(self.rows[bp, "OWN_RESERVE_EQUAL"]["filled"], 10)

    def test_required_exit_refusal_and_unavailable_price_are_distinct(self):
        for bp in (3, 10):
            exit_row = self.rows[bp, "REQUIRED_EXIT_WORSE_TICK"]
            unknown = self.rows[bp, "MISSING_EXECUTION_PRICE"]
            self.assertTrue(exit_row["unfulfilled_exit"])
            self.assertEqual((exit_row["filled"], exit_row["fee_micro"], exit_row["gross_micro"]), (0, 0, 0))
            self.assertIsNone(exit_row["synthetic_release"])
            self.assertEqual(unknown["legacy_status"], "UNKNOWN")
            self.assertIsNone(unknown["filled"])
