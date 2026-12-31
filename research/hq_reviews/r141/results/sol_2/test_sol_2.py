"""Учебные проверки строгого порога, хвоста и защиты выпуска"""

import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r141 import feed
from r141.results.sol_2 import study
from r141.results.sol_2.api import risk
from r141.results.sol_2.release import Release, subtract


class Sol2Tests(unittest.TestCase):
    def test_strict_exceedance_with_a_quantile_equal_to_the_limit(self):
        result = risk((0.45, 0.25, *(-0.03,) * 18))
        self.assertEqual(result["n"], 20)
        self.assertEqual(result["above"], 1)
        self.assertEqual(result["var"], 0.25)
        self.assertAlmostEqual(result["es"], 0.45)
        self.assertLess(risk((-0.15, -0.07))["es"], 0)

    def test_fractional_tail_splits_a_tie(self):
        losses = (0.42, 0.25, 0.25, *(-0.10,) * 19)
        q, weights = feed.tail(losses)
        self.assertEqual(q, 0.25)
        self.assertEqual(weights[1], weights[2])
        self.assertAlmostEqual(sum(weights), 1)
        self.assertAlmostEqual(risk(losses)["es"], (0.42 + 0.1 * 0.25) / 1.1)

    def test_capital_ratio_checks_existing_monthly_factors(self):
        g = (0.95, 1.02, 0.98, 1.01, *([1.0] * 10))
        loss = feed.annual(g)
        self.assertEqual(study.verify_capital(g, loss), 3)
        with self.assertRaisesRegex(study.Invalid, "^CAPITAL_IDENTITY$"):
            study.verify_capital(g, (loss[0] + 0.001, *loss[1:]))
        with self.assertRaisesRegex(study.Invalid, "^MONTHLY_MULTIPLIER$"):
            study.verify_capital((0.0, *g[1:]), loss)

    def test_paired_tail_switch_cannot_reveal_two_window_contributions(self):
        n = 240
        left_values = tuple(0.55 - i * 0.0007 for i in range(n))
        right_values = tuple(0.41 - i * 0.0004 for i in range(n))
        w_left = tuple(1 / 12 if i < 12 else 0.0 for i in range(n))
        w_right = tuple(1 / 12 if 1 <= i < 13 else 0.0 for i in range(n))
        a = study.item(left_values, w_left, {"H": w_left})
        b = study.item(right_values, w_right, {"M": w_right})
        pair = study.item(subtract(left_values, right_values), w_right, {"H": w_right, "M": tuple(-w for w in w_right)})
        release = Release(("H", "M"))
        self.assertTrue(release.allow(a))
        self.assertTrue(release.allow(b))
        self.assertFalse(release.allow(pair, [subtract(a.terms, b.terms)]))

    def test_all_phases_and_ideal_sample_size(self):
        losses = {name: tuple(0.5 if i % 23 == 0 else -0.1 for i in range(259)) for name in feed.BOOKS}
        phases = list(study.phase_rows(losses))
        self.assertEqual([r[0][0]["windows"] for r in phases], [22] * 7 + [21] * 5)
        self.assertEqual(sum(r[0][0]["above_25"] for r in phases), risk(losses["H"])["above"])
        self.assertTrue(all(r["own_sign"] == r["paired_sign"] == "ZERO" for _, signs in phases for r in signs))
        ideal = study.ideal_bound(22)
        self.assertEqual(ideal["required_years"], 59)
        self.assertGreater(Fraction(19, 20) ** 58, Fraction(1, 20))
        self.assertLessEqual(Fraction(19, 20) ** 59, Fraction(1, 20))
        self.assertGreater(ideal["calendar_upper_percent"], 5)


if __name__ == "__main__":
    unittest.main()
