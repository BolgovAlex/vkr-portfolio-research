from fractions import Fraction as Q
import unittest

from api import feed, limits


def scenario(x, y, unit):
    den = unit**2
    _, q_ind = feed.previous.summary([a * b for a in x for b in y], den)
    row = dict(x=x, y=y, den=den, q_ind=q_ind)
    q_max = feed.quantiles((row,))["high"][0]
    return feed.size(row, q_max)


class LimitsTests(unittest.TestCase):
    def test_derivative_zero_at_protected_cap(self):
        x = (12,) * 40 + (16,) * 9
        y = (6,) * 3 + (9,) * 6 + (12,) * 37 + (18,) * 3
        plan = scenario(x, y, 12)
        self.assertEqual((plan["q_ind"], plan["q_max"]), (Q(1, 3), Q(1, 2)))
        self.assertEqual((plan["cap_i"], plan["cap_r"]), (Q(3, 4), Q(1, 2)))
        self.assertEqual(feed.sign_at(plan["diff"], plan["den"], plan["cap_r"]), 0)
        self.assertEqual((plan["z_i"], plan["z_r"]), (Q(1, 2), Q(1, 2)))
        result = limits((plan,))
        self.assertEqual(result["at_limit"], 1)
        self.assertEqual(result["shrunk"], 0)
        self.assertEqual(result["over_i"], 0)

    def test_extra_cut_with_independence_already_binding(self):
        x = (25, 28) + (32,) * 9 + (64,) * 38
        plan = scenario(x, x, 40)
        self.assertEqual((plan["q_ind"], plan["q_max"]), (Q(9, 25), Q(1, 2)))
        self.assertEqual((plan["z_i"], plan["z_r"]), (Q(25, 36), Q(1, 2)))
        result = limits((plan,))
        self.assertEqual(
            result, dict(disputed=0, affected=0, extra=1, shrunk=1, at_limit=1,
                         over_i=1, over_r=0, pp1=1, pp5=1, pp10=1),
        )

    def test_exact_inclusive_size_thresholds(self):
        eps = Q(1, 1 << 180)
        thresholds = (Q(1, 100), Q(1, 20), Q(1, 10))
        sizes = tuple(x for t in thresholds for x in (t - eps, t))
        rows = tuple(
            dict(q_ind=Q(1, 4), q_max=Q(1, 2), z_i=Q(1, 2) + gap, z_r=Q(1, 2), changed=True)
            for gap in sizes
        )
        result = limits(rows)
        self.assertEqual(result["disputed"], 6)
        self.assertEqual(result["affected"], 6)
        self.assertEqual(result["over_i"], 6)
        self.assertEqual((result["pp1"], result["pp5"], result["pp10"]), (5, 3, 1))

    def test_inconsistent_sign_stops(self):
        row = dict(q_ind=Q(1, 4), q_max=Q(1, 2), z_i=Q(3, 5), z_r=Q(1, 2), changed=False)
        with self.assertRaisesRegex(ValueError, "Эквивалентность"):
            limits((row,))


if __name__ == "__main__":
    unittest.main()
