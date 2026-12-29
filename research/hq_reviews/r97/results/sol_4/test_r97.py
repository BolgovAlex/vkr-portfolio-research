"""Авторские проверки одного закрытия и разбора готовых записей"""

import csv
import json
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from close import process
from impact import analyze, mechanical
from r97_sol4_prices import CENT_MICRO, shifted_price, within_limit
from r97_sol4_probes import SYN, calendar, request, snapshot
from run import run, static_tables

ROOT = Path(__file__).resolve().parents[5]


class CloseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calendar = calendar(ROOT)

    def test_rounding_and_integer_limit_equivalence(self):
        for c in (1, 999, 1000, 1001, 1007, 1999, 2000, 2001):
            for change in (-1, 1):
                p = shifted_price(c, change)
                exact_price = Fraction(c) + change * Fraction(c, 1000)
                for limit in (p - 1, p, p + 1):
                    self.assertEqual(within_limit(p, change, limit),
                                     exact_price <= limit if change > 0 else exact_price >= limit)
        self.assertEqual(shifted_price(1000, 1), 1001)
        self.assertEqual(shifted_price(1001, 1), 1003)

    def test_buy_touch_and_refusal_use_p_and_return_c(self):
        q = request(self.calendar, "BUY", 1001, 1003)
        intact = deepcopy(q)
        result = process(q)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["prices_cents"], {SYN: 1001})
        self.assertEqual(result["fills"], [{"security_id": SYN, "change": 10, "filled": 10, "price_cents": 1003,
                                           "fee_micro": 30090, "required_exit": False, "release": None}])
        self.assertEqual(q, intact)
        q["orders"][0]["limit_cents"] = 1002
        refused = process(q)
        self.assertEqual(refused["prices_cents"], {SYN: 1001})
        self.assertEqual(refused["fills"][0], {**result["fills"][0], "filled": 0, "fee_micro": 0})

    def test_required_exit_refused_at_1000(self):
        result = process(request(self.calendar, "SELL", 1001, 1000))
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["prices_cents"], {SYN: 1001})
        self.assertEqual(result["fills"][0], {"security_id": SYN, "change": -10, "filled": 0, "price_cents": 999,
                                              "fee_micro": 0, "required_exit": True, "release": None})

    def test_required_exit_touch_releases_by_old_calendar(self):
        result = process(request(self.calendar, "SELL", 1001, 999))
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["fills"][0], {"security_id": SYN, "change": -10, "filled": -10, "price_cents": 999,
                                              "fee_micro": 29970, "required_exit": True, "release": "2019-02-06"})

    def test_held_mark_missing_without_orders_is_unknown(self):
        q = request(self.calendar, "HOLD", 1001, 1000)
        self.assertEqual(process(q), {"status": "OK", "prices_cents": {SYN: 1001}, "fills": []})
        for price in ({}, {SYN: "UNKNOWN"}, {SYN: None}):
            q["prices_cents"] = price
            self.assertEqual(process(q), {"status": "UNKNOWN", "issues": [
                {"key": f"prices_cents/{SYN}", "reason": "CLOSE_PRICE_MISSING"}]})

    def test_nonpositive_mark_or_execution_stops(self):
        for c, reason in ((0, "INVALID_INTEGER"), (-1, "INVALID_INTEGER"), (True, "INVALID_INTEGER"),
                          (1, "NONPOSITIVE_EXECUTION_PRICE")):
            with self.subTest(c=c):
                ans = process(request(self.calendar, "SELL", c, 1))
                self.assertEqual(ans["status"], "STOP")
                self.assertEqual(ans["issues"][0]["reason"], reason)

    def test_scope_and_reserve_guards_remain(self):
        q = request(self.calendar, "BUY", 1001, 1003)
        self.assertEqual(process({**q, "synthetic": False})["issues"][0]["reason"], "SYNTHETIC_INPUT_REQUIRED")
        self.assertEqual(process({**q, "prices_cents": {SYN: 1001, "CUSIP.037833100": 100}})["issues"][0]["reason"],
                         "R82_SYNTHETIC_ID_REQUIRED")
        bad = request(self.calendar, "BUY", 1001, 1003, qty=100_000)
        self.assertEqual(process(bad)["issues"][0]["reason"], "INSUFFICIENT_SIGNAL_CASH")
        bad = request(self.calendar, "SELL", 1001, 999)
        bad["orders"][0]["change"] = -11
        self.assertEqual(process(bad)["issues"][0]["reason"], "ZERO_ORDER_OR_SELL_ABOVE_HOLDING")


class ImpactTest(unittest.TestCase):
    def make_pair(self):
        return snapshot("H", 1001, 1001, 1003, 10, 10), snapshot("H", 1001, 1003, 1003, 10, 10)

    def test_three_models_mechanical_vs_direct(self):
        examples = (
            ("H", 1001, 1003, 1003, 10, 200_000, 99_900, 0, None),
            ("B", 1001, 1003, 1002, 0, 0, 0, 1, "2019-01-02"),
            ("M", 1000, 1001, 1001, 10, 100_000, 0, 0, None),
        )
        for model, c, p, lim, filled, direct, tick, conflicts, first in examples:
            with self.subTest(model=model):
                before = snapshot(model, c, c, lim, 10, 10)
                after = snapshot(model, c, p, lim, 10, filled)
                result = analyze(before, after)
                self.assertEqual((result["status"], result["model"], result["transitions"]), ("OK", model, 1))
                totals = result["totals"]
                self.assertEqual(totals["base_slip_micro"], (p - c) * 10 * CENT_MICRO)
                self.assertEqual(totals["base_fee_delta_micro"], 30 * (p - c))
                self.assertEqual(totals["mechanical_effect_micro"], -totals["base_slip_micro"] - totals["base_fee_delta_micro"])
                self.assertEqual((totals["slip_micro"], totals["tick_extra_micro"], totals["limit_conflicts"],
                                  totals["first_fill_change"]), (direct, tick, conflicts, first))
                self.assertEqual(result["rows"][0]["slip_micro"], direct)

    def test_comparison_sale_refusal_keeps_mechanical_fee_credit(self):
        before = snapshot("H", 1000, 1000, 1001, 10, 10)
        after = snapshot("H", 1000, 1001, 1001, 10, 10)
        second = "2019-01-03"
        for raw, p, qty in ((before, 1001, -10), (after, 999, 0)):
            code = {"date": second, "signal": "2019-01-02", "security_id": SYN}
            fee, gross = 3 * abs(qty) * p, abs(qty) * p * CENT_MICRO
            raw["through"] = second
            raw["daily"].append({"date": second, "signal": code["signal"], "fees_micro": fee, "gross_micro": gross,
                                 "slip_micro": qty * (p - 1001) * CENT_MICRO, "earned_micro": 0, "paid_micro": 0})
            raw["orders"].append({**code, "order_change": -10, "filled": qty, "limit_cents": 1000, "close_cents": 1001,
                                  "price_cents": p, "fee_micro": fee})
            raw["lots"].append({**code, "submitted": -10, "filled": qty})
        result = analyze(before, after)
        self.assertEqual(result["status"], "OK")
        row = result["rows"][-1]
        self.assertEqual((row["base_slip_micro"], row["base_fee_delta_micro"], row["mechanical_effect_micro"]),
                         (200_000, -60, -199_940))
        self.assertEqual((row["slip_micro"], row["tick_extra_micro"], row["limit_conflicts"]), (0, 0, 1))

    def test_incomplete_or_different_prefixes(self):
        old, new = self.make_pair()
        empty = {**old, "through": "2018-12-31", "daily": [], "orders": [], "lots": [], "claims": []}
        self.assertEqual(analyze(empty, empty)["issues"][0]["reason"], "NO_CONFIRMED_TRANSITION")
        self.assertEqual(analyze(empty, empty)["status"], "UNKNOWN")
        self.assertEqual(analyze(old, {**new, "through": "2019-01-03"})["issues"][0]["reason"], "PREFIX_KEY_MISMATCH")
        self.assertEqual(analyze(old, {**new, "model": "M"})["status"], "STOP")

    def test_future_and_mismatched_confirmed_dates(self):
        old, new = self.make_pair()
        for raw in (old, new):
            last = "2019-01-04"
            raw["through"] = last
            raw["daily"].append({"date": last, "signal": None, "fees_micro": 0, "gross_micro": 0, "slip_micro": 0,
                                 "earned_micro": 0, "paid_micro": 0})
        new["daily"].insert(1, {**new["daily"][-1], "date": "2019-01-03"})
        self.assertEqual(analyze(old, new)["issues"][0]["reason"], "DIFFERENT_CONFIRMED_DATES")
        new["daily"].append({**new["daily"][-1], "date": "2019-01-07"})
        self.assertEqual(analyze(old, new)["issues"][0]["reason"], "DAY_OUTSIDE_PREFIX_OR_REPEATED")

    def test_sparse_missing_order_or_fee_is_unknown(self):
        old, new = self.make_pair()
        without_order = {**new, "orders": []}
        self.assertEqual(analyze(old, without_order)["issues"][0]["reason"], "MISSING_ORDER_FOR_SUBMISSION")
        self.assertEqual(analyze(old, without_order)["status"], "UNKNOWN")
        del new["daily"][0]["fees_micro"]
        self.assertEqual(analyze(old, new)["issues"][0]["reason"], "MISSING_FEES_MICRO")

    def test_contradictory_execution_or_totals_stop(self):
        old, new = self.make_pair()
        altered = deepcopy(new)
        altered["orders"][0]["price_cents"] = 1001
        self.assertEqual(analyze(old, altered)["issues"][0]["reason"], "EXECUTION_PRICE_MISMATCH")
        altered = deepcopy(new)
        altered["orders"][0]["limit_cents"] = 1002
        self.assertEqual(analyze(old, altered)["issues"][0]["reason"], "FILL_OR_LIMIT_MISMATCH")
        altered = deepcopy(new)
        altered["daily"][0]["slip_micro"] -= 1
        self.assertEqual(analyze(old, altered)["issues"][0]["reason"], "ORDER_TOTALS_MISMATCH")

    def test_known_zero_claim_and_contradiction(self):
        old, new = self.make_pair()
        new["claims"] = [{"security_id": SYN, "origin": "2019-01-02", "amount_micro": 0, "pay_close": None}]
        self.assertEqual(analyze(old, new)["status"], "OK")
        new["claims"][0]["amount_micro"] = 1
        self.assertEqual(analyze(old, new)["issues"][0]["reason"], "CLAIM_FLOW_MISMATCH")

    def test_marker_and_scope_required_even_on_nonexecuted_lot(self):
        old, new = self.make_pair()
        self.assertEqual(analyze(old, {**new, "synthetic": False})["status"], "STOP")
        new["lots"].append({"date": new["through"], "signal": new["orders"][0]["signal"],
                            "security_id": "CUSIP.037833100", "submitted": 0, "filled": 0})
        self.assertEqual(analyze(old, new)["issues"][0]["reason"], "R82_SYNTHETIC_ID_REQUIRED")


class PinnedTest(unittest.TestCase):
    def test_all_base_books_and_specific_rounded_package(self):
        books, orders, packets, sides = static_tables(ROOT)
        self.assertEqual([r["status"] for r in books], ["OK"] * 6)
        self.assertEqual(len(orders), 369)
        self.assertEqual(sum(r["base_slip_micro"] for r in orders), 3_226_220_000)
        self.assertEqual(sum(r["base_tick_extra_micro"] for r in orders), 873_125_130)
        self.assertEqual(sum(r["limit_conflicts"] for r in orders), 0)
        self.assertEqual([r["base_fee_delta_micro"] for r in sides], [554_145, -413_721])
        biggest = max(packets, key=lambda row: row["base_tick_extra_micro"])
        self.assertEqual((biggest["year"], biggest["model"], biggest["date"], biggest["base_tick_extra_micro"]),
                         ("2019", "H", "2019-11-01", 29_337_460))
        self.assertEqual(sides[0]["max_effective_bp_q"], "20000/1001")

    def test_mechanical_proxy_checks_direction_for_old_book(self):
        base = snapshot("B", 1001, 1001, 1002, 10, 10)
        result = mechanical(base)
        self.assertEqual(result["status"], "OK")
        total = result["totals"]
        self.assertEqual((total["limit_conflicts"], total["mechanical_effect_micro"]), (1, -200_060))
        self.assertEqual(result["rows"][0]["hypothetical_price_cents"], 1003)

    def test_cli_writes_stop_unknown_and_all_required_totals(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "result"
            run(ROOT, out)
            self.assertEqual(sum(p.is_file() for p in out.iterdir()), 8)
            summary = json.loads((out / "summary.json").read_text())
            self.assertEqual((summary["status"], summary["adaptive_path"], summary["market_admission"]),
                             ("OK", "UNKNOWN", "STOP"))
            self.assertEqual({row["status"] for row in summary["close_cases"]}, {"OK", "UNKNOWN", "STOP"})
            with (out / "impact_probes.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                expected = {"base_slip_micro", "base_fee_delta_micro", "mechanical_effect_micro", "limit_conflicts",
                            "slip_micro", "tick_extra_micro"}
                self.assertTrue(expected <= set(reader.fieldnames or []))
                self.assertEqual([r["model"] for r in reader], ["H", "B", "M"])


if __name__ == "__main__":
    unittest.main()
