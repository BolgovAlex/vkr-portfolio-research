import unittest
from fractions import Fraction
from itertools import product

from envelope import PriceKey, envelope, solve_witness, witness_value


def key(headroom: str, *, purchase_b: int = 0, purchase_m: int = 0, purchase_h: int = 0) -> PriceKey:
    return {"headroom": Fraction(headroom), "costs": {"H": purchase_h, "B": purchase_b, "M": purchase_m}}


class EnvelopeTests(unittest.TestCase):
    def setUp(self):
        self.keys = [
            key("1/10", purchase_b=100, purchase_m=20),
            key("1/5", purchase_m=40),
            key("0", purchase_b=100, purchase_m=10),
            key("3/10", purchase_b=20, purchase_m=20),
            key("3/20", purchase_b=20),
        ]

    def test_exact_vertices_and_crossing_between_breakpoints(self):
        result = envelope(self.keys, "B", "M", Fraction(21, 2))
        fields = ("cap", "lower", "upper", "lower_slope_right", "upper_slope_right")
        expected = [
            (0, Fraction(21, 2), Fraction(21, 2), -100, 40),
            (Fraction(1, 10), Fraction(1, 2), Fraction(29, 2), -20, 40),
            (Fraction(3, 20), Fraction(-1, 2), Fraction(33, 2), 0, 40),
            (Fraction(1, 5), Fraction(-1, 2), Fraction(37, 2), 0, 0),
            (Fraction(3, 10), Fraction(-1, 2), Fraction(37, 2), 0, 0),
        ]
        self.assertEqual([[row[field] for field in fields] for row in result["vertices"]],
                         [list(row) for row in expected])
        self.assertEqual(result["crossing"], {"boundary": "lower", "status": "STRICT_CHANGE_POSSIBLE",
                                             "first_cap": Fraction(1, 8), "strict_change": True})
        cap = Fraction(1, 8)
        shifts = solve_witness(self.keys, "B", "M", cap, "lower")
        self.assertEqual(shifts, (Fraction(1, 10), 0, 0, 0, cap))
        self.assertEqual(witness_value(self.keys, "B", "M", result["d0"], shifts, cap), 0)
        cap = result["max_cap"]
        shifts = solve_witness(self.keys, "B", "M", cap, "lower")
        self.assertEqual(witness_value(self.keys, "B", "M", result["d0"], shifts, cap), Fraction(-1, 2))

    def test_exact_achievability_for_both_bounds_and_reversed_pair(self):
        d0 = Fraction(21, 2)
        positive = envelope(self.keys, "B", "M", d0)
        negative = envelope(self.keys, "M", "B", -d0)
        self.assertEqual(negative["crossing"]["boundary"], "upper")
        self.assertEqual(negative["crossing"]["first_cap"], positive["crossing"]["first_cap"])
        for direct, reverse in zip(positive["vertices"], negative["vertices"], strict=True):
            with self.subTest(cap=direct["cap"]):
                self.assertEqual(direct["lower"], -reverse["upper"])
                self.assertEqual(direct["upper"], -reverse["lower"])
                self.assertEqual(direct["lower_slope_right"], -reverse["upper_slope_right"])
                self.assertEqual(direct["upper_slope_right"], -reverse["lower_slope_right"])
                shift_bounds = [(0, min(direct["cap"], row["headroom"])) for row in self.keys]
                corners = [witness_value(self.keys, "B", "M", d0, shifts, direct["cap"])
                           for shifts in product(*shift_bounds)]
                lower = solve_witness(self.keys, "B", "M", direct["cap"], "lower")
                upper = solve_witness(self.keys, "B", "M", direct["cap"], "upper")
                self.assertEqual(witness_value(self.keys, "B", "M", d0, lower), min(corners))
                self.assertEqual(witness_value(self.keys, "B", "M", d0, upper), max(corners))
                self.assertEqual((direct["lower"], direct["upper"]), (min(corners), max(corners)))

    def test_saturated_touch_and_unreachable_sign_change(self):
        touch = envelope(self.keys, "B", "M", 11)
        self.assertEqual(touch["crossing"], {"boundary": "lower", "status": "TOUCH_ONLY",
                                            "first_cap": Fraction(3, 20), "strict_change": False})
        self.assertEqual(touch["saturated_lower"], 0)
        unreachable = envelope(self.keys, "B", "M", -9)
        self.assertEqual(unreachable["crossing"], {"boundary": "upper", "status": "UNREACHABLE",
                                                  "first_cap": None, "strict_change": False})
        self.assertEqual(unreachable["saturated_upper"], -1)

    def test_identical_shift_uses_a_third_policy_key_with_zero_pair_difference(self):
        keys = [key("1/2", purchase_b=100, purchase_m=50), key("1/20", purchase_h=80)]
        result = envelope(keys, "B", "M", 10)
        self.assertEqual(result["crossing"]["first_cap"], Fraction(1, 5))
        uniform = result["uniform"]
        self.assertEqual(uniform, {"max_cap": Fraction(1, 20), "slope": -50, "at_max": Fraction(15, 2),
                                   "limiting_key_count": 1, "status": "UNREACHABLE", "first_cap": None,
                                   "strict_change": False})
        shifts = solve_witness(keys, "B", "M", uniform["max_cap"], "uniform")
        self.assertEqual(shifts, (Fraction(1, 20), Fraction(1, 20)))
        self.assertEqual(witness_value(keys, "B", "M", 10, shifts), uniform["at_max"])
        earlier = envelope(keys, "B", "M", 2)["uniform"]
        self.assertEqual((earlier["status"], earlier["first_cap"], earlier["strict_change"]),
                         ("STRICT_CHANGE_POSSIBLE", Fraction(1, 25), True))
        touch = envelope(keys, "B", "M", Fraction(5, 2))["uniform"]
        self.assertEqual((touch["status"], touch["first_cap"], touch["strict_change"]),
                         ("TOUCH_ONLY", Fraction(1, 20), False))

    def test_zero_start_reaches_zero_without_initial_sign(self):
        result = envelope(self.keys, "B", "M", 0)
        self.assertEqual(result["crossing"], {"boundary": None, "status": "NO_INITIAL_SIGN",
                                             "first_cap": 0, "strict_change": False})
        self.assertEqual(result["uniform"]["max_cap"], 0)
        self.assertEqual(result["uniform"]["status"], "NO_INITIAL_SIGN")
        self.assertEqual((result["saturated_lower"], result["saturated_upper"]), (-11, 8))

    def test_empty_keys_and_inadmissible_witnesses(self):
        empty = envelope([], "B", "M", 4)
        self.assertEqual((empty["max_cap"], empty["saturated_lower"], empty["saturated_upper"]), (0, 4, 4))
        self.assertEqual(empty["crossing"]["status"], "UNREACHABLE")
        with self.assertRaises(ValueError):
            solve_witness(self.keys, "B", "M", Fraction(1, 10), "uniform")
        with self.assertRaises(ValueError):
            witness_value(self.keys, "B", "M", 4, [0] * 4)
        with self.assertRaises(ValueError):
            witness_value(self.keys, "B", "M", 4, [0, 0, 1, 0, 0])
        with self.assertRaises(ValueError):
            witness_value(self.keys, "B", "M", 4, [Fraction(1, 10), 0, 0, 0, 0], Fraction(1, 20))
        with self.assertRaises(ValueError):
            envelope([key("-1/5")], "B", "M", 4)


if __name__ == "__main__":
    unittest.main()
