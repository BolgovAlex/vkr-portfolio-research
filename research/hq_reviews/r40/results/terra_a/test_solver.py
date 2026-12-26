"""Полный перебор малых групп для проверки точного DP"""

import random
import sys
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import solver


def position(sid, side, q, mark, limit):
    return {'security_id': sid, 'side': side, 'Q': q, 'S': mark, 'L': limit}


def assess(rows, vector):
    turnover = sum(row['Q'] * row['S'] for row in rows)
    d = sum(vector[row['security_id']] * row['S'] for row in rows)
    loss = sum((row['Q'] - vector[row['security_id']]) *
               ((10003 * (row['L'] - row['S'])) if row['side'] == 'BUY'
                else (9997 * (row['S'] - row['L']))) for row in rows)
    return d, loss, turnover, loss <= 10 * turnover


def brute(rows):
    states = []
    for vector in product(*(range(row['Q'] + 1) for row in rows)):
        vector = {row['security_id']: k for row, k in zip(rows, vector)}
        d, _, _, passing = assess(rows, vector)
        states.append((d, passing))
    passing = [d for d, yes in states if yes]
    failing = [d for d, yes in states if not yes]
    minimum = min(passing)
    maximum = max(failing) if failing else None
    guarantee = min(d for d, _ in states if d > maximum) if failing else 0
    return minimum, maximum, guarantee, set(passing) & set(failing)


class SolverTests(unittest.TestCase):
    def compare_brute(self, rows):
        result = solver.solve(rows)
        if not rows:
            self.assertEqual(result['status'], 'NOT_APPLICABLE')
            self.assertIsNone(result['minimum_cents'])
            self.assertEqual(result['turnover_cents'], 0)
            return
        self.assertEqual(result['status'], 'OK', result)
        minimum, maximum, guarantee, ambiguous = brute(rows)
        self.assertEqual((result['minimum_cents'], result['max_failure_cents'], result['guarantee_cents']),
                         (minimum, maximum, guarantee))
        self.assertLessEqual(result['necessary_cents'], minimum)
        if maximum is not None:
            self.assertLess(maximum, result['sufficient_cents'])
        self.assertTrue(result['proof']['complete'])
        self.assertLessEqual(result['proof']['steps'], result['proof']['step_budget'])
        self.assertLessEqual(result['proof']['estimated_memory_bytes'], result['proof']['memory_budget_bytes'])
        for name, d, passing in (('minimum', minimum, True), ('guarantee', guarantee, True),
                                 ('max_failure', maximum, False)):
            vector = result['vectors'].get(name)
            if d is None:
                self.assertIsNone(vector)
                continue
            self.assertEqual(set(vector), {row['security_id'] for row in rows})
            self.assertTrue(all(type(vector[r['security_id']]) is int and 0 <= vector[r['security_id']] <= r['Q'] for r in rows))
            actual_d, loss, turnover, actual_pass = assess(rows, vector)
            self.assertEqual((actual_d, actual_pass), (d, passing), (rows, name, vector, loss, turnover))
        if ambiguous:
            a = result['vectors']['ambiguity_pass']
            b = result['vectors']['ambiguity_fail']
            da, _, _, pa = assess(rows, a)
            db, _, _, pb = assess(rows, b)
            self.assertEqual((da, db, pa, pb), (da, da, True, False))
            self.assertIn(da, ambiguous)
        self.assertEqual(result['actual_depth'], 'UNKNOWN')
        self.assertEqual(result['execution'], 'UNKNOWN')
        self.assertEqual(result, solver.solve(list(reversed(rows))))

    def test_exact_fee_cap_and_shared_depth(self):
        rows = [position('BUY', 'BUY', 50, 20, 21), position('SELL', 'SELL', 50, 20, 19)]
        result = solver.solve(rows)
        self.assertEqual((result['turnover_cents'], result['minimum_cents'], result['max_failure_cents'],
                          result['guarantee_cents']), (2000, 1960, 1960, 1980))
        self.assertEqual(assess(rows, {'BUY': 49, 'SELL': 49}), (1960, 20000, 2000, True))
        self.assertEqual(assess(rows, {'BUY': 48, 'SELL': 50}), (1960, 20006, 2000, False))
        self.compare_brute(rows)

    def test_random_buy_sell_all(self):
        rng = random.Random(402014)
        self.compare_brute([])
        for _ in range(700):
            rows = []
            for i in range(rng.randint(1, 5)):
                side = rng.choice(('BUY', 'SELL'))
                mark = rng.choice((20, 100, 1000, 9997, 10000))
                gap = rng.randrange(0, min(mark, 100))
                limit = mark + gap if side == 'BUY' else mark - gap
                rows.append(position(str(i), side, rng.randint(1, 4), mark, limit))
            with self.subTest(rows=rows):
                self.compare_brute(rows)

    def test_no_failure_and_zero_weight(self):
        rows = [position('X', 'BUY', 4, 10000, 10001), position('Y', 'SELL', 1, 10000, 10000)]
        self.compare_brute(rows)
        result = solver.solve(rows)
        self.assertEqual((result['minimum_cents'], result['max_failure_cents'], result['guarantee_cents']), (0, None, 0))
        rows = [position('X', 'BUY', 4, 10000, 10500), position('Y', 'SELL', 2, 10000, 10000)]
        self.compare_brute(rows)

    def test_limits_keep_proven_intervals(self):
        rows = [position('X', 'BUY', 10, 1000, 1050), position('Y', 'SELL', 10, 500, 475)]
        complete = solver.solve(rows)
        for kwargs, reason in (({'max_steps': 20}, 'STEP_LIMIT'), ({'max_memory_bytes': 1}, 'MEMORY_LIMIT')):
            stopped = solver.solve(rows, **kwargs)
            self.assertEqual((stopped['status'], stopped['reason']), ('UNKNOWN', reason))
            self.assertIsNone(stopped['minimum_cents'])
            self.assertIsNone(stopped['max_failure_cents'])
            self.assertIsNone(stopped['guarantee_cents'])
            for key, actual in (('minimum_cents', complete['minimum_cents']), ('max_failure_cents', complete['max_failure_cents']),
                                ('guarantee_cents', complete['guarantee_cents'])):
                lo, hi = stopped['intervals'][key]
                self.assertLessEqual(lo, actual)
                self.assertLessEqual(actual, hi)
            _, _, _, passes = assess(rows, stopped['vectors']['known_failure'])
            self.assertFalse(passes)
        with patch.object(solver, '_advance', side_effect=MemoryError):
            stopped = solver.solve(rows)
        self.assertEqual((stopped['status'], stopped['reason']), ('UNKNOWN', 'MEMORY_LIMIT'))
        self.assertFalse(stopped['proof']['complete'])
        self.assertIn('known_failure', stopped['vectors'])

    def test_gcd_gap_and_guarantee_above_sufficient(self):
        rows = [position('X', 'BUY', 2, 600, 630), position('Y', 'SELL', 2, 900, 855)]
        self.compare_brute(rows)
        result = solver.solve(rows)
        self.assertEqual(result['proof']['gcd_cents'], 300)
        self.assertGreaterEqual(result['guarantee_cents'], result['max_failure_cents'] + 1)

    def test_guarantee_is_next_attainable_not_one_cent(self):
        rows = [position('X', 'BUY', 1, 100, 105)]
        result = solver.solve(rows)
        self.assertEqual((result['minimum_cents'], result['max_failure_cents'], result['guarantee_cents']), (100, 0, 100))
        self.assertEqual(result['sufficient_cents'], 99)
        self.assertGreater(result['guarantee_cents'], result['sufficient_cents'])
        self.compare_brute(rows)

    def test_invalid_inputs(self):
        row = position('X', 'BUY', 2, 100, 105)
        variants = ([row, row], [position('X', 'BUY', 0, 100, 105)], [position('X', 'BUY', 2, 100, 99)],
                    [position('X', 'SELL', 2, 100, 101)], [position('X', 'OTHER', 2, 100, 105)],
                    [position('X', 'BUY', True, 100, 105)])
        for v in variants:
            with self.subTest(v=v), self.assertRaises(ValueError):
                solver.solve(v)
        for kw in ({'max_steps': -1}, {'max_memory_bytes': -1}):
            with self.assertRaises(ValueError):
                solver.solve([row], **kw)


if __name__ == '__main__':
    unittest.main()
