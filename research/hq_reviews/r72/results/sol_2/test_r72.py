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


def points(*values):
    return [{"date": f"2030-01-{i:02}", "cents": value} for i, value in enumerate(values, 2)]


def request(*values):
    return {"op": "windows", "points": points(*values)}


class Arithmetic(unittest.TestCase):
    def test_import_absolute_path_and_pure_json(self):
        source = Path(__file__).with_name("adapter.py").resolve()
        spec = importlib.util.spec_from_file_location("r72_absolute_test", source)
        module = importlib.util.module_from_spec(spec)
        cwd = Path.cwd()
        spec.loader.exec_module(module)
        self.assertEqual(Path.cwd(), cwd)
        call = request(1000, 1200, 900, 1100)
        before = deepcopy(call)
        with patch("builtins.open", side_effect=AssertionError("adapter opened file")):
            answer = module.process(call)
        self.assertEqual(answer, json.loads(json.dumps(answer)))
        self.assertEqual(call, before)
        self.assertEqual((answer["gross"], answer["drawdown"], answer["recovery"]), ("11/10", "1/4", None))

    def test_earliest_tied_peak_and_trough_and_first_recovery(self):
        answer = adapter.process(request(100, 120, 120, 90, 120, 90, 121))
        self.assertEqual((answer["drawdown"], answer["peak"], answer["trough"], answer["recovery"]),
                         ("1/4", "2030-01-03", "2030-01-05", "2030-01-06"))
        different_peaks = adapter.process(request(100, 80, 150, 120, 150))
        self.assertEqual((different_peaks["drawdown"], different_peaks["peak"], different_peaks["trough"], different_peaks["recovery"]),
                         ("1/5", "2030-01-02", "2030-01-03", "2030-01-04"))

    def test_flat_and_censored_are_distinct(self):
        answer, metrics = run.compute_chain(points(100, 100, 100))
        self.assertEqual((answer["drawdown"], answer["peak"], answer["trough"], answer["recovery"]),
                         ("0", "2030-01-02", "2030-01-02", None))
        self.assertEqual(metrics["recovery_status"], "NO_DRAWDOWN")
        answer, metrics = run.compute_chain(points(100, 90, 99))
        self.assertIsNone(answer["recovery"])
        self.assertEqual((metrics["recovery_status"], metrics["recovery_followup_end"], metrics["followup_days_after_trough"]),
                         ("RIGHT_CENSORED", "2030-01-04", 1))

    def test_telescoping_first_transition_and_remaining_minimum(self):
        answer, metrics = run.compute_chain(points(100, 90, 110, 100, 120))
        self.assertEqual((answer["gross"], metrics["daily_product"]), ("6/5", "6/5"))
        self.assertEqual((metrics["first_gross"], metrics["remaining_gross"]), ("9/10", "4/3"))
        self.assertEqual((metrics["min_close_from_signal"], metrics["min_close_from_first"], metrics["post_first_drawdown"]),
                         ("9/10", "1", "1/11"))

    def test_missing_does_not_bridge_even_if_price_returns_later(self):
        for vals, previous, missing in (((100, None, 120, None), "2030-01-02", "2030-01-03"),
                                         ((None, 110), None, "2030-01-02")):
            answer, metrics = run.compute_chain(points(*vals))
            self.assertEqual((answer["status"], answer["last_prefix_date"], answer["first_missing_date"]),
                             ("UNKNOWN", previous, missing))
            self.assertEqual(metrics, {})
            self.assertNotIn("gross", answer)

    def test_format_failures_are_stop_and_order_is_preserved(self):
        for bad in (False, 0, -1, "100", 100.0):
            answer = adapter.process(request(100, bad))
            self.assertEqual(answer["status"], "STOP")
            self.assertTrue(answer["reason"])
        for stamp in ("2030-01-01", "2030-01-02", "20300103", "2030-02-31"):
            call = request(100, None)
            call["points"][1]["date"] = stamp
            self.assertEqual(adapter.process(call)["status"], "STOP")
        self.assertEqual(adapter.process(request(100))["status"], "STOP")

    def test_unused_phase_cannot_fill_unknown_close(self):
        s, f, e = ("2030-01-02", "2030-01-03", "2030-01-04")
        sid = "SYN.01"
        window = run.Window(s, (f, e), (sid,))
        rows = []
        for phase, stamp, status, value in (
            ("signal", s, "OK", "100"),
            ("close", f, "UNKNOWN", ""),
            ("execution", f, "OK", "100"),
            ("conditional_close", f, "SCENARIO_ONLY", "105"),
            ("close", e, "OK", "110"),
        ):
            rows.append({"phase": phase, "signal": s, "date": stamp, "security_id": sid, "status": status,
                         **dict.fromkeys(run.MODES.values(), value)})
        prices = run.index_prices(rows, [window], {s: {sid}})
        chains, gaps = run.all_chains([window], prices)
        self.assertEqual([x["status"] for x in chains], ["UNKNOWN"] * 4)
        self.assertTrue(all((g["gap_kind"], g["first_missing"], g["last_prefix_date"]) == ("SOURCE_UNKNOWN", f, s) for g in gaps))
        del prices["close", s, f, sid]
        _, absent = run.all_chains([window], prices)
        self.assertTrue(all(g["gap_kind"] == "MISSING_ROW" for g in absent))

    def test_strict_five_percent_and_common_complete_keys(self):
        s, f, e = ("2030-01-02", "2030-01-03", "2030-01-04")
        window = run.Window(s, (f, e), ("TIE", "LARGE", "GAP"))
        rows = []
        for sid, mid in (("TIE", 95), ("LARGE", 94), ("GAP", 90)):
            for mode in run.MODES:
                quote = points(100, None if sid == "GAP" and mode == "0" else mid, 101)
                answer, metrics = run.compute_chain(quote)
                rows.append(dict(signal=s, security_id=sid, regime=mode, **answer, **metrics))
        summaries, example = run.comparison_rows([window], rows)
        self.assertTrue(all((r["common_complete_keys"], r["positive_final_and_drawdown_gt_5pct"],
                             r["joint_share_in_common"]) == (2, 1, "1/2") for r in summaries))
        self.assertEqual((example["security_id"], example["drawdown"]), ("LARGE", "3/50"))


class PublishedData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.hashes, _ = run.load_inputs(ROOT)
        cls.windows, cls.known = run.build_windows(cls.data["windows"], cls.data["sessions"], cls.data["universe"])
        cls.prices = run.index_prices(cls.data["prices"], cls.windows, cls.known)
        cls.chains, cls.gaps = run.all_chains(cls.windows, cls.prices)
        cls.comparisons, cls.example = run.comparison_rows(cls.windows, cls.chains)

    def test_stitched_calendar_has_252_unique_transitions(self):
        windows = self.windows
        dates = [stamp for window in windows for stamp in window.closes]
        self.assertEqual((len(windows), len(dates), len(set(dates))), (12, 252, 252))
        self.assertEqual((windows[0].signal, dates[-1]), (run.START, run.END))
        for before, after in zip(windows, windows[1:]):
            self.assertEqual(before.closes[-1], after.signal)
            self.assertEqual(len(after.active), 16)
        stitches = run.check_stitches(windows, self.prices)
        self.assertEqual(len(stitches), 11)
        self.assertTrue(all(r["same_known_prices"] + r["unknown_pairs"] == r["shared_active_keys"] for r in stitches))
        before, after = windows[:2]
        sid = min(set(before.active) & set(after.active))
        conflicting = {**self.prices, ("signal", after.signal, after.signal, sid): (1, 1, 1, 1)}
        with self.assertRaises(adapter.Refusal) as rejection:
            run.check_stitches(windows, conflicting)
        self.assertEqual(rejection.exception.response["status"], "STOP")

    def test_gaps_and_common_full_keys(self):
        self.assertEqual((len(self.chains), sum(r["status"] == "OK" for r in self.chains), len(self.gaps)), (768, 756, 12))
        self.assertEqual({(g["first_missing"], g["last_prefix_date"]) for g in self.gaps},
                         {("2020-06-12", "2020-06-11"), ("2020-10-08", "2020-10-07"), ("2020-12-14", "2020-12-11")})
        self.assertEqual(len(self.comparisons), 48)
        totals = [(sum(row["common_complete_keys"] for row in self.comparisons if row["regime"] == m),
                   sum(row["positive_final_and_drawdown_gt_5pct"] for row in self.comparisons if row["regime"] == m))
                  for m in run.MODES]
        self.assertEqual(totals, [(189, 28), (189, 45), (189, 39), (189, 36)])
        self.assertEqual((self.example["signal"], self.example["security_id"], self.example["regime"],
                          self.example["drawdown"], self.example["recovery_status"]),
                         ("2020-02-28", "CUSIP.931142103", "0", "2839/15156", "RIGHT_CENSORED"))

    def test_first_two_signals_use_physically_truncated_inputs(self):
        evidence = run.short_control(self.windows, self.prices)
        self.assertEqual(len(evidence), 256)
        self.assertTrue(all(row["same_under_next_price_change"] == 1 for row in evidence))
        signal = [row for row in evidence if row["kind"] == "signal_only"]
        first = [row for row in evidence if row["kind"] == "first_transition"]
        self.assertEqual((len(signal), len(first)), (128, 128))
        self.assertTrue(all(row["marks"] == 1 and row["gross"] == "" for row in signal))
        self.assertTrue(all(row["marks"] == 2 and row["gross"] for row in first))
        self.assertEqual({row["through"] for row in first}, {"2020-01-02", "2020-02-03"})

    def test_repeat_bytes_and_example(self):
        with tempfile.TemporaryDirectory() as temp:
            one, two = Path(temp) / "one", Path(temp) / "two"
            for out in (one, two):
                status = run.run(ROOT, out)
                self.assertEqual((status["status"], status["account_use"], status["yearly_portfolio_risk"]),
                                 ("OK", "NOT_GRANTED", "UNKNOWN"))
            self.assertEqual({p.name: p.read_bytes() for p in one.iterdir()},
                             {p.name: p.read_bytes() for p in two.iterdir()})
            saved = json.loads((one / "example.json").read_bytes())
            self.assertEqual(adapter.process(saved["request"]), saved["response"])
            with (one / "windows.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(len(list(csv.DictReader(file))), 768)

    def test_missing_or_changed_inventory_has_distinct_status(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(run.run(root, root / "missing")["status"], "UNKNOWN")
            path = root / run.INVENTORY
            path.parent.mkdir(parents=True)
            path.write_text("changed", encoding="utf-8")
            self.assertEqual(run.run(root, root / "changed")["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
