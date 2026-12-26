"""Проверки искусственных лимитов, точных денег и строгих отказов"""

import copy
import json
import sys
import tempfile
import unittest
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run
import source

ROOT = Path(__file__).resolve().parents[5]


class FillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs, cls.pricing, cls.hashes = source.read_inputs(ROOT)

    def evaluate(self, inputs):
        return run.evaluate(**inputs, pricing=self.pricing)

    def test_limit_touch_and_both_neighboring_cents(self):
        for side, expected in (('BUY', ((7, 693), (7, 700), (0, 0))),
                               ('SELL', ((0, 0), (-7, 700), (-7, 707)))):
            with self.subTest(side=side):
                achieved = tuple(run.conditional_fill(side, 7, 100, close, self.pricing) for close in (99, 100, 101))
                self.assertEqual(achieved, expected)
        self.assertEqual(run.fee_usd(0), '0.000000')
        self.assertEqual(run.fee_usd(707), '0.002121')

    def test_full_interface_and_exact_money(self):
        original = copy.deepcopy(self.inputs)
        fills, summary = self.evaluate(self.inputs)
        self.assertEqual(self.inputs, original)
        self.assertEqual((len(fills), len(summary)), (205, 15))
        keys = {(r['model'], r['signal'], r['case'], r['security_id']) for r in fills}
        self.assertEqual(len(keys), 205)
        orders = {(r['model'], r['security_id']): r for r in self.inputs['prices']}
        quotes = {(r['case'], r['security_id']): r['close_cents'] for r in self.inputs['synthetic']}
        books = {r['model']: tuple(r[k] for k in source.K_FIELDS) for r in self.inputs['preflight']}
        on = {'MARK': {'BUY', 'SELL'}, 'TOUCH': {'BUY', 'SELL'}, 'NONE': set(), 'BUY_ONLY': {'BUY'}, 'SELL_ONLY': {'SELL'}}
        groups = defaultdict(list)
        for row in fills:
            self.assertEqual(tuple(row), run.FILLS_FIELDS)
            self.assertTrue(all(isinstance(value, str) for value in row.values()))
            model, case, sid = (row[k] for k in ('model', 'case', 'security_id'))
            self.assertEqual(tuple(row[k] for k in source.K_FIELDS), books[model])
            order = orders[model, sid]
            self.assertEqual(row['close_cents'], quotes[case, sid])
            self.assertEqual(row['scope'], source.SCOPE)
            side, q = order['trade_side'], int(order['quantity'])
            expected = (q if side == 'BUY' else -q) if side in on[case] else 0
            gross = Fraction(abs(expected) * int(quotes[case, sid]), 100)
            self.assertEqual(int(row['filled_signed']), expected)
            self.assertEqual(Fraction(row['gross_usd']), gross)
            self.assertEqual(Fraction(row['fee_usd']), gross * Fraction(3, 10_000))
            groups[model, case].append(row)
        self.assertEqual(sum(r['filled_signed'] != '0' for r in fills), 123)
        for row in summary:
            group = groups[row['model'], row['case']]
            self.assertEqual(int(row['fill_count']), sum(r['filled_signed'] != '0' for r in group))
            self.assertEqual(int(row['refusal_count']), sum(r['filled_signed'] == '0' for r in group))
            for k in ('gross_usd', 'fee_usd'):
                self.assertEqual(Fraction(row[k]), sum(Fraction(r[k]) for r in group))
            self.assertEqual((row['scope'], row['submission'], row['actual_execution']), ('SYNTHETIC_ONLY', 'STOP', 'UNKNOWN'))
        self.assertEqual((fills, summary), self.evaluate({k: list(reversed(v)) for k, v in self.inputs.items()}))

    def test_missing_and_zero_prices_have_the_same_refusal(self):
        row = self.inputs['synthetic'][-1]
        key = {k: row[k] for k in ('case', 'security_id')}
        absent = {k: v for k, v in row.items() if k != 'close_cents'}
        prefix = self.inputs['synthetic'][:-1]
        variants = [prefix, [*prefix, absent], [*prefix, {**row, 'close_cents': '0'}], [*prefix, {**row, 'close_cents': ''}]]
        for artificial in variants:
            with self.subTest(rows=len(artificial)), patch.object(run, 'conditional_fill', side_effect=AssertionError('partial fill')):
                with self.assertRaisesRegex(source.Stop, '^missing or nonpositive synthetic price$') as stopped:
                    self.evaluate({**self.inputs, 'synthetic': artificial})
                self.assertEqual(stopped.exception.key, key)

    def test_duplicate_scope_case_and_version_tampering(self):
        rows = self.inputs['synthetic']
        for description, artificial in (
                ('invalid or duplicate synthetic price key', [*rows, rows[-1]]),
                ('invalid synthetic price scope', [*rows[:-1], {**rows[-1], 'scope': 'OBSERVED'}]),
                ('synthetic price differs from the case definition', [*rows[:-1], {**rows[-1], 'close_cents': '1'}])):
            with self.subTest(description=description), patch.object(run, 'conditional_fill', side_effect=AssertionError('partial fill')):
                with self.assertRaisesRegex(source.Stop, description):
                    self.evaluate({**self.inputs, 'synthetic': artificial})
        last = self.inputs['prices'][-1]
        prices = [*self.inputs['prices'][:-1], {**last, 'queue_sha256': '0' * 64}]
        with self.assertRaisesRegex(source.Stop, 'order version differs from preflight'):
            self.evaluate({**self.inputs, 'prices': prices})
        preflight = [*self.inputs['preflight'][:-1], {**self.inputs['preflight'][-1], 'submission': 'READY'}]
        with self.assertRaisesRegex(source.Stop, 'strict preflight status differs'):
            self.evaluate({**self.inputs, 'preflight': preflight})

    def test_pins_and_read_boundary(self):
        original = Path.read_bytes
        seen = []

        def audited(path):
            seen.append(str(path.relative_to(ROOT)))
            return original(path)

        with patch.object(Path, 'read_bytes', new=audited):
            _, _, hashes = source.read_inputs(ROOT)
        self.assertCountEqual(seen, source.PINS)
        self.assertEqual(hashes, self.hashes)
        with patch.object(Path, 'open', side_effect=AssertionError('calculation attempted a file read')):
            self.evaluate(self.inputs)

    def test_missing_input_stop_keeps_context(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            output = root / 'out'
            self.assertEqual(run.main(root, output), 2)
            self.assertEqual({p.name for p in output.iterdir()}, {'status.json'})
            status = json.loads((output / 'status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['status'], 'STOP')
            self.assertEqual(status['key'], {'path': source.PREFLIGHT})
            self.assertEqual({k: status[k] for k in run.CONTEXT}, run.CONTEXT)

    def test_changed_input_and_symlink_fail_before_use(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            path = root / source.SYNTHETIC
            path.parent.mkdir(parents=True)
            path.write_bytes(b'changed')
            with self.assertRaisesRegex(source.Stop, 'SHA mismatch'):
                source.Locked(root).read(source.SYNTHETIC)
            path.unlink()
            target = root / 'outside'
            target.write_bytes(b'symlink target')
            path.symlink_to(target)
            with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink opened')):
                with self.assertRaisesRegex(source.Stop, 'symlink'):
                    source.Locked(root).read(source.SYNTHETIC)


if __name__ == '__main__':
    unittest.main()
