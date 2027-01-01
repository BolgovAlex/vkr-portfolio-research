from copy import deepcopy
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r198 import feed
from r198.results.sol_4 import api


def _fill(qty, price=10_000):
    fee = 3 * abs(qty) * price
    return {"qty": qty, "price": price, "fee": fee, "net": -qty * price * feed.CENT - fee}


def _test_step(positive):
    marks = {"TEST_A": 9_990, "TEST_B": 10_005, "TEST_C": 10_000, "TEST_S": 10_005}
    close_marks = (
        {"TEST_A": 10_007, "TEST_B": 10_005, "TEST_C": 10_000, "TEST_S": 10_006}
        if positive
        else {"TEST_A": 9_999, "TEST_B": 10_001, "TEST_C": 10_006, "TEST_S": 9_988}
    )
    cash = 1_000 * feed.USD
    claim = "71/D/TEST_S"
    claims = {claim: 250_125}
    return {
        "step": 72,
        "cash": cash,
        "old": {"TEST_S": 1},
        "claims": claims,
        "marks": marks,
        "nav": cash + claims[claim] + marks["TEST_S"] * feed.CENT,
        "active": list(marks),
        "next": {"step": 73, "active": list(marks), "marks": close_marks},
        "credits": {claim: True},
        "dividends": {"TEST_S": 400_000},
        "sales": {"TEST_S": _fill(-1)},
        "buys": {"TEST_A": _fill(2), "TEST_B": _fill(4), "TEST_C": _fill(1)},
    }


def _close_nav(s, stage):
    credited = sum(s["claims"][k] for k, paid in s["credits"].items() if paid)
    earned = sum(s["old"][name] * dividend for name, dividend in s["dividends"].items())
    trades = feed.trades(s, stage)
    cash = s["cash"] + credited + sum(fill["net"] for fill in trades.values() if fill["qty"] > 0)
    claims = sum(s["claims"].values()) - credited + earned + sum(
        fill["net"] for fill in trades.values() if fill["qty"] < 0
    )
    equity = sum(qty * s["next"]["marks"][name] * feed.CENT for name, qty in feed.positions(s, stage).items())
    return cash + claims + equity


class EnvelopeTest(unittest.TestCase):
    def assert_witness(self, s, witness):
        hold = _close_nav(s, "HOLD")
        reduced = feed.reduced(s, witness["kept"])
        self.assertEqual(_close_nav(reduced, "DONE") - hold, witness["net"])

    def test_published_key_result_and_direct_nav(self):
        s = dict(feed.cases())["B/full"]
        original = deepcopy(s)
        result = api.envelope(s)
        self.assertEqual(result["net"], -1_281_456)
        self.assertEqual((result["low"]["net"], result["high"]["net"]), (-12_315_490, 11_078_070))
        self.assertEqual((result["flip"]["count"], result["flip"]["net"]), (2, 428_418))
        self.assertNotIn("TEST_G", result["flip"]["kept"])
        self.assertEqual(result["costs"], {"slippage": 510_000, "fee": 231_456, "slippage_bp": "4080/617"})
        for key in ("low", "high", "flip"):
            self.assert_witness(s, result[key])
        self.assertEqual(_close_nav(s, "DONE") - _close_nav(s, "HOLD"), result["net"])
        self.assertEqual(s, original)

    def test_strict_change_after_exact_equality_in_both_directions(self):
        for positive in (True, False):
            with self.subTest(positive=positive):
                s = _test_step(positive)
                result = api.envelope(s)
                net = result["net"]
                names = tuple(s["buys"])
                total = sum(row["qty"] for row in s["buys"].values())
                hold = _close_nav(s, "HOLD")
                observed = []
                for sizes in product(*(range(s["buys"][name]["qty"] + 1) for name in names)):
                    reduced = feed.reduced(s, dict(zip(names, sizes, strict=True)))
                    observed.append((_close_nav(reduced, "DONE") - hold, total - sum(sizes)))
                self.assertEqual(net, 40_000 if positive else -40_000)
                self.assertEqual(result["low"]["net"], min(value for value, _ in observed))
                self.assertEqual(result["high"]["net"], max(value for value, _ in observed))
                self.assertEqual(result["flip"]["count"], min(n for value, n in observed if value * net < 0))
                self.assertEqual((result["equal"]["count"], result["flip"]["count"]), (1, 2))
                self.assertEqual(result["components"]["TEST_B"]["slippage_bp"], "-10000/2001")
                for key in ("low", "high", "equal", "flip"):
                    self.assert_witness(s, result[key])

    def test_one_side_no_turnover_and_unknown(self):
        s = _test_step(True)
        only_sales = api.envelope(dict(s, buys={}))
        self.assertEqual(only_sales["flip"]["reason"], "OPPOSITE_SIGN_UNATTAINABLE")
        self.assertEqual(only_sales["net"], -90_000)
        empty = api.envelope(dict(s, sales={}, buys={}))
        self.assertEqual(empty["net"], 0)
        self.assertEqual(empty["equal"]["count"], 0)
        self.assertEqual(empty["flip"]["reason"], "BASELINE_ZERO")
        self.assertIsNone(empty["costs"]["slippage_bp"])
        self.assertEqual(api.envelope(dict(s, next=None))["status"], "UNKNOWN")
        self.assertEqual(api.envelope(dict(s, marks=s["marks"] | {"TEST_S": None}))["status"], "UNKNOWN")
        wrong_fee = deepcopy(s)
        wrong_fee["buys"]["TEST_A"]["fee"] -= 1
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            api.envelope(wrong_fee)
