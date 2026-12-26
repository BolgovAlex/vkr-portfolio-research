"""Малый перебор и денежная сверка опубликованных векторов"""

import csv
from fractions import Fraction as F
from itertools import product
import json
from math import ceil, floor
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r39.results.sol_1.execution import Account, Holding
from research.hq_reviews.r41.results.sol_1.cuts import cut_case, restore_nav
from research.hq_reviews.r41.results.sol_1.run import WATCHED, baseline, verified


def account(cash, positions):
    return Account("T", "2020-02-28", F(cash), F(), F(),
                   {sid: Holding(q, F(mark), True) for sid, (q, mark) in positions.items()})


def buy_cost(mark):
    return F(floor(105 * mark), 100) * F(10003, 10000)


def ledger(book, filled):
    cash, unsettled = book.settled, book.unsettled
    values = {}
    for sid, holding in book.holdings.items():
        signed = filled[sid]
        if signed > 0:
            cash -= signed * buy_cost(holding.mark)
        if signed < 0:
            unsettled += -signed * F(ceil(95 * holding.mark), 100) * F(9997, 10000)
        values[sid] = (holding.shares + signed) * holding.mark
    equity = sum(values.values())
    nav = cash + unsettled + book.rights + equity
    return nav, 4 * nav / 5 - equity, {sid: nav / 10 - value for sid, value in values.items()}


def minimum_by_enumeration(book, package, watched, retained):
    intervals = [(retained,) if sid == watched else range(qty + 1) if qty > 0 else (qty,)
                 for sid, qty in package.items()]
    valid = []
    for candidates in product(*intervals):
        sizes = dict(zip(package, candidates))
        reserve = sum(qty * buy_cost(book.holdings[sid].mark) for sid, qty in sizes.items() if qty > 0)
        fills = [range(qty + 1) if qty > 0 else (qty,) for qty in candidates]
        acceptable = reserve <= book.settled
        for quantities in product(*fills):
            nav, slack80, slack10 = ledger(book, dict(zip(package, quantities)))
            acceptable &= nav > 0 and min(slack80, *slack10.values()) >= 0
        if acceptable:
            valid.append(sum(package[sid] - qty for sid, qty in sizes.items()))
    return min(valid, default=None)


class CutTests(unittest.TestCase):
    def test_exact_ceiling_and_one_fewer(self):
        result = restore_nav({"A": 1, "B": 4}, {"A": F(5), "B": F("2.5")}, F(10))
        self.assertTrue(result.enough)
        self.assertEqual(result.recovered, 10)
        self.assertEqual(result.removed, {"A": 1, "B": 2})
        self.assertEqual(result.one_fewer(), {"A": 1, "B": 1})

    def test_equal_per_share_losses(self):
        first = restore_nav({"B": 4, "A": 1}, {"B": F(2), "A": F(2)}, F(3))
        second = restore_nav({"A": 1, "B": 4}, {"A": F(2), "B": F(2)}, F(3))
        self.assertEqual(first, second)
        self.assertEqual(first.removed, {"A": 1, "B": 1})
        self.assertEqual(first.recovered, 4)
        self.assertEqual(first.one_fewer(), {"A": 1, "B": 0})

    def test_no_solution_at_fixed_one(self):
        book = account(950, {"X": (1, 50), "Y": (0, 40)})
        package = {"X": 1, "Y": 2}
        result = cut_case(book, package, "X", 1)
        self.assertEqual(result.status, "STOP")
        self.assertIsNone(result.upper)
        self.assertFalse(result.proof.enough)
        self.assertEqual(result.tested.package, {"X": 1, "Y": 0})
        self.assertLess(result.watch_slack, 0)
        self.assertIsNone(minimum_by_enumeration(book, package, "X", 1))

    def test_complete_integer_enumeration_in_both_cases(self):
        book = account("917.0114", {"X": (1, 50), "Y": (0, 80), "Z": (0, 20), "S": (1, 40)})
        package = {"X": 1, "Y": 1, "Z": 2, "S": -1}
        for retained, expectation in ((1, 1), (0, 1)):
            exact = minimum_by_enumeration(book, package, "X", retained)
            result = cut_case(book, package, "X", retained)
            self.assertEqual(exact, expectation)
            self.assertEqual((result.status, result.lower, result.upper), ("PASS", exact, exact))
            self.assertEqual(result.tested.package["S"], -1)

    def test_other_issue_can_leave_an_interval(self):
        book = account(905, {"X": (0, 20), "Y": (10, 10), "Z": (0, 12)})
        package = {"X": 1, "Y": 1, "Z": 1}
        result = cut_case(book, package, "X", 1)
        self.assertEqual((result.status, result.lower, result.upper), ("UNKNOWN", 0, 2))
        self.assertEqual(minimum_by_enumeration(book, package, "X", 1), 1)


def verify_saved(destination):
    codes = {}
    with (destination / "cuts.csv").open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            codes[row["case"]] = row
    with (destination / "witness.csv").open(newline="", encoding="utf-8") as file:
        witnesses = list(csv.DictReader(file))
    receipt = json.loads((destination / "receipt.json").read_bytes())
    _, raw = verified(ROOT)
    book, package, _, _, _, _ = baseline(ROOT, raw)
    test = unittest.TestCase()
    test.assertEqual(set(codes), {"KEEP_ONE", "REMOVE_ONE"})
    test.assertEqual(len(witnesses), 2 * len(package))
    test.assertEqual((receipt["authorization"], receipt["submission"], receipt["actual_market_execution"]),
                     ("NOT_GRANTED", "STOP", "UNKNOWN"))

    costs = {sid: buy_cost(book.holdings[sid].mark) for sid, qty in package.items() if qty > 0}
    test.assertTrue(all(cost > book.holdings[sid].mark for sid, cost in costs.items()))
    for case, row in codes.items():
        data = {item["security_id"]: item for item in witnesses if item["case"] == case}
        test.assertEqual(data.keys(), package.keys())
        retained = int(row["retained_watch_shares"])
        tested = {sid: int(item["tested_signed"]) for sid, item in data.items()}
        test.assertEqual(tested[WATCHED], retained)
        reserve = sum(qty * costs[sid] for sid, qty in tested.items() if qty > 0)
        test.assertEqual(F(row["reserve_usd"]), reserve)
        test.assertEqual(F(row["unused_usd"]), book.settled - reserve)
        sum_released = F()
        for sid, qty in package.items():
            test.assertEqual(int(data[sid]["original_signed"]), qty)
            if qty > 0:
                test.assertLessEqual(0, tested[sid])
                test.assertLessEqual(tested[sid], qty)
            else:
                test.assertEqual(tested[sid], qty)
            released = (qty - tested[sid]) * costs.get(sid, F())
            test.assertEqual(F(data[sid]["released_usd"]), released)
            sum_released += released
        test.assertEqual(F(row["released_usd"]), sum_released)

        for label in ("80", "10"):
            fills = {sid: int(item[f"filled_at_min{label}_signed"]) for sid, item in data.items()}
            for sid, qty in tested.items():
                if qty <= 0:
                    test.assertEqual(fills[sid], qty)
                else:
                    test.assertIn(fills[sid], range(qty + 1))
            _, slack80, slack10 = ledger(book, fills)
            slack = slack80 if label == "80" else slack10[row["worst10_security_id"]]
            test.assertEqual(slack, F(row[f"worst{label}_usd"]))

        only_watch = package | {WATCHED: retained}
        start_nav, _, start_slack10 = ledger(book, only_watch)
        end_nav, end_slack80, end_slack10 = ledger(book, tested)
        tightest = min(end_slack10, key=lambda sid: (end_slack10[sid], sid))
        test.assertEqual(start_slack10[WATCHED], F(row["only_watch_slack10_usd"]))
        test.assertEqual(end_slack10[WATCHED], F(row["tested_watch_slack10_usd"]))
        test.assertEqual(end_nav, F(row["min_nav_usd"]))
        test.assertEqual(end_slack80, F(row["worst80_usd"]))
        test.assertEqual(tightest, row["worst10_security_id"])
        test.assertEqual(end_slack10[tightest], F(row["worst10_usd"]))
        if row["status"] == "STOP":
            test.assertTrue(all(qty <= 0 or sid == WATCHED for sid, qty in tested.items()))
            test.assertLess(F(row["tested_watch_slack10_usd"]), 0)
            test.assertEqual(end_nav - start_nav, F(row["recovered_nav_by_prefix_usd"]))
            test.assertEqual(row["upper_removed"], "")
            continue

        test.assertGreater(F(row["min_nav_usd"]), 0)
        test.assertGreaterEqual(F(row["worst80_usd"]), 0)
        test.assertGreaterEqual(F(row["worst10_usd"]), 0)
        test.assertGreaterEqual(book.settled, reserve)
        lower = int(row["lower_removed"])
        upper = int(row["upper_removed"])
        test.assertLessEqual(lower, upper)
        test.assertEqual(sum(package[sid] - qty for sid, qty in tested.items()), upper)
        if row["k_minus_one_other"] == "":
            test.assertEqual(row["k_other"], "0")
            continue
        previous = {sid: int(item["k_minus_one_removed_other"]) for sid, item in data.items()}
        test.assertEqual(sum(previous.values()), int(row["k_other"]) - 1)
        test.assertEqual(int(row["k_other"]) + int(row["forced_removed"]), lower)

        losses = {sid: cost - book.holdings[sid].mark for sid, cost in costs.items() if sid != WATCHED}
        used, left = [], []
        recovery = F()
        for sid, loss in losses.items():
            test.assertEqual(loss, F(data[sid]["loss_per_other_share_usd"]))
            cut = previous[sid]
            test.assertLessEqual(0, cut)
            test.assertLessEqual(cut, package[sid])
            if cut:
                used.append(loss)
            if cut < package[sid]:
                left.append(loss)
            recovery += cut * loss
        if used and left:
            test.assertGreaterEqual(min(used), max(left))
        test.assertEqual(recovery, F(row["k_minus_one_recovered_nav_usd"]))
        too_few = {sid: qty - previous.get(sid, 0) for sid, qty in only_watch.items()}
        slack = ledger(book, too_few)[2][WATCHED]
        test.assertLess(slack, 0)
        test.assertEqual(slack, F(row["k_minus_one_watch_slack10_usd"]))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CutTests)
    if len(sys.argv) > 1:
        destination = Path(sys.argv[1])
        suite.addTest(unittest.FunctionTestCase(lambda: verify_saved(destination),
                                               description="Денежная сверка опубликованных векторов"))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
