"""Проверки тестовых позиций и независимая денежная сверка NAV"""

import csv
from fractions import Fraction as F
import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r29.results.sol_1.sources import Refusal
from research.hq_reviews.r44.results.sol_1.projection import Ticket, project_case
from research.hq_reviews.r44.results.sol_1.run import (
    ACCOUNTS,
    LIMIT_FIELDS,
    POSITION_FIELDS,
    PREFLIGHT,
    SYNTHETIC,
    TICKETS,
    verified,
)


class PositionTests(unittest.TestCase):
    def test_touch_fills_both_sides_and_charges_commission_once(self):
        tickets = {"A": Ticket(1, 1, F(100), True), "B": Ticket(1, -1, F(100), False)}
        positions, limits, exits = project_case("T", "TOUCH", F(300), tickets, {"A": 10500, "B": 9500})
        self.assertEqual([(row["filled_signed"], row["after"], row["value_usd"]) for row in positions],
                         [(1, 2, "210"), (-1, 0, "0")])
        self.assertEqual((limits["nav_usd"], limits["equity_usd"], limits["slack80_usd"], limits["slack10_usd"]),
                         ("299.94", "210", "29.952", "-180.006"))
        self.assertEqual(exits, [])

    def test_rejected_sale_retains_and_revalues_the_holding(self):
        tickets = {"X": Ticket(3, -3, F(100), False)}
        positions, limits, exits = project_case("T", "NONE", F(1000), tickets, {"X": 9499})
        self.assertEqual((positions[0]["filled_signed"], positions[0]["after"], positions[0]["value_usd"]),
                         (0, 3, "284.97"))
        self.assertEqual(limits["nav_usd"], "984.97")
        self.assertEqual(exits, positions)

    def test_missing_price_requires_zero_held_and_zero_change(self):
        with self.assertRaises(Refusal) as failure:
            project_case("T", "NONE", F(1000), {"X": Ticket(3, 0, F(100), True)}, {})
        self.assertEqual(failure.exception.status, "UNKNOWN")
        with self.assertRaises(Refusal):
            project_case("T", "SELL_ONLY", F(1000), {"X": Ticket(3, -3, F(100), False)}, {})
        positions, limits, _ = project_case("T", "MARK", F(1000), {"N": Ticket(0, 0, F(25), True)}, {})
        self.assertEqual((positions[0]["after"], positions[0]["value_usd"], limits["nav_usd"]), (0, "0", "1000"))

    def test_all_tied_issues_are_sorted(self):
        tickets = {"Z": Ticket(1, 0, F(100), True), "A": Ticket(2, 0, F(50), True)}
        _, limits, _ = project_case("T", "MARK", F(500), tickets, {"Z": 10000, "A": 5000})
        self.assertEqual((limits["tightest"], limits["slack10_usd"]), ("A|Z", "-50"))

    def test_short_position_and_strict_case_are_refused(self):
        tickets = {"X": Ticket(1, -2, F(100), True)}
        with self.assertRaisesRegex(Refusal, "отрицательная"):
            project_case("T", "SELL_ONLY", F(500), tickets, {"X": 9500})
        with self.assertRaisesRegex(Refusal, "искусственный случай"):
            project_case("T", "STRICT", F(500), tickets, {})


def read_output(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def check_saved(destination):
    test = unittest.TestCase()
    _, raw = verified(ROOT)
    ticket_rows = list(csv.DictReader(raw[TICKETS].decode().splitlines()))
    prices = {(r["case"], r["security_id"]): F(int(r["close_cents"]), 100)
              for r in csv.DictReader(raw[SYNTHETIC].decode().splitlines())}
    gate = {r["model"]: r for r in csv.DictReader(raw[PREFLIGHT].decode().splitlines())}
    cases = ("MARK", "TOUCH", "NONE", "BUY_ONLY", "SELL_ONLY")
    positions = read_output(destination / "positions.csv")
    limits = read_output(destination / "limits.csv")
    failed = read_output(destination / "failed_exits.csv")
    by_position = {(r["case"], r["model"], r["security_id"]): r for r in positions}
    by_limit = {(r["case"], r["model"]): r for r in limits}
    test.assertEqual(len(positions), len(by_position))
    test.assertEqual(len(limits), len(by_limit))
    test.assertEqual(by_position.keys(), {(case, r["model"], r["security_id"]) for case in cases for r in ticket_rows})
    test.assertEqual(by_limit.keys(), {(case, model) for case in cases for model in ACCOUNTS})

    expected_failures = {}
    for model, path in ACCOUNTS.items():
        account = json.loads(raw[path])
        opening_cash = F(account["cash"])
        rights = sum(F(right["amount"]) for right in account["rights"])
        tickets = [row for row in ticket_rows if row["model"] == model]
        for case in cases:
            cash, unsettled = opening_cash, F()
            values = {}
            for ticket in tickets:
                sid = ticket["security_id"]
                held, change = int(ticket["held"]), int(ticket["change"])
                price = prices.get((case, sid), F())
                filled = change
                if case == "NONE" or (case == "BUY_ONLY" and change < 0) or (case == "SELL_ONLY" and change > 0):
                    filled = 0
                qty = held + filled
                value = qty * price
                values[sid] = value
                if filled > 0:
                    cash -= filled * price * F(10003, 10000)
                if filled < 0:
                    unsettled += -filled * price * F(9997, 10000)
                key = case, model, sid
                observed = by_position[key]
                test.assertEqual(tuple(observed), POSITION_FIELDS)
                test.assertEqual((int(observed["held"]), int(observed["filled_signed"]), int(observed["after"]),
                                  F(observed["value_usd"]), observed["scope"]),
                                 (held, filled, qty, value, "SYNTHETIC_ONLY"))
                test.assertGreaterEqual(qty, 0)
                test.assertNotIn("/", observed["value_usd"])
                if ticket["active"] == "False" and qty:
                    expected_failures[key] = observed
            test.assertGreaterEqual(cash, F(gate[model]["unused_usd"]))
            equity = sum(values.values())
            nav = cash + unsettled + rights + equity
            max_value = max(values.values())
            tightest = "|".join(sorted(sid for sid, value in values.items() if value == max_value))
            observed = by_limit[case, model]
            test.assertEqual(tuple(observed), LIMIT_FIELDS)
            for field, value in (("nav_usd", nav), ("equity_usd", equity),
                                 ("slack80_usd", nav * 4 / 5 - equity), ("slack10_usd", nav / 10 - max_value)):
                test.assertNotIn("/", observed[field])
                test.assertEqual(F(observed[field]), value, (case, model, field))
            test.assertEqual((observed["tightest"], observed["scope"]), (tightest, "SYNTHETIC_ONLY"))

    test.assertEqual(len(failed), 22)
    test.assertEqual({(r["case"], r["model"], r["security_id"]): r for r in failed}, expected_failures)
    receipt = json.loads((destination / "receipt.json").read_bytes())
    test.assertEqual((receipt["positions"], receipt["limits"], receipt["price_rows"]), (295, 15, 95))
    for cap in ("80", "10"):
        test.assertEqual(receipt[f"slack{cap}_failures"],
                         [[row["case"], row["model"]] for row in limits if F(row[f"slack{cap}_usd"]) < 0])
    test.assertEqual(receipt["failed_exits_by_case"], {case: sum(r["case"] == case for r in failed) for case in cases})
    test.assertEqual((receipt["strict_transition"], receipt["strict_price_reads"], receipt["submission"],
                      receipt["actual_market_execution"], receipt["scope"]),
                     ("STOP", 0, "STOP", "UNKNOWN", "SYNTHETIC_ONLY"))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PositionTests)
    if len(sys.argv) > 1:
        destination = Path(sys.argv[1])
        suite.addTest(unittest.FunctionTestCase(lambda: check_saved(destination),
                                               description="Сверка 295 позиций и NAV через компоненты"))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
