import copy
import csv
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

from adapter import CALENDAR, DATES, FIRSTS, START_MICRO, process
from examples import EQUALITY, bound_examples, make_request, micro
from run import INPUTS, SESSIONS, build, denominator_comparison, runs


ROOT = ROLE.parents[4]


class ContractTests(unittest.TestCase):
    def test_calendar_and_first_sessions_match_the_pinned_rows(self):
        with (ROOT / SESSIONS).open(newline="", encoding="utf-8") as file:
            dated = [(r["signal"], r["date"]) for r in csv.DictReader(file)]
        self.assertEqual(list(CALENDAR), dated)
        first = {}
        for signal, day in dated:
            first.setdefault(signal, day)
        self.assertEqual(FIRSTS, tuple(first.items()))
        self.assertEqual((len(DATES), len(set(DATES)), len(FIRSTS)), (252, 252, 12))

    def test_independent_import_and_no_input_mutation(self):
        spec = importlib.util.spec_from_file_location("r76_test_exposure", ROLE / "adapter.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        request = make_request("H")
        before = copy.deepcopy(request)
        with patch("builtins.open", side_effect=AssertionError("data read")), patch("io.open", side_effect=AssertionError("data read")):
            spec.loader.exec_module(module)
            actual = module.process(request)
        self.assertEqual(actual, json.loads(json.dumps(actual)))
        self.assertEqual(actual["status"], "OK")
        self.assertEqual(request, before)

    def test_incomplete_gate_produces_no_annual_statistics(self):
        request = dict(make_request("H"), complete=False, rows="unavailable")
        result = process(request)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(set(result), {"status", "reason"})
        self.assertEqual(process(dict(request, complete=0))["status"], "STOP")
        self.assertEqual(process(dict(request, complete=1))["status"], "STOP")
        self.assertEqual(process(dict(request, regime=0))["status"], "STOP")

    def test_missing_date_or_measure_is_unknown_at_the_boundary(self):
        request = make_request("H")
        request["rows"][1]["equity_micro"] = None
        del request["rows"][2]
        result = process(request)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn("equity_micro", result["reason"])
        self.assertIn("2020-01-03", result["reason"])
        self.assertNotIn("gross_bp", result)
        request = make_request("H")
        del request["rows"][4]["date"]
        result = process(request)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn(DATES[4], result["reason"])

    def test_bad_date_order_and_extra_values_stop_even_with_a_gap(self):
        def duplicate(rows):
            rows[1]["date"] = rows[0]["date"]

        def swap(rows):
            rows[2], rows[3] = rows[3], rows[2]

        def extra(rows):
            rows[1]["date"] = "2020-01-04"

        for mutate in (duplicate, swap, extra):
            with self.subTest(mutation=mutate.__name__):
                request = make_request("H")
                del request["rows"][10]
                mutate(request["rows"])
                self.assertEqual(process(request)["status"], "STOP")

    def test_off_window_on_signal_pending_first_and_on_ordinary_close(self):
        for day in ("2020-01-03", "2020-01-31", "2020-02-04"):
            for key in ("buy_micro", "sell_micro"):
                with self.subTest(day=day, key=key):
                    request = make_request("H")
                    row = next(row for row in request["rows"] if row["date"] == day)
                    row[key] = 1
                    result = process(request)
                    self.assertEqual(result["status"], "STOP")
                    self.assertIn(day, result["reason"])

    def test_money_is_integer_and_nav_positive(self):
        for updates in ({"nav_micro": 0}, {"equity_micro": True}, {"buy_micro": False},
                        {"sell_micro": -1}, {"largest_micro": "9000000000"}):
            with self.subTest(updates=updates):
                request = make_request("H")
                request["rows"][0].update(updates)
                self.assertEqual(process(request)["status"], "STOP")

    def test_known_bad_concentration_not_hidden_by_unavailable_amount(self):
        for updates in ({"largest_micro": 0}, {"equity_micro": micro(200_000)},
                        {"largest_micro": micro(200_000), "equity_micro": None},
                        {"largest_micro": micro(99_000), "nav_micro": None}):
            with self.subTest(updates=updates):
                request = make_request("H")
                request["rows"][0].update(updates)
                self.assertEqual(process(request)["status"], "STOP")


class MeasurementTests(unittest.TestCase):
    def test_turnover_identity_and_distribution_by_signal(self):
        request = make_request("H")
        result = process(request)
        self.assertEqual((result["buy_micro"], result["sell_micro"], result["gross_micro"]),
                         (micro(94_000), micro(23_000), micro(117_000)))
        self.assertEqual((result["gross_bp"], result["half_gross_bp"], result["signal_gross_bp"]),
                         ("11700", "5850", "10880"))
        self.assertEqual((result["net_abs_micro"], result["replacement_micro"]), (micro(81_000), micro(36_000)))
        for window in result["by_signal"]:
            self.assertEqual(window["gross_micro"], window["replacement_micro"] + window["net_abs_micro"])
            self.assertEqual(window["replacement_micro"], 2 * min(window["buy_micro"], window["sell_micro"]))
        expected = sum(F(10_000 * row["equity_micro"], row["nav_micro"]) for row in request["rows"]) / 252
        self.assertEqual(F(result["mean_equity_bp"]), expected)

    def test_pre_signal_nav_is_distinct_from_the_filled_close(self):
        request = make_request("H")
        result = process(request)
        self.assertEqual(result["by_signal"][0]["nav_before_micro"], START_MICRO)
        filled_close = next(r for r in request["rows"] if r["date"] == "2020-02-03")
        filled_close["nav_micro"] = micro(135_000)
        self.assertEqual(process(request)["signal_gross_bp"], result["signal_gross_bp"])
        signal = next(r for r in request["rows"] if r["date"] == "2020-01-31")
        signal["nav_micro"] = micro(130_000)
        changed = process(request)
        expected = F(10_880) - F(2_080) + F(10_000 * 26_000, 130_000)
        self.assertEqual(F(changed["signal_gross_bp"]), expected)
        self.assertEqual(changed["gross_bp"], "11700")

    def test_policy_order_reverses_at_the_effective_denominator(self):
        books = {model: process(make_request(model)) for model in ("H", "M")}
        h, m = books["H"], books["M"]
        self.assertEqual((m["gross_bp"], m["signal_gross_bp"]), ("11300", "12225"))
        self.assertGreater(F(h["gross_bp"]), F(m["gross_bp"]))
        self.assertLess(F(h["signal_gross_bp"]), F(m["signal_gross_bp"]))
        comparison = denominator_comparison(books)
        self.assertLess(F(1), F(comparison["gross_ratio"]))
        self.assertLess(F(comparison["gross_ratio"]), F(comparison["effective_nav_ratio"]))

    def test_equal_annual_sides_counts_and_different_runs(self):
        h, b, m = (process(make_request(model)) for model in ("H", "B", "M"))
        for key in ("buy_micro", "sell_micro", "gross_micro"):
            self.assertEqual(h[key], b[key])
        for result in (h, b):
            self.assertEqual(tuple(result[k] for k in ("equity_days", "issue_days", "joint_days", "any_days")),
                             (6, 6, 5, 7))
            self.assertEqual(result["any_days"], result["equity_days"] + result["issue_days"] - result["joint_days"])
        self.assertEqual((h["longest_any"], b["longest_any"], m["longest_any"]), (7, 1, 0))
        self.assertEqual(runs(make_request("H")), [{"first": "2020-01-23", "last": "2020-01-31", "days": 7}])
        self.assertEqual(len(runs(make_request("B"))), 7)
        self.assertEqual(tuple(result["signal_closes"]["any_days"] for result in (h, b, m)), (1, 0, 0))
        self.assertEqual(m["any_days"], 0)

    def test_exact_caps_and_one_micro_over_either(self):
        for greater, expected in ((None, (0, 0)), ("equity_micro", (1, 0)), ("largest_micro", (0, 1))):
            with self.subTest(greater=greater):
                request = make_request("M")
                row = next(row for row in request["rows"] if row["date"] == EQUALITY)
                self.assertEqual((5 * row["equity_micro"], 10 * row["largest_micro"]),
                                 (4 * row["nav_micro"], row["nav_micro"]))
                if greater:
                    row[greater] += 1
                result = process(request)
                self.assertEqual((result["equity_days"], result["issue_days"]), expected)

    def test_zero_equity_and_zero_turnover(self):
        request = make_request("M")
        for row in request["rows"]:
            row.update(equity_micro=0, largest_micro=0, buy_micro=0, sell_micro=0)
        result = process(request)
        for key in ("gross_bp", "half_gross_bp", "signal_gross_bp", "mean_equity_bp"):
            self.assertEqual(result[key], "0")
        self.assertEqual(result["longest_any"], 0)

    def test_two_value_witnesses_attain_the_count_bounds(self):
        report = bound_examples(make_request("H"))
        final = report["closing_bounds"][-1]
        limits = (final["min_issues_above_10pct"], final["max_issues_above_10pct"])
        self.assertEqual(limits, (1, 8))
        for witness, expected in zip(report["same_totals"], limits, strict=True):
            values = witness["values_micro"].values()
            self.assertEqual(max(values), final["largest_micro"])
            self.assertEqual(sum(values), final["equity_micro"])
            self.assertEqual(sum(10 * value > final["nav_micro"] for value in values), expected)


class ReproductionTests(unittest.TestCase):
    def test_missing_and_changed_pinned_inputs(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            self.assertEqual(build(root)["receipt.json"]["status"], "UNKNOWN")
            path = root / INPUTS[0]
            path.parent.mkdir(parents=True)
            path.write_bytes(b"signal,date\n")
            out = build(root)
            self.assertEqual(out["receipt.json"]["status"], "STOP")
            self.assertEqual(set(out), {"receipt.json"})

    def test_deliverables_include_success_and_both_refusal_statuses(self):
        artifacts = build(ROOT)
        self.assertEqual(set(artifacts), {"analysis.json", "bounds.json", "example.json", "receipt.json",
                                          "refusals.json", "section.md"})
        self.assertEqual(artifacts["receipt.json"]["status"], "OK")
        self.assertEqual(set(artifacts["receipt.json"]["refusal_statuses"].values()), {"UNKNOWN", "STOP"})
        self.assertEqual(process(artifacts["example.json"]["request"]), artifacts["example.json"]["response"])


if __name__ == "__main__":
    unittest.main()
