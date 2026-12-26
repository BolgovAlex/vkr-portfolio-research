"""Точные граничные случаи и проверка закрепленного пакета"""

import copy
import json
import sys
import tempfile
import types
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run
import shock
import source

ROOT = Path(__file__).resolve().parents[5]


class ShockTests(unittest.TestCase):
    def test_fee_affects_buy_and_sell_differently(self):
        self.assertEqual(shock.unit_loss('BUY', 100, 105), 50_015)
        self.assertEqual(shock.unit_loss('SELL', 100, 95), 49_985)
        self.assertEqual(shock.first_failure(5, 50_015, 250_000).first_fail_shares, 5)
        self.assertIsNone(shock.first_failure(5, 49_985, 250_000).first_fail_shares)

    def test_inclusive_cap_and_unreachable_next_share(self):
        unit = shock.unit_loss('BUY', 100, 101)
        self.assertEqual(shock.first_failure(3, unit, 2 * unit), shock.Shock(3 * unit, 3, 2 * unit, 3 * unit))
        self.assertEqual(shock.first_failure(2, unit, 2 * unit), shock.Shock(2 * unit, None, 2 * unit, None))
        self.assertEqual(shock.first_failure(7, 0, 0), shock.Shock(0, None, 0, None))

    def test_small_exhaustive_single_row(self):
        cases = [('BUY', 93, 97), ('SELL', 93, 89), ('BUY', 20, 20)]
        for side, mark, limit in cases:
            fee_factor = 1 + Fraction(3 if side == 'BUY' else -3, 10_000)
            term = abs(Fraction(limit - mark, 100)) * fee_factor
            unit = shock.unit_loss(side, mark, limit)
            for q in range(1, 6):
                losses = [n * term for n in range(q + 1)]
                for cap in sorted({0, 1, unit - 1, unit, q * unit - 1, q * unit, q * unit + 1} - {-1}):
                    result = shock.first_failure(q, unit, cap)
                    eligible = [n for n, value in enumerate(losses) if value <= Fraction(cap, shock.USD_SCALE)]
                    rejected = [n for n in range(q + 1) if n not in eligible]
                    self.assertEqual(result.first_fail_shares, min(rejected) if rejected else None)
                    self.assertEqual(Fraction(shock.usd(result.last_pass_loss)), losses[max(eligible)])
                    if rejected:
                        self.assertEqual(Fraction(shock.usd(result.first_fail_loss)), losses[min(rejected)])


class SourceTests(unittest.TestCase):
    def test_boundary_inputs_and_saved_witnesses(self):
        original = Path.read_bytes
        seen = []

        def audited(path):
            seen.append(str(path.relative_to(ROOT)))
            return original(path)

        with patch.object(Path, 'read_bytes', new=audited):
            orders, books, info, hashes = source.read_inputs(ROOT)
        self.assertCountEqual(seen, source.PINS)
        self.assertEqual(hashes, source.PINS)
        self.assertEqual(info, {'decision_rows': 59, 'nonzero_rows': 41, 'r40_witness_vectors_checked': 15,
                                'r40_witness_security_rows_checked': 205})
        shocks, summary = run.evaluate(orders, books)
        self.assertEqual(len(shocks), 41)
        self.assertEqual(len(summary), 9)
        for row in shocks:
            order = orders[(row['model'], source.SIGNAL, row['security_id'])]
            unit = Fraction(row['unit_loss_usd'])
            cap = Fraction(row['cap_usd'])
            q = row['quantity']
            self.assertEqual(q, abs(order['change']))
            self.assertEqual(Fraction(row['max_loss_usd']), q * unit)
            self.assertLessEqual(Fraction(row['last_pass_loss_usd']), cap)
            if row['first_fail_shares'] == run.UNREACHABLE:
                self.assertEqual(Fraction(row['last_pass_loss_usd']), q * unit)
                self.assertEqual(row['first_fail_loss_usd'], run.UNREACHABLE)
            else:
                failed = row['first_fail_shares']
                self.assertTrue(1 <= failed <= q)
                self.assertEqual(Fraction(row['last_pass_loss_usd']), (failed - 1) * unit)
                self.assertEqual(Fraction(row['first_fail_loss_usd']), failed * unit)
                self.assertGreater(failed * unit, cap)
        for row in summary:
            book = books[row['model']]
            self.assertEqual(Fraction(row['cap_usd']), Fraction(row['book_turnover_usd']) / 1000)
            self.assertEqual(row['reachable_fail_count'] + row['unreachable_fail_count'], row['order_count'])
            if row['side'] == 'ALL':
                self.assertEqual(Fraction(row['all_at_limit_loss_usd']), Fraction(book['full_loss'], shock.USD_SCALE))

    def test_missing_or_changed_witness_is_stop(self):
        locked = source.Locked(ROOT)
        prior = types.ModuleType('r41_test_r39_source')
        exec(compile(locked.read(source.R39_SOURCE), source.R39_SOURCE, 'exec'), prior.__dict__)
        orders, books, _, _ = source.read_inputs(ROOT)
        valid = prior.csv_rows(locked.read(source.WITNESSES), source.WITNESS_FIELDS)
        with self.assertRaisesRegex(source.Stop, 'incomplete R40 witness'):
            source.verify_witnesses(prior, valid[1:], orders, books)
        altered = copy.deepcopy(valid)
        altered[0]['loss_usd_exact'] = '0'
        with self.assertRaisesRegex(source.Stop, 'contribution differs'):
            source.verify_witnesses(prior, altered, orders, books)

    def test_cli_missing_pin_records_stop_and_unknown(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            output = root / 'out'
            self.assertEqual(run.main(root, output), 2)
            self.assertEqual({p.name for p in output.iterdir()}, {'status.json'})
            status = json.loads((output / 'status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['status'], 'STOP')
            self.assertEqual(status['key'], {'path': source.R39_SOURCE})
            for key, value in run.CONTEXT.items():
                self.assertEqual(status[key], value)

    def test_tamper_and_symlink_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            path = root / source.R39_SOURCE
            path.parent.mkdir(parents=True)
            path.write_bytes(b'changed')
            with self.assertRaisesRegex(source.Stop, 'SHA mismatch'):
                source.Locked(root).read(source.R39_SOURCE)
            path.unlink()
            target = root / 'outside'
            target.write_bytes(b'symlink target')
            path.symlink_to(target)
            with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink opened')):
                with self.assertRaisesRegex(source.Stop, 'symlink'):
                    source.Locked(root).read(source.R39_SOURCE)
                with self.assertRaisesRegex(source.Stop, 'not an allowed input'):
                    source.Locked(root).read('outside')


if __name__ == '__main__':
    unittest.main()
