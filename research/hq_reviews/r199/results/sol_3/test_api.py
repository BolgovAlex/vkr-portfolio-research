from copy import deepcopy
from fractions import Fraction
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r199 import feed
from r199.results.sol_3.api import funding, study


def state(cash, claims, old, marks, buys):
    return {
        "step": 87,
        "cash": cash,
        "claims": claims,
        "old": old,
        "marks": marks,
        "buys": buys,
        "nav": cash + claims + sum(qty * marks[name] * feed.CENT for name, qty in old.items()),
    }


def corner_checks(s, r, x, deposit):
    names = sorted(x)
    range_qty = [range(x[name] + 1) for name in names]
    price_ends = [(1, s["buys"][name][1]) for name in names]
    for qty in product(*range_qty):
        held = s["old"].copy()
        for name, filled in zip(names, qty):
            held[name] = held.get(name, 0) + filled
        for prices in product(*price_ends):
            spent = sum(q * p * (feed.CENT + feed.FEE_BP) for q, p in zip(qty, prices))
            cash = s["cash"] + deposit - spent
            for signs in product((-1, 1), repeat=len(held)):
                values = [
                    held[name] * s["marks"][name] * feed.CENT * Fraction(feed.DEN + sign * r, feed.DEN)
                    for name, sign in zip(held, signs)
                ]
                equity = sum(values)
                nav = cash + s["claims"] + equity
                yield cash >= 0 and nav > 0 and 5 * equity <= 4 * nav and all(
                    10 * value <= nav for value in values
                )


class FundingTests(unittest.TestCase):
    def test_primary_numbers_and_last_cent_in_all_cases(self):
        result = study()
        rows = result["cases"]
        self.assertEqual(len(rows), 36)
        main = result["summary"]["by_radius"]["100"]
        self.assertEqual(main["full_needs_deposit"], 8)
        self.assertEqual(main["empty_needs_deposit"], 6)
        self.assertEqual(main["more_due_to_buys"], 2)
        self.assertEqual(main["cash_gap_cases"], 0)
        self.assertEqual(main["max_full_deposit"], 110_900_000)

        b = rows["B/full/100"]
        self.assertEqual(b["exact_gap"], "13633956")
        self.assertEqual(b["deposit"], 13_640_000)
        self.assertEqual(b["rounding"], "6044")
        self.assertEqual(b["binding"], ["TEST_H"])
        self.assertEqual(b["cash_gap"], 0)
        self.assertEqual(b["reserve"], 651_835_492)
        self.assertEqual(b["empty"]["deposit"], 0)
        self.assertEqual(rows["H/full/100"]["additional_deposit"], 13_570_000)
        self.assertEqual(rows["M/full/100"]["deposit"], 0)
        self.assertEqual(rows["H/half/100"]["empty"]["binding"], ["TEST_A", "TEST_B"])
        self.assertEqual(rows["H/half/100"]["empty"]["deposit"], 10_020_000)

        for key, s, r in feed.cases():
            for x, row in ((feed.initial(s), rows[key]), ({}, rows[key]["empty"])):
                with self.subTest(case=key, bought=bool(x)):
                    d = row["deposit"]
                    covered = feed.evaluate(s, r, x, d)
                    self.assertTrue(covered["ok"])
                    self.assertEqual(covered["free"], s["cash"] + d - row["reserve"])
                    self.assertEqual(covered["nav"], covered["equity"] + covered["free"] + s["claims"])
                    if d:
                        previous = feed.evaluate(s, r, x, d - feed.CENT)
                        self.assertFalse(previous["ok"])

    def test_claims_outside_cash_and_two_kinds_of_ties(self):
        s = state(0, 9_090_000, {}, {"TEST_A": 100}, {"TEST_A": [1, 100]})
        x = feed.initial(s)
        a = funding(s, 100, x)
        self.assertEqual(a["cash_gap"], 1_000_300)
        self.assertEqual(a["risk_gap"], "1000300")
        self.assertEqual(a["deposit"], 1_010_000)
        self.assertEqual(a["free"], 9_700)
        self.assertEqual(a["binding"], ["CASH", "TEST_A"])
        self.assertEqual(a["cent_binding"], a["binding"])

        s["claims"] += 1
        s["nav"] += 1
        b = funding(s, 100, x)
        self.assertEqual(b["deposit"], a["deposit"])
        self.assertEqual(b["binding"], ["CASH"])
        self.assertEqual(b["cent_binding"], ["CASH", "TEST_A"])
        self.assertEqual(b["risk_gap"], "1000299")
        previous = feed.evaluate(s, 100, x, b["deposit"] - feed.CENT)
        self.assertEqual(previous["free"], -300)
        self.assertLess(previous["margins"]["TEST_A"], 0)

    def test_total_limit_keeps_fractional_microdollar(self):
        old = {f"TEST_{i}": 1 for i in range(12)}
        marks = dict.fromkeys(old, 100)
        marks["TEST_0"] = 101
        s = state(0, 0, old, marks, {})
        row = funding(s, 1, {})
        self.assertEqual(row["risk_gap"], "12011201/4")
        self.assertEqual(row["deposit"], 3_010_000)
        self.assertEqual(row["binding"], ["TOTAL"])
        self.assertTrue(feed.evaluate(s, 1, {}, row["deposit"])["ok"])
        self.assertFalse(feed.evaluate(s, 1, {}, row["deposit"] - feed.CENT)["ok"])

    def test_partial_executions_and_price_corners(self):
        s = state(
            20_000_000, 1_000_000, {"TEST_A": 2, "TEST_Z": 1},
            {"TEST_A": 101, "TEST_B": 103, "TEST_Z": 405},
            {"TEST_A": [1, 102], "TEST_B": [2, 104]},
        )
        x = feed.initial(s)
        original = deepcopy((s, x))
        row = funding(s, 100, x)
        self.assertEqual((s, x), original)
        self.assertTrue(all(corner_checks(s, 100, x, row["deposit"])))
        self.assertFalse(all(corner_checks(s, 100, x, row["deposit"] - feed.CENT)))

    def test_missing_and_conflicting_input(self):
        s = state(1_000_000, 0, {}, {"TEST_A": 100}, {"TEST_A": [1, 100]})
        row = funding(s, 100, None)
        self.assertEqual(row["status"], "UNKNOWN")
        self.assertIsNone(row["deposit"])
        with self.assertRaisesRegex(ValueError, "^STOP"):
            funding(s, 100, {"TEST_A": 2})


if __name__ == "__main__":
    unittest.main()
