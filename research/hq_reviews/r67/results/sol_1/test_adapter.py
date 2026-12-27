from copy import deepcopy
from fractions import Fraction as F
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import load_module, process, r64, signal_slice
from cases import CONTROL_CASE, artificial_cases, closed_account, decision, roundtrip
from static_checks import study


ROOT = HERE.parents[4]


def mark_rows(payload):
    rows = []
    for row in payload["universe"]:
        p = payload["marks_cents"][row["security_id"]]
        rows.append(dict(**row, universe_status="PASS", nominal_mark_admitted="1", admission="CONDITIONAL",
                         mark_status="conditional_nominal_close", mark_usd=f"{p // 100}.{p % 100:02d}"))
    return rows


class SliceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.example = load_module("r67_fixture_slice_tests", CONTROL_CASE).Example()
        cls.signal = cls.example.windows[1]["signal"]

    def setUp(self):
        self.payload = self.example.at_signal(self.signal)
        self.marks = mark_rows(self.payload)
        self.old = next(row["security_id"] for row in self.payload["universe"] if row["active"] == "0")

    def test_roundtrip_matches_original_shape_and_order(self):
        universe = self.payload["universe"]
        original = deepcopy((universe, self.marks))
        result = signal_slice(self.signal, universe, self.marks)
        self.assertEqual(list(result), ["universe", "marks_cents"])
        self.assertEqual(result, self.payload)
        self.assertEqual((universe, self.marks), original)

    def test_missing_active_mark_keeps_universe_but_blocks_decision(self):
        sid = next(row["security_id"] for row in self.payload["universe"] if row["active"] == "1")
        marks = [row for row in self.marks if row["security_id"] != sid]
        result = signal_slice(self.signal, self.payload["universe"], marks)
        self.assertEqual(result["universe"], self.payload["universe"])
        self.assertNotIn(sid, result["marks_cents"])
        request = decision(self.signal, result, closed_account("E", self.signal, self.payload, {}, 100_000_000_000))
        answer = process(request)
        self.assertEqual((answer["status"], answer["issues"][0]["key"]), ("UNKNOWN", f"request/marks_cents/{sid}"))

    def test_unadmitted_numeric_value_is_unused_without_holding(self):
        raw = next(row for row in self.marks if row["security_id"] == self.old)
        raw.update(nominal_mark_admitted="0", admission="UNKNOWN", mark_status="insufficient_published_nominal_anchors")
        result = signal_slice(self.signal, self.payload["universe"], self.marks)
        self.assertNotIn(self.old, result["marks_cents"])
        for model in ("E", "C"):
            account = closed_account(model, self.signal, self.payload, {}, 100_000_000_000)
            request = decision(self.signal, result, account)
            self.assertEqual(process(request), r64.process(request))
            self.assertEqual(process(request)["status"], "OK")
        held = closed_account("E", self.signal, self.payload, {self.old: 1}, 100_000_000_000)
        self.assertEqual(process(decision(self.signal, result, held))["status"], "UNKNOWN")

    def test_duplicate_and_noncent_admission_are_stops(self):
        row = self.marks[0]
        duplicate = signal_slice(self.signal, self.payload["universe"], [*self.marks, row.copy()])
        self.assertEqual((duplicate["status"], duplicate["issues"][0]["key"]),
                         ("STOP", f'marks/{self.signal}/{row["security_id"]}'))
        row["mark_usd"] = "33.001"
        malformed = signal_slice(self.signal, self.payload["universe"], self.marks)
        self.assertEqual(malformed["status"], "STOP")

    def test_other_date_cannot_replace_selected_price(self):
        future = dict(self.marks[0], signal=self.example.windows[2]["signal"], mark_usd="999999")
        result = signal_slice(self.signal, self.payload["universe"], [future, *self.marks])
        self.assertEqual(result, self.payload)

    def test_decision_is_read_only_after_import(self):
        account = closed_account("E", self.signal, self.payload, {self.old: 80}, 50_000_000_000)
        request = decision(self.signal, self.payload, account)
        original = deepcopy(request)
        with patch("builtins.open", side_effect=AssertionError("попытка читать файл")), patch.object(
            Path, "open", side_effect=AssertionError("попытка читать файл")
        ):
            self.assertEqual(process(request)["status"], "OK")
        self.assertEqual(request, original)


class ArtificialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = artificial_cases()

    def test_three_variants_have_independent_price_and_mark_consequences(self):
        sold, refused, missing = self.result["variants"]
        self.assertEqual((sold["sell_limit_cents"], sold["fill_shares"], sold["old_shares_after"]), (9981, -80, 0))
        self.assertEqual(sold["unsettled_micro"], 8_413_475_200)
        self.assertEqual((refused["close_cents"], refused["fill_shares"], refused["old_shares_after"]), (9980, 0, 80))
        self.assertTrue(refused["unfilled_exits"])
        self.assertEqual((missing["decision_status"], missing["future_requested"], missing["old_shares_after"]), ("UNKNOWN", False, None))
        pass_case, fail_case = self.result["cases"][:2]
        self.assertEqual(pass_case["request"], fail_case["request"])
        self.assertEqual(pass_case["response"]["decision"], fail_case["response"]["decision"])
        json.dumps(self.result)

    def test_missing_dependency_stops_before_asking_example_for_future(self):
        class NoFuture:
            def inputs(self, *_):
                raise AssertionError("запрошена будущая сессия")

        request = next(row["request"] for row in self.result["cases"] if row["case"] == "MISSING_SIGNAL_MARK")
        answer = roundtrip(NoFuture(), request, None, None, None, self.result["old"], self.result["execution"])
        self.assertEqual((answer["decision"]["status"], answer["future_requested"]), ("UNKNOWN", False))

    def test_old_mark_changes_another_purchase_and_reserve(self):
        row = self.result["marked"]
        self.assertEqual((row["original_limit_cents"], row["revised_limit_cents"]), (9981, 12831))
        self.assertEqual((row["original_order_shares"], row["revised_order_shares"]), (48, 49))
        self.assertGreater(row["revised_reserve_micro"], row["original_reserve_micro"])

    def test_same_nav_but_late_release_ties_cash_and_reduces_reserve(self):
        before, after = self.result["settlement"]
        self.assertEqual(before["nav_micro"], after["nav_micro"])
        self.assertEqual(before["capital_ratio"], after["capital_ratio"])
        self.assertEqual(before["cash_micro"] - after["cash_micro"], before["proceeds_micro"])
        self.assertEqual(before["raw_reserve_micro"], after["raw_reserve_micro"])
        self.assertEqual((before["buy_shares"], after["buy_shares"]), (79, 0))
        self.assertEqual((before["reserve_micro"], after["reserve_micro"]), (6_800_219_454, 0))
        self.assertEqual(F(before["buy_cash_factor"]), 1)
        self.assertLess(F(after["buy_cash_factor"]), 1)

    def test_e_and_c_accept_unheld_inactive_mark_gap(self):
        cases = {item["case"]: item["response"] for item in self.result["cases"]}
        self.assertEqual((cases["E_UNUSED_MARK"]["status"], cases["C_UNUSED_MARK"]["status"]), ("OK", "OK"))
        self.assertEqual((cases["C_UNUSED_MARK"]["orders"], cases["C_UNUSED_MARK"]["reserve_micro"]), ([], 0))
        conflict = cases["CONFLICTING_SIGNAL_MARK"]
        self.assertEqual((conflict["status"], conflict["issues"][0]["key"]),
                         ("STOP", f'request/account/marks_cents/{self.result["old"]}'))


class StaticTests(unittest.TestCase):
    def test_490_key_coverage_keeps_unavailable_cusip_in_composition(self):
        signals, keys, _ = study(ROOT)
        self.assertEqual((len(signals), len(keys)), (12, 490))
        self.assertEqual(sum(row["admitted"] for row in signals), 489)
        self.assertEqual(sum(row["active_admitted"] for row in signals), 192)
        self.assertEqual(sum(row["possible_prior_holding"] for row in signals), 435)
        self.assertEqual(sum(row["possible_prior_holding_admitted"] for row in signals), 434)
        self.assertEqual(sum(row["inactive_prior_holding"] for row in signals), 298)
        self.assertEqual(sum(row["reentered_admitted"] for row in signals), 13)
        missing, = [row for row in keys if row["status"] == "UNKNOWN"]
        self.assertEqual((missing["signal"], missing["security_id"]), ("2020-11-30", "CUSIP.717081103"))
        self.assertTrue(missing["inactive_prior_holding"])

    def test_first_inactive_quote_passing_price_is_not_confirmation(self):
        _, _, rows = study(ROOT)
        self.assertEqual(len(rows), 7)
        self.assertEqual((rows[0]["signal"], rows[0]["purpose"], rows[0]["price_condition"]),
                         ("2020-05-29", "VOLUNTARY_IF_SENT", "FAIL"))
        first = rows[1]
        self.assertEqual((first["signal"], first["sell_limit_cents"], first["close_cents"]), ("2020-06-30", 3107, 3374))
        self.assertTrue(all(row["price_condition"] == "PASS" for row in rows[1:-1]))
        self.assertEqual((rows[-1]["mark_status"], rows[-1]["close_status"]), ("UNKNOWN", "UNKNOWN"))
        self.assertTrue(all(row["confirmed_sale"] == "UNKNOWN" for row in rows))


if __name__ == "__main__":
    unittest.main()
