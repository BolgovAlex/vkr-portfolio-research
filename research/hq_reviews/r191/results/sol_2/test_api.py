import sys
import unittest
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import risk


P = (Fraction(1, 9), Fraction(4, 9), Fraction(4, 9))


def example(weights=P, capitals=("70000", "90000", "104000")):
    return [
        {
            "version": "R19",
            "book": "H",
            "regime": regime,
            "weight": weight,
            "status": "PASS" if capital is not None else "UNKNOWN",
            "nav_usd": Decimal(capital) if capital is not None else None,
        }
        for regime, (weight, capital) in enumerate(zip(weights, capitals))
    ]


class RiskTests(unittest.TestCase):
    def test_exact_distances_and_full_participation(self):
        rows = example()
        before = deepcopy(rows)
        result = risk(rows)
        self.assertEqual(rows, before)
        self.assertEqual((result["var95"], result["es95"]), (Fraction(3, 10),) * 2)
        self.assertEqual((result["max_x_var"], result["max_x_es"]), (Fraction(5, 6),) * 2)
        var = result["var_shift"]
        es = result["es_shift"]
        self.assertEqual((var["tv"], var["loss"]), (Fraction(11, 180), Fraction(1, 10)))
        self.assertEqual((es["tv"], es["loss"]), (Fraction(53, 720), Fraction(1, 4)))
        at_var = risk(example(var["weights"]))
        self.assertEqual(at_var["es95"], Fraction(3, 10))
        at_es = risk(example(es["weights"]))
        self.assertEqual((at_es["max_x_var"], at_es["max_x_es"]), (1, 1))
        smaller = es["weights"].copy()
        smaller[0] += Fraction(1, 1000)
        smaller[2] -= Fraction(1, 1000)
        self.assertGreater(risk(example(smaller))["es95"], Fraction(1, 4))

    def test_left_quantile_jumps_at_exactly_five_percent(self):
        middle = Fraction(4, 9)
        expected = (
            (Fraction(49, 1000), Fraction(1, 10), Fraction(37, 125)),
            (Fraction(1, 20), Fraction(1, 10), Fraction(3, 10)),
            (Fraction(51, 1000), Fraction(3, 10), Fraction(3, 10)),
        )
        for worst, var, es in expected:
            with self.subTest(worst=worst):
                result = risk(example((worst, middle, 1 - worst - middle)))
                self.assertEqual((result["var95"], result["es95"]), (var, es))

    def test_es_boundary_after_removing_entire_worst_atom(self):
        p = (Fraction(1, 50), Fraction(1, 25), Fraction(47, 50))
        result = risk(example(p, ("50000", "60000", "90000")))
        self.assertEqual(result["var_shift"]["tv"], Fraction(1, 100))
        es = result["es_shift"]
        self.assertEqual(es["tv"], Fraction(7, 200))
        self.assertEqual(es["weights"], [0, Fraction(1, 40), Fraction(39, 40)])
        self.assertEqual(es["loss"], Fraction(1, 4))

    def test_equal_limit_and_impossible_boundary(self):
        at_limit = risk(example(capitals=("75000", "75000", "75000")))
        for name in ("var_shift", "es_shift"):
            self.assertEqual((at_limit[name]["tv"], at_limit[name]["attained"]), (0, True))
        impossible = risk(example(capitals=("50000", "60000", "70000")))
        for name in ("var_shift", "es_shift"):
            self.assertFalse(impossible[name]["attained"])
            self.assertIsNone(impossible[name]["tv"])

    def test_missing_capital_and_wrong_version(self):
        incomplete = risk(example(capitals=(None, "90000", "104000")))
        self.assertEqual(incomplete["status"], "UNKNOWN")
        self.assertIsNone(incomplete["var95"])
        self.assertIsNone(incomplete["es_shift"]["attained"])
        zero_mass = risk(example((Fraction(0), Fraction(1, 2), Fraction(1, 2)),
                                 (None, "90000", "104000")))
        self.assertEqual(zero_mass["es_shift"]["tv"], 0)
        rows = example()
        rows[1]["version"] = "R77"
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            risk(rows)


if __name__ == "__main__":
    unittest.main()
