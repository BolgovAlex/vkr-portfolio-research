import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import experiment as e
import roster
import run


ROOT = Path(__file__).resolve().parents[5]


def request(**changes):
    return {"op": "continuation", "stage": "prefix", "outcome": "DEPENDENT_UNKNOWN", "completed": 21, **changes}


class Continuation(unittest.TestCase):
    def test_isolated_import_and_json_roundtrip(self):
        source = Path(__file__).with_name("adapter.py").resolve()
        spec = importlib.util.spec_from_file_location("r74_absolute_test", source)
        module = importlib.util.module_from_spec(spec)
        cwd = Path.cwd()
        spec.loader.exec_module(module)
        self.assertEqual(cwd, Path.cwd())
        call = request()
        before = deepcopy(call)
        with patch("builtins.open", side_effect=AssertionError("adapter opened file")):
            answer = module.process(call)
        self.assertEqual(call, before)
        self.assertEqual(answer, json.loads(json.dumps(answer)))
        self.assertEqual(answer, {"status": "OK", "action": "LOCAL_STOP", "skip_year": True, "retain_complete": True})

    def test_all_outcomes_at_both_ends_of_each_stage(self):
        for stage, total in adapter.TOTAL.items():
            groups = ((adapter.CONTINUE, ("NEXT", "ACCEPT")), (adapter.LOCAL, ("LOCAL_STOP",) * 2),
                      (adapter.GLOBAL, ("GLOBAL_STOP",) * 2), ({"CLOCK"}, ("TIME_STOP",) * 2))
            for outcomes, actions in groups:
                for outcome in outcomes:
                    for completed, action in zip((0, total), actions, strict=True):
                        with self.subTest(stage=stage, outcome=outcome, completed=completed):
                            result = adapter.process(request(stage=stage, outcome=outcome, completed=completed))
                            self.assertEqual((result["status"], result["action"]), ("OK", action))
                            self.assertIs(result["skip_year"], stage == "prefix" and action == "LOCAL_STOP")
                            self.assertIs(result["retain_complete"], action != "GLOBAL_STOP")

    def test_invalid_is_stop_and_absent_is_unknown(self):
        for field, raw in (("completed", True), ("completed", -1), ("completed", 23),
                           ("completed", "21"), ("stage", "yearly"), ("outcome", []), ("outcome", "LOW_CASH")):
            result = adapter.process(request(**{field: raw}))
            self.assertEqual((result["status"], result["key"]), ("STOP", field))
            self.assertTrue(result["reason"])
        for field in ("stage", "outcome", "completed"):
            call = request()
            del call[field]
            result = adapter.process(call)
            self.assertEqual((result["status"], result["key"]), ("UNKNOWN", field))


class Logs(unittest.TestCase):
    def test_ordinary_refusal_and_local_calendars(self):
        traces, boundaries = e.synthetic_checks()
        by_name = {r["case"]: r for r in traces}
        self.assertEqual(by_name["ORDINARY_REFUSAL"]["action"], "NEXT")
        for case in ("REQUIRED_EXIT_LAST_PREFIX_CLOSE", "MISSING_DEPENDENT_QUOTE_LAST_PREFIX"):
            row = by_name[case]
            self.assertEqual((row["action"], row["skip_year"], row["local_detected_by_short_control"]), ("LOCAL_STOP", True, 1))
        self.assertEqual(by_name["REQUIRED_EXIT_LAST_PREFIX_CLOSE"]["completed"], 22)
        self.assertEqual(by_name["MISSING_DEPENDENT_QUOTE_LAST_PREFIX"]["completed"], 21)
        late = by_name["MISSING_DEPENDENT_QUOTE_AFTER_PREFIX"]
        self.assertEqual((late["action"], late["skip_year"], late["local_detected_by_short_control"]), ("LOCAL_STOP", False, 0))
        h, b = boundaries
        self.assertNotEqual(h["own_last_verified"], h["last_shared_verified"])
        self.assertEqual(h["last_shared_verified"], b["own_last_verified"])
        self.assertEqual((h["own_completed"], h["common_completed"]), (5, 2))

    def test_integrity_errors_have_precedence(self):
        traces, _ = e.synthetic_checks()
        index = {r["case"]: r for r in traces}
        for name in ("PROOF_ERROR_CLAIMED_LOCAL", "LEDGER_ERROR", "CALENDAR_REPLACED", "START_CONFIRMATION_LOST",
                     "PREFIX_REPLACED_CLAIMED_LOCAL", "NO_PREFIX_PROOF_CLAIMED_LOCAL", "CLOCK_AND_SHARED_CONFLICT",
                     "MISSING_WITHOUT_PROVEN_DEPENDENCE", "DIRTY_CLOCK"):
            row = index[name]
            self.assertEqual(row["action"], "GLOBAL_STOP")
            self.assertIs(row["retain_complete"], False)
        self.assertEqual(index["START_CONFIRMATION_LOST"]["attempt_spent"], 1)
        self.assertEqual(index["MATCHED_PREFIX_GATE"]["action"], "NEXT")

    def test_clock_exact_and_below_threshold(self):
        for field, bound in (("command_ms", e.COMMAND_MS), ("attempt_ms", e.ATTEMPT_MS), ("wall_left_ms", 0)):
            edge = e.event_at("prefix", 2, close_verified=False, clock={field: bound, "clean": True})
            stopped = e.inspect_log("prefix", edge)
            self.assertEqual((stopped["action"], stopped["completed"], stopped["retain_complete"]), ("TIME_STOP", 1, True))
            prior = bound + 1 if field == "wall_left_ms" else bound - 1
            safe = e.inspect_log("prefix", e.event_at("prefix", 2, clock={field: prior, "clean": True}))
            self.assertEqual((safe["action"], safe["completed"]), ("NEXT", 2))
        continued = edge + [e.synthetic_rows("prefix", 3)[-1]]
        self.assertEqual(e.inspect_log("prefix", continued)["outcome"], "LEDGER_MISMATCH")


class PinnedSchedule(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.hashes, _ = roster.load_inputs(ROOT)
        cls.seats = roster.validate_calendar(cls.data["calendar"], cls.data["windows"], cls.data["sessions"])
        cls.stops = roster.stop_counts(cls.seats)
        cls.events, cls.books, cls.pairs = e.coverage_examples(cls.seats)

    def test_full_calendar_and_all_dependency_counts(self):
        self.assertEqual(Counter(seat.stage for seat in self.seats), {"prefix": 18, "year": 108})
        self.assertEqual(Counter(seat.model for seat in self.seats), dict.fromkeys(roster.MODELS, 42))
        self.assertTrue(all(row["authorization"] == "NOT_GRANTED" for row in self.stops))
        for stage, total in adapter.TOTAL.items():
            for regime in roster.MODES:
                for model in roster.MODELS:
                    chain = [seat for seat in self.seats if (seat.stage, seat.regime, seat.model) == (stage, regime, model)]
                    self.assertEqual(sum(s.through_end - s.through_signal for s in chain), total)
        for row in self.stops:
            self.assertEqual(row["local_remaining_independent"] + row["local_remaining_dependent"], 126 - row["slot"])
            self.assertEqual(row["global_remaining_forbidden"], 126 - row["slot"])
            self.assertEqual(row["global_forbidden_if_current_unissued"], 127 - row["slot"])
            self.assertEqual(row["local_year_slots_skipped"], 12 if row["stage"] == "prefix" else 0)
        first, last = self.stops[0], self.stops[-1]
        self.assertEqual((first["local_remaining_independent"], first["local_remaining_dependent"]), (112, 13))
        self.assertEqual((last["local_remaining_dependent"], last["local_terminal_result"]), (0, "UNKNOWN"))

    def test_calendar_reordering_or_grant_is_stop(self):
        data = self.data
        rows = data["calendar"]
        changed = ([rows[1], rows[0], *rows[2:]],
                   [{**rows[0], "authorization": "GRANTED"}, *rows[1:]], rows[:-1])
        for variant, status in zip(changed, ("STOP", "STOP", "UNKNOWN"), strict=True):
            with self.assertRaises(adapter.Refusal) as rejection:
                roster.validate_calendar(variant, data["windows"], data["sessions"])
            self.assertEqual(rejection.exception.response["status"], status)

    def test_bounds_and_evidentiary_value_of_retained_outcomes(self):
        books = {(r["case"], r["model"]): r for r in self.books}
        ordinary = books["LOCAL_PREFIX_AND_LOCAL_YEAR", "H"]
        self.assertEqual((ordinary["outcomes_min"], ordinary["outcomes_max"], ordinary["missing_mass_min"]), (1, 2, "4/9"))
        twice = books["TWO_LOCAL_ON_H", "H"]
        self.assertEqual((twice["outcomes_max"], twice["missing_mass_min"], twice["missing_mass_max"]), (1, "5/9", "1"))
        clean = books["LOCAL_AND_PURE_CLOCK", "H"]
        self.assertEqual((clean["outcomes_min"], clean["outcomes_max"], clean["bad_mass_lower"],
                          clean["loss_limit_verdict"], clean["point_risk_status"]), (1, 1, "1/9", "FAIL", "UNKNOWN"))
        equal = books["LOCAL_AND_PURE_CLOCK", "M"]
        self.assertEqual((equal["known_terminal_micro"], equal["bad_mass_lower"], equal["loss_limit_verdict"]),
                         ("75000000000", "0", "UNKNOWN"))
        for model in roster.MODELS:
            broken = books["LOCAL_AND_SHARED_BREAK", model]
            self.assertEqual((broken["outcomes_min"], broken["outcomes_max"], broken["missing_mass_min"],
                              broken["loss_limit_verdict"]), (0, 0, "1", "UNKNOWN"))
        pair = next(r for r in self.pairs if r["case"] == "LOCAL_AND_PURE_CLOCK" and r["pair"] == "H-M")
        self.assertEqual((pair["matched_regimes"], pair["matched_count_min"], pair["matched_count_max"]), ("0", 1, 1))

    def test_older_unverified_or_skipped_year_cannot_be_substituted(self):
        with self.assertRaises(adapter.Refusal) as missing:
            e.coverage_after(self.seats, [(19, "CLOCK", 0)], [])
        self.assertEqual(missing.exception.response["key"], "receipts")
        with self.assertRaises(adapter.Refusal) as skipped:
            e.coverage_after(self.seats, [(2, "DEPENDENT_UNKNOWN", 21), (7, "CLOCK", 0)], [])
        self.assertEqual(skipped.exception.response["key"], "7")
        false_receipt = {**e.receipt(0, "H", 74_000_000_000), "completed": 22, "stage": "prefix"}
        with self.assertRaises(adapter.Refusal):
            e.coverage_after(self.seats, [(19, "CLOCK", 0)], [false_receipt])

    def test_repeat_and_example(self):
        with tempfile.TemporaryDirectory() as temp:
            one, two = Path(temp) / "one", Path(temp) / "two"
            for out in (one, two):
                status = run.run(ROOT, out)
                self.assertEqual((status["status"], status["budget_granted"], status["yearly_outcomes"]), ("OK", 0, "UNKNOWN"))
            self.assertEqual({p.name: p.read_bytes() for p in one.iterdir()},
                             {p.name: p.read_bytes() for p in two.iterdir()})
            demo = json.loads((one / "example.json").read_bytes())
            self.assertEqual(adapter.process(demo["request"]), demo["response"])
            with (one / "stops.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(len(list(csv.DictReader(file))), 126)

    def test_missing_and_changed_inventory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(run.run(root, root / "missing")["status"], "UNKNOWN")
            path = root / roster.INVENTORY
            path.parent.mkdir(parents=True)
            path.write_text("changed", encoding="utf-8")
            self.assertEqual(run.run(root, root / "changed")["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
