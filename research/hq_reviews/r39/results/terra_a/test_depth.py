"""Полный перебор малых искусственных групп и граничные случаи R39"""

import itertools
import random
import sys
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import depth

NET = Fraction(9997, 10000)


def pos(sid, side, q, mark, limit):
    return {'security_id': sid, 'side': side, 'Q': q, 'S': mark, 'L': limit}


def evaluate_vector(rows, vector):
    d = sum(row['S'] * vector[row['security_id']] for row in rows)
    t = sum(row['Q'] * row['S'] for row in rows)
    loss = sum((row['Q'] - vector[row['security_id']]) *
               (10003 * (row['L'] - row['S']) if row['side'] == 'BUY'
                else 9997 * (row['S'] - row['L'])) for row in rows)
    return d, loss, t, loss <= 10 * t


def brute(rows):
    states = []
    for numbers in itertools.product(*(range(row['Q'] + 1) for row in rows)):
        vector = {row['security_id']: k for row, k in zip(rows, numbers)}
        d, _, _, passed = evaluate_vector(rows, vector)
        states.append((d, passed, vector))
    passing = [d for d, yes, _ in states if yes]
    failing = [d for d, yes, _ in states if not yes]
    minimum = min(passing)
    maximum = max(failing) if failing else None
    guarantee = min(d for d, _, _ in states if d > maximum) if failing else 0
    return minimum, maximum, guarantee, set(passing) & set(failing)


class DepthTests(unittest.TestCase):
    def assert_vector(self, rows, result, name, target, passed):
        vector = result['vectors'][name]
        self.assertEqual(set(vector), {r['security_id'] for r in rows})
        self.assertTrue(all(type(vector[r['security_id']]) is int and 0 <= vector[r['security_id']] <= r['Q'] for r in rows))
        d, _, _, yes = evaluate_vector(rows, vector)
        self.assertEqual((d, yes), (target, passed))

    def compare_brute(self, rows):
        result = depth.analyze(rows, NET)
        if not rows:
            self.assertEqual(result['status'], 'NOT_APPLICABLE')
            self.assertEqual(result['turnover_cents'], 0)
            self.assertIsNone(result['min_depth_cents'])
            self.assertIsNone(result['guarantee_cents'])
            self.assertEqual(result['ambiguity_status'], 'NOT_APPLICABLE')
            return
        self.assertEqual(result['status'], 'OK')
        minimum, maximum, guarantee, ambiguous = brute(rows)
        self.assertEqual((result['min_depth_cents'], result['max_failure_cents'], result['guarantee_cents']),
                         (minimum, maximum, guarantee))
        self.assertEqual(result['ambiguity_status'], 'FOUND' if ambiguous else 'NONE')
        self.assert_vector(rows, result, 'minimum', minimum, True)
        self.assert_vector(rows, result, 'guarantee', guarantee, True)
        if maximum is not None:
            self.assert_vector(rows, result, 'max_failure', maximum, False)
        else:
            self.assertIsNone(result['vectors']['max_failure'])
        if ambiguous:
            pass_vector, fail_vector = result['vectors']['ambiguity_pass'], result['vectors']['ambiguity_fail']
            d1, _, _, pass1 = evaluate_vector(rows, pass_vector)
            d2, _, _, pass2 = evaluate_vector(rows, fail_vector)
            self.assertIn(d1, ambiguous)
            self.assertEqual((d1, pass1, d2, pass2), (d1, True, d1, False))
        else:
            self.assertNotIn('ambiguity_pass', result['vectors'])

    def test_equal_buy_sell_boundary_and_equal_depth(self):
        rows = [pos('BUY', 'BUY', 50, 20, 21), pos('SELL', 'SELL', 50, 20, 19)]
        result = depth.analyze(rows, NET)
        self.assertEqual((result['turnover_cents'], result['min_depth_cents'], result['max_failure_cents'],
                          result['guarantee_cents']), (2000, 1960, 1960, 1980))
        self.assertEqual(result['ambiguity_status'], 'FOUND')
        self.assertEqual(evaluate_vector(rows, {'BUY': 49, 'SELL': 49}), (1960, 20000, 2000, True))
        self.assertEqual(evaluate_vector(rows, {'BUY': 48, 'SELL': 50}), (1960, 20006, 2000, False))
        self.assertEqual(evaluate_vector(rows, {'BUY': 50, 'SELL': 48}), (1960, 19994, 2000, True))
        self.compare_brute(rows)

    def test_small_random_complete_enumerations(self):
        rng = random.Random(393901)
        self.compare_brute([])
        for _ in range(160):
            rows = []
            for i in range(rng.randint(1, 5)):
                side = rng.choice(('BUY', 'SELL'))
                mark = rng.choice((20, 100, 1000, 9997, 10000))
                gap = rng.randrange(0, min(mark, 100))
                limit = mark + gap if side == 'BUY' else mark - gap
                rows.append(pos(str(i), side, rng.randint(1, 3), mark, limit))
            with self.subTest(rows=rows):
                self.compare_brute(rows)
                self.assertEqual(depth.analyze(rows, NET), depth.analyze(list(reversed(rows)), NET))

    def test_single_side_and_no_failure(self):
        for side in ('BUY', 'SELL'):
            mark = 10000
            rows = [pos('X', side, 4, mark, mark + 1 if side == 'BUY' else mark - 1)]
            self.compare_brute(rows)
            result = depth.analyze(rows, NET)
            self.assertEqual((result['min_depth_cents'], result['max_failure_cents'], result['guarantee_cents']), (0, None, 0))
            self.assertEqual(result['ambiguity_status'], 'NONE')

    def test_ambiguity_interior_and_no_premature_none(self):
        rows = [pos('A', 'SELL', 1, 10000, 9980), pos('B', 'SELL', 3, 100, 80), pos('C', 'BUY', 1, 10000, 10000)]
        result = depth.analyze(rows, NET)
        self.assertEqual((result['min_depth_cents'], result['max_failure_cents']), (300, 20100))
        self.assertEqual(result['ambiguity_status'], 'FOUND')
        self.assertEqual(evaluate_vector(rows, result['vectors']['ambiguity_pass'])[0], 10200)
        self.compare_brute(rows)
        with patch.object(depth, 'MAX_AMBIGUITY_PAIRS', 0):
            exact = depth.analyze(rows, NET)
        self.assertEqual(exact['ambiguity_status'], 'FOUND')
        self.assertEqual(evaluate_vector(rows, exact['vectors']['ambiguity_pass'])[0], 10200)
        self.assertGreater(exact['ambiguity_depth_work_estimate'], 0)
        self.assertLessEqual(exact['ambiguity_depth_work_estimate'], exact['ambiguity_depth_work_budget'])
        with patch.object(depth, 'MAX_AMBIGUITY_PAIRS', 0), patch.object(depth, 'MAX_AMBIGUITY_DEPTH_WORK', 0):
            result = depth.analyze(rows, NET)
        self.assertEqual(result['status'], 'OK')
        self.assertEqual(result['ambiguity_status'], 'UNKNOWN')
        self.assertNotIn('ambiguity_pass', result['vectors'])

    def test_disjoint_boundaries_prove_no_ambiguity_even_without_search(self):
        rows = [pos('A', 'SELL', 1, 10000, 9900), pos('B', 'SELL', 1, 20000, 19800)]
        with patch.object(depth, 'MAX_AMBIGUITY_PAIRS', 0), patch.object(depth, 'MAX_AMBIGUITY_DEPTH_WORK', 0):
            result = depth.analyze(rows, NET)
        self.assertGreater(result['min_depth_cents'], result['max_failure_cents'])
        self.assertEqual(result['ambiguity_status'], 'NONE')
        self.assertEqual(result['ambiguity_depth_work_estimate'], 0)
        self.assertEqual(result['ambiguity_depth_work_budget'], 0)

    def test_invalid_inputs(self):
        row = pos('X', 'BUY', 2, 100, 105)
        for invalid in ([row, row], [pos('X', 'BUY', 0, 100, 105)], [pos('X', 'BUY', 2, 100, 99)],
                        [pos('X', 'SELL', 2, 100, 101)], [pos('X', 'OTHER', 2, 100, 105)],
                        [pos('X', 'BUY', True, 100, 105)], [pos('', 'BUY', 2, 100, 105)]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                depth.analyze(invalid, NET)
        for invalid in (1, 0.9997, Fraction(9998, 10000)):
            with self.subTest(net=invalid), self.assertRaises(ValueError):
                depth.analyze([row], invalid)

    def test_resource_limit_and_interruption_preserve_unknown(self):
        rows = [pos('X', 'BUY', 3, 100, 150), pos('Y', 'SELL', 3, 100, 50)]
        with patch.object(depth, 'MAX_HALF_STATES', 1), patch.object(depth, 'MAX_COMPLEMENT_NODES', 0):
            result = depth.analyze(rows, NET)
        self.assertEqual((result['status'], result['reason'], result['ambiguity_status']), ('UNKNOWN', 'RESOURCE_LIMIT', 'UNKNOWN'))
        self.assertIsNone(result['min_depth_cents'])
        self.assertIsNone(result['max_failure_cents'])
        self.assertEqual(result['vectors'], {})
        for error, reason in ((MemoryError, 'RESOURCE_LIMIT'), (KeyboardInterrupt, 'INTERRUPTED')):
            with patch.object(depth, '_states', side_effect=error):
                result = depth.analyze(rows, NET)
            self.assertEqual((result['status'], result['reason'], result['ambiguity_status']), ('UNKNOWN', reason, 'UNKNOWN'))
            self.assertIsNone(result['guarantee_cents'])

    def test_complement_exact_against_full_enumeration(self):
        fixtures = [
            [pos('A', 'BUY', 50, 20, 21), pos('B', 'SELL', 50, 20, 19)],
            [pos('A', 'SELL', 1, 10000, 9980), pos('B', 'SELL', 3, 100, 80), pos('C', 'BUY', 1, 10000, 10000)],
            [pos('A', 'BUY', 2, 10000, 10050), pos('B', 'BUY', 4, 100, 100), pos('C', 'SELL', 3, 1000, 950)],
        ]
        rng = random.Random(393902)
        for _ in range(160):
            rows = []
            for i in range(rng.randint(1, 5)):
                side = rng.choice(('BUY', 'SELL'))
                mark = rng.choice((20, 100, 1000, 9997, 10000))
                gap = rng.randrange(0, min(mark, 100))
                limit = mark + gap if side == 'BUY' else mark - gap
                rows.append(pos(str(i), side, rng.randint(1, 3), mark, limit))
            fixtures.append(rows)
        used = found = 0
        for rows in fixtures:
            with self.subTest(rows=rows), patch.object(depth, 'MAX_HALF_STATES', 0):
                result = depth.analyze(rows, NET)
                self.assertEqual(result['status'], 'OK')
                if result['method'] == 'COMPLEMENT_DFS':
                    used += 1
                    found += result['ambiguity_status'] == 'FOUND'
                    self.assertGreater(result['compl_work'], 0)
                    self.assertLessEqual(result['compl_work'], result['compl_budget'])
                self.compare_brute(rows)
                self.assertEqual(result, depth.analyze(list(reversed(rows)), NET))
        self.assertGreater(used, 100)
        self.assertGreater(found, 0)

    def test_complement_resource_and_memory_limits_preserve_unknown(self):
        rows = [pos('A', 'BUY', 3, 100, 150), pos('B', 'SELL', 3, 100, 50)]
        for field in ('MAX_COMPLEMENT_NODES', 'MAX_COMPLEMENT_DEPTHS'):
            with self.subTest(field=field), patch.object(depth, 'MAX_HALF_STATES', 0), patch.object(depth, field, 0):
                result = depth.analyze(rows, NET)
            self.assertEqual(result['method'], 'COMPLEMENT_DFS')
            self.assertEqual((result['status'], result['reason'], result['ambiguity_status']), ('UNKNOWN', 'RESOURCE_LIMIT', 'UNKNOWN'))
            self.assertIsNone(result['min_depth_cents'])
            self.assertIsNone(result['max_failure_cents'])
            self.assertIsNone(result['guarantee_cents'])
            self.assertEqual(result['vectors'], {})
            self.assertLessEqual(result['compl_work'], result['compl_budget'])

    def test_reachable_guarantee_not_one_cent_after_failure(self):
        rows = [pos('A', 'SELL', 1, 10000, 9900), pos('B', 'SELL', 1, 20000, 19800)]
        self.compare_brute(rows)
        result = depth.analyze(rows, NET)
        self.assertEqual(result['min_depth_cents'], 30000)
        self.assertEqual(result['max_failure_cents'], 20000)
        self.assertEqual(result['guarantee_cents'], 30000)


if __name__ == '__main__':
    unittest.main()
