import copy
import sys
import tempfile
import unittest
from fractions import Fraction as F
from itertools import product
from pathlib import Path
from typing import Any
from unittest.mock import patch


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from adapter import process
from examples import HELD, KEYS, NEW, RETURNING, UNUSED, make_case, mark_unknown
from run import INPUTS, build, load_sources, run_chain, stage_statuses
from weights import ISSUE_CAP, STOCK_CAP, crossing_examples, rounding_effect, rounding_examples


ROOT = ROLE.parents[4]


def request_and_source() -> tuple[dict[str, Any], dict[str, Any]]:
    source, projected, account = make_case()
    request = dict(op="handoff", model="H", signal=source["signal"], account=account,
                   marks=source["marks"], projected=projected)
    return request, source


def row_for(request, sid):
    return next(row for row in request["marks"] if row["security_id"] == sid)


class HandoffTests(unittest.TestCase):
    def test_pure_copy_order_and_input_schema(self):
        request, _ = request_and_source()
        request["marks"].reverse()
        before = copy.deepcopy(request)
        with patch("builtins.open", side_effect=AssertionError("input read")), patch("io.open", side_effect=AssertionError("input read")):
            result = process(request)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(request, before)
        self.assertEqual(set(result), {"status", "working_marks", "check_request"})
        expected = [r["security_id"] for r in request["marks"]]
        self.assertEqual([r["security_id"] for r in result["working_marks"]], expected)
        self.assertEqual([r["security_id"] for r in result["check_request"]["rows"]], expected)
        for nominal, work in zip(request["marks"], result["working_marks"], strict=True):
            self.assertIsNot(nominal, work)
            self.assertEqual({k: v for k, v in nominal.items() if k != "mark_usd"},
                             {k: v for k, v in work.items() if k != "mark_usd"})
        self.assertEqual(row_for({"marks": result["working_marks"]}, HELD)["mark_usd"], "125.00")
        self.assertEqual(row_for(request, HELD)["mark_usd"], "100.00")
        self.assertEqual(result["working_marks"][0]["mark_usd"], "")

    def test_money_queues_keep_distinct_sums_and_zero_rows(self):
        request, _ = request_and_source()
        checked = process(request)["check_request"]
        self.assertEqual((checked["cash_micro"], checked["pending_micro"], checked["rights_micro"],
                          checked["nav_micro"]), (8_600_000_000, 125_000_000, 25_000_000, 10_200_000_000))
        self.assertEqual(request["account"]["rights"][1]["amount_micro"], 0)
        rows = {r["security_id"]: r for r in checked["rows"]}
        self.assertEqual(rows[HELD], dict(security_id=HELD, active=True, held=10, mark_cents=12_500, prior_cents=12_500))
        self.assertEqual(rows[NEW], dict(security_id=NEW, active=True, held=0, mark_cents=10_000, prior_cents=None))
        self.assertEqual(rows[RETURNING]["held"], 4)
        self.assertFalse(rows[RETURNING]["active"])
        self.assertIsNone(rows[UNUSED]["mark_cents"])

    def test_explicit_missing_keeps_unknown_only_for_required_quotes(self):
        for sid, expected in ((HELD, "UNKNOWN"), (NEW, "UNKNOWN"), (RETURNING, "UNKNOWN"), (UNUSED, "OK")):
            with self.subTest(sid=sid):
                request, source = request_and_source()
                mark_unknown(source, request["projected"], sid)
                result = process(request)
                self.assertEqual(result["status"], expected)
                if expected != "OK":
                    self.assertNotIn("check_request", result)

    def test_source_has_to_admit_the_selected_price(self):
        request, _ = request_and_source()
        request["projected"][HELD] = None
        self.assertEqual(process(request)["status"], "STOP")
        request, _ = request_and_source()
        request["projected"][UNUSED] = dict(nominal_cents=1_000, cents=1_250)
        self.assertEqual(process(request)["status"], "STOP")
        request, _ = request_and_source()
        row_for(request, UNUSED)["mark_usd"] = "10.00"
        self.assertEqual(process(request)["status"], "STOP")

    def test_nominal_units_and_exact_two_decimal_output(self):
        for key, value in (("nominal_cents", 10_001), ("nominal_cents", "10000"), ("cents", True), ("cents", 0)):
            with self.subTest(key=key, value=value):
                request, _ = request_and_source()
                request["projected"][HELD][key] = value
                self.assertEqual(process(request)["status"], "STOP")
        for subcent in ("100.001", "NaN", "0"):
            with self.subTest(subcent=subcent):
                request, _ = request_and_source()
                row_for(request, HELD)["mark_usd"] = subcent
                self.assertEqual(process(request)["status"], "STOP")
        request, _ = request_and_source()
        row_for(request, NEW)["mark_usd"] = "80.000"
        request["projected"][NEW]["cents"] = 10_009
        self.assertEqual(process(request)["working_marks"][1]["mark_usd"], "100.09")

    def test_key_set_and_membership(self):
        request, _ = request_and_source()
        request["projected"]["SYNTHETIC_99"] = request["projected"].pop(NEW)
        self.assertEqual(process(request)["status"], "STOP")
        request, _ = request_and_source()
        request["marks"][1] = dict(request["marks"][0])
        self.assertEqual(process(request)["status"], "STOP")
        for field in ({"ordinal": "1"}, {"ordinal": "17"}, {"active": 1}, {"active": "0", "ordinal": ""}):
            with self.subTest(field=field):
                request, _ = request_and_source()
                row_for(request, NEW).update(field)
                self.assertEqual(process(request)["status"], "STOP")
        request, _ = request_and_source()
        row_for(request, UNUSED)["ordinal"] = "16"
        self.assertEqual(process(request)["status"], "STOP")

    def test_holding_missing_from_slice_stays_unknown(self):
        request, _ = request_and_source()
        request["marks"].remove(row_for(request, RETURNING))
        request["projected"].pop(RETURNING)
        result = process(request)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn(RETURNING, result["reason"])
        request["projected"][HELD]["cents"] += 1
        self.assertEqual(process(request)["status"], "STOP")

    def test_bad_account_stops_even_alongside_expected_gap(self):
        for component, field, value in (("scalar", "nav_micro", 10_200_000_001),
                                        ("scalar", "cash_micro", True), ("rights", "amount_micro", -1),
                                        ("unsettled", "amount_micro", "125000000"),
                                        ("stock", HELD, 0), ("marks_cents", HELD, 0)):
            with self.subTest(component=component, field=field):
                request, source = request_and_source()
                mark_unknown(source, request["projected"], NEW)
                account = request["account"]
                if component == "scalar":
                    account[field] = value
                elif component in ("rights", "unsettled"):
                    account[component][0][field] = value
                else:
                    account[component][field] = value
                self.assertEqual(process(request)["status"], "STOP")
        request, _ = request_and_source()
        request["account"]["marks_cents"][KEYS[3]] = 10
        self.assertEqual(process(request)["status"], "STOP")

    def test_dates_model_and_same_close_cannot_be_substituted(self):
        for update in ({"date": "2020-02-03"}, {"model": "B"}):
            request, _ = request_and_source()
            request["account"].update(update)
            self.assertEqual(process(request)["status"], "STOP")
        for field in ({"signal": "2020-02-03"}, {"signal_at_utc": "2020-02-03T23:00:00+00:00"}):
            request, _ = request_and_source()
            row_for(request, HELD).update(field)
            self.assertEqual(process(request)["status"], "STOP")
        request, _ = request_and_source()
        request["projected"][HELD]["cents"] -= 2
        request["projected"][RETURNING]["cents"] += 5
        self.assertEqual(process(request)["status"], "STOP")


class ChainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources, _, issues = load_sources(ROOT)
        if issues:
            raise AssertionError(issues)

    def test_source_check_prepare_and_reentry(self):
        for returning, exits in ((False, [RETURNING]), (True, [])):
            with self.subTest(returning=returning):
                source, projected, account = make_case(returning=returning)
                before = copy.deepcopy((source, projected, account))
                with patch.object(self.sources["r58"], "packet", side_effect=AssertionError("packet called")):
                    stages, _ = run_chain(self.sources, source, projected, account)
                self.assertEqual((source, projected, account), before)
                self.assertEqual(list(stage_statuses(stages).values()), ["OK"] * 4)
                self.assertEqual(stages["r74"]["exits"], exits)
                self.assertEqual(stages["r74"]["equity_micro"], 1_450_000_000)
                self.assertEqual(stages["r58"]["state"]["nav_usd"], "10200")
                self.assertIn(UNUSED, stages["source"]["diagnostics"][0]["key"])
                self.assertIn(UNUSED, stages["r58"]["diagnostics"][0]["key"])
                rows = {row["security_id"]: row for row in stages["r58"]["holdings"]}
                self.assertEqual((rows[RETURNING]["held_shares"], rows[RETURNING]["mark_usd"]), ("4", "50"))
                self.assertNotIn(UNUSED, rows)

    def test_no_downstream_call_after_unknown_or_damaged_input(self):
        for source_refusal, expected in ((False, ("OK", "UNKNOWN", None, None)), (True, ("STOP", None, None, None))):
            source, projected, account = make_case()
            if source_refusal:
                source["marks"][0]["signal"] = "2020-02-03"
            else:
                mark_unknown(source, projected, HELD)
            with (patch.object(self.sources["r74"], "process", side_effect=AssertionError("R74 called")),
                  patch.object(self.sources["r58"], "process", side_effect=AssertionError("R58 called"))):
                stages, _ = run_chain(self.sources, source, projected, account)
            self.assertEqual(tuple(stage_statuses(stages).values()), expected)

    def test_missing_and_changed_pinned_inputs(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            self.assertEqual(build(root)["receipt.json"]["status"], "UNKNOWN")
            path = root / INPUTS[0]
            path.parent.mkdir(parents=True)
            path.write_bytes(b"raise AssertionError('changed module called')\n")
            out = build(root)
            self.assertEqual(out["receipt.json"]["status"], "STOP")
            self.assertEqual(set(out), {"receipt.json"})


class WeightTests(unittest.TestCase):
    def test_strict_ticks_and_relative_price_denominator(self):
        expected = {
            "issue_other_quotes": (F(6_800, 7), 972, 971, -290),
            "issue_own_quote": (F(9_200, 9), 1_022, 1_023, 230),
            "all_stock_common_quote": (F(800), 800, 801, F(11_000, 79)),
        }
        for key, example in crossing_examples().items():
            with self.subTest(key=key):
                self.assertEqual(tuple(example[f] for f in ("root_cents", "last_pass_cents", "first_breach_cents",
                                                            "first_shift_bp")), expected[key])
                self.assertLessEqual(example["last_weight"], example["cap"])
                self.assertGreater(example["weight_after"], example["cap"])
                self.assertEqual(example["price_effect"] + example["denominator_effect"], example["weight_change"])

    def test_unchanged_quote_with_changed_nav(self):
        row = crossing_examples()["issue_other_quotes"]
        self.assertEqual(row["price_effect"], 0)
        self.assertEqual(row["weight_after"], F(10_000, 99_970))
        self.assertEqual(row["denominator_effect"], F(10_000, 99_970) - F(10_000, 102_000))
        self.assertEqual(F(10_000, 80_000 + 20_000), ISSUE_CAP)

    def test_nearest_even_and_separate_rounding_change(self):
        rounding = rounding_effect((3, 5), (F(101, 2), 90), (F(203, 2), F(209, 2)), 1_000, (0,), ISSUE_CAP)
        self.assertEqual(rounding["rounded_cents"], (102, 104))
        self.assertEqual(rounding["errors_cents"], (F(1, 2), F(-1, 2)))
        self.assertNotEqual(rounding["initial_rounding_effect"], 0)
        expected = rounding["raw"]["weight_change"] + rounding["rounding"]["weight_change"] - rounding["initial_rounding_effect"]
        self.assertEqual(rounding["rounded_weight_change"], expected)
        rounding_delta = (3 * F(1, 2) - rounding["raw"]["weight_after"] * (3 - 5) / 2) / rounding["nav_rounded_cents"]
        self.assertEqual(rounding_delta, rounding["rounding"]["weight_change"])

    def test_actual_status_flips_at_both_caps(self):
        examples = rounding_examples()
        for group, cap, raw_m, rounded_m in (("issue", ISSUE_CAP, F(-3, 10), F(1, 2)),
                                             ("stock", STOCK_CAP, F(-12, 5), 4)):
            case = examples["near", group]
            self.assertEqual((case["cap"], case["raw_margin_cents"], case["rounded_margin_cents"]), (cap, raw_m, rounded_m))
            self.assertFalse(case["raw_breach"])
            self.assertTrue(case["rounded_breach"])
            self.assertFalse(case["breach_guaranteed"])

    def test_guarantee_on_all_corners_of_rounding_errors(self):
        examples = rounding_examples()
        for name in ("issue", "stock"):
            case = examples["clear", name]
            self.assertTrue(case["breach_guaranteed"])
            group, tau, money = case["group"], case["cap"], case["money_cents"]
            margins = []
            for corner in product((F(-1, 2), F(1, 2)), repeat=len(case["shares"])):
                values = [q * (p + e) for q, p, e in zip(case["shares"], case["after_cents"], corner, strict=True)]
                margins.append(sum(values[i] for i in group) - tau * (sum(values) + money))
            self.assertGreater(min(margins), 0)
            self.assertEqual(min(margins), case["raw_margin_cents"] - case["margin_error_bound_cents"])


if __name__ == "__main__":
    unittest.main()
