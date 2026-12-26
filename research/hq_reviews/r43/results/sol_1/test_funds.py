"""Пороговые проверки и сверка границ с сохраненными количествами"""

import csv
from fractions import Fraction as F
import json
from math import ceil, floor
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r20.results.sol_1.run import RawOrder
from research.hq_reviews.r43.results.sol_1.cash_band import (
    MICRO,
    CashBand,
    cash_band,
    just_below_lower,
    micro_steps,
    quantities_at,
    reserve,
)
from research.hq_reviews.r43.results.sol_1.run import BOUNDARY, DECISION, FUNDS_FIELDS, K, TICKETS, verified


def order(sid, shares, cents):
    return RawOrder(("T", "2020-02-28", sid), shares, cents)


class FundsTests(unittest.TestCase):
    def test_exact_touch_and_one_micro(self):
        orders = {"A": order("A", 2, 10_000)}
        band = cash_band(orders, {"A": 1})
        lower = F("100.03")
        self.assertEqual((band.lower, band.upper), (lower, F("200.06")))
        self.assertTrue(band.contains(lower))
        assert band.upper is not None
        self.assertFalse(band.contains(band.upper))
        self.assertEqual(quantities_at(orders, band.full_reserve, lower), {"A": 1})
        self.assertEqual(quantities_at(orders, band.full_reserve, band.upper), {"A": 2})
        steps = micro_steps(lower, band)
        self.assertEqual((steps.safe_decrease, steps.first_decrease), (0, 1))
        self.assertEqual((steps.safe_increase, steps.first_increase), (100_029_999, 100_030_000))

    def test_simultaneous_transitions_on_both_sides(self):
        orders = {"A": order("A", 2, 10_000), "B": order("B", 4, 10_000), "S": order("S", -3, 5_000)}
        before, after = {"A": 0, "B": 1, "S": -3}, {"A": 1, "B": 2, "S": -3}
        low_band, high_band = cash_band(orders, before), cash_band(orders, after)
        self.assertEqual(low_band.upper, high_band.lower)
        self.assertEqual(just_below_lower(orders, high_band), before)
        assert low_band.upper is not None
        self.assertEqual(quantities_at(orders, low_band.full_reserve, low_band.upper), after)
        for sid in ("A", "B"):
            self.assertEqual(low_band.by_purchase[sid][1], low_band.upper)
            self.assertEqual(high_band.by_purchase[sid][0], high_band.lower)

    def test_micro_steps_round_different_directions(self):
        band = CashBand(F(5), F("3.0000004"), F("4.0000001"), {})
        steps = micro_steps(F("3.5"), band)
        self.assertEqual((steps.safe_decrease, steps.first_decrease), (499_999, 500_000))
        self.assertEqual((steps.safe_increase, steps.first_increase), (500_000, 500_001))

    def test_no_purchases_and_fully_funded_purchases(self):
        orders = {"S": order("S", -2, 5_000), "N": order("N", 0, 0)}
        changes = {"S": -2, "N": 0}
        band = cash_band(orders, changes)
        self.assertEqual((band.full_reserve, band.lower, band.upper), (0, 0, None))
        self.assertEqual(quantities_at(orders, band.full_reserve, F()), changes)
        self.assertEqual(reserve(orders, changes), 0)
        steps = micro_steps(F("0.000002"), band)
        self.assertEqual((steps.safe_decrease, steps.first_decrease, steps.first_increase), (2, None, None))
        self.assertIsNone(just_below_lower(orders, band))

        full = cash_band({"A": order("A", 3, 10_000)}, {"A": 3})
        self.assertEqual(full.lower, full.full_reserve)
        self.assertIsNone(full.upper)
        self.assertTrue(full.contains(full.full_reserve))

    def test_incompatible_quantity_vectors(self):
        orders = {"A": order("A", 2, 10_000), "B": order("B", 4, 10_000)}
        with self.assertRaisesRegex(ValueError, "нет общего"):
            cash_band(orders, {"A": 0, "B": 2})
        with self.assertRaisesRegex(ValueError, "без покупки"):
            cash_band({"S": order("S", -2, 5_000)}, {"S": -1})


def read_output(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def verify_saved(destination):
    test = unittest.TestCase()
    _, raw = verified(ROOT)
    ticket_rows = list(csv.DictReader(raw[TICKETS].decode().splitlines()))
    decisions = {(r["model"], r["signal"], r["security_id"]): int(r["cash_limited_signed"])
                 for r in csv.DictReader(raw[DECISION].decode().splitlines())}
    source = {r["model"]: r for r in csv.DictReader(raw[BOUNDARY].decode().splitlines())}
    funds = read_output(destination / "funds.csv")
    bounds = {r["model"]: r for r in read_output(destination / "bounds.csv")}
    certificates = read_output(destination / "witness.csv")
    test.assertEqual(len(funds), 3)
    test.assertEqual(len(certificates), 27)
    test.assertEqual({row["model"] for row in funds}, set(source))
    for row in funds:
        model = row["model"]
        test.assertEqual(tuple(row), FUNDS_FIELDS)
        test.assertEqual(row, {field: source[model][field] for field in FUNDS_FIELDS})
        tickets = [item for item in ticket_rows if item["model"] == model]
        quantities = {}
        accepted = {}
        costs = {}
        for ticket in tickets:
            sid = ticket["security_id"]
            test.assertTrue(all(row[field] == ticket[field] for field in K))
            held, target, change = (int(ticket[field]) for field in ("held", "target", "change"))
            quantities[sid] = target - held
            accepted[sid] = change
            test.assertEqual(change, decisions[model, ticket["signal"], sid])
            test.assertGreaterEqual(held + change, 0)
            if quantities[sid] > 0:
                costs[sid] = F(floor(105 * F(ticket["mark_usd"])) * 10_003, 1_000_000)
            else:
                test.assertEqual(change, quantities[sid])
            if ticket["active"] == "False":
                test.assertEqual((target, change), (0, -held))

        full = sum(qty * costs[sid] for sid, qty in quantities.items() if qty > 0)
        test.assertEqual(F(row["reserve_usd"]), sum(accepted[sid] * cost for sid, cost in costs.items()))
        cash = F(row["cash_before_usd"])
        test.assertEqual(F(row["unused_usd"]), cash - F(row["reserve_usd"]))

        def direct(at):
            return {sid: min(q, floor(at * q / full)) if q > 0 else q for sid, q in quantities.items()}

        low = max(full * accepted[sid] / quantities[sid] for sid in costs)
        high = min(full * (accepted[sid] + 1) / quantities[sid]
                   for sid in costs if accepted[sid] < quantities[sid])
        reported = bounds[model]
        test.assertEqual(F(reported["full_reserve_usd"]), full)
        test.assertEqual(F(int(reported["lower_usd_num"]), int(reported["lower_usd_den"])), low)
        test.assertEqual(F(int(reported["upper_usd_num"]), int(reported["upper_usd_den"])), high)
        test.assertEqual((reported["lower_included"], reported["upper_included"]), ("YES", "NO"))
        test.assertEqual(direct(low), accepted)
        test.assertEqual(direct(cash), accepted)
        test.assertNotEqual(direct(high), accepted)
        for direction, sign, label in (("decrease", -1, "lower"), ("increase", 1, "higher")):
            safe = int(reported[f"max_{direction}_micro_usd"])
            first = int(reported[f"first_{direction}_micro_usd"])
            test.assertEqual(first, safe + 1)
            test.assertEqual(direct(cash + sign * F(safe, MICRO)), accepted)
            first_cash = cash + sign * F(first, MICRO)
            test.assertEqual(F(reported[f"first_{label}_cash_usd"]), first_cash)
            test.assertNotEqual(direct(first_cash), accepted)
        proof = {item["security_id"]: item for item in certificates if item["model"] == model}
        test.assertEqual(proof.keys(), costs.keys())
        left_sids, right_sids = set(), set()
        for sid, item in proof.items():
            qty, before = quantities[sid], accepted[sid]
            test.assertEqual(F(item["unit_with_fee_usd"]), costs[sid])
            test.assertEqual(int(item["limit_cents"]) * F(10_003, 1_000_000), costs[sid])
            test.assertEqual(int(item["requested_shares"]), qty)
            test.assertEqual(int(item["change"]), before)
            test.assertEqual(int(item["shares_just_below_lower"]), ceil(low * qty / full) - 1)
            test.assertEqual(int(item["shares_at_upper"]), direct(high)[sid])
            for direction, label in (("decrease", "lower"), ("increase", "higher")):
                changed = direct(F(reported[f"first_{label}_cash_usd"]))
                test.assertEqual(int(item[f"shares_at_first_{direction}"]), changed[sid])
            if int(item["shares_just_below_lower"]) != before:
                left_sids.add(sid)
            if int(item["shares_at_upper"]) != before:
                right_sids.add(sid)
        test.assertEqual(left_sids, {sid for sid in costs if low * quantities[sid] == full * accepted[sid]})
        test.assertEqual(right_sids, {sid for sid in costs if high * quantities[sid] == full * (accepted[sid] + 1)})

    receipt = json.loads((destination / "receipt.json").read_bytes())
    test.assertEqual((receipt["rows"], receipt["nonzero"], receipt["full_exits"]), (59, 41, 11))
    test.assertEqual((receipt["submission"], receipt["transition_2020_03_02"], receipt["actual_spendable_cash"]),
                     ("STOP", "STOP", "UNKNOWN"))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FundsTests)
    if len(sys.argv) > 1:
        destination = Path(sys.argv[1])
        suite.addTest(unittest.FunctionTestCase(lambda: verify_saved(destination),
                                               description="Сверка кассы, резервов и обеих границ"))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
