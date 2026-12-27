import copy
import importlib.util
import json
import sys
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from adapter import CENT_MICRO, process
from examples import A, ACTIVE, B, EXIT, IGNORED, NEW, UNUSED, make_cases, new_state, stock_row, weights
from layout import Issue, slot_checks, windows_by_signal
from run import CALENDAR, R71, calculate, read_csv, write


ROOT = ROLE.parents[4]


class DecisionTests(unittest.TestCase):
    def test_exact_book_order_and_only_required_marks(self):
        state = new_state()
        held = stock_row(state, IGNORED)
        held.update(held=1, prior_cents=held["mark_cents"])
        state["nav_micro"] += held["mark_cents"] * CENT_MICRO
        state["rows"].reverse()
        state.update(regime=2, scales={"future": "UNKNOWN"})
        before = copy.deepcopy(state)
        result = process(state)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["active_ids"], list(reversed(ACTIVE)))
        self.assertEqual(result["exits"], [EXIT, IGNORED])
        self.assertEqual(result["equity_micro"], 1_440_000_000)
        self.assertEqual(set(result["marks_cents"]), {*ACTIVE, EXIT, IGNORED})
        self.assertEqual(set(result), {"status", "active_ids", "exits", "equity_micro", "marks_cents"})
        self.assertEqual(state, before)

    def test_active_without_prior_outside_held_and_unused(self):
        probes = make_cases()
        base = process(probes["complete"])
        self.assertEqual(base["status"], "OK")
        self.assertNotIn(UNUSED, base["marks_cents"])
        self.assertNotIn(IGNORED, base["marks_cents"])
        self.assertEqual(base["exits"], [EXIT])
        first = process(probes["new_active_without_prior"])
        self.assertIn(NEW, first["active_ids"])
        self.assertEqual(first["marks_cents"][NEW], 12_345)
        self.assertNotIn(ACTIVE[-1], first["marks_cents"])
        reentry = process(probes["reentry_already_held"])
        self.assertEqual(reentry["exits"], [])
        self.assertIn(EXIT, reentry["active_ids"])
        self.assertEqual(process(probes["zero_holdings"])["equity_micro"], 0)

    def test_required_mark_missing_and_missing_prior_are_separate(self):
        probes = make_cases()
        for case, field, sid in (
            ("missing_active_without_holding", "missing_mark_ids", ACTIVE[-1]),
            ("missing_held_exit_mark", "missing_mark_ids", EXIT),
            ("missing_held_prior", "missing_prior_ids", A),
        ):
            with self.subTest(case=case):
                result = process(probes[case])
                self.assertEqual(result["status"], "UNKNOWN")
                self.assertEqual(result[field], [sid])
                self.assertNotIn("equity_micro", result)

    def test_drift_with_preserved_equity_stops_by_security(self):
        state = make_cases()["one_cent_same_aggregate"]
        rows = [r for r in state["rows"] if r["held"]]
        self.assertEqual(sum(r["held"]*r["mark_cents"] for r in rows), sum(r["held"]*r["prior_cents"] for r in rows))
        self.assertEqual(stock_row(state, A)["mark_cents"]-stock_row(state, A)["prior_cents"], 1)
        stock_row(state, ACTIVE[-1])["mark_cents"] = None
        result = process(state)
        self.assertEqual(result["status"], "STOP")
        self.assertIn(A, result["reason"])

    def test_money_components_and_missing_data(self):
        probes = make_cases()
        self.assertEqual(process(probes["double_rights"])["status"], "STOP")
        self.assertEqual(process(probes["nav_omits_pending"])["status"], "STOP")
        missing = process(probes["nav_missing"])
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertIn("nav_micro", missing["missing_fields"])
        missing = process(probes["missing_active_row"])
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertIn("active_rows", missing["missing_fields"])
        q = copy.deepcopy(probes["missing_held_prior"])
        q["cash_micro"] = q["nav_micro"] + 1
        self.assertEqual(process(q)["status"], "STOP")

    def test_rejects_bad_types_duplicate_and_excess_active(self):
        for key, value in (("held", True), ("active", 1), ("mark_cents", 0), ("prior_cents", False), ("held", -1)):
            with self.subTest(key=key, value=value):
                q = new_state()
                stock_row(q, B)[key] = value
                self.assertEqual(process(q)["status"], "STOP")
        q = new_state()
        q["rows"].append(copy.deepcopy(q["rows"][0]))
        self.assertEqual(process(q)["status"], "STOP")
        q = new_state()
        stock_row(q, EXIT)["active"] = True
        self.assertEqual(process(q)["status"], "STOP")
        for key, value in (("cash_micro", True), ("signal", "2030-02-31"), ("nav_micro", 0), ("model", "OTHER")):
            self.assertEqual(process(dict(new_state(), **{key: value}))["status"], "STOP")

    def test_absolute_import_has_no_input_access(self):
        spec = importlib.util.spec_from_file_location("r74_local_adapter_demo", ROLE / "adapter.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        query = new_state()
        with patch("builtins.open", side_effect=AssertionError("data read")), patch("io.open", side_effect=AssertionError("data read")):
            spec.loader.exec_module(module)
            actual = module.process(query)
        self.assertEqual(actual, json.loads(json.dumps(process(query))))


class StudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipt, cls.output = calculate(ROOT)

    def test_all_slots_closed_and_signal_only(self):
        r = self.receipt
        self.assertEqual(r["status"], "OK")
        self.assertEqual((r["slots"], r["slots_by_stage"], r["signals"], r["transitions"]),
                         (126, {"prefix": 18, "year": 108}, 12, 252))
        slots = self.output["slots"]
        self.assertTrue(all(row["authorization"] == "NOT_GRANTED" for row in slots))
        self.assertTrue(all(row["own_close_required"] == row["signal"] and row["price_phase_required"] == "signal" for row in slots))
        forbidden = {"held", "nav_micro", "cash_micro", "mark_cents", "prior_cents"}
        self.assertTrue(all(not forbidden.intersection(row) for row in self.output["mark_keys"] + slots))

    def test_unknown_dependency_on_frozen_keys(self):
        r = self.receipt
        self.assertEqual((r["marks"], r["active_mark_keys"], r["unknown_always_keys"], r["unknown_if_held_keys"]), (490, 192, 0, 1))
        missing = [row for row in self.output["mark_keys"] if row["projection_status"] == "UNKNOWN"]
        self.assertEqual([(row["signal"], row["security_id"], row["missing_dependency"]) for row in missing],
                         [("2020-11-30", "CUSIP.717081103", "IF_HELD")])
        self.assertEqual(r["reentry_events"], 13)

    def test_changed_authorization_or_later_close_stops(self):
        windows = windows_by_signal(read_csv(ROOT, R71 / "layout/windows.csv"), read_csv(ROOT, R71 / "layout/sessions.csv"))
        summaries = {row["signal"]: row for row in self.output["signals"]}
        for changed in ({"authorization": "GRANTED"}, {"execution": "2020-01-03"}):
            rows = read_csv(ROOT, CALENDAR)
            rows[0].update(changed)
            with self.assertRaisesRegex(Issue, "порядок"):
                slot_checks(rows, windows, summaries)

    def test_reference_preserves_account_and_marks(self):
        cases = self.output["examples"]["cases"]
        self.assertEqual(len(cases), 12)
        exact = cases["complete"]
        self.assertEqual(exact["response"]["equity_micro"], 1_340_000_000)
        self.assertEqual(exact["r58_reference"]["equity_micro"], exact["response"]["equity_micro"])
        self.assertEqual(exact["r58_reference"]["unused_missing_marks"], 1)
        self.assertEqual(cases["reentry_already_held"]["r58_reference"]["exits"], [])
        self.assertEqual(cases["one_cent_same_aggregate"]["r58_reference"]["status"], "STOP")
        self.assertEqual(cases["missing_held_prior"]["r58_reference"]["status"], "STOP")
        self.assertEqual(cases["missing_held_prior"]["response"]["status"], "UNKNOWN")

    def test_rescaling_changes_funded_weights_only(self):
        observations = {(row["case"], row["scale"]): row for row in weights()}
        scaled = observations["FIXED_MONEY", F(3, 2)]
        self.assertEqual((scaled["a_over_b"], scaled["nav_micro"], scaled["weight_a"]), (2, 10_600_000_000, F(6, 53)))
        self.assertEqual(scaled["stale_value_error_a_micro"], 352_000_000)
        self.assertLess(observations["FIXED_MONEY", F(1, 2)]["weight_change_a"], 0)
        for scale in (F(1, 2), F(1), F(3, 2)):
            self.assertEqual(observations["STOCK_ONLY", scale]["weight_change_a"], 0)


class CustodyTests(unittest.TestCase):
    def test_missing_and_changed_hash_are_distinct(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            receipt, output = calculate(root)
            self.assertEqual(receipt["status"], "UNKNOWN")
            write(root / "out", receipt, output)
            self.assertEqual(json.loads((root / "out/receipt.json").read_text())["status"], "UNKNOWN")
            missing = root / receipt["issues"][0]["key"]
            missing.parent.mkdir(parents=True)
            missing.write_text("changed\n")
            receipt, _ = calculate(root)
            self.assertEqual(receipt["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
