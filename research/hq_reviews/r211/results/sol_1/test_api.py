"""Авторские проверки чувствительности к порядку и равных капиталов"""

from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r211 import feed
from r211.results.sol_1.api import orders


def _cent(text):
    return D(text).quantize(D("0.01"))


def _logs(q, r):
    share, selection = (str(v * 10_000) for v in (q, r))
    return dict(
        fee="0", equity_share=share, selection=selection,
        q_first=share, r_second=selection, q_second=share, r_first=selection,
    )


class TestOrders(unittest.TestCase):
    def test_strict_primary_and_h_m(self):
        cases = {c["id"]: c for c in feed.cases()}
        bh = orders(cases["STRICT/B-H"])
        self.assertEqual(_cent(bh["delta_usd"]), D("-88503.81"))
        best = bh["best_selection"]
        self.assertEqual((best["method"], best["mode"]), ("forward", "qr"))
        self.assertEqual(_cent(best["r_usd"]), D("-109449.94"))
        self.assertEqual(_cent(best["gain_vs_global_mean_usd"]), D("8809.67"))
        self.assertLess(D(best["r_usd"]), D(bh["delta_usd"]) - feed.CENT)

        for window, gap, low, high in (
            ("STRICT", "11276.73", "-4582.68", "-3994.75"),
            ("FLAT", "25753.91", "3437.18", "4659.65"),
        ):
            result = orders(cases[f"{window}/H-M"])
            self.assertEqual(_cent(result["delta_usd"]), D(gap))
            residual = result["ranges_usd"]["without_q"]
            self.assertEqual((_cent(residual["low"]), _cent(residual["high"])), (D(low), D(high)))
            for modes in result["methods"].values():
                for parts in modes.values():
                    self.assertEqual(sum(map(D, parts.values())).quantize(feed.CENT), D(gap))

    def test_equal_factors_and_equal_final_capitals(self):
        with localcontext() as ctx:
            ctx.prec = 50
            log2 = D(2).ln()
            same_year_q = D("0.01")
            years = [
                (100_000, 200_000, log2, D(0)),
                (200_000, 200_000, same_year_q, -same_year_q),
                (200_000, 100_000, D(0), -log2),
            ]
            c = dict(
                left={"nav_usd": "100000"}, right={"nav_usd": "100000"},
                years=[
                    dict(left={"open": str(a), "close": str(b)},
                         right={"open": "100000", "close": "100000"}, log_bp=_logs(q, r))
                    for a, b, q, r in years
                ],
                log_bp=_logs(log2 + same_year_q, -log2 - same_year_q),
            )
        result = orders(c)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(_cent(result["delta_usd"]), D(0))
        for method, expected in (("global", "70314.72"), ("forward", "102000"), ("reverse", "50500")):
            parts = result["methods"][method]["mean"]
            self.assertEqual(_cent(parts["q"]), D(expected))
            self.assertEqual(_cent(parts["r"]), -D(expected))
        self.assertEqual(orders(dict(c, log_bp=None))["reason"], "MISSING_COMPONENTS")


if __name__ == "__main__":
    unittest.main()
