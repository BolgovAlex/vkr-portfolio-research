"""Пороговые проверки и независимая денежная сверка сохраненной сетки"""

import csv
from decimal import Decimal
from fractions import Fraction as F
import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r29.results.sol_1.sources import Refusal
from research.hq_reviews.r42.results.sol_1.run import (
    COMBINED,
    COMMON,
    MARK,
    MODELS,
    RISK_FIELDS,
    Margins,
    assess,
    evaluate,
    read_curves,
    verified,
)


def example_grid():
    return [
        dict(security_id="DEPTH", trade_side="BUY", depth_shares=str(depth), unit_loss_usd="5",
             H_shares="3", H_loss_usd=str(5 * (3 - depth)),
             B_shares="0", B_loss_usd="0",
             M_shares="1", M_loss_usd=str(5 * max(1 - depth, 0)))
        for depth in range(4)
    ]


class RiskTests(unittest.TestCase):
    def test_exact_touch_of_both_caps(self):
        baseline = Margins(F(1000), F(8), F(1), "CAP")
        touch = baseline.after_loss(F(10))
        self.assertEqual((touch.nav, touch.slack80, touch.slack10), (990, 0, 0))
        self.assertTrue(touch.passes)
        self.assertFalse(baseline.after_loss(F("10.000001")).passes)

    def test_absent_order_keeps_mark_from_zero_depth(self):
        baseline = Margins(F(1000), F(100), F(3), "CAP")
        books = dict.fromkeys(MODELS, baseline)
        risk, thresholds = evaluate(books, read_curves(example_grid()))
        actual = [row for row in risk if row["model"] == "B"]
        self.assertEqual(len(actual), 4)
        for row in actual:
            self.assertEqual((row["nav_usd"], row["slack80_usd"], row["slack10_usd"], row["passes"]),
                             ("1000", "100", "3", "YES"))
        row = next(row for row in thresholds if row["model"] == "B")
        self.assertEqual((row["order_shares"], row["minimum_depth_shares"], row["previous_depth_shares"]),
                         (0, 0, None))

    def test_first_failure_precedes_minimum_and_keeps_distinct_issue(self):
        baseline = Margins(F(1000), F(12), F(1), "CAP")
        books = dict.fromkeys(MODELS, baseline)
        risk, thresholds = evaluate(books, read_curves(example_grid()))
        row = next(row for row in thresholds if row["model"] == "H")
        self.assertEqual((row["minimum_depth_shares"], row["previous_depth_shares"]), (1, 0))
        self.assertEqual((row["slack80_at_previous_usd"], row["slack10_at_previous_usd"]), ("0", "-0.5"))
        self.assertEqual((row["security_id"], row["tightest"]), ("DEPTH", "CAP"))
        outcomes = [r["passes"] for r in risk if r["model"] == "H"]
        self.assertEqual(outcomes, ["NO", "YES", "YES", "YES"])

    def test_only_equity_can_fail_and_no_pass_is_stop(self):
        scores, minimum = assess(Margins(F(1000), F(6), F(10), "CAP"), [F(10), F(5), F()])
        self.assertEqual(minimum, 1)
        self.assertEqual((scores[0].slack80, scores[0].slack10, scores[0].passes), (-2, 9, False))
        books = dict.fromkeys(MODELS, Margins(F(1000), F(-1), F(10), "CAP"))
        _, thresholds = evaluate(books, read_curves(example_grid()))
        for row in thresholds:
            self.assertEqual((row["status"], row["minimum_depth_shares"]), ("STOP", None))

    def test_missing_duplicate_and_inconsistent_depth_are_refused(self):
        records = example_grid()
        with self.assertRaises(Refusal) as missing:
            read_curves(records[:1] + records[2:])
        self.assertEqual(missing.exception.status, "UNKNOWN")
        with self.assertRaisesRegex(Refusal, "повтор"):
            read_curves([*records, records[0]])
        with self.assertRaisesRegex(Refusal, "расходится"):
            read_curves([records[0] | {"B_loss_usd": "1"}, *records[1:]])


def check_saved(destination):
    test = unittest.TestCase()
    _, raw = verified(ROOT)
    mark = {row["model"]: row for row in csv.DictReader(raw[MARK].decode().splitlines()) if row["price"] == "MARK"}
    combined = {row["model"]: row for row in csv.DictReader(raw[COMBINED].decode().splitlines())}
    grid = {(row["security_id"], row["trade_side"], row["depth_shares"]): row
            for row in csv.DictReader(raw[COMMON].decode().splitlines())}
    groups = {(sid, side) for sid, side, _ in grid}

    seen = set()
    results = {}
    with (destination / "risk.csv").open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        test.assertEqual(tuple(reader.fieldnames or ()), RISK_FIELDS)
        for row in reader:
            model = row["model"]
            sid, side, depth = key = row["security_id"], row["trade_side"], row["depth_shares"]
            test.assertNotIn((model, *key), seen)
            seen.add((model, *key))
            before = mark[model]
            depth_record = grid[key]
            nav_mark = Decimal(before["full_nav_usd"])
            equity = Decimal(before["full_equity_usd"])
            largest_position = nav_mark / 10 - Decimal(before["full10_usd"])
            nav = nav_mark - Decimal(depth_record[f"{model}_loss_usd"])
            slack80, slack10 = nav * 4 / 5 - equity, nav / 10 - largest_position
            passed = "YES" if nav > 0 and min(slack80, slack10) >= 0 else "NO"
            test.assertEqual((Decimal(row["nav_usd"]), Decimal(row["slack80_usd"]), Decimal(row["slack10_usd"])),
                             (nav, slack80, slack10))
            test.assertEqual((row["passes"], row["tightest"]), (passed, before["full10_security_id"]))
            results.setdefault((model, sid, side), {})[int(depth)] = row
    test.assertEqual(seen, {(model, *key) for model in MODELS for key in grid})

    checked = set()
    with (destination / "thresholds.csv").open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            key = row["model"], row["security_id"], row["trade_side"]
            test.assertNotIn(key, checked)
            checked.add(key)
            scores = results[key]
            feasible = [depth for depth, item in scores.items() if item["passes"] == "YES"]
            test.assertEqual(int(row["max_depth_shares"]), max(scores))
            if not feasible:
                test.assertEqual((row["status"], row["minimum_depth_shares"]), ("STOP", ""))
                continue
            first = min(feasible)
            test.assertEqual(sorted(feasible), list(range(first, max(scores) + 1)))
            test.assertEqual((row["status"], int(row["minimum_depth_shares"])), ("PASS", first))
            test.assertEqual((row["slack80_at_min_usd"], row["slack10_at_min_usd"], row["tightest"]),
                             (scores[first]["slack80_usd"], scores[first]["slack10_usd"], scores[first]["tightest"]))
            if first:
                previous = scores[first - 1]
                test.assertEqual(int(row["previous_depth_shares"]), first - 1)
                test.assertEqual((row["slack80_at_previous_usd"], row["slack10_at_previous_usd"]),
                                 (previous["slack80_usd"], previous["slack10_usd"]))
            else:
                test.assertEqual((row["previous_depth_shares"], row["slack80_at_previous_usd"],
                                  row["slack10_at_previous_usd"]), ("", "", ""))
    test.assertEqual(checked, {(model, sid, side) for model in MODELS for sid, side in groups})

    with (destination / "loss_budget.csv").open(newline="", encoding="utf-8") as file:
        budgets = {row["model"]: row for row in csv.DictReader(file)}
    test.assertEqual(budgets.keys(), set(MODELS))
    for model, budget in budgets.items():
        control = combined[model]
        test.assertEqual((budget["slack80_at_cap_usd"], budget["slack10_at_cap_usd"],
                          budget["guarantee_full_within_cap"]),
                         (control["floor80_usd"], control["floor10_usd"], control["guarantee_full_within_cap"]))
        losses = [Decimal(row[f"{model}_loss_usd"]) for row in grid.values()]
        test.assertEqual(Decimal(budget["max_scenario_loss_usd"]), max(losses))
        test.assertEqual(int(budget["grid_rows_above_cap"]),
                         sum(loss > Decimal(control["loss_cap_usd"]) for loss in losses))
    receipt = json.loads((destination / "receipt.json").read_bytes())
    test.assertEqual((receipt["risk_rows"], receipt["threshold_rows"]), (len(seen), len(checked)))
    test.assertEqual((receipt["submission"], receipt["actual_depth"], receipt["actual_market_execution"]),
                     ("STOP", "UNKNOWN", "UNKNOWN"))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RiskTests)
    if len(sys.argv) > 1:
        destination = Path(sys.argv[1])
        suite.addTest(unittest.FunctionTestCase(lambda: check_saved(destination),
                                               description="Денежная сверка всей сохраненной сетки"))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
