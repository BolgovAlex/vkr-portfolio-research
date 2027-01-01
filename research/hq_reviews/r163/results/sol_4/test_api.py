import json
from itertools import product
from math import fsum
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r163 import feed
from r163.results.sol_4.api import _analysis, asymmetry
from r163.results.sol_4.run import TOY_C, TOY_EXIT, TOY_V, TOY_W, _toy_points, main


def entry(value, base, hot, buy):
    return dict(
        cash=0.25,
        base=dict.fromkeys(feed.FEES, value),
        points={
            (fee, price): dict(payment=need + 0.25, proceeds=0.6)
            for fee in feed.FEES
            for price, need in zip(feed.BOX, (base, hot, buy), strict=True)
        },
    )


def artificial_rows(*entries):
    return tuple({"books": dict.fromkeys(feed.BOOKS, e)} for e in entries)


def direct_price(buy_shift, sale_shift, exit_shift):
    """Решение независимо от исходного метода через баланс денежного остатка"""
    fee = 0.001
    cash = 1 - fsum(TOY_C) - TOY_EXIT

    def amounts(scale):
        changes = tuple(scale * w - c for w, c in zip(TOY_W, TOY_C, strict=True))
        payment = fsum(
            max(0, x) * (1 + shift) * (1 + fee)
            for x, shift in zip(changes, buy_shift, strict=True)
        )
        proceeds = fsum(
            [TOY_EXIT * (1 - exit_shift) * (1 - fee),
             *(max(0, -x) * (1 - shift) * (1 - fee)
               for x, shift in zip(changes, sale_shift, strict=True))]
        )
        return payment, proceeds

    left, right = 0.0, 1.0
    for _ in range(55):
        mid = (left + right) / 2
        q, l = amounts(mid)
        if mid * (1 - fsum(TOY_W)) > cash + l - q:
            right = mid
        else:
            left = mid
    scale = (left + right) / 2
    return amounts(scale)


class AsymmetryTests(unittest.TestCase):
    def test_local_extra_and_loss_of_guarantee_are_distinct(self):
        switch = entry(2, 0.50, 0.49, 0.51)
        fail_before = entry(2, 0.55, 0.54, 0.56)
        rows = artificial_rows(switch, fail_before)
        result, half, _ = _analysis(rows)
        self.assertEqual(result["10"]["H"]["0"], {"higher": 2, "extra": [0, 0, 1, 0, 0]})
        self.assertEqual(result["10"]["H"]["100"], {"higher": 0, "extra": [0] * 5})
        self.assertEqual(half["10"]["H"], {"SYM": False, "BOX": False})
        self.assertEqual(_analysis(artificial_rows(switch))[1]["10"]["H"],
                         {"SYM": True, "BOX": False})

    def test_local_and_owner_tolerances_have_different_scales(self):
        border = entry(5, 0.20, 0.20, 0.20 + 0.75 * feed.EPS)
        counts = asymmetry(artificial_rows(border))["10"]["H"]["0"]
        self.assertEqual(counts, {"higher": 0, "extra": [0, 0, 1, 0, 0]})

    def test_price_box_with_switching_side_against_direct_grid(self):
        points = _toy_points(feed)
        self.assertGreater(points[feed.BUY]["A"] * TOY_W[0], TOY_C[0])
        self.assertLess(points[feed.HOT]["A"] * TOY_W[0], TOY_C[0])
        cash = 1 - fsum(TOY_C) - TOY_EXIT
        cases = tuple(
            direct_price((b1, b2), (s1, s2), exit_slip)
            for b1, b2, s1, s2, exit_slip in product((0, 0.0005, 0.001), repeat=5)
        )
        for rho in feed.GRID:
            with self.subTest(rho=rho):
                numeric = max(max(0.0, q - cash - rho / 100 * l) for q, l in cases)
                vertices = max(
                    max(0.0, p["payment"] - cash - rho / 100 * p["proceeds"])
                    for p in points.values()
                )
                self.assertAlmostEqual(numeric, vertices, places=12)
        self.assertTrue(all(
            feed.funded(TOY_V * (points[p]["payment"] - cash), 50) for p in feed.SYM
        ))
        self.assertFalse(feed.funded(TOY_V * (points[feed.BUY]["payment"] - cash), 50))

    def test_public_outputs_keep_only_counts_and_grid_statuses(self):
        rows = artificial_rows(entry(2, 0.50, 0.49, 0.51))
        with TemporaryDirectory() as work:
            output = Path(work) / "output"
            argv = ["run.py", str(Path(__file__).resolve().parents[5]), str(output), "artificial"]
            with patch.object(feed, "panel", return_value=rows) as panel, patch.object(sys, "argv", argv):
                self.assertEqual(main(), 0)
                panel.assert_called_once_with(Path("artificial"))
            public = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(set(public), {"status", "result", "half_guarantee", "guarantee_losses"})
            self.assertEqual(public["result"], asymmetry(rows))
            draft = (output / "section.md").read_text(encoding="utf-8")
            self.assertNotIn("Суммы поправок BUY минус HOT", draft)
            self.assertIn("На этой вымышленной корзине", draft)


if __name__ == "__main__":
    unittest.main()
