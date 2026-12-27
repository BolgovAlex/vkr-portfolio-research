import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import run


ROOT = Path(__file__).resolve().parents[5]


def example():
    return run.request_for(1, "2030-01-07", [
        {"t": 0, "date": "2030-01-02", "scale": "1", "signal": 1, "next_close": 0},
        {"t": 1, "date": "2030-01-03", "scale": "17/20", "signal": 0, "next_close": 1},
        {"t": 2, "date": "2030-01-04", "scale": "2", "signal": 1, "next_close": 0},
        {"t": 3, "date": "2030-01-07", "scale": "7/4", "signal": 0, "next_close": 1},
    ])


class Slice(unittest.TestCase):
    def test_absolute_import_uses_only_request_and_preserves_input(self):
        source = Path(__file__).with_name("adapter.py").resolve()
        spec = importlib.util.spec_from_file_location("r71_abs_test", source)
        module = importlib.util.module_from_spec(spec)
        cwd = Path.cwd()
        spec.loader.exec_module(module)
        self.assertEqual(Path.cwd(), cwd)
        request = example()
        request["unused_future"] = {"scale": "-123"}
        request["timeline"][-1]["unused_future"] = "irrelevant"
        previous = deepcopy(request)
        with patch("builtins.open", side_effect=AssertionError("adapter opened file")):
            answer = module.process(request)
        self.assertEqual(answer, {"status": "OK", "t": 3, "date": "2030-01-07", "scale": "7/4", "signal": 0, "next_close": 1})
        self.assertEqual(request, previous)
        self.assertEqual(json.loads(json.dumps(answer)), answer)

    def test_initial_boundary_is_accepted(self):
        full = example()["timeline"]
        answer = adapter.process(run.request_for(0, full[0]["date"], full[:1]))
        self.assertEqual(answer, {"status": "OK", **full[0]})

    def test_explicit_tail_and_truncated_current_have_distinct_statuses(self):
        day = "2030-01-04"
        full = example()["timeline"]
        for rows, expected in ((full, "STOP"), (full[:2], "UNKNOWN"), ([], "UNKNOWN")):
            with self.subTest(expected=expected, rows=len(rows)):
                response = adapter.process(run.request_for(2, day, rows))
                self.assertEqual(response["status"], expected)
                self.assertTrue(response["reason"])
                self.assertNotIn("t", response)

    def test_numbers_and_phases_reject_bool_conflicts_and_nonpositive_scale(self):
        replacements = (
            (0, "t", False), (1, "signal", False), (1, "next_close", True), (0, "t", 1),
            (0, "signal", 0), (0, "scale", "2"), (1, "next_close", 0), (2, "next_close", 1),
            (1, "scale", "0"), (1, "scale", "-1/4"), (1, "scale", "1/0"), (1, "scale", "1.5"),
            (1, "scale", 1), (2, "date", "2030-01-03"), (2, "date", "20300104"),
        )
        for step, field, value in replacements:
            with self.subTest(step=step, field=field, value=value):
                request = example()
                request["timeline"][step][field] = value
                self.assertEqual(adapter.process(request)["status"], "STOP")
        request = example()
        request["regime"] = True
        self.assertEqual(adapter.process(request)["status"], "STOP")

    def test_missing_values_are_unknown(self):
        for missing in (None, "", "UNKNOWN"):
            request = example()
            request["timeline"][1]["scale"] = missing
            response = adapter.process(request)
            self.assertEqual((response["status"], response["key"]), ("UNKNOWN", "timeline/1/scale"))

    def test_future_row_is_not_pulled_by_cut(self):
        timeline = example()["timeline"]
        cut = run.cut_at(run.without_tail(timeline[:3]), timeline[2]["date"])
        self.assertEqual(cut, timeline[:3])

    def test_empty_state_swap_stops_before_adapter_call(self):
        state = {"model": "M", "regime": 0, "start_date": run.START, "payload": {}}
        before = deepcopy(state)
        with patch.object(adapter, "process", side_effect=AssertionError("state crossed into adapter")):
            answer = run.synthetic_state_slice("M", state, example())
        self.assertEqual((answer["status"], answer["key"]), ("STOP", "state"))
        self.assertEqual(state, before)


class PublishedLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.hashes, cls.meta = run.load_inputs(ROOT)
        cls.grid = run.build_calendar(cls.data["windows"], cls.data["sessions"])
        cls.factors, cls.timelines = run.load_scale(cls.data["scale"], cls.grid)
        cls.checks = run.prefix_checks(cls.grid, cls.factors, cls.timelines)

    def test_calendar_has_unique_ordered_dates_and_eleven_shared_signal_dates(self):
        grid = self.grid
        self.assertEqual([row["t"] for row in grid], list(range(253)))
        self.assertEqual(len({row["date"] for row in grid}), len(grid))
        self.assertEqual((grid[0]["date"], grid[-1]["date"]), (run.START, run.END))
        self.assertEqual((sum(r["signal"] for r in grid), sum(r["next_close"] for r in grid)), (12, 12))
        self.assertEqual(sum(r["signal"] == 1 and r["t"] > 0 for r in grid), 11)
        self.assertEqual((grid[21]["date"], grid[21]["valuation_window"], grid[21]["phase_order"]),
                         ("2020-01-31", run.START, "valuation_at_close|signal_after_valuation"))
        self.assertEqual((grid[22]["date"], grid[22]["limit_for_signal"], grid[22]["phase_order"]),
                         (run.SHORT_END, "2020-01-31", "limit_check_at_close|valuation_at_close"))
        self.assertEqual(run.verify_layout(self.data, grid),
                         {"mark_keys": 490, "execution_keys": 490, "close_keys": 10319, "unknown_close_keys": 43})

    def test_annual_and_short_resources_are_separate(self):
        plan = run.obligations(self.grid)
        self.assertEqual(len({(r["model"], r["regime"]) for r in plan}), 9)
        self.assertEqual(sum(r["annual_decision_slots"] for r in plan), 108)
        self.assertEqual(sum(r["annual_transitions"] for r in plan), 2268)
        for row in plan:
            self.assertEqual((row["short_marks"], row["short_signal_checks"], row["short_transitions"]), (23, 2, 22))
            self.assertEqual((row["planned_initial_nav_micro"], row["planned_initial_positions"]), (100_000_000_000, 0))
            self.assertEqual((row["resource_status"], row["annual_outcome"]), ("NOT_GRANTED", "UNKNOWN"))

    def test_three_regimes_repeat_all_physical_and_mutated_prefixes(self):
        for name in ("physical_files", "changed_next_scale"):
            source = [r for r in self.checks if r["case"] == name]
            self.assertEqual(len({(r["regime"], r["through"]) for r in source}), 72)
            self.assertTrue(all(r["result_date"] == r["through"] and r["rows_sent"] == r["result_t"] + 1 for r in source))
        for regime in run.MASSES:
            diagnosed = {r["case"]: r for r in self.checks if r["regime"] == regime}
            self.assertEqual(diagnosed["truncated_current"]["status"], "UNKNOWN")
            self.assertEqual(diagnosed["missing_inner_step"]["status"], "STOP")
            reindexed = diagnosed["missing_calendar_date_reindexed"]
            self.assertEqual((reindexed["standalone_status"], reindexed["status"]), ("OK", "STOP"))
            self.assertEqual(diagnosed["unfiltered_tail"]["status"], "STOP")
        swaps = [r for r in self.checks if r["case"] == "synthetic_state_swap"]
        self.assertEqual(len(swaps), 18)
        self.assertTrue(all(r["status"] == "STOP" and r["regime"] != r["state_regime"] for r in swaps))

    def test_layout_refuses_missing_or_duplicated_sessions(self):
        rows = self.data["sessions"]
        with self.assertRaises(adapter.Refusal) as missing:
            run.build_calendar(self.data["windows"], rows[1:])
        self.assertEqual(missing.exception.response["status"], "UNKNOWN")
        with self.assertRaises(adapter.Refusal) as duplicate:
            run.build_calendar(self.data["windows"], [rows[1], *rows[1:]])
        self.assertEqual(duplicate.exception.response["status"], "STOP")

    def test_replay_is_byte_identical(self):
        with tempfile.TemporaryDirectory() as temp:
            one, two = Path(temp) / "one", Path(temp) / "two"
            for path in (one, two):
                status = run.run(ROOT, path)
                self.assertEqual((status["status"], status["new_runs"], status["yearly_outcomes"]),
                                 ("OK", "NOT_GRANTED", "UNKNOWN"))
            self.assertEqual({p.name: p.read_bytes() for p in one.iterdir()},
                             {p.name: p.read_bytes() for p in two.iterdir()})
            saved = json.loads((one / "example.json").read_bytes())
            self.assertEqual(adapter.process(saved["request"]), saved["response"])
            with (one / "calendar.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(len(list(csv.DictReader(file))), 759)

    def test_missing_or_changed_inventory_produces_status(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(run.run(root, root / "missing")["status"], "UNKNOWN")
            path = root / run.INVENTORY
            path.parent.mkdir(parents=True)
            path.write_text("changed", encoding="utf-8")
            self.assertEqual(run.run(root, root / "changed")["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
