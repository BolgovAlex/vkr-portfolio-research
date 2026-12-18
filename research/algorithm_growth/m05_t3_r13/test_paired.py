import unittest
from fractions import Fraction as Q

import paired


def atom(key, *, constant=0, slope=0, rights=0, base_mass=1, mass_slope=0, digest=None):
    return paired.Atom(key, digest or key, Q(constant), Q(slope), Q(rights), Q(base_mass), Q(mass_slope))


class ExactQuantiles(unittest.TestCase):
    def test_tail_mass_equal_to_one_percent_keeps_lower_atom(self):
        low = atom("low", constant=1, mass_slope=-1)
        high = atom("high", constant=10, base_mass=0, mass_slope=1)
        atoms = [low, high]
        self.assertEqual(paired.q_knots([atoms]), [Q(0), Q(1, 100), Q(1)])
        self.assertEqual(paired.active(atoms, Q(1, 100)), low)
        self.assertEqual(paired.active(atoms, Q(101, 10000)), high)
        self.assertEqual(paired.active(atoms, Q(1)), high)

    def test_equal_error_cancels_the_shared_slope(self):
        k = atom("K", constant=2, slope=100)
        m = atom("M", constant=1, slope=100)
        bounds = paired.band("A", "series", Q(1, 2), k, m, (0, 0), (0, 0))
        self.assertEqual(paired.difference(bounds["minimum"]), 1)
        self.assertEqual(paired.difference(bounds["maximum"]), 1)
        separate_low = k.loss(-paired.ERROR) - m.loss(paired.ERROR)
        self.assertLess(separate_low, 0)

    def test_shared_hash_retains_a_tie_over_the_whole_partial_interval(self):
        x = atom("base", rights=2, digest="same")
        y = atom("pair_34", rights=2, digest="same")
        equivalent = atom("pair_24", rights=2, digest="other")
        self.assertEqual(paired.rank_certificate([x, y]), ([], 1))
        with self.assertRaisesRegex(ValueError, "смена порядка"):
            paired.rank_certificate([x, equivalent])

    def test_conditional_minimum_at_an_internal_error_crossing(self):
        k = [atom("increasing", slope=100, base_mass=Q(1, 2)),
             atom("decreasing", slope=-100, base_mass=Q(1, 2))]
        m = [atom("middle", constant=Q(1, 2))]
        cells = paired.conditional_group("C", "series", (k, m), {})
        self.assertEqual(len(cells), 1)
        self.assertEqual(cells[0]["q_interval"], "[0,1]")
        self.assertEqual(Q(cells[0]["error"]), 0)
        self.assertEqual(paired.difference(cells[0]), Q(-1, 2))
        for error in (-paired.ERROR, paired.ERROR):
            self.assertEqual(max(a.loss(error) for a in k) - m[0].loss(error), Q(1, 2))


if __name__ == "__main__":
    unittest.main()
