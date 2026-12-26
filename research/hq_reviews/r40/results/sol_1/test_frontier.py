"""Авторские проверки на малых счетах и контроль сохраненных свидетелей"""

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

from research.hq_reviews.r29.results.sol_1.sources import Refusal
from research.hq_reviews.r39.results.sol_1.execution import Account, Holding
from research.hq_reviews.r39.results.sol_1.run import accounts
from research.hq_reviews.r40.results.sol_1.frontier import PRICES, REGIMES, PartialFills
from research.hq_reviews.r40.results.sol_1.run import DECISION, read_package, verified


def book(cash, positions, unsettled=0, rights=0):
    return Account("T", "2020-02-28", F(cash), F(unsettled), F(rights),
                   {sid: Holding(qty, F(mark), True) for sid, (qty, mark) in positions.items()})


def ledger(account, filled, price):
    """Денежная сверка по проводкам без коэффициентов задачи минимизации"""
    settled, unsettled = account.settled, account.unsettled
    values = {}
    for sid, holding in account.holdings.items():
        signed = filled[sid]
        mark = holding.mark
        execution = mark
        if price == "LIMIT" and signed:
            execution = F(floor(105 * mark) if signed > 0 else ceil(95 * mark), 100)
        amount = abs(signed) * execution
        fee = amount * F(3, 10_000)
        if signed > 0:
            settled -= amount + fee
        if signed < 0:
            unsettled += amount - fee
        values[sid] = (holding.shares + signed) * mark
    equity = sum(values.values())
    nav = settled + unsettled + account.rights + equity
    return nav, 4 * nav / 5 - equity, {sid: nav / 10 - value for sid, value in values.items()}


def brute(account, package, price, regime):
    intervals = []
    for signed in package.values():
        if signed < 0 and regime == "SOLD":
            intervals.append((signed,))
        else:
            intervals.append(range(min(signed, 0), max(signed, 0) + 1))
    states = [ledger(account, dict(zip(package, quantities)), price) for quantities in product(*intervals)]
    nav = min(state[0] for state in states)
    slack80 = min(state[1] for state in states)
    slack10, sid = min((value, sid) for state in states for sid, value in state[2].items())
    return nav, slack80, slack10, sid


class FrontierTests(unittest.TestCase):
    def test_all_integer_fills_at_each_step(self):
        holdings = {f"K{index}": (8, "10.00") for index in range(9)}
        account = book(194, holdings | {"S": (7, "10.21"), "X": (0, "15.31"), "Y": (0, "17.19")},
                       unsettled=11, rights=4)
        changes = dict.fromkeys(holdings, 0) | {"S": -3, "X": 3, "Y": 2}
        points = [F(0), F(1, 3), F(1, 2), F(2, 3), F(1)]
        for price, regime in product(PRICES, REGIMES):
            problem = PartialFills(account, changes, price, regime)
            valid = []
            for alpha in sorted(points + [(a + b) / 2 for a, b in zip(points, points[1:])]):
                check = problem.at(alpha)
                expected_package = {sid: floor(alpha * qty) if qty > 0 else qty
                                    for sid, qty in changes.items()}
                self.assertEqual(check.package, expected_package)
                nav, slack80, slack10, sid = brute(account, expected_package, price, regime)
                self.assertEqual((check.nav.slack, check.total.slack, check.issue.slack, check.security_id),
                                 (nav, slack80, slack10, sid))
                self.assertEqual(ledger(account, check.nav.filled_signed, price)[0], nav)
                self.assertEqual(ledger(account, check.total.filled_signed, price)[1], slack80)
                self.assertEqual(ledger(account, check.issue.filled_signed, price)[2][sid], slack10)
                if alpha in points and nav > 0 and slack80 >= 0 and slack10 >= 0:
                    valid.append(alpha)
            interval = problem.frontier()
            self.assertEqual(valid, points[:len(valid)])
            assert interval.last is not None
            self.assertEqual(interval.last.alpha, valid[-1])
            self.assertEqual(interval.included, len(valid) == len(points))
            self.assertEqual(interval.right, F(1) if interval.included else points[len(valid)])

    def test_touch_then_first_failure(self):
        problem = PartialFills(book("1000.03", {"X": (0, 100)}), {"X": 3}, "MARK", "INDEPENDENT")
        frontier = problem.frontier()
        assert frontier.last is not None and frontier.first_failure is not None
        self.assertEqual((frontier.right, frontier.included), (F(2, 3), False))
        self.assertEqual(frontier.last.alpha, F(1, 3))
        self.assertEqual(frontier.last.issue.slack, 0)
        self.assertEqual(frontier.first_failure.issue.filled_signed, {"X": 2})
        self.assertEqual(problem.at(F(1)).reserve - frontier.last.reserve, F("210.063"))
        self.assertFalse(problem.at(F(2, 3)).passes)
        self.assertTrue(problem.at(F(1999, 3000)).passes)

    def test_exact_touch_of_both_caps_includes_one(self):
        positions = {f"P{index}": (0, 100) for index in range(8)}
        account = book("1000.24", positions)
        changes = dict.fromkeys(positions, 1)
        frontier = PartialFills(account, changes, "MARK", "SOLD").frontier()
        assert frontier.last is not None
        self.assertEqual((frontier.right, frontier.included), (1, True))
        self.assertEqual((frontier.last.total.slack, frontier.last.issue.slack), (0, 0))
        self.assertIsNone(frontier.first_failure)

    def test_stop_at_zero_can_disappear_with_fixed_sales(self):
        account = book(890, {"S": (11, 10), "X": (0, 10)})
        changes = {"S": -2, "X": 3}
        independent = PartialFills(account, changes, "LIMIT", "INDEPENDENT").frontier()
        sold = PartialFills(account, changes, "LIMIT", "SOLD").frontier()
        assert independent.first_failure is not None and sold.last is not None
        self.assertEqual((independent.right, independent.included, independent.last), (0, False, None))
        self.assertEqual(independent.first_failure.issue.filled_signed, {"S": 0, "X": 0})
        self.assertEqual(independent.first_failure.issue.slack, -10)
        self.assertEqual((sold.right, sold.included), (1, True))
        self.assertEqual(sold.last.issue.filled_signed["S"], -2)
        self.assertEqual(sold.last.reserve, F("31.50945"))
        self.assertEqual(account.settled, 890)

    def test_failed_full_package_can_exclude_one(self):
        problem = PartialFills(book(1000, {"X": (0, 100)}), {"X": 1}, "MARK", "SOLD")
        frontier = problem.frontier()
        assert frontier.last is not None and frontier.first_failure is not None
        self.assertEqual((frontier.right, frontier.included), (1, False))
        self.assertEqual(frontier.last.package, {"X": 0})
        self.assertEqual(frontier.first_failure.package, {"X": 1})

    def test_package_keys_not_row_order(self):
        account = book(1000, {"S": (2, 20), "X": (0, 15)})
        rows = [dict(model="T", signal=account.signal, security_id=sid, cash_limited_signed=str(qty))
                for sid, qty in (("X", 1), ("S", -1))]
        self.assertEqual(read_package({"T": account}, list(reversed(rows))), {"T": {"X": 1, "S": -1}})
        with self.assertRaisesRegex(Refusal, "повтор"):
            read_package({"T": account}, [*rows, rows[0]])
        with self.assertRaises(Refusal) as failure:
            read_package({"T": account}, rows[:1])
        self.assertEqual(failure.exception.status, "UNKNOWN")


def verify_saved(destination):
    with (destination / "frontiers.csv").open(newline="", encoding="utf-8") as file:
        frontiers = list(csv.DictReader(file))
    report = json.loads((destination / "bounds.json").read_bytes())
    with (destination / "r39_check.csv").open(newline="", encoding="utf-8") as file:
        control = list(csv.DictReader(file))
    _, raw = verified(ROOT)
    books = accounts(ROOT)
    packages = read_package(books, csv.DictReader(raw[DECISION].decode().splitlines()))
    test = unittest.TestCase()
    test.assertEqual(len(frontiers), 12)
    test.assertEqual(len(control), 6)
    test.assertEqual({(row["model"], row["price"], row["status"]) for row in control},
                     set(product(books, PRICES, ("PASS",))))
    test.assertEqual(report["submission"], "STOP")
    keys = ("model", "price", "regime")
    test.assertEqual({tuple(row[key] for key in keys) for row in frontiers},
                     set(product(books, PRICES, REGIMES)))
    for row, bound in zip(frontiers, report["cases"], strict=True):
        model, price, regime = (row[key] for key in keys)
        test.assertTrue(all(row[key] == bound[key] for key in keys))
        changes = packages[model]
        last, first = bound["last_allowed"], bound["first_failure"]
        right = F(row["right"])
        if last is None:
            test.assertEqual((row["status"], right, row["included"]), ("STOP", 0, "False"))
            test.assertEqual((row["removed_shares"], row["released_usd"]), ("", ""))
        else:
            test.assertEqual(row["status"], "PASS")
            test.assertGreater(F(last["min_nav_usd"]), 0)
            test.assertGreaterEqual(F(last["worst80_usd"]), 0)
            test.assertGreaterEqual(F(last["worst10_usd"]), 0)
            if first is None:
                alpha = F(1)
                test.assertEqual((right, row["included"]), (1, "True"))
            else:
                alpha = max(F(ceil(right * qty) - 1, qty) for qty in changes.values() if qty > 0)
                test.assertEqual(row["included"], "False")
            test.assertEqual(F(last["alpha"]), alpha)
            test.assertEqual(last["package_signed"],
                             {sid: floor(alpha * qty) if qty > 0 else qty for sid, qty in changes.items()})
            removed = {sid: qty - floor(alpha * qty) for sid, qty in changes.items() if qty > 0}
            test.assertEqual(int(row["removed_shares"]), sum(removed.values()))
            per_cent = F(10_003, 1_000_000)
            release = sum(qty * floor(105 * books[model].holdings[sid].mark) * per_cent
                          for sid, qty in removed.items())
            test.assertEqual(F(row["released_usd"]), release)
            test.assertEqual(F(last["reserve_usd"]) + release, F(bound["original_reserve_usd"]))
        if first is None:
            continue
        test.assertEqual(F(first["alpha"]), right)
        test.assertEqual(first["package_signed"],
                         {sid: floor(right * qty) if qty > 0 else qty for sid, qty in changes.items()})
        test.assertTrue(first["violations"])
        for norm, witness in first["violations"].items():
            quantities = witness["filled_signed"]
            test.assertEqual(quantities.keys(), changes.keys())
            for sid, qty in changes.items():
                cap = floor(right * qty) if qty > 0 else qty
                if regime == "SOLD" and qty < 0:
                    test.assertEqual(quantities[sid], cap)
                else:
                    test.assertLessEqual(min(cap, 0), quantities[sid])
                    test.assertLessEqual(quantities[sid], max(cap, 0))
            nav, slack80, slack10 = ledger(books[model], quantities, price)
            if norm == "NAV":
                test.assertEqual(nav, F(witness["nav_usd"]))
                test.assertLessEqual(nav, 0)
            else:
                slack = slack80 if norm == "80" else slack10[witness["security_id"]]
                test.assertEqual(slack, F(witness["slack_usd"]))
                test.assertLess(slack, 0)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FrontierTests)
    if len(sys.argv) > 1:
        destination = Path(sys.argv[1])
        suite.addTest(unittest.FunctionTestCase(lambda: verify_saved(destination),
                                               description="Сверка границ и свидетелей в сохраненной выдаче"))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
