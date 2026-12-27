"""Проверки на искусственных входах без прогонов торговой программы"""

import sys
import unittest
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from itertools import combinations
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from growth import (Flow, SCALE, ZERO, allocate, bp, check_log, concentration,
                    factor_bounds, factors, minimal_sets, sign, total)
from ledger import calendars, index_flows, paired, periods, reconcile
from run import compute


class Coefficient(unittest.TestCase):
    def test_limit_with_cancellation(self):
        k, simple = factors(10**8, 10**8)
        gain, loss = [allocate(x, k, simple) for x in (10**7, -10**7)]
        self.assertEqual(Q(gain.log, SCALE), 1000)
        self.assertEqual(Q(loss.log, SCALE), -1000)
        self.assertEqual(gain.log, gain.simple)
        self.assertEqual(total([gain, loss]).log, 0)
        self.assertEqual(allocate(0, k, simple), ZERO)

    def test_direct_log_and_enclosure(self):
        with localcontext() as ctx:
            ctx.prec = 150
            for before, after in ((10**11, 10**11 + 1), (10**11, 10**11 - 1),
                                  (7, 9), (9, 7), (123, 51), (10**30, 10**30 + 1),
                                  (1, 1500), (1500, 1)):
                expected = Q((Decimal(after) / before).ln() * 10_000 / (after - before))
                k, simple = factors(before, after)
                self.assertLessEqual(abs(SCALE * expected - k), 1)
                self.assertEqual(factors(after, before)[0], k)
                lo, hi = factor_bounds(before, after)
                self.assertLessEqual(lo, hi)
                check_log(allocate(after - before, k, simple), before, after)

    def test_simple_overstates_one_book(self):
        for a, b in ((80, 85), (115, 93)):
            v = allocate(b-a, *factors(a, b))
            self.assertLess(v.log, v.simple)
            self.assertEqual(Q(bp(v.simple)), round(Q(10_000*(b-a), a), 15))

    def test_no_log_for_nonpositive_capital(self):
        for v in (0, -1):
            with self.assertRaisesRegex(ValueError, "NONPOSITIVE_NAV"):
                factors(v, 1)

    def test_proportionality_and_splitting(self):
        k = factors(100, 103)
        x, y = allocate(7, *k), allocate(-4, *k)
        self.assertEqual(x.log * -4, y.log * 7)
        self.assertEqual(total([x, y]).log, allocate(3, *k).log)
        self.assertEqual(total([allocate(2, *k), allocate(5, *k)]), x)


class Sources(unittest.TestCase):
    def test_exit_entry_and_refusal(self):
        key = dict(model="X", date="d")
        lots = [dict(key, security_id="A", prior="3", current="0", prior_cents="150", close_cents="120"),
                dict(key, security_id="B", prior="0", current="8", prior_cents="", close_cents="120")]
        fees = [dict(model="X", execution="d", security_id="A", fee_micro="1080"),
                dict(model="X", execution="d", security_id="C", fee_micro="0")]
        flows = index_flows(lots, [], fees)
        self.assertEqual(flows["X", "d"]["A"], [-900000, 0, -1080])
        self.assertEqual(flows["X", "d"]["B"], [0, 0, 0])
        self.assertEqual(flows["X", "d"]["C"], [0, 0, 0])
        with self.assertRaisesRegex(ValueError, "MISSING_PRICE"):
            index_flows([lots[0] | {"prior_cents": ""}], [], [])
        with self.assertRaisesRegex(ValueError, "SOURCE_KEY"):
            index_flows([], [], fees * 2)

    def test_paid_is_not_earned(self):
        earned = dict(model="X", security_id="A", date="d", origin="d", kind="earned", amount_micro="100")
        paid = earned | dict(date="e", kind="paid")
        flows = index_flows([], [earned, paid], [])
        self.assertEqual(len(flows), 1)
        self.assertEqual(flows["X", "d"]["A"], [0, 100, 0])
        with self.assertRaisesRegex(ValueError, "RIGHT_ORIGIN"):
            index_flows([], [earned | {"origin": "c"}], [])

    def test_money_before_log(self):
        row = dict(model="X", date="d", price_micro="20", earned_micro="7", cost_micro="27", nav_micro="100")
        values, check = reconcile(row, 100, {"A": [20, 7, -27]})
        self.assertEqual([x.log // SCALE for x in values["A"]], [2000, 700, -2700])
        self.assertEqual(check["nav_diff_micro"], 0)
        for faulty in [row | dict(nav_micro="101"), row | dict(price_micro="21", cost_micro="28")]:
            with self.assertRaisesRegex(ArithmeticError, "MONEY"):
                reconcile(faulty, 100, {"A": [20, 7, -27]})

    def test_pair_has_two_denominators(self):
        a = allocate(5, *factors(100, 105))
        b = allocate(5, *factors(200, 205))
        books = {("X", "d"): {"A": (a, ZERO, ZERO), "B": (ZERO, a, ZERO)},
                 ("Y", "d"): {"A": (b, ZERO, ZERO), "C": (ZERO, b, ZERO)}}
        values = paired(books, "X-Y", ["c", "d"])["d"]
        self.assertEqual(values["A", "price"].micro, 0)
        self.assertGreater(values["A", "price"].log, 0)
        self.assertEqual(values["B", "earned"].log, a.log)
        self.assertEqual(values["C", "earned"].log, -b.log)


def artificial(amounts):
    return {str(i): Flow(0, x*SCALE, 0, 0) for i, x in enumerate(amounts)}


class Removal(unittest.TestCase):
    def test_exact_zero_counts(self):
        info = concentration(artificial([6, 4, -4]))
        self.assertEqual(info["minimum"], 1)
        self.assertEqual(info["keys"], ["0"])
        self.assertEqual(Q(info["remainder_bp"]), 0)
        self.assertEqual(concentration(artificial([2, -2]))["minimum"], 0)

    def test_near_equality_not_decided_by_display(self):
        book = artificial([6, 4, -4])
        book["1"] = Flow(0, 4*SCALE + 1, 0, 2)
        self.assertEqual(concentration(book)["status"], "UNKNOWN")
        self.assertIsNone(sign(book["1"].minus(artificial([4])["0"])))

    def test_all_certificates_against_plain_subsets(self):
        for amounts in ([8, 6, 6, 1, -3, -5], [-8, -6, -6, -1, 3, 5],
                        [8, 4, 4, 2, 1], [6, 5, -4, 3, 2, 1, -2]):
            groups = artificial(amounts)
            start = sum(amounts)
            info = concentration(groups)
            for k in range(1, len(groups)+1):
                valid = {frozenset(c) for c in combinations(groups, k)
                         if (start - sum(amounts[int(i)] for i in c))*start <= 0}
                if valid:
                    self.assertEqual(info["minimum"], k)
                    self.assertEqual({frozenset(r["keys"].split()) for r in minimal_sets(groups, info)}, valid)
                    break

    def test_share_divides_by_absolute_sum(self):
        info = concentration(artificial([8, 4, -4]))
        self.assertEqual(Q(info["largest_abs_share"]), Q(1, 2))
        self.assertEqual(info["largest_negative"], "2")
        self.assertEqual(info["largest_positive"], "0")


class Calendar(unittest.TestCase):
    def test_closed_right_edges(self):
        dates = list(range(9))
        spans = list(periods(dates, [1, 3, 6], [0, 2, 5, 8]))
        for selection in ({"month"}, {"completed", "edge"}):
            self.assertEqual(sorted(d for kind, _, s, t in spans if kind in selection
                                    for d in dates if s < d <= t), dates[1:])

    def test_whole_static_grid(self):
        dates = ["2019-12-31"] + [f"2020-{i:02d}-{j:02d}" for i in range(1, 13) for j in range(1, 22)]
        dates[-1] = "2020-12-30"
        inputs = {k: [] for k in ("batches", "accounts", "lots", "orders", "dividends")}
        for m, multiplier in zip("BHM", (3, 2, 1)):
            for i in range(12):
                inputs["batches"].append(dict(model=m, signal=dates[i*21], execution=dates[i*21+1]))
            for i, d in enumerate(dates):
                amount = (i >= 7) * multiplier * 10_000
                inputs["accounts"].append(dict(model=m, date=d, nav_micro=str(10**11+amount),
                    price_micro=str(amount if i == 7 else 0), earned_micro="0", cost_micro="0"))
                if i:
                    inputs["lots"].append(dict(model=m, date=d, security_id="A", prior=str(multiplier),
                        prior_cents=str(10 + (i > 7)), close_cents=str(10 + (i >= 7))))
        tables = compute(inputs)
        self.assertEqual(len(tables["transitions"]), 756)
        self.assertEqual(len(tables["periods"]), 81)
        self.assertEqual(len(tables["minimal_sets"]), 6)
        self.assertTrue(all(r["minimum"] == 1 for r in tables["concentration"]))
        with self.assertRaisesRegex(ValueError, "EXECUTION_GRID"):
            calendars(inputs["accounts"], inputs["batches"][1:])


if __name__ == "__main__":
    unittest.main()
