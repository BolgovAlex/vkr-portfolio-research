"""Авторские пробы точного количества и кассы при произвольной цели"""

import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r130 import feed as previous
from r131 import feed
from r131.results.sol_4.api import size

F = Fraction
START, END = "2021-10-29", "2021-11-30"
QUOTE = "conditional_nominal_vendor_close"


def frames():
    sessions = feed.sessions(END)
    span = sessions[sessions.index(START):]
    job = {"day": START, "end": END, "keys": ("A", "B")}
    signal = {
        "day": START,
        "members": {
            name: {"cusip": f"CUSIP_{name}", "permno": None, "values": dict.fromkeys(previous.FIELDS, 1)}
            for name in ("A", "B", "C")
        },
    }
    frame = {
        "start": START, "day": END, "span": span,
        "nominal": [{
            "kind": "entry", "anchor": START, "date": span[1], "security_id": "CUSIP_A",
            "price": "10", "quote": QUOTE,
        }],
        "actions": [],
    }
    return job, signal, frame


class SizeTest(unittest.TestCase):
    def test_exact_share_threshold_and_both_sides(self):
        job, signal, frame = frames()
        for capital, wanted in ((99.99, 0), (100.0, 1), (100.01, 1)):
            with self.subTest(capital=capital):
                q = size(job, signal, (0.1, 0.0), capital, frame)["quantities"]
                self.assertEqual(q, {"A": wanted, "B": 0, "C": 0})

    def test_unknown_price_and_arbitrary_capital_have_separate_budget(self):
        job, signal, frame = frames()
        before = deepcopy((job, signal, frame))
        result = size(job, signal, (0.35, 0.2), 100.0, frame)
        self.assertEqual(result["quantities"], {"A": 3, "B": None, "C": 0})
        self.assertEqual(
            (result["cash"], result["whole"], result["rounding"], result["unpriced"]),
            (F(9, 20), F(3, 10), F(1, 20), F(1, 5)),
        )
        self.assertEqual(result["buy_fee"], F(9, 100000))
        self.assertEqual(result["reserve"], F(1, 2) - F(9, 100000))
        self.assertEqual(sum(result[k] for k in ("whole", "unpriced", "buy_fee", "reserve")), 1)
        self.assertEqual((job, signal, frame), before)

    def test_small_positive_weight_is_retained_and_all_cash_is_exact(self):
        job, signal, frame = frames()
        holdings = size(job, signal, (0, 1e-14), 100000, frame)
        self.assertIsNone(holdings["quantities"]["B"])
        self.assertEqual(holdings["unpriced"], F(1, 10**14))
        cash = size(job | {"keys": ()}, signal, (), 100, frame | {"nominal": []})
        self.assertEqual(cash["reserve"], 1)
        self.assertEqual(cash["quantities"], dict.fromkeys(signal["members"], 0))

    def test_negative_reserve_measures_funding_gap(self):
        job, signal, frame = frames()
        result = size(job, signal, (1, 0), 100, frame)
        self.assertEqual(result["reserve"], -F(3, 10000))

    def test_dates_keys_and_invalid_values(self):
        job, signal, frame = frames()
        for wrong in ("2021-11-01", "2021-12-31"):
            with self.subTest(wrong=wrong):
                with self.assertRaises(ValueError):
                    size(job | {"end": wrong}, signal, (0.1, 0.2), 100, frame | {"day": wrong})
        with self.assertRaises(ValueError):
            size(job | {"keys": ("A", "A")}, signal, (0.1, 0.2), 100, frame)
        for x, nav in (((-0.1, 0.2), 100), ((0.1, float("nan")), 100), ((0.4, 0.7), 100), ((0.1, 0.2), 0)):
            with self.subTest(x=x, nav=nav):
                with self.assertRaises(ValueError):
                    size(job, signal, x, nav, frame)


if __name__ == "__main__":
    unittest.main()
