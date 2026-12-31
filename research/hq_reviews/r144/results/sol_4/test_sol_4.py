import sys
import unittest
from math import fsum, log
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r144 import feed
from r144.results.sol_4.api import _costs, reprice
from r144.results.sol_4.effects import diagnostic_choice, dispatch
from r144.results.sol_4.publication import Publication
from r144.results.sol_4.run import CONTROLS, economic, first_losses, pricing


def setup(q, c, e=0.0, r=()):
    return {"points": {a: {"q": weights} for a, weights in q.items()}, "c": c, "e": e, "r": r}


class PriceTest(unittest.TestCase):
    def test_side_changes_inside_fixed_target(self):
        old, exit_value, q = 0.09995, 0.1, 0.1
        row = setup({"H": (q,)}, (old,), exit_value, (0.03,))
        zero = reprice(row, "H", 0)
        stress = reprice(row, "H", 100)
        sell_rate = (1 - 0.01) * feed.FEE + 0.01
        expected = (1 - sell_rate * (old + exit_value)) / (1 - sell_rate * q)
        self.assertGreater(zero["buys"], 0)
        self.assertEqual(stress["buys"], 0)
        self.assertGreater(stress["sells"], exit_value)
        self.assertAlmostEqual(stress["A"], expected, places=14)
        self.assertAlmostEqual(stress["factor"], expected * (1 + q * 0.03), places=14)
        self.assertAlmostEqual(fsum(stress[k] for k in ("A", "commission", "slippage")), 1, places=14)

    def test_cash_exit_and_commission_on_shifted_sale(self):
        row = setup({"M": ()}, (), 0.25)
        p = reprice(row, "M", 25)
        self.assertEqual((p["buys"], p["sells"]), (0, 0.25))
        self.assertAlmostEqual(p["commission"], 0.25 * (1 - 0.0025) * feed.FEE, places=14)
        self.assertAlmostEqual(p["slippage"], 0.25 * 0.0025, places=14)
        self.assertEqual(p["A"], p["factor"])

    def test_diagnostic_depends_on_costs_before_outcome(self):
        row = setup({"H": (0.05,), "B": (0.1,)}, (0.0,))
        base = {a: _costs(row, a, 0) for a in ("H", "B")}
        points = {a: _costs(row, a, 100) for a in ("H", "B")}
        self.assertEqual(diagnostic_choice(0.00005, base, base), ("B", 0))
        action, correction = diagnostic_choice(0.00005, points, base)
        self.assertEqual(action, "H")
        for r in (-0.2, 0.4):
            observed = row | {"r": (r,)}
            before = log(reprice(observed, "B", 0)["factor"]) - log(reprice(observed, "H", 0)["factor"])
            after = log(reprice(observed, "B", 100)["factor"]) - log(reprice(observed, "H", 100)["factor"])
            self.assertAlmostEqual(after - before, correction, places=14)

    def test_ready_point_shape_uses_input_value_over_capital(self):
        targets = {"H": (0.05,), "B": (0.10,), "M": (0.08,)}
        source = setup(targets, (0.06,), 0.1, (0.04,))
        base = {a: reprice(source, a, 0) for a in targets}
        row = source | {
            "points": {a: base[a] | {"x": (base[a]["A"] * q[0],)} for a, q in targets.items()},
            "g": {a: p["factor"] for a, p in base.items()},
            "d": log(base["B"]["factor"]) - log(base["H"]["factor"]),
            "pred": {"mix": 0.001}, "choice": {"mix": "B", "H": "H"},
        }
        records = list(dispatch(row))
        self.assertEqual(len(records), 7)
        self.assertTrue(all(r["fixed"] == "B" for r in records))
        self.assertAlmostEqual(reprice(row, "B", 25)["factor"], reprice(source, "B", 25)["factor"], places=14)

    def test_exact_contact_is_balanced(self):
        q = 0.10
        e = 0.05
        slip = 0.001
        sell_rate = (1 - slip) * feed.FEE + slip
        existing = q * (1 - sell_rate * e)
        row = setup({"B": (q,)}, (existing,), e, (0.0,))
        result = reprice(row, "B", 10)
        self.assertAlmostEqual(result["A"], 1 - sell_rate * e, places=14)
        self.assertAlmostEqual(result["sells"], e, places=14)
        self.assertAlmostEqual(result["buys"], 0, places=14)

    def test_publication_hides_rare_remainder_and_rate_difference(self):
        a = (0.001,) * 6
        b = tuple(0.003 + t * 0.0002 for t in range(6))
        total = tuple(x + y + (0.00002 if t == 5 else 0) for t, (x, y) in enumerate(zip(a, b, strict=True)))
        self.assertEqual(Publication((a, b)).assess(total)["status"], "DIFFERENCE_WITHHELD")
        public = Publication()
        self.assertEqual(public.assess(a, centered=a)["status"], "OK")
        other = tuple(x + y for x, y in zip(a, b, strict=True))
        near = (*a[:-1], a[-1] + 0.0001)
        self.assertEqual(public.assess(other, centered=near)["status"], "DIFFERENCE_WITHHELD")

    def test_open_rows_keep_only_signs_and_counts_even_with_full_support(self):
        row = {
            "fixed": "B",
            "contrasts": {"by_H": 0.009, "H": 0.01, "B": 0.02, "M": 0.03},
            "active": dict.fromkeys(CONTROLS, True),
            "cost": {"commission": 0.0007, "slippage": 0.0},
            "flips": (),
        }
        records = {r["control"]: r for r in economic({0: [row] * 6})}
        for c, r in records.items():
            self.assertEqual(set(r), {"bp", "price_percent", "control", "different_actions", "support_months", "status", "sign"})
            self.assertEqual((r["support_months"], r["status"]), (6, "OK"))
            self.assertEqual(r["sign"], 1 if c in ("B", "M") else None)
        for r in pricing({0: [row] * 6}):
            self.assertEqual(set(r), {"bp", "price_percent", "field", "arm", "side_flip_months", "support_months", "status"})

    def test_first_loss_uses_only_opened_signs(self):
        signs = {"by_H": (1, 1, 0), "H": (0, 1, -1), "B": (1, None, -1), "M": (1, 1, 1)}
        rows = [
            {"bp": bp, "control": c, "sign": s}
            for c in CONTROLS for bp, s in zip((0, 1, 5), signs[c], strict=True)
        ]
        self.assertEqual(
            [(r["status"], r["bp"]) for r in first_losses(rows)],
            [("FIRST_NONPOSITIVE", 5), ("NO_INITIAL_ADVANTAGE", None),
             ("UNKNOWN_SUPPORT", None), ("POSITIVE_THROUGH_GRID", None)],
        )


if __name__ == "__main__":
    unittest.main()
