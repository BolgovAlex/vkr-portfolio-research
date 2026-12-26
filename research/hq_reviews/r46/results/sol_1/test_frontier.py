"""Пороговые проверки и независимая сверка всех сохраненных интервалов"""

import csv
from fractions import Fraction as F
import json
from math import floor, lcm
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r46.results.sol_1.frontier import Book, Fill, Order, evaluate, sweep
from research.hq_reviews.r46.results.sol_1.inputs import CASES, SLICES, read_books, read_slices, verified
from research.hq_reviews.r46.results.sol_1.run import build_example, describe_ranges


CONTEXT = dict(case="TEST", model="T", scope="SYNTHETIC_ONLY")


class FrontierTests(unittest.TestCase):
    def test_saturated_depth_changes_reserve_but_not_execution(self):
        book = Book(F(1000), F(), {"X": Order(0, 4, F(10), 1050)})
        slices = {"X": (Fill(2, 1020), Fill(0, 1051))}
        earlier, later = [evaluate(book, slices, alpha) for alpha in (F(1, 2), F(3, 4))]
        self.assertEqual((earlier.buy_demand, later.buy_demand), ({"X": 2}, {"X": 3}))
        self.assertEqual((earlier.filled_signed, earlier.nav), (later.filled_signed, later.nav))
        self.assertLess(earlier.reserve, later.reserve)

    def test_nonmonotone_disjoint_intervals_and_simultaneous_changes(self):
        book = Book(F(905), F(), {
            "X": Order(10, 4, F("9.5"), 950), "Y": Order(0, 2, F(30), 3150), "Z": Order(0, 2, F(30), 3150),
        })
        slices = {"X": (Fill(1, 950),), "Y": (Fill(2, 200),), "Z": (Fill(2, 200),)}
        states, ranges = sweep(book, slices)
        intervals, edges = describe_ranges(CONTEXT, states, ranges)
        self.assertEqual(ranges, [(0, 0), (2, 4)])
        self.assertEqual([(r["lower_num"], r["lower_den"], r["upper_num"], r["upper_den"], r["upper_included"])
                          for r in intervals], [(0, 1, 1, 4, "NO"), (1, 2, 1, 1, "YES")])
        self.assertEqual(states[2].buy_demand, {"X": 2, "Y": 1, "Z": 1})
        self.assertEqual(edges[2]["demand_outside_to_inside"], "X:1>2|Y:0>1|Z:0>1")
        self.assertEqual(edges[2]["fills_outside_to_inside"], "Y:0>1|Z:0>1")
        self.assertEqual(edges[2]["outside_blocking"], "10")

    def test_singleton_at_one_and_exact_touch(self):
        book = Book(F(899), F(), {"X": Order(1, 0, F(101), 0), "Y": Order(0, 1, F(20), 2100)})
        states, ranges = sweep(book, {"Y": (Fill(1, 100),)})
        intervals, _ = describe_ranges(CONTEXT, states, ranges)
        self.assertEqual(ranges, [(1, 1)])
        self.assertEqual((intervals[0]["lower_num"], intervals[0]["upper_num"], intervals[0]["upper_included"]),
                         (1, 1, "YES"))
        touching = Book(F(900), F(), {"X": Order(1, 0, F(100), 0)})
        self.assertTrue(evaluate(touching, {}, F()).admissible)
        self.assertEqual(evaluate(touching, {}, F()).slack10, 0)

    def test_sale_receivable_cannot_fund_reserve(self):
        book = Book(F(1000), F(500), {"S": Order(10, -10, F(10), 950, True), "X": Order(0, 2, F(30), 60000)})
        slices = {"S": (Fill(10, 3000),), "X": (Fill(2, 100),)}
        states, ranges = sweep(book, slices)
        sample = build_example(CONTEXT, book, states, ranges)
        self.assertEqual(states[-1].blocking, ("CASH",))
        self.assertGreater(states[-1].sales_due, states[-1].reserve - book.cash)
        self.assertEqual(states[-1].filled_signed["S"], states[1].filled_signed["S"])
        self.assertEqual(sample["reserve_released_usd"], "600.18")

    def test_empty_interval_keeps_a_numeric_witness(self):
        book = Book(F(898), F(), {"X": Order(1, 0, F(102), 0)})
        states, ranges = sweep(book, {})
        self.assertEqual(ranges, [])
        sample = build_example(CONTEXT, book, states, ranges)
        self.assertEqual((sample["selection"], sample["best_joint_slack_usd"]), ("BEST_BLOCKED", "-2"))
        selected = sample["selected"]
        assert isinstance(selected, dict)
        self.assertEqual(selected["blocking"], ["10"])


def independent(book, slices, alpha):
    """Сверка NAV через переоценку исполнений и комиссию на каждом уровне"""
    nav = book.cash + book.rights + sum(order.held * order.mark for order in book.orders.values())
    equity, reserve = F(), F()
    demand, filled = {}, {}
    for sid, order in book.orders.items():
        if order.change > 0:
            target = floor(alpha * order.change)
            demand[sid] = target
            reserve += F(target * order.limit_cents, 100) * F(10003, 10000)
        else:
            target = -order.change
        cumulative = 0
        sign = -1 if order.change < 0 else 1
        for level in slices.get(sid, ()):
            previous = cumulative
            cumulative += level.qty
            qty = min(target, cumulative) - min(target, previous)
            px = F(level.price_cents, 100)
            nav += sign * qty * (order.mark - px) - qty * px * F(3, 10000)
        filled[sid] = sign * min(cumulative, target)
        equity += (order.held + filled[sid]) * order.mark
    largest = max((order.held + filled[sid]) * order.mark for sid, order in book.orders.items())
    slack80, slack10 = nav * F(8, 10) - equity, nav * F(1, 10) - largest
    valid = nav > 0 and min(slack80, slack10) >= 0 and reserve <= book.cash
    return valid, slack80, slack10, reserve, nav, demand, filled


def read_output(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def boundary_fraction(row, side):
    return F(int(row[f"{side}_num"]), int(row[f"{side}_den"]))


def check_saved(destination):
    test = unittest.TestCase()
    raw = verified(ROOT)
    books, issues = read_books(raw)
    slices = read_slices(raw, books, issues)
    broken = raw | {SLICES: b"\n".join(raw[SLICES].splitlines()[:-1]) + b"\n"}
    with test.assertRaisesRegex(ValueError, "пропуск строки исполнения"):
        read_slices(broken, books, issues)
    rows = read_output(destination / "frontiers.csv")
    intervals = read_output(destination / "intervals.csv")
    edges = read_output(destination / "boundary_checks.csv")
    exits = read_output(destination / "failed_exits.csv")
    cases = {(row["case"], row["model"]): row for row in rows}
    test.assertEqual(len(rows), len(cases))
    test.assertEqual(cases.keys(), {(case, model) for case in CASES for model in books})
    examples = json.loads((destination / "examples.json").read_bytes())
    checks = 0
    expected_exits = set()
    for (case, model), row in cases.items():
        book = books[model]
        group = [r for r in intervals if (r["case"], r["model"]) == (case, model)]
        raw_ranges = [(boundary_fraction(r, "lower"), boundary_fraction(r, "upper"), r["upper_included"] == "YES")
                      for r in group]
        test.assertTrue(all(r["lower_included"] == "YES" and r["scope"] == "SYNTHETIC_ONLY" for r in group))
        test.assertEqual(row["scope"], "SYNTHETIC_ONLY")
        test.assertEqual(int(row["interval_count"]), len(raw_ranges))
        test.assertEqual(row["has_admissible"], "YES" if raw_ranges else "NO")
        test.assertTrue(all(a[1] < b[0] for a, b in zip(raw_ranges, raw_ranges[1:])))
        # Целые шаги на общей решетке дают независимый способ склеить совпавшие пороги
        sizes = {order.change for order in book.orders.values() if order.change > 0}
        denominator = lcm(*sizes)
        ticks = sorted({0, denominator} | {k * (denominator // q) for q in sizes for k in range(1, q)})
        points = {F(tick, denominator): independent(book, slices[case, model], F(tick, denominator))
                  for tick in ticks}
        checks += len(points)
        for alpha, point in points.items():
            covered = any(low <= alpha and (alpha < high or included and alpha == high)
                          for low, high, included in raw_ranges)
            test.assertEqual(covered, point[0], (case, model, alpha))
        full = points[F(1)]
        test.assertEqual((row["admissible_at_1"], F(row["slack80_at_1_usd"]), F(row["slack10_at_1_usd"])),
                         ("YES" if full[0] else "NO", full[1], full[2]))
        for sid, order in book.orders.items():
            if order.required_exit and order.held + full[6][sid]:
                expected_exits.add((case, model, sid, order.held, full[6][sid], order.held + full[6][sid]))

        scenario = examples[case][model]
        selected = scenario["selected"]
        fraction = selected["alpha"]
        alpha = F(fraction["numerator"], fraction["denominator"])
        state = points[alpha]
        admissible = [a for a, point in points.items() if point[0]]
        if admissible:
            test.assertEqual(alpha, max(admissible))
        else:
            test.assertFalse(state[0])
        test.assertEqual((F(selected["slack80_usd"]), F(selected["slack10_usd"]),
                          F(selected["reserve_usd"]), F(selected["nav_usd"])), state[1:5])
        test.assertEqual(scenario["removed_buy_shares"], sum(full[5].values()) - sum(state[5].values()))
        test.assertEqual(F(scenario["reserve_released_usd"]), full[3] - state[3])
        for order_row in scenario["orders"]:
            sid = order_row["security_id"]
            original = book.orders[sid]
            test.assertEqual(order_row["selected_demand_signed"], state[5].get(sid, original.change))
            test.assertEqual(order_row["selected_filled_signed"], state[6][sid])
            test.assertEqual(order_row["original_filled_signed"], full[6][sid])
        for edge in (r for r in edges if (r["case"], r["model"]) == (case, model)):
            inside = boundary_fraction(edge, "inside")
            test.assertTrue(points[inside][0])
            test.assertEqual((F(edge["inside_slack80_usd"]), F(edge["inside_slack10_usd"]),
                              F(edge["inside_reserve_usd"])), points[inside][1:4])
            if edge["outside_num"] != "":
                neighbor = boundary_fraction(edge, "outside")
                test.assertFalse(points[neighbor][0])
                test.assertEqual((F(edge["outside_slack80_usd"]), F(edge["outside_slack10_usd"]),
                                  F(edge["outside_reserve_usd"])), points[neighbor][1:4])
                lo, hi = sorted((inside, neighbor))
                test.assertFalse(any(lo < a < hi for a in points))
                for before, after, field in (
                    (points[neighbor][5], points[inside][5], "demand_outside_to_inside"),
                    (points[neighbor][6], points[inside][6], "fills_outside_to_inside"),
                ):
                    expected = {f"{sid}:{before[sid]}>{qty}" for sid, qty in after.items() if before[sid] != qty}
                    test.assertEqual(set(filter(None, edge[field].split("|"))), expected)
        test.assertEqual(int(row["incomplete_exits"]), sum(v[:2] == (case, model) for v in expected_exits))

    test.assertEqual(len(edges), 2 * len(intervals))
    test.assertEqual(len(exits), len(expected_exits))
    test.assertEqual({(r["case"], r["model"], r["security_id"], int(r["held"]), int(r["filled_signed"]), int(r["after"]))
                      for r in exits}, expected_exits)
    receipt = json.loads((destination / "receipt.json").read_bytes())
    test.assertEqual((receipt["states_checked"], receipt["case_models"], receipt["interval_count"]),
                     (checks, len(rows), len(intervals)))
    test.assertEqual((receipt["submission"], receipt["transition"], receipt["actual_market_execution"]),
                     ("STOP", "STOP", "UNKNOWN"))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FrontierTests)
    if len(sys.argv) > 1:
        destination = Path(sys.argv[1])
        suite.addTest(unittest.FunctionTestCase(lambda: check_saved(destination),
                                               description="Независимая сверка всех порогов и выходов"))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
