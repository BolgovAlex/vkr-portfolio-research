"""Проверки общего и отдельных стаканов на малых состояниях"""

import itertools
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cost
import run
import source

ROOT = Path(__file__).resolve().parents[5]


def illustrative_grid(h, b, m, unit):
    shares = (h, b, m)
    levels = tuple(tuple((q - min(d, q)) * unit for q in shares) for d in range(max(shares) + 1))
    return source.DepthGrid(shares, unit, levels)


class MathTests(unittest.TestCase):
    def test_equal_quantities_and_shared_depth_is_not_added(self):
        grid = illustrative_grid(h=4, b=4, m=1, unit=250_000)
        costs, bounds, _ = run.evaluate({('SYNTHETIC', 'SELL'): grid}, {'H': 0, 'B': 0, 'M': 0})
        pair_costs = [r for r in costs if r['pair'] == 'B-H']
        self.assertTrue(all(r['delta_usd'] == '0.000000' for r in pair_costs))
        self.assertEqual(pair_costs[-1]['depth_shares'], 4)
        self.assertEqual(pair_costs[-1]['both_within_cap'], 'YES')
        row = next(r for r in bounds if r['pair'] == 'B-H')
        self.assertEqual(row['first_both_within_cap_depth_shares'], 4)
        self.assertEqual(row['independent_min_delta_usd'], '-1.000000')
        self.assertEqual(row['independent_max_delta_usd'], '1.000000')

    def test_different_quantities_and_exact_cap(self):
        grid = illustrative_grid(h=3, b=5, m=7, unit=100_000)
        key = {'security_id': 'SYNTHETIC', 'trade_side': 'BUY', 'pair': 'B-H'}
        row, cases, _ = run.compare_pair(grid, 1, 0, left_cap=200_000, right_cap=100_000, key=key)
        self.assertEqual(row['independent_min_delta_usd'], '-0.300000')
        self.assertEqual(row['common_min_delta_usd'], '0.000000')
        self.assertEqual(row['common_max_delta_usd'], '0.200000')
        self.assertEqual(row['first_both_within_cap_depth_shares'], 3)
        self.assertEqual((cases[2]['left_loss_usd'], cases[2]['right_loss_usd'], cases[2]['both_within_cap']),
                         ('0.300000', '0.100000', 'NO'))
        self.assertEqual((cases[3]['left_loss_usd'], cases[3]['right_loss_usd'], cases[3]['both_within_cap']),
                         ('0.200000', '0.000000', 'YES'))

    def test_one_side_and_both_sides_absent_from_pair(self):
        one = cost.pair_bounds(0, 3, 10, 0, 20)
        self.assertEqual((one.common_min.delta, one.common_max.delta), (-30, 0))
        self.assertEqual((one.independent_min.delta, one.independent_max.delta), (-30, 0))
        self.assertEqual(one.first_both_depth, 1)
        grid = illustrative_grid(h=0, b=0, m=4, unit=3)
        key = {'security_id': 'SYNTHETIC', 'trade_side': 'SELL', 'pair': 'B-H'}
        result, costs, _ = run.compare_pair(grid, 1, 0, 0, 0, key)
        self.assertEqual(result['first_both_within_cap_depth_shares'], 0)
        self.assertTrue(all(row['both_within_cap'] == 'YES' and row['delta_usd'] == '0.000000' for row in costs))

    def test_small_exhaustive_both_depth_rules(self):
        for ql, qr, unit, cap_l, cap_r in itertools.product(range(5), range(5), (0, 1, 3), (0, 2, 5), (0, 1, 6)):
            maximum = max(ql, qr) + 2
            left = [(ql - min(ql, d)) * unit for d in range(maximum + 1)]
            right = [(qr - min(qr, d)) * unit for d in range(maximum + 1)]
            shared = [a - b for a, b in zip(left, right)]
            separate = [a - b for a, b in itertools.product(left, right)]
            expected_first = next(d for d, (a, b) in enumerate(zip(left, right)) if a <= cap_l and b <= cap_r)
            result = cost.pair_bounds(ql, qr, unit, cap_l, cap_r)
            self.assertEqual((result.common_min.delta, result.common_max.delta), (min(shared), max(shared)))
            self.assertEqual((result.independent_min.delta, result.independent_max.delta), (min(separate), max(separate)))
            self.assertEqual(result.first_both_depth, expected_first)
            for end in (result.common_min, result.common_max, result.independent_min, result.independent_max):
                self.assertEqual(left[end.left_depth] - right[end.right_depth], end.delta)


class InputTests(unittest.TestCase):
    def test_pins_and_every_pair_row(self):
        original = Path.read_bytes
        seen = []

        def audited(path):
            seen.append(str(path.relative_to(ROOT)))
            return original(path)

        with patch.object(Path, 'read_bytes', new=audited):
            grids, caps, hashes = source.read_inputs(ROOT)
        self.assertCountEqual(seen, source.PINS)
        self.assertEqual(hashes, source.PINS)
        costs, bounds, stats = run.evaluate(grids, caps)
        self.assertEqual(len(costs), 5043)
        self.assertEqual(len(bounds), 57)
        self.assertEqual(len({(r['security_id'], r['trade_side'], r['depth_shares'], r['pair']) for r in costs}), 5043)
        for r in costs:
            left_book, right_book = r['pair'].split('-')
            left, right = Fraction(r['left_loss_usd']), Fraction(r['right_loss_usd'])
            self.assertEqual(Fraction(r['delta_usd']), left - right)
            passed = (left <= Fraction(caps[left_book], cost.USD_SCALE) and right <= Fraction(caps[right_book], cost.USD_SCALE))
            self.assertEqual(r['both_within_cap'], 'YES' if passed else 'NO')
        for result in stats.values():
            self.assertEqual(result['depth_rows'], 1681)
            self.assertEqual(result['strictly_narrower'], result['independent_both_strict_signs'])
            self.assertEqual(result['common_both_strict_signs'], 0)

    def test_duplicate_or_changed_common_terms_fail(self):
        caps = source.read_caps(source.checked_table(ROOT, source.CAPS, source.CAP_FIELDS)[0])
        orders = source.read_order_terms(source.checked_table(ROOT, source.SHOCKS, source.SHOCK_FIELDS)[0], caps)
        rows, _ = source.checked_table(ROOT, source.GRID, source.GRID_FIELDS)
        with self.assertRaisesRegex(source.Stop, 'duplicate depth key'):
            source.read_grid([rows[1], *rows[1:]], orders)
        changed = [{**rows[0], 'H_loss_usd': '0'}, *rows[1:]]
        with self.assertRaisesRegex(source.Stop, 'depth row loss differs'):
            source.read_grid(changed, orders)
        changed = [{**rows[0], 'B_shares': '0'}, *rows[1:]]
        with self.assertRaisesRegex(source.Stop, 'quantities or unit loss differ'):
            source.read_grid(changed, orders)

    def test_wrong_bytes_and_symlink_are_stop(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            path = root / source.GRID
            path.parent.mkdir(parents=True)
            path.write_bytes(b'changed')
            with self.assertRaisesRegex(source.Stop, 'SHA mismatch'):
                source.checked_table(root, source.GRID, source.GRID_FIELDS)
            path.unlink()
            target = root / 'outside'
            target.write_bytes(b'symlink target')
            path.symlink_to(target)
            with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink opened')):
                with self.assertRaisesRegex(source.Stop, 'symlink'):
                    source.checked_table(root, source.GRID, source.GRID_FIELDS)
                with self.assertRaisesRegex(source.Stop, 'not an allowed input'):
                    source.checked_table(root, 'outside', source.GRID_FIELDS)

    def test_missing_caps_retains_context(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            output = root / 'out'
            self.assertEqual(run.main(root, output), 2)
            self.assertEqual({p.name for p in output.iterdir()}, {'status.json'})
            status = json.loads((output / 'status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['status'], 'STOP')
            self.assertEqual(status['key'], {'path': source.CAPS})
            self.assertEqual({k: status[k] for k in run.CONTEXT}, run.CONTEXT)


if __name__ == '__main__':
    unittest.main()
