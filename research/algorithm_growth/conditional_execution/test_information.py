"""Проверки оптимума и границ по полному перебору небольших пакетов."""

from itertools import product
import unittest

import numpy as np

from information import conditional, score_policy, solve_cell


class InformationTests(unittest.TestCase):
    def test_integer_scores_match_exhaustive_masks(self):
        rng = np.random.default_rng(20261125)
        for width in range(1, 8):
            masks = np.asarray(list(product((0, 1), repeat=width))).T
            for _ in range(18):
                base = rng.integers(-10, 10, 21, dtype=np.int64).astype(float)
                margins = rng.integers(-4, 5, (len(base), width), dtype=np.int64).astype(float)
                exact = int(np.count_nonzero(base[:, None] + margins @ masks > 0., axis=0).max())
                proven = solve_cell(base, margins, 5000, 0.)
                self.assertEqual((proven.lower, proven.upper), (exact, exact))
                bounded = solve_cell(base, margins, 1, 0.)
                self.assertLessEqual(bounded.lower, exact)
                self.assertGreaterEqual(bounded.upper, exact)

    def test_rounding_boundary_still_returns_a_bound(self):
        base = np.asarray([-2., 5.]) * 1e-12
        margins = np.asarray([[-4., 1., 3.], [-2., -2., 2.]]) * 1e-12
        result = solve_cell(base, margins, 100, 2e-12)
        self.assertLessEqual(result.lower, 2)
        self.assertGreaterEqual(result.upper, 2)
        self.assertEqual(result.lower, int(np.count_nonzero(base + margins[:, result.mask].sum(axis=1) > 2e-12)))

    def test_information_partitions_strictly_change_the_risk(self):
        stress_a = [-.60, -.60, .60, .60]
        stress_b = [.60, .60, -.60, -.60]
        returns = np.asarray([stress_a] * 6 + [stress_b] * 6 + [[0.] * 4] * 988)
        native_groups = np.asarray([[False] * 4, [True] * 4])
        costs = np.full(4, (9 + 9 * 101 * .0003) / 10000)
        limit = .1
        base = np.full(len(returns), -limit)
        moves = -.09 * returns + limit * costs
        cells = np.asarray([0] * 9 + [1] * 3 + [2] * 988)
        static = solve_cell(base, moves, 100, 1e-12)
        adapted = conditional(base, moves, cells, (0, 1, 2), 100, 1e-12)
        full = np.count_nonzero(base + np.maximum(moves, 0.).sum(axis=1) > 0.)
        four = max(np.count_nonzero(base + moves[:, mask].sum(axis=1) > 0.) for mask in native_groups)
        self.assertEqual((four, static.lower, static.upper, full), (0, 6, 6, 12))
        self.assertEqual(sum(row.lower for row in adapted.values()), 9)
        self.assertEqual(sum(row.upper for row in adapted.values()), 9)
        self.assertEqual(score_policy(base, moves, cells, {key: row.mask for key, row in adapted.items()}, 1e-12), 9)


if __name__ == '__main__':
    unittest.main()
