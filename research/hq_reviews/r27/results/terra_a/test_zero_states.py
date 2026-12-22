"""Изолированные проверки 30 искусственных состояний без рыночных сделок"""

import copy
import csv
import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import run

spec = importlib.util.spec_from_file_location("r26_runner_for_zero_tests", ROOT / "research/hq_reviews/r26/results/terra_a/run.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class ArtificialInputs:
    """Только синтетические даты, выпуски, цены и контрольные суммы"""

    def __init__(self):
        self.root = ROOT
        self.signals = ["2019-12-31"] + [f"2020-{month:02d}-25" for month in range(1, 12)]
        self.securities = ("CUSIP.FAKE001", "CUSIP.FAKE002")
        self.executions = {
            signal: (date.fromisoformat(signal) + timedelta(days=1)).isoformat()
            for signal in self.signals
        }
        self.windows = [dict(signal=signal, execution=self.executions[signal]) for signal in self.signals]
        self.universe = [dict(signal=signal, security_id=sid, active="1")
                         for signal in self.signals for sid in self.securities]
        self.sessions = run.csv_bytes(
            [dict(signal=signal, date=self.executions[signal]) for signal in self.signals],
            ("signal", "date"),
        )
        self.prices = run.csv_bytes([
            dict(signal=signal, date=self.executions[signal], security_id=self.securities[0],
                 source_rows="1", source_status="conditional_nominal_vendor_close", source_close_usd="10.25",
                 share_factor_from_anchor="1.0", cash_failure="false", basis_failure="false", unit="USD",
                 admissible="OK", admissible_close_usd="10.25", reason="")
            for signal in self.signals
        ], run.bridge.PRICE_REQUIRED)
        self.session_path = run.R25 + "inputs/sessions.csv"
        self.price_path = run.R25 + "results/terra_a/closes.csv"
        self.expected = {self.session_path: sha(self.sessions), self.price_path: sha(self.prices)}
        self.timeline = []

    def data(self, path):
        if path == run.R25 + "inputs/windows.csv":
            return copy.deepcopy(self.windows)
        if path == run.R25 + "inputs/universe.csv":
            return copy.deepcopy(self.universe)
        raise AssertionError(("unexpected input", path))

    def read(self, path):
        self.timeline.append(("read", path))
        if path == self.session_path:
            return self.sessions
        if path == self.price_path:
            return self.prices
        raise AssertionError(("unexpected input", path))


def csv_rows(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


class IndependentZeroStateTests(unittest.TestCase):
    def setUp(self):
        self.inputs = ArtificialInputs()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name)

    def test_each_book_passes_packet_window_price_and_separate_complete_inventory(self):
        prepared = []
        opened = []
        fills = []
        quotes = []
        gates = []
        original_prepare = run.bridge.prepare
        original_open = run.bridge.open_window
        original_fills = run.bridge.Window.fills
        original_quote = run.bridge.Window.quote
        original_gate = runner.engine.gate

        def trace_prepare(*args, **kwargs):
            self.inputs.timeline.append(("prepare",))
            packet = original_prepare(*args, **kwargs)
            prepared.append(packet)
            return packet

        def trace_open(*args, **kwargs):
            self.inputs.timeline.append(("open", args[1]))
            window = original_open(*args, **kwargs)
            opened.append(window)
            return window

        def trace_fills(window, holdings, marks, **kwargs):
            result = original_fills(window, holdings, marks, **kwargs)
            fills.append((window.signal, copy.deepcopy(holdings), copy.deepcopy(marks), kwargs, result))
            return result

        def trace_quote(window, day, security_id):
            result = original_quote(window, day, security_id)
            quotes.append((window.signal, day, security_id, result))
            return result

        def trace_gate(quote, held, pending, rights):
            result = original_gate(quote, held, pending, rights)
            gates.append((quote, held, pending, rights, result))
            return result

        with patch.object(run.bridge, "prepare", side_effect=trace_prepare), \
             patch.object(run.bridge, "open_window", side_effect=trace_open), \
             patch.object(run.bridge.Window, "fills", new=trace_fills), \
             patch.object(run.bridge.Window, "quote", new=trace_quote), \
             patch.object(runner.engine, "gate", side_effect=trace_gate):
            self.assertEqual(run.independent_zero_states(self.inputs, runner, self.output), 30)

        self.assertEqual((len(prepared), len(opened), len(fills), len(quotes), len(gates)), (30, 60, 60, 60, 30))
        first_read = next(i for i, event in enumerate(self.inputs.timeline) if event[0] == "read")
        self.assertEqual(first_read, 30)
        self.assertTrue(all(event == ("prepare",) for event in self.inputs.timeline[:first_read]))
        self.assertTrue(all(not packet.orders and len(packet.packets) == 1 and packet.packets[0]["order_count"] == "0" for packet in prepared))
        self.assertTrue(all(len(h) == 2 and marks == [] and options["inventory_complete"] is True and result == []
                            for _, h, marks, options, result in fills))
        self.assertTrue(all(q["status"] == "UNKNOWN" and q["value_usd"] is None and held == 0 and pending == 0 and rights is False
                            and result["valuation"] == "NOT_REQUIRED" for q, held, pending, rights, result in gates))

        states = csv_rows(self.output / "zero_states.csv")
        holdings = csv_rows(self.output / "zero_holdings.csv")
        expected_keys = {(model, signal) for signal in self.inputs.signals[2:] for model in ("B", "H", "M")}
        self.assertEqual(len(states), 30)
        self.assertEqual({(row["model"], row["signal"]) for row in states}, expected_keys)
        self.assertEqual(len(holdings), 60)
        self.assertEqual(len({(row["model"], row["signal"], row["security_id"]) for row in holdings}), 60)
        grouped = defaultdict(list)
        for row in holdings:
            self.assertEqual((row["origin"], row["held_shares"], row["mark_usd"]), ("SYNTHETIC_ISOLATED", "0", ""))
            grouped[(row["model"], row["signal"])].append({name: row[name] for name in ("model", "signal", "security_id", "held_shares", "mark_usd")})
        self.assertEqual(set(grouped), expected_keys)
        self.assertTrue(all({row["security_id"] for row in items} == set(self.inputs.securities) for items in grouped.values()))
        self.assertEqual(len({row["snapshot_sha256"] for row in states}), 30)
        self.assertEqual(len({row["manifest_sha256"] for row in states}), 30)
        self.assertEqual(len({row["orders_sha256"] for row in states}), 1)
        for row in states:
            key = row["model"], row["signal"]
            self.assertEqual((row["origin"], row["cash_usd"], row["nav_usd"], row["unsettled_usd"], row["rights_usd"]),
                             ("SYNTHETIC_ISOLATED", "100000", "100000", "0", "0"))
            self.assertEqual((row["explicit_complete_inventory"], row["securities"], row["orders"], row["queues"]),
                             ("1", "2", "none", "empty"))
            self.assertEqual((row["source_price_status"], row["synthetic_missing_price_status"], row["valuation"], row["execution"], row["old_rights"], row["check"]),
                             ("OK", "UNKNOWN", "NOT_REQUIRED", "NOT_REQUIRED", "NO_OLD_RIGHTS", "PASS"))
            self.assertEqual(row["execution_date"], self.inputs.executions[row["signal"]])
            state = dict(model=row["model"], signal=row["signal"], nav_usd=row["nav_usd"], settled_usd=row["cash_usd"],
                         unsettled_usd=row["unsettled_usd"], rights_usd=row["rights_usd"])
            snapshot = {"state": state, "holdings": grouped[key], "orders": [], "unsettled": [], "rights": [], "complete": True}
            raw = json.dumps(snapshot, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
            self.assertEqual(row["snapshot_sha256"], sha(raw))
        observed_quotes = Counter((s, d, sid, q["status"]) for s, d, sid, q in quotes)
        self.assertEqual(len(observed_quotes), 20)
        for signal in self.inputs.signals[2:]:
            for expected_status in ("OK", "UNKNOWN"):
                self.assertEqual(observed_quotes[(signal, self.inputs.executions[signal], self.inputs.securities[0], expected_status)], 3)

    def test_prepare_failure_cannot_emit_successful_states(self):
        with patch.object(run.bridge, "prepare", side_effect=run.bridge.Stop("synthetic prepare failure")):
            with self.assertRaisesRegex(run.bridge.Stop, "synthetic prepare failure"):
                run.independent_zero_states(self.inputs, runner, self.output)
        self.assertFalse((self.output / "zero_states.csv").exists())
        self.assertFalse((self.output / "zero_holdings.csv").exists())
        self.assertEqual(self.inputs.timeline, [])

    def test_open_failure_cannot_emit_successful_states(self):
        with patch.object(run.bridge, "open_window", side_effect=run.bridge.Stop("synthetic window failure")):
            with self.assertRaisesRegex(run.bridge.Stop, "synthetic window failure"):
                run.independent_zero_states(self.inputs, runner, self.output)
        self.assertFalse((self.output / "zero_states.csv").exists())
        self.assertFalse((self.output / "zero_holdings.csv").exists())

    def test_changed_calendar_sha_and_incomplete_universe_stop(self):
        self.inputs.expected[self.inputs.session_path] = "0" * 64
        with self.assertRaises(run.bridge.Stop):
            run.independent_zero_states(self.inputs, runner, self.output)
        self.assertFalse((self.output / "zero_states.csv").exists())
        self.inputs.expected[self.inputs.session_path] = sha(self.inputs.sessions)
        self.inputs.universe = [r for r in self.inputs.universe if r["signal"] != self.inputs.signals[2]]
        with self.assertRaisesRegex(ValueError, "inventory incomplete"):
            run.independent_zero_states(self.inputs, runner, self.output)
        self.assertFalse((self.output / "zero_states.csv").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
