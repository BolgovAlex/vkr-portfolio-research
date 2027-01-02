"""Авторские проверки главной пары, общих границ и равенства порогу"""

from decimal import Decimal as D
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r215 import feed
from r215.results.sol_1.api import decision


def _round(value, precision=".01"):
    return D(value).quantize(D(precision))


def _book(capital, turn, dd, lo, hi):
    return dict(
        nav_usd=capital, turnover=turn, max_drawdown=dd, cagr="0", fees_usd="0",
        substitutions=0, fee10_usd={"low": lo, "high": hi},
    )


class TestDecision(unittest.TestCase):
    def test_strict_book_comparisons_and_common_fee10_band(self):
        c = next(c for c in feed.cases() if c["id"] == "STRICT")
        result = decision(c)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(tuple(result["books"]), feed.BOOKS)
        self.assertEqual(_round(result["books"]["M"]["nav_usd"]), D("382046.79"))
        pair = result["pairs"]["B-M"]
        self.assertEqual(_round(pair["delta_usd"]), D("-77227.09"))
        self.assertEqual(pair["failed_criteria"], ["growth", "turn", "dd"])
        self.assertEqual(pair["direct_interval"]["status"], "UNKNOWN")
        self.assertEqual(_round(pair["shortfall_usd"]), D("122598.43"))
        self.assertEqual(_round(pair["fee10_delta_usd"]["low"]), D("-71549.35"))
        self.assertEqual(_round(pair["fee10_delta_usd"]["high"]), D("-71511.05"))
        self.assertEqual(_round(pair["fee10_shortfall_usd"]["low"]), D("112446.29"))
        self.assertEqual(_round(pair["fee10_shortfall_usd"]["high"]), D("112486.92"))
        widths = result["b_m_fee10_via_h"]
        self.assertEqual(_round(widths["direct_width_usd"], ".000001"), D("38.293698"))
        self.assertEqual(_round(widths["naive_width_usd"], ".000001"), D("78.881258"))
        h = c["books"]["H"]["fee10_usd"]
        self.assertEqual(_round(widths["excess_width_usd"], ".000001"),
                         (2 * (D(h["high"]) - D(h["low"]))).quantize(D(".000001")))
        self.assertEqual(result["pairs"]["H-M"]["failed_criteria"], ["growth"])
        self.assertEqual(result["pairs"]["M-E"]["growth_status"], "PASS")
        self.assertEqual(result["pairs"]["M-E"]["fee10_growth_status"], "FAIL")

    def test_inclusive_thresholds_and_shared_h_cancellation(self):
        c = dict(id="TEST", start=feed.START, months=12, open_usd="100000", books={
            "B": _book("100500", ".25", ".10", "100500", "100500"),
            "M": _book("100000", "0", ".05", "100000", "100000"),
            "H": _book("100000", "0", "0", "90000", "110000"),
            "E": _book("100000", "0", "0", "100000", "100000"),
        })
        result = decision(c)
        pair = result["pairs"]["B-M"]
        for field in ("growth", "turn", "dd"):
            self.assertEqual(pair[field + "_status"], "PASS")
            self.assertEqual(D(pair[field + "_margin_pp"]), 0)
        self.assertEqual(pair["fee10_growth_status"], "PASS")
        self.assertEqual(D(pair["fee10_shortfall_usd"]["high"]), 0)
        widths = result["b_m_fee10_via_h"]
        self.assertEqual(D(widths["direct_width_usd"]), 0)
        self.assertEqual(D(widths["naive_width_usd"]), 40000)
        self.assertEqual(D(widths["direct_width_year_pp"]), 0)
        self.assertLess(D(widths["naive_year_pct"]["low"]), D(".5"))
        self.assertGreater(D(widths["naive_year_pct"]["high"]), D(".5"))

    def test_unknown_band_preserves_base_screen(self):
        c = next(c for c in feed.cases() if c["id"] == "STRICT")
        del c["books"]["H"]["fee10_usd"]
        result = decision(c)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["pairs"]["B-H"]["growth_status"], "FAIL")
        self.assertEqual(result["pairs"]["B-H"]["fee10_growth_status"], "UNKNOWN")
        self.assertEqual(result["pairs"]["B-M"]["fee10_growth_status"], "FAIL")
        self.assertEqual(result["b_m_fee10_via_h"]["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
