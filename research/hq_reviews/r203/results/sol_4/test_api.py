from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r203 import feed
from r203.results.sol_4 import api


def _synthetic():
    usd = feed.USD
    return {
        "book": "H", "signal": "2020-04-30", "execution": "2020-05-01",
        "end": "2020-05-29", "phase": "MODEL", "start": 1_000 * usd,
        "positions": {
            "BUY": {"held": 0, "target": 10, "sent": 7, "m": 100 * usd, "limit": 101 * usd},
            "SELL": {"held": 5, "target": 0, "sent": -4, "m": 25 * usd, "limit": 24 * usd},
            "CUT": {"held": 0, "target": 3, "sent": 0, "m": 5 * usd, "limit": None},
        },
        "fills": {
            "BUY": {"q": 5, "price": 101 * usd, "fee": 151_500},
            "SELL": {"q": 0, "price": None, "fee": 0},
        },
        "marks": {"BUY": None, "SELL": 27 * usd, "CUT": None},
    }


class ExecutionTest(unittest.TestCase):
    def test_partial_refused_and_unsubmitted_with_missing_price(self):
        c = _synthetic()
        original = deepcopy(c)
        r = api.execution(c)
        self.assertEqual(r["execution"], 5_151_500)
        self.assertEqual(r["unsubmitted_qty"], {"BUY": 3, "SELL": -1, "CUT": 3})
        self.assertEqual(r["orders"]["BUY"]["reply"]["status"], "PARTIAL")
        self.assertEqual(r["orders"]["SELL"]["reply"]["status"], "REFUSED")
        self.assertIsNone(r["orders"]["SELL"]["reply"]["price"])
        self.assertEqual(r["orders"]["SELL"]["execution"], 0)
        self.assertNotIn("CUT", r["orders"])
        self.assertEqual(r["rejected"]["coeff"], {"2020-05-29/BUY": 2})
        self.assertEqual(r["rejected"]["constant"], -208_000_000)
        self.assertIsNone(r["rejected"]["exact"])
        self.assertEqual(r["reversal"], "UNKNOWN")
        self.assertEqual(r["rejected_lines"]["SELL"]["rejected"]["exact"], -8_000_000)
        self.assertEqual(c, original)

        known = api.execution(c | {"marks": c["marks"] | {"BUY": 100 * feed.USD}})
        self.assertEqual(known["submission"]["exact"], -2_848_500)
        self.assertEqual(known["reversal"], "YES")

    def test_zero_endpoint_no_fills_and_fee_conflict(self):
        # Касание нуля не доказывает строгую смену знака
        just_touches = api._form(0, {"2020-05-29/SELL": -1})
        self.assertEqual(just_touches["sign"], "UNKNOWN")
        self.assertEqual(api._reversal(1, just_touches), "UNKNOWN")
        self.assertEqual(api._reversal(1, api._form(0, {"2020-05-29/BUY": 1})), "NO")
        self.assertEqual(api._reversal(1, api._form(-1, {"2020-05-29/SELL": -1})), "YES")

        c = _synthetic()
        c["fills"]["BUY"] = {"q": 0, "price": None, "fee": 0}
        r = api.execution(c)
        self.assertEqual((r["execution"], r["filled_notional"], r["bp_filled"]["execution"]), (0, 0, None))
        self.assertEqual(r["bp_nav"]["execution"], "0")
        c["fills"]["BUY"]["fee"] = 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.execution(c)
        del c["fills"]["BUY"]
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.execution(c)

    def test_published_amounts_and_normalization_reversal(self):
        result = api.study()
        cases = result["cases"]
        summary = result["summary"]
        overall = summary["overall"]
        self.assertEqual((len(cases), overall["position_rows"], overall["orders"]), (36, 666, 431))
        self.assertEqual((overall["refused"], overall["partial"], overall["both_cut_and_rejection"]), (22, 0, 20))
        self.assertEqual(overall["reversal"], {"YES": 0, "NO": 33, "UNKNOWN": 3})

        b = cases["B/2020-04-30"]
        self.assertEqual((b["price_gap"], b["fees"], b["execution"]), (243_720_000, 19_620_528, 263_340_528))
        self.assertEqual((b["rejected"]["exact"], b["submission"]["exact"]), (126_520_000, 389_860_528))
        issue = "CUSIP.023135106"
        self.assertEqual(b["rejected_lines"][issue]["qty"], -4)
        self.assertEqual(b["orders"][issue]["reply"]["qty"], 0)
        self.assertEqual(b["unsubmitted_qty"]["CUSIP.110122108"], 112)

        compare = summary["denominator_comparison"]
        self.assertEqual((compare["pairs"], compare["counts"]["reversed"]), (36, 2))
        h, m = (compare["example"]["books"][k] for k in ("H", "M"))
        self.assertLess(Fraction(h["bp_filled"]), Fraction(m["bp_filled"]))
        self.assertGreater(Fraction(h["bp_nav"]), Fraction(m["bp_nav"]))
        self.assertEqual(cases["B/2020-05-29"]["phase"], "PLAN_CLOSE_3")
