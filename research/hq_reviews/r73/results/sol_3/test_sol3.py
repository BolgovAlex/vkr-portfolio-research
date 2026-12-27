"""Авторские проверки изолированных денежных состояний и двух сборок"""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import process
from run import analyze, verify_inputs
from study import BASE_CASH_MICRO, CAPITAL_MICRO, PAYMENT_MICRO, funds_request, lots, threshold


ROOT = HERE.parents[4]


class FundsTests(unittest.TestCase):
    def test_three_states_keep_the_same_total_and_preserve_the_request(self):
        for state, expected in (("OPEN", (125, 40, 0)), ("PAID_LOCKED", (125, 0, 40)), ("AVAILABLE", (165, 0, 0))):
            request = funds_request(125, 40, state)
            saved = deepcopy(request)
            response = process(request)
            self.assertEqual(response, dict(zip(("cash_micro", "receivable_micro", "locked_micro"), expected), status="OK"))
            self.assertEqual(sum(response[k] for k in ("cash_micro", "receivable_micro", "locked_micro")), 165)
            self.assertEqual(request, saved)

    def test_zeros_are_measured_values(self):
        for state in ("OPEN", "PAID_LOCKED", "AVAILABLE"):
            self.assertEqual(process(funds_request(0, 0, state)),
                             dict(status="OK", cash_micro=0, receivable_micro=0, locked_micro=0))

    def test_unknown_amount_or_access_does_not_create_spendable_cash(self):
        for request in (funds_request(100, 2, None), dict(op="funds", free_micro=100, right_micro=2)):
            self.assertEqual(process(request), dict(status="UNKNOWN", reason="MISSING_AVAILABILITY_STATE"))
        for field in ("free_micro", "right_micro"):
            result = process(dict(funds_request(100, 2, "OPEN"), **{field: None}))
            self.assertEqual(result, dict(status="UNKNOWN", reason="MISSING_MONEY_AMOUNT", fields=[field]))

    def test_only_nonnegative_integers_and_known_states(self):
        for field in ("free_micro", "right_micro"):
            for value in (True, False, -1, 1.0, "1"):
                result = process(dict(funds_request(100, 2, "OPEN"), **{field: value}))
                self.assertEqual(result, dict(status="STOP", reason="EXPECTED_NONNEGATIVE_INTEGER", field=field))
        self.assertEqual(process(funds_request(100, 2, "PAID"))["status"], "STOP")
        self.assertEqual(process({"op": "other"})["status"], "STOP")

    def test_absolute_import_without_working_directory_or_file_reads(self):
        code = """
import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import patch

path, bytes_json = sys.argv[1:]
where = Path.cwd()
spec = importlib.util.spec_from_file_location('r73_funds', path)
module = importlib.util.module_from_spec(spec)
with patch('builtins.open', side_effect=AssertionError('unexpected open')), \
     patch('pathlib.Path.open', side_effect=AssertionError('unexpected Path.open')):
    spec.loader.exec_module(module)
    result = module.process(json.loads(bytes_json))
assert Path.cwd() == where
print(json.dumps(result))
"""
        request = funds_request(10**26 + 1, 7, "AVAILABLE")
        with TemporaryDirectory() as workdir:
            child = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(HERE / "adapter.py"),
                                    json.dumps(request)], cwd=workdir, check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(child.stdout)["cash_micro"], 10**26 + 8)


class StudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs(ROOT)
        cls.report, cls.tables, cls.sample = analyze(ROOT)

    def test_assemblies_carry_one_fee_and_identical_rights(self):
        a, b = self.tables["assembly"]
        self.assertEqual([(r["bp"], r["files_verified"], r["buy_limit_cents"], r["reserve_unit_micro"]) for r in (a, b)],
                         [(3, 28, 10_500, 105_031_500), (10, 28, 10_500, 105_105_000)])
        self.assertEqual(a["rights_sha256"], b["rights_sha256"])
        self.assertNotEqual(a["reserve_helpers_sha256"], b["reserve_helpers_sha256"])
        self.assertEqual((self.report["optimization_calls"], self.report["trading_path_calls"], self.report["annual_run"]),
                         (0, 0, "NOT_GRANTED"))

    def test_origin_sale_same_day_purchase_and_missing_evidence(self):
        for bp in (3, 10):
            rows = {r["case"]: r for r in self.tables["rights"] if r["bp"] == bp}
            origin, sold, paid = (rows[k] for k in ("HELD_BEFORE_ORIGIN_SOLD_AT_CLOSE", "AFTER_SALE_BEFORE_PAYMENT",
                                                   "PAYMENT_CLOSE_AFTER_SALE"))
            self.assertEqual((origin["quantity_before"], origin["quantity_after_close"], origin["earned_micro"]),
                             (5, 0, PAYMENT_MICRO))
            self.assertEqual((sold["quantity_before"], sold["remaining_rights_micro"], sold["paid_micro"]),
                             (0, PAYMENT_MICRO, 0))
            self.assertEqual((paid["remaining_rights_micro"], paid["paid_micro"], paid["actual_spendability"]),
                             (0, PAYMENT_MICRO, "UNKNOWN"))
            bought = rows["BOUGHT_AT_ORIGIN_CLOSE"]
            self.assertEqual((bought["quantity_before"], bought["quantity_after_close"], bought["earned_micro"]), (0, 5, 0))
            self.assertEqual(rows["AFTER_SAME_DAY_ACQUISITION"]["remaining_rights_micro"], 0)
            self.assertEqual(rows["EXPLICIT_ZERO_AMOUNT"]["earned_micro"], 0)
            self.assertEqual(rows["MISSING_COVERAGE"]["reason"], "MISSING_COVERAGE")
            self.assertEqual(rows["MISSING_AMOUNT"]["reason"], "MISSING_DIVIDEND_TERMS")
            self.assertEqual([rows[k]["status"] for k in ("MISSING_COVERAGE", "MISSING_AMOUNT", "DUPLICATE_EVENT")],
                             ["UNKNOWN", "UNKNOWN", "STOP"])

    def test_exact_interval_endpoints_for_every_lot_boundary(self):
        rows = self.tables["intervals"]
        self.assertEqual(len(rows), 20)
        for r in rows:
            k, u = r["lot_boundary"], r["unit_reserve_micro"]
            low, high = r["cash_min_inclusive_micro"], r["cash_max_exclusive_micro"]
            for c, expected in ((low - 1, False), (low, True), (high - 1, True), (high, False)):
                changes = lots(c, u) < k <= lots(c + PAYMENT_MICRO, u)
                self.assertEqual(changes, expected, (r["bp"], k, c))
        self.assertEqual(threshold(5, 1, 0, 6), (0, 5, 5))
        self.assertEqual(threshold(5, 1, 5, 0), (5, 5, None))
        share = [r for r in self.tables["shared_intervals"] if r["nonempty"]]
        self.assertEqual([r["lot_boundary"] for r in share], list(range(1, 8)))
        self.assertEqual((share[4]["both_cash_min_inclusive_micro"], share[4]["both_cash_max_exclusive_micro"]),
                         (524_975_000, 525_157_500))

    def test_common_vector_and_example_with_both_rates_responding(self):
        rows = self.report["hypothetical_affordable_lots"]
        self.assertEqual([list(rows["COMMON"][str(bp)].values()) for bp in (3, 10)], [[10, 10, 10], [9, 9, 10]])
        self.assertEqual([list(rows["BOTH_RESPOND"][str(bp)].values()) for bp in (3, 10)], [[4, 4, 5], [4, 4, 5]])
        self.assertEqual(self.sample["response"]["cash_micro"], BASE_CASH_MICRO + PAYMENT_MICRO)

    def test_one_micro_short_equal_and_over(self):
        rows = self.tables["boundaries"]
        for bp in (3, 10):
            reserve = [r for r in rows if r["bp"] == bp and r["case"] == "CASH_AROUND_FULL_RESERVE"]
            self.assertEqual([(r["margin_micro"], r["affordable_lots"]) for r in reserve], [(-1, 9), (0, 10), (1, 10)])
        cash = [r for r in rows if r["bp"] == 10 and r["case"] == "PAYMENT_AROUND_COMMON_AMOUNT"]
        self.assertEqual([(r["margin_micro"], r["affordable_lots"]) for r in cash], [(-1, 9), (0, 10), (1, 10)])

    def test_nav_conservation_and_double_counting_are_distinct(self):
        rows = {r["case"]: r for r in self.tables["ledger"]}
        correct = [rows[k] for k in ("OPEN", "PAID_LOCKED", "AVAILABLE")]
        self.assertEqual([r["shown_nav_micro"] for r in correct], [CAPITAL_MICRO] * 3)
        self.assertEqual([r["affordable_lots"] for r in correct], [9, 9, 10])
        early = rows["PREMATURE_CASH"]
        self.assertEqual((early["cash_error_micro"], early["component_error_micro"], early["affordable_lots"]),
                         (PAYMENT_MICRO, 0, 10))
        doubled = rows["DOUBLE_COUNTED_PAYMENT"]
        self.assertEqual((doubled["funds_status"], doubled["illustration_status"], doubled["shown_nav_micro"]),
                         ("OK", "STOP", CAPITAL_MICRO + PAYMENT_MICRO))
        missing = rows["MISSING_AVAILABILITY"]
        self.assertEqual((missing["funds_status"], missing["min_affordable_lots_if_state_missing"],
                          missing["max_affordable_lots_if_state_missing"]), ("UNKNOWN", 9, 10))


if __name__ == "__main__":
    unittest.main()
