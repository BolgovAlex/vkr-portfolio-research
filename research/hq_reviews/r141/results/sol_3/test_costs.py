"""Границы разложения, общий вес окна и признаки знака"""

from math import log, log1p
import unittest

from api import Effect, _months, _windows, costs
from run import _axis_vectors, _publishable


def account(g, fee):
    return dict(g=tuple(g), fee=tuple(fee))


class CostsTests(unittest.TestCase):
    def test_fee_paid_on_full_exit_and_fractional_window_weights(self):
        b = account([0.875] + [1.0] * 11 + [1.015625], [0.125] + [0.0] * 12)
        c = account([1.0] * 13, [0.0] * 13)
        z = costs(b, c, (0.25, 0.75))
        self.assertAlmostEqual(z["gross"], 0.75 * log(1.015625))
        self.assertAlmostEqual(z["drag"], 0.25 * log1p(0.125 / 0.875))
        self.assertAlmostEqual(z["net"], 0.25 * log(0.875) + 0.75 * log(1.015625))
        self.assertEqual(z["net"], z["gross"] - z["drag"])

    def test_gross_tie_and_strict_sign_reversal(self):
        c = account([1.0] * 12, [0.0] * 12)
        for fee, gross in ((0.03125, 0.0), (0.0625, log(1.03125))):
            with self.subTest(fee=fee):
                b = account([0.96875] + [1.0] * 11, [fee] + [0] * 11)
                observed, = _windows(_months(b, c))
                self.assertLess(observed.net, 0)
                self.assertAlmostEqual(observed.gross, gross)
                self.assertGreater(observed.drag, 0)

    def test_nonpositive_multiplier_stops_the_decomposition(self):
        c = account([1.0] * 12, [0.0] * 12)
        b = account([0.0] + [1.0] * 11, [0.1] + [0.0] * 11)
        with self.assertRaisesRegex(ValueError, "MONTH_INPUT"):
            costs(b, c, (1.0,))
        with self.assertRaisesRegex(ValueError, "WINDOW_WEIGHTS"):
            costs(c, c, (0.5,))


class DisclosureTests(unittest.TestCase):
    def test_one_month_in_many_overlapping_windows_stays_private(self):
        zero = Effect(0.0, 0.0, 0.0)
        months = [zero] * 24
        months[11] = Effect(-0.001, 0.002, 0.003)
        years = _windows(months)
        vectors = _axis_vectors(months, years, (1.0 / len(years),) * len(years))
        self.assertEqual(sum(v != 0.0 for v in vectors["drag"][0]), 12)
        self.assertEqual(sum(v != 0.0 for v in vectors["drag"][1]), 1)
        self.assertFalse(_publishable(vectors, []))


if __name__ == "__main__":
    unittest.main()
