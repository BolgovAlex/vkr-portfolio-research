import csv
import importlib.util
import inspect
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from execution import prepare, prepare_one_cent, settle
from flows import comparison_axis, read_flows, window_outputs
from run import R105, fixture_module, read_rows, run
from stress import evaluate, price_group

ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / R105).is_dir())
MARKS = {"T000": 1000, "T001": 2000, "T599": 2000}


class ExecutionTests(unittest.TestCase):
    def test_exact_public_importlib_contract(self):
        spec = importlib.util.spec_from_file_location("r105_external_execution", Path(__file__).with_name("execution.py"))
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(list(inspect.signature(mod.prepare).parameters), ["old", "target", "cash", "marks"])
        self.assertEqual(list(inspect.signature(mod.settle).parameters), ["package", "prices"])
        package = mod.prepare({"T599": 2}, {"T000": 1}, 10_013_003, MARKS)
        self.assertEqual(package, {"orders": {"T000": (1, 1001), "T599": (-2, 1998)}, "reserve": 10_013_003})
        self.assertTrue(all(type(order) is tuple for order in package["orders"].values()))
        self.assertEqual(mod.settle(package, {"T000": 1001, "T599": 1998}), {
            "filled": {"T000": 1, "T599": -2}, "paid": 10_013_003, "sales": {"T599": 39_948_012}, "fee": 14_991,
        })

    def test_key_order_independent_of_mapping_insertion(self):
        target = {"T001": 1, "T000": 1}
        old = {"T599": 2, "T510": 1}
        marks = dict(MARKS, T510=3000)
        direct = prepare(old, target, 30_039_008, marks)
        reversed_ = prepare(dict(reversed(list(old.items()))), dict(reversed(list(target.items()))),
                            30_039_008, dict(reversed(list(marks.items()))))
        self.assertEqual(direct, reversed_)
        self.assertEqual(list(direct["orders"]), ["T000", "T510", "T599"])
        rebuilt_package = dict(direct, orders=dict(reversed(list(direct["orders"].items()))))
        self.assertEqual(list(settle(rebuilt_package, marks)["filled"]), ["T000", "T510", "T599"])

    def test_cash_one_short_and_refusal_non_reallocation(self):
        target = {"T001": 1, "T000": 1}
        exact = prepare({}, target, 30_039_009, MARKS)
        short = prepare({}, target, 30_039_008, MARKS)
        self.assertEqual(exact, {"orders": {"T000": (1, 1001), "T001": (1, 2002)}, "reserve": 30_039_009})
        self.assertEqual(short, {"orders": {"T000": (1, 1001)}, "reserve": 10_013_003})
        before = deepcopy(short)
        self.assertEqual(settle(short, {"T000": 1002, "T001": 1990}), {
            "filled": {}, "paid": 0, "sales": {}, "fee": 0,
        })
        self.assertEqual(settle(short, {"T000": 998})["filled"], {"T000": 1})
        self.assertEqual(short, before)

    def test_sales_no_financing_and_rejected_exit_can_be_retried(self):
        old = {"T599": 2}
        target = {"T000": 1}
        package = prepare(old, target, 0, MARKS)
        self.assertEqual(package, {"orders": {"T599": (-2, 1998)}, "reserve": 0})
        self.assertEqual(settle(package, {"T599": 1997})["filled"], {})
        self.assertEqual(old, {"T599": 2})
        next_package = prepare(old, target, 0, dict(MARKS, T599=2100))
        self.assertEqual(next_package, {"orders": {"T599": (-2, 2098)}, "reserve": 0})
        result = settle(next_package, {"T599": 2098})
        self.assertEqual(result["filled"], {"T599": -2})
        self.assertEqual(result["sales"], {"T599": 41_947_412})
        self.assertEqual(result["paid"], 0)

    def test_missing_price_is_only_required_for_actual_order(self):
        package = prepare({"T599": 1}, {"T000": 1}, 10_013_003, MARKS)
        before = deepcopy(package)
        with self.assertRaisesRegex(ValueError, r"^UNKNOWN prices\[T599\]"):
            settle(package, {"T000": 1001, "T599": None})
        with self.assertRaisesRegex(ValueError, r"^UNKNOWN prices\[T000\]"):
            settle(package, {"T599": 1998})
        self.assertEqual(package, before)
        self.assertEqual(settle(package, {"T000": 1001, "T599": 1998, "T001": None})["filled"],
                         {"T000": 1, "T599": -1})
        empty = prepare({"T599": 1}, {"T599": 1, "T001": 0}, 0, {})
        self.assertEqual(settle(empty, {}), {"filled": {}, "paid": 0, "sales": {}, "fee": 0})

    def test_positive_mark_types_and_consistent_reserve(self):
        with self.assertRaisesRegex(ValueError, "^STOP old"):
            prepare({"T599": 0}, {}, 0, MARKS)
        with self.assertRaisesRegex(ValueError, "^STOP target"):
            prepare({}, {"T001": True}, 100_000_000, MARKS)
        with self.assertRaisesRegex(ValueError, "^STOP cash"):
            prepare({}, {"T001": 1}, 1.0, MARKS)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN marks"):
            prepare({"T599": 1}, {}, 0, {"T599": None})
        package = prepare({}, {"T000": 1}, 10_013_003, MARKS)
        for changed in (
            dict(package, reserve=8), dict(package, orders={"T000": [1, 1001]}),
            dict(package, orders={"T000": (1, 0)}), dict(package, orders={"T000": (0, 1001)}),
        ):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "^STOP"):
                settle(changed, MARKS)
        for price in (0, True, 1000.0, -1):
            with self.subTest(price=price), self.assertRaisesRegex(ValueError, "^STOP prices"):
                settle(package, {"T000": price})

    def test_exact_mark_threshold_and_touches_both_sides(self):
        for mark in (700, 999, 1000, 1999, 2000, 4999, 5000):
            marks = {"A": mark, "B": mark}
            rel = prepare({"B": 1}, {"A": 1}, 100_000_000, marks)
            cent = prepare_one_cent({"B": 1}, {"A": 1}, 100_000_000, marks)
            self.assertEqual(rel["orders"], {"A": (1, mark + mark // 1000), "B": (-1, mark - mark // 1000)})
            self.assertEqual(cent["orders"], {"A": (1, mark + 1), "B": (-1, mark - 1)})
            prices = {key: value[1] for key, value in rel["orders"].items()}
            self.assertEqual(settle(rel, prices)["filled"], {"A": 1, "B": -1})


class EvaluationTests(unittest.TestCase):
    def test_price_bands_include_their_lower_mark(self):
        self.assertEqual([price_group(mark) for mark in (999, 1000, 1999, 2000, 4999, 5000)],
                         ["LT_10_USD", "10_TO_LT_20_USD", "10_TO_LT_20_USD",
                          "20_TO_LT_50_USD", "20_TO_LT_50_USD", "GE_50_USD"])

    def test_all_packages_of_test_step_fixed_before_outcome(self):
        fixture = fixture_module(ROOT)
        outcome_calls = []

        def observe(step):
            self.assertEqual(relative.call_count, 1000)
            self.assertEqual(absolute.call_count, 1000)
            outcome_calls.append(step)
            return fixture.outcome(step)

        one_step = SimpleNamespace(SIZE=1, initial=fixture.initial, signal=fixture.signal, outcome=observe)
        with (patch("stress.prepare", wraps=prepare) as relative,
              patch("stress.prepare_one_cent", wraps=prepare_one_cent) as absolute):
            rows, matched, examples = evaluate(one_step)
        self.assertEqual(outcome_calls, [0])
        self.assertEqual(sum(row["submissions"] for row in rows), 2000)
        self.assertEqual(sum(row["submissions"] for row in matched), 1000)
        self.assertTrue(all(case["step"] == 0 for case in examples))


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.raw = read_rows(ROOT / R105 / "shared/flows.csv")
        self.axis = comparison_axis(read_flows(self.raw))

    def test_all_600_months_keep_unknown_and_terminal_separate(self):
        self.assertEqual(len(self.axis), 600)
        self.assertEqual(sum(row["status"] == "UNKNOWN" for row in self.axis), 38)
        self.assertIsNone(self.axis[0]["h60"])
        self.assertIsNone(self.axis[0]["incoming"])
        self.assertEqual(self.axis[-1]["h60"], 405)
        self.assertEqual(self.axis[-1]["no_close"], 1)
        self.assertEqual(self.axis[-1]["status"], "NO_NEXT_DECISION")
        self.assertIsNone(self.axis[-1]["incoming"])
        self.assertIsNone(self.axis[-1]["next_h60"])

    def test_pair_identity_and_joint_price_statuses(self):
        for left, right in zip(self.axis[38:-1], self.axis[39:], strict=True):
            self.assertEqual(left["kept"] + left["incoming"], right["h60"])
            self.assertEqual(left["net_change"], left["incoming"] - left["exit"] - left["lost_p"] - left["lost_h"])
            self.assertEqual(left["no_close"], left["lost_no_close"] + left["kept_no_close"])

    def test_four_denominators_and_first_counterexample(self):
        windows, causes, examples = window_outputs(self.axis)
        self.assertEqual([row["known_pairs"] for row in windows], [299, 419, 479, 561])
        self.assertEqual([row["months_gaps_cover_old_losses"] for row in windows], [170, 237, 265, 297])
        self.assertEqual([row["months_gaps_recover_whole_next_set"] for row in windows], [46, 60, 70, 80])
        self.assertEqual([row["lost_with_end_mark"] for row in windows], [214, 300, 362, 479])
        self.assertEqual([row["first_loss_with_end_mark"] for row in windows],
                         ["1996-12-31", "1987-03-31", "1981-12-31", "1975-02-28"])
        self.assertEqual([row["observations"] for row in causes[:4]], [489, 8, 0, 112527])
        self.assertEqual(windows[0]["h60_include_terminal"], 113429)
        self.assertEqual(windows[0]["end_mark_missing_include_terminal"], 284)
        first = next(row for row in examples if row["years"] == 25 and row["criterion"] == "ALL_OLD_LOSSES_FLAGGED")
        self.assertEqual((first["no_close"], first["exit_with_close"], first["incoming"]), (1, 3, 0))

    def test_damaged_flows_stop_before_publishing_counts(self):
        with self.assertRaisesRegex(ValueError, "^STOP повторная"):
            read_flows([self.raw[0], *self.raw])
        with self.assertRaisesRegex(ValueError, "^STOP неполное"):
            read_flows([dict(self.raw[0], kept="0"), *self.raw[1:]])
        with self.assertRaisesRegex(ValueError, "^STOP тождество"):
            read_flows([dict(self.raw[0], incoming="0"), *self.raw[1:]])
        with self.assertRaisesRegex(ValueError, "^STOP на последней"):
            read_flows([*self.raw[:-1], dict(self.raw[-1], incoming="0")])


class PublishedOutputTests(unittest.TestCase):
    def test_pinned_public_repeat_and_compact_outputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "result"
            run(ROOT, out)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["wide_market_run"], "STOP")
            self.assertEqual(summary["market_execution_status"], "UNKNOWN")
            results = summary["synthetic"]["totals_by_limit"]
            self.assertEqual([results[key]["submissions"] for key in ("10_BP", "ONE_CENT")], [600000, 600000])
            self.assertEqual([results[key]["limit_refusals"] for key in ("10_BP", "ONE_CENT")], [127730, 230472])
            pair = summary["synthetic"]["matched_decisions"]
            self.assertEqual((pair["different_decisions"], pair["only_10bp_filled"], pair["only_1cent_filled"]),
                             (105736, 104239, 1497))
            self.assertEqual(summary["archive"]["windows"][0]["lost_with_end_mark"], 214)
            with (out / "execution_by_price.csv").open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 16)
            self.assertTrue(all(row["commission_bp_exact"] == "3" for row in rows))
            with (out / "execution_examples.csv").open(newline="", encoding="utf-8") as file:
                self.assertLess(len(list(csv.DictReader(file))), 50)
            examples = json.loads((out / "contract_examples.json").read_text(encoding="utf-8"))
            self.assertEqual(len(examples[0]["package"]["orders"]), 9)
            self.assertEqual(examples[0]["package"]["orders"]["T599"][0], -2)
            self.assertEqual([case["status"] for case in examples], ["OK", "OK", "OK", "OK", "UNKNOWN", "STOP"])


if __name__ == "__main__":
    unittest.main()
