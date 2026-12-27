"""Тесты на вымышленных капиталах, рациональных множителях и фиксированных стартах"""

import sys
import unittest
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from itertools import product
from math import prod
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import (Atom, TARGET, bp, check_symmetry, counts, degenerate,
                       design, distribution, judgment, masses, quantile, to_target)
from run import panel, sample, start_table, summarize


def path_value(ratios, block, starts):
    # Прямое развертывание ряда без сжатия по кратностям
    double = list(ratios) * 2
    path = []
    for i in starts:
        path.extend(double[i:i + block])
    return prod(path[:len(ratios)])


class Blocks(unittest.TestCase):
    def test_wrap_and_crop(self):
        self.assertEqual(counts(5, 3, (4, 3)), (1, 1, 0, 1, 2))
        self.assertEqual(counts(11, 6, (10, 5)), (1,) * 11)
        self.assertEqual(counts(11, 3, (9, 1, 4, 7)), (1,) * 11)

    def test_start_rejections(self):
        for args in ((11, 12, (0,)), (11, 0, (0,)), (5, 3, (3,)),
                     (5, 3, (3, -1)), (5, 3, (5, 0)), (5, 3, (False, 1))):
            with self.assertRaises(ValueError):
                counts(*args)
        with self.assertRaisesRegex(ValueError, "START_KEY"):
            start_table([dict(block=6, draw=1, starts="0 1")], 11)
        with self.assertRaisesRegex(ValueError, "DRAW_COUNT"):
            start_table([dict(block=6, draw=0, starts="0 1")], 11)

    def test_direct_enumeration(self):
        ratios = [Q(1, 3), Q(3, 5), Q(7, 11), Q(1), Q(11, 7)]
        for block in (2, 3, 4, 5):
            k = (5 + block - 1) // block
            vectors = list(product(range(5), repeat=k))
            draws = vectors[::3] + vectors[-2:]
            dist = distribution(ratios, design(5, block, draws))
            exact = Counter(path_value(ratios, block, s) for s in vectors)
            sim = Counter(path_value(ratios, block, s) for s in draws)
            self.assertEqual({a.ratio: a.vectors for a in dist}, exact)
            self.assertEqual({a.ratio: a.draws for a in dist if a.draws}, sim)
            self.assertEqual(sum(a.vectors for a in dist), 5**k)
            for atom in dist:
                self.assertEqual(atom.ratio, prod(r**j for r, j in zip(ratios, atom.witness)))

    def test_degeneracy_and_periodicity(self):
        for ratios, b, expected in (([2, 3, 2, 3, 2, 3], 4, True),
                                    ([2, 3, 2, 3, 2, 3], 3, False),
                                    ([2, 3, 4, 5, 6], 5, True),
                                    ([7] * 5, 3, True), ([7, 7, 7, 7, 8], 3, False)):
            n = len(ratios)
            plan = design(n, b, [(0,) * ((n + b - 1) // b)])
            self.assertEqual(degenerate(ratios, b), expected)
            self.assertEqual(len(distribution(list(map(Q, ratios)), plan)) == 1, expected)

    def test_exact_ties_even_when_counts_differ(self):
        dist = distribution([Q(2), Q(4), Q(8)], design(3, 1, [(0, 1, 2)]))
        atom = next(x for x in dist if x.ratio == 64)
        self.assertEqual(atom.vectors, 7)
        self.assertEqual(atom.draws, 1)

    def test_complementary_blocks(self):
        for n in (11, 12):
            ratios = list(map(Q, (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)[:n]))
            atoms = distribution(ratios, design(n, 6, [(0, 0)]))
            check_symmetry(atoms, prod(ratios))
            self.assertEqual(len(atoms), 111 if n == 11 else 73)
            self.assertEqual(atoms[len(atoms) // 2].vectors, n)
            with self.assertRaisesRegex(ArithmeticError, "SYMMETRY"):
                check_symmetry(atoms[1:], prod(ratios))

    def test_different_exact_values_with_same_printout(self):
        x, y = Q(1), Q(1) + Q(1, 10**30)
        self.assertEqual(bp(x), bp(y))
        dist = distribution([x, y], design(2, 1, [(0, 1)]))
        self.assertEqual(len(dist), 3)
        self.assertEqual(masses(dist, 2)["exact_p_le_zero"], "1/4")


class Boundaries(unittest.TestCase):
    def test_threshold_exact_equality(self):
        for n in (1, 11, 12, 24):
            self.assertGreater(to_target(Q(2), n), 0)
            self.assertLess(to_target(Q(1), n), 0)
        self.assertEqual(to_target(TARGET, 12), 0)
        self.assertEqual(to_target(TARGET**2, 24), 0)
        self.assertEqual(to_target(TARGET - Q(1, 10**50), 12), -1)

    def test_generalized_inverse_and_type_seven(self):
        atoms = [Atom(Q(1), 1, 0, ()), Atom(Q(4), 2, 1, ()), Atom(Q(9), 1, 1, ())]
        self.assertEqual(quantile(atoms, 1, Q(1, 4), "exact").ratio, 1)
        self.assertEqual(quantile(atoms, 1, Q(3, 4), "exact").ratio, 4)
        q = quantile(atoms, 1, Q(1, 4), "linear")
        self.assertEqual((q.first, q.last, q.fraction), (1, 2, Q(3, 4)))
        self.assertEqual((q.ratio, q.periods), (64, 4))
        s = quantile(atoms, 1, Q(1, 2), "sim")
        self.assertEqual(s.audit()["value_bp"], bp(Q(6)))
        self.assertEqual((s.first_atom, s.last_atom), (2, 3))

    def test_interpolated_boundary(self):
        atoms = [Atom(Q(1), 1, 1, ()), Atom(TARGET**2, 1, 1, ())]
        q = quantile(atoms, 12, Q(1, 2), "sim")
        self.assertEqual(q.audit()["vs_delta"], 0)
        self.assertEqual(q.audit()["value_bp"], bp(TARGET, 12))

    def test_mass_counts_include_equalities(self):
        atoms = [Atom(Q(1), 3, 1, ()), Atom(TARGET, 2, 5, ())]
        self.assertEqual(masses(atoms, 12), dict(exact_p_le_zero="3/5", exact_p_ge_delta="2/5",
                                                  sim_p_le_zero="1/6", sim_p_ge_delta="5/6"))

    def test_s01_growth_alone(self):
        def cut(r):
            return quantile([Atom(r, 1, 1, ())], 12, Q(1, 2), "exact").audit()
        lower, zero, upper = cut(1 / TARGET), cut(Q(1)), cut(TARGET)
        self.assertEqual(judgment(TARGET, 12, zero, upper), "UNRESOLVED")
        self.assertEqual(judgment(TARGET, 12, upper, upper), "POSITIVE")
        self.assertEqual(judgment(1 / TARGET, 12, lower, lower), "NEGATIVE")
        self.assertEqual(judgment(Q(1), 12, zero, zero), "EQUIVALENT")
        self.assertEqual(judgment(Q(1), 12, lower, upper), "UNRESOLVED")

    def test_precision_against_direct_ratio(self):
        with localcontext() as ctx:
            ctx.prec = 100
            for r in (Q(1), Q(21, 100), Q(201, 200), Q(11, 7)**400, Q(13, 19)**431):
                direct = (Decimal(r.numerator) / r.denominator).ln() * 10_000 / 11
                self.assertLessEqual(abs(Q(bp(r, 11)) - Q(direct)), Q(1, 10**15))

    def test_full_block_has_no_inference(self):
        plan = design(12, 12, [(i,) for i in range(12)])
        info, audit, atoms = summarize({"n": 12, "block": 12}, [Q(2)] + [Q(1)] * 11, plan)
        self.assertEqual(len(atoms), 1)
        self.assertEqual({r["value_bp"] for r in audit}, {bp(Q(2), 12)})
        self.assertEqual(info["growth_only"], "NOT_INFORMATIVE")


class Dates(unittest.TestCase):
    def test_calendar_from_closes(self):
        dates = ["2019-12-31"] + [f"2020-{m:02d}-{d:02d}" for m in range(1, 13) for d in range(1, 22)]
        dates[-1] = "2020-12-30"
        data = [dict(date=d, model=m, nav_micro=str(10**11)) for m in "HBM" for d in dates]
        batches = [dict(model=m, signal=dates[i*21], execution=dates[i*21+1])
                   for m in "HBM" for i in range(12)]
        _, grids = panel(data[::-1], batches[::-1])
        self.assertEqual(grids[11], dates[1::21])
        self.assertEqual(grids[12], dates[::21])
        for bad in (data[:-1], data + data[:1], data[:-1] + [data[-1] | {"nav_micro": ""}]):
            with self.assertRaisesRegex(ValueError, "STOP NAV"):
                panel(bad, batches)
        with self.assertRaisesRegex(ValueError, "EXECUTION_CALENDAR"):
            panel(data, batches[1:])

    def test_one_month_deleted(self):
        keys = [str(i) for i in range(12)]
        nav = {"B": {k: (105 if int(k) > 4 else 100) for k in keys},
               "M": dict.fromkeys(keys, 100)}
        ratios, rows = sample(nav, "B-M", keys)
        self.assertEqual(prod(ratios), Q(21, 20))
        self.assertEqual(rows[4]["without_bp"], bp(Q(1)))
        self.assertEqual(rows[4]["change_bp"], bp(Q(20, 21), 11))
        self.assertEqual(rows[6]["without_bp"], bp(Q(21, 20), 10))
        self.assertEqual(rows[6]["change_bp"], bp(Q(21, 20), 110))


if __name__ == "__main__":
    unittest.main()
