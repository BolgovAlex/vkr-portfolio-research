from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r199 import feed
from r199.results.sol_4 import api


def _state(cash, claims, old, marks, buys):
    nav = cash + claims + sum(qty * marks[name] * feed.CENT for name, qty in old.items())
    return {
        "step": 72,
        "cash": cash,
        "old": old,
        "claims": claims,
        "marks": marks,
        "nav": nav,
        "buys": buys,
    }


def _orders_at(s, alpha):
    return {
        name: int(count * alpha)
        for name, count in feed.initial(s).items()
        if int(count * alpha)
    }


class ProportionalTest(unittest.TestCase):
    def assert_boundary(self, s, r, result):
        left = Fraction(result["left"])
        right = Fraction(result["right"])
        for alpha in (left, (left + right) / 2):
            self.assertEqual(_orders_at(s, alpha), result["buys"])
            self.assertTrue(feed.evaluate(s, r, _orders_at(s, alpha))["ok"])
        self.assertEqual(feed.evaluate(s, r, _orders_at(s, right))["ok"], result["right_closed"])
        if result["first_rejected"] is not None:
            self.assertEqual(_orders_at(s, right), result["first_rejected"]["buys"])

    def test_published_key_result_and_single_issue_cut(self):
        cases = {key: (s, r) for key, s, r in feed.cases() if key in {"B/full/100", "B/full/500", "B/half/100"}}
        s, r = cases["B/full/100"]
        original = deepcopy(s)
        result = api.proportional(s, r)
        self.assertEqual((result["left"], result["right"], result["right_closed"]), ("32/33", "1", False))
        self.assertEqual((result["turnover"], result["reserve"], result["free"]), (502_050_000, 502_470_696, 267_529_304))
        self.assertEqual((result["reduction"]["share_fraction"], result["reduction"]["turnover_fraction"]), ("7/75", "2984/13025"))
        self.assert_boundary(s, r, result)
        self.assertEqual(s, original)

        s, r = cases["B/full/500"]
        result = api.proportional(s, r)
        self.assertEqual((result["left"], result["right"]), ("31/33", "18/19"))
        self.assertEqual(result["first_rejected"]["added"], {"TEST_H": 1})
        self.assertEqual(result["first_rejected"]["violations"], {"TEST_H": -128_282_600_000})
        self.assertEqual(result["buys"]["TEST_F"], 1)
        added_f = feed.evaluate(s, r, result["buys"] | {"TEST_F": 2})
        self.assertTrue(added_f["ok"])
        self.assertEqual(added_f["turnover"] - result["turnover"], 37_000_000)

        s, r = cases["B/half/100"]
        result = api.proportional(s, r)
        self.assertFalse(result["feasible"])
        self.assertEqual(result["first_rejected"]["alpha"], "0")
        self.assertEqual(set(result["first_rejected"]["violations"]), {"TEST_A", "TEST_B"})

    def test_exact_zero_cash_passes_and_claims_cannot_pay_for_next_share(self):
        s = _state(20_006, 2_000_000, {}, {"TEST_A": 1, "TEST_B": 1}, {"TEST_A": [3, 1], "TEST_B": [2, 1]})
        result = api.proportional(s, 100)
        self.assertEqual(result["buys"], {"TEST_A": 1, "TEST_B": 1})
        self.assertEqual(result["free"], 0)
        self.assertEqual((result["left"], result["right"]), ("1/2", "2/3"))
        self.assertEqual(result["first_rejected"]["violations"], {"CASH": -10_003})
        self.assert_boundary(s, 100, result)

    def test_distinct_breakpoints_beyond_float_precision(self):
        q = 10**18
        s = _state(q // 2 * 10_003, q * feed.USD, {}, {"TEST_A": 1}, {"TEST_A": [q, 1]})
        result = api.proportional(s, 500)
        self.assertEqual(result["buys"], {"TEST_A": q // 2})
        self.assertEqual(Fraction(result["right"]), Fraction(q // 2 + 1, q))
        self.assert_boundary(s, 500, result)

    def test_empty_feasible_empty_infeasible_and_unknown(self):
        s = _state(9 * feed.USD, 0, {"TEST_A": 1}, {"TEST_A": 100}, {})
        allowed = api.proportional(s, 0)
        self.assertEqual((allowed["buys"], allowed["left"], allowed["right"], allowed["right_closed"]), ({}, "0", "1", True))
        self.assertEqual(feed.evaluate(s, 0, {})["margins"]["TEST_A"], 0)
        blocked = api.proportional(s, 1)
        self.assertEqual((blocked["status"], blocked["feasible"], blocked["left"]), ("PASS", False, None))
        self.assertEqual(blocked["first_rejected"]["violations"], {"TEST_A": -9_000_000})
        self.assertEqual(api.proportional(dict(s, marks={}), 0)["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            api.proportional(s, 10_000)
