"""Проверки ключа FE, суммы и однократности в пяти тестовых случаях"""

import csv
import hashlib
import io
import json
import sys
import tempfile
import types
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
run = types.ModuleType('r44_sol_3_run_test')
run.__file__ = str(HERE / 'run.py')
sys.modules[run.__name__] = run
exec(compile((HERE / 'run.py').read_bytes(), run.__file__, 'exec'), run.__dict__)

FIELDS = (
    'model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256', 'mode', 'security_id', 'origin', 'action',
    'amount_usd', 'credit_close_usd', 'available_today_usd', 'available_next_usd', 'rights_after_usd', 'scope',
)
CASES = {'MARK': True, 'TOUCH': True, 'NONE': False, 'BUY_ONLY': False, 'SELL_ONLY': True}
EXPECTED = {
    'H': ('68.25', '86.3', '18.05'),
    'B': ('0', '23.75', '23.75'),
    'M': ('64.35', '82.4', '18.05'),
}
FE = ('CUSIP.337932107', '2020-02-06')


def csv_rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode('utf-8'), newline='')))


def scoped_csv(raw):
    rows = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''))
    return [row for row in rows if row['security_id'] == FE[0]]


def encoded(rows):
    handle = io.StringIO(newline='')
    writer = csv.DictWriter(handle, fieldnames=tuple(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return handle.getvalue().encode('utf-8')


class TransferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = run.read_pinned(ROOT)
        cls.source = run.verify_inputs(cls.files)
        cls.rows = run.prepare(cls.source)

    def test_exact_contract_versions_and_totals(self):
        binding = {r['model']: tuple(r[field] for field in FIELDS[:5]) for r in csv_rows(self.files[run.PREFLIGHT])}
        strict_queue = {(r['model'], r['mode']): r for r in csv_rows(self.files[run.QUEUE])
                        if (r['security_id'], r['origin']) == FE}
        self.assertEqual(len(self.rows), 9)
        self.assertEqual({(r['model'], r['mode']) for r in self.rows}, {(m, n) for m in EXPECTED for n in run.MODES})
        for row in self.rows:
            model, mode = row['model'], row['mode']
            amount, keep, close = EXPECTED[model]
            self.assertEqual(tuple(row), FIELDS)
            self.assertTrue(all(isinstance(value, str) for value in row.values()))
            self.assertEqual(tuple(row[field] for field in FIELDS[:5]), binding[model])
            self.assertEqual((row['security_id'], row['origin']), FE)
            self.assertEqual((row['scope'], row['amount_usd']), ('SYNTHETIC_ONLY', amount))
            key = model, mode
            expected_effects = {
                'STRICT': ('STOP', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN'),
                'KEEP': ('PRESERVE', '0', '0', '0', keep),
                'PLAN_CLOSE': ('CLOSE', amount, '0', amount, close),
            }
            fields = ('action', 'credit_close_usd', 'available_today_usd', 'available_next_usd', 'rights_after_usd')
            self.assertEqual(tuple(row[field] for field in fields), expected_effects[mode])
            self.assertEqual(tuple(row[field] for field in fields[:-1]), tuple(strict_queue[key][f] for f in fields[:-1]))

    def test_strict_never_yields_a_successor_state(self):
        before = self.source.rights.copy()
        for model in EXPECTED:
            row, after = run.apply_transfer(self.source, model, 'STRICT', open_rights=before)
            self.assertIsNone(after)
            self.assertEqual(row['action'], 'STOP')
            self.assertEqual(before, self.source.rights)

    def test_five_cases_preserve_keys_independently_of_sale(self):
        cases = run.read_pinned(ROOT, run.CASE_PINS)
        price_rows = scoped_csv(cases[run.SYNTHETIC])
        price = {row['case']: row for row in price_rows}
        self.assertEqual(len(price_rows), 5)
        self.assertEqual(set(price), set(CASES))
        tickets = {row['model']: row for row in scoped_csv(cases[run.TICKETS])}
        limits = {row['model']: row for row in scoped_csv(cases[run.LIMITS])}
        self.assertEqual(set(tickets), {'H', 'M'})
        self.assertEqual(set(limits), {'H', 'M'})
        positions = {m: dict(json.loads(self.files[p])['positions']) for m, p in run.ACCOUNTS.items()}
        originals = self.source.rights.copy()
        expected = {(row['model'], row['mode']): row for row in self.rows}
        for case, sale_passes in CASES.items():
            self.assertEqual(price[case]['scope'], 'SYNTHETIC_ONLY')
            close = int(price[case]['close_cents'])
            for model in EXPECTED:
                with self.subTest(case=case, model=model):
                    fe_key = model, *FE
                    test_positions = positions[model].copy()
                    held = test_positions.get(FE[0], 0)
                    change = 0
                    order = limits.get(model)
                    if order is not None:
                        self.assertEqual(tuple(order[f] for f in FIELDS[:5]), tuple(expected[(model, 'KEEP')][f] for f in FIELDS[:5]))
                        self.assertEqual(tuple(tickets[model][f] for f in FIELDS[:5]), tuple(order[f] for f in FIELDS[:5]))
                        self.assertEqual((order['trade_side'], int(order['quantity']), int(tickets[model]['held']),
                                          int(tickets[model]['change'])), ('SELL', held, held, -held))
                        limit_cents = Fraction(order['limit_usd']) * 100
                        self.assertEqual(limit_cents, 4231)
                        self.assertEqual(close >= limit_cents, sale_passes)
                        change = -int(order['quantity']) if close >= limit_cents else 0
                    test_positions[FE[0]] = held + change
                    self.assertEqual(test_positions[FE[0]], 0 if sale_passes else held)
                    keep, kept = run.apply_transfer(self.source, model, 'KEEP', open_rights=originals)
                    transfer, after = run.apply_transfer(self.source, model, 'PLAN_CLOSE', open_rights=originals)
                    self.assertEqual(keep, expected[(model, 'KEEP')])
                    self.assertEqual(transfer, expected[(model, 'PLAN_CLOSE')])
                    self.assertEqual(kept, originals)
                    self.assertEqual((transfer['model'], transfer['security_id'], transfer['origin']), fe_key)
                    remaining = {key: right for key, right in originals.items() if key != fe_key}
                    self.assertEqual(after, remaining)
                    with self.assertRaisesRegex(run.Refusal, 'STOP: transfer:right_already_closed:'):
                        run.apply_transfer(self.source, model, 'PLAN_CLOSE', open_rights=after)
                    self.assertEqual(after, remaining)
                    wrong_book = next(other for other in EXPECTED if other != model)
                    with self.assertRaisesRegex(run.Refusal, 'STOP: copy:incomplete_or_foreign_keys'):
                        run.apply_transfer(self.source, model, 'PLAN_CLOSE', rows=self.source.rows[(wrong_book, 'PLAN_CLOSE')])
                    wrong_version = [row.copy() for row in self.source.rows[(model, 'PLAN_CLOSE')]]
                    wrong_version[-1]['account_sha256'] = self.source.preflight[wrong_book]['account_sha256']
                    with self.assertRaisesRegex(run.Refusal, 'STOP: copy:identity_version_or_effect'):
                        run.apply_transfer(self.source, model, 'PLAN_CLOSE', rows=wrong_version)
                    self.assertEqual(originals, self.source.rights)
        self.assertEqual(positions['B'].get(FE[0], 0), 0)

    def test_duplicate_missing_zero_or_early_release_fails_without_mutation(self):
        before = self.source.rights.copy()
        b = self.source.rows[('B', 'PLAN_CLOSE')]
        fe = next(row for row in b if row['action'] == 'CLOSE')
        altered = [dict(row, available_today_usd='0.01') if row == fe else row.copy() for row in b]
        for rows, reason in (
            (b + [fe.copy()], 'duplicate_key'),
            ([row for row in b if row != fe], 'incomplete_or_foreign_keys'),
            (altered, 'identity_version_or_effect'),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(run.Refusal, f'STOP: copy:{reason}'):
                run.apply_transfer(self.source, 'B', 'PLAN_CLOSE', open_rights=before, rows=rows)
            self.assertEqual(before, self.source.rights)

    def test_changed_queue_and_replaced_zero_key_are_refused(self):
        queue = csv_rows(self.files[run.QUEUE])
        target = next(r for r in queue if r['model'] == 'B' and r['mode'] == 'PLAN_CLOSE' and r['action'] == 'CLOSE')
        for field, value in (('amount_usd', '0.01'), ('security_id', 'CUSIP.999999999'),
                             ('action', 'PRESERVE'), ('credit_close_usd', '0.01')):
            changed = [dict(row, **{field: value}) if row == target else row for row in queue]
            with self.subTest(field=field), self.assertRaisesRegex(run.Refusal, 'STOP: queue:'):
                run.verify_inputs({**self.files, run.QUEUE: encoded(changed)})

    def test_rights_sum_and_available_credits_match_control_exactly(self):
        cases = (('KEEP', 'rights_after_usd', '86.31'), ('PLAN_CLOSE', 'rights_after_usd', '18.06'),
                 ('PLAN_CLOSE', 'cash_after_close_usd', '40585.412347'),
                 ('PLAN_CLOSE', 'available_after_reserve_next_usd', '437.621622'),
                 ('STRICT', 'rights_after_count', '6'))
        for mode, field, value in cases:
            with self.subTest(mode=mode, field=field):
                balances = csv_rows(self.files[run.BALANCES])
                next(row for row in balances if (row['model'], row['mode']) == ('H', mode))[field] = value
                bad = run.verify_inputs({**self.files, run.BALANCES: encoded(balances)})
                before = bad.rights.copy()
                with self.assertRaisesRegex(run.Refusal, 'STOP: balances:after'):
                    run.apply_transfer(bad, 'H', mode)
                self.assertEqual(bad.rights, before)

    def test_reorder_and_recompute_from_original(self):
        changed = self.files.copy()
        for path in (run.PREFLIGHT, run.QUEUE, run.BALANCES):
            changed[path] = encoded(list(reversed(csv_rows(self.files[path]))))
        self.assertEqual(run.prepare(run.verify_inputs(changed)), self.rows)
        self.assertEqual(run.prepare(self.source), self.rows)

    def test_only_declared_transfer_inputs_are_read(self):
        original = Path.read_bytes
        seen = []
        paths = {ROOT / path for path in run.PINS}

        def tracked(path):
            if path.is_relative_to(ROOT):
                self.assertIn(path, paths)
                seen.append(path)
            return original(path)

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'out'
            with patch.object(Path, 'read_bytes', tracked):
                run.build(ROOT, output)
            self.assertCountEqual(seen, paths)
            self.assertEqual(run.read_pinned(ROOT), self.files)
            self.assertEqual(csv_rows((output / 'transfers.csv').read_bytes()), self.rows)
            versions = csv_rows((output / 'input_versions.csv').read_bytes())
            self.assertEqual({r['path']: r['sha256'] for r in versions}, run.PINS | run.CASE_PINS)

    def test_missing_and_modified_files_cannot_emit_a_partial_result(self):
        original = Path.read_bytes
        for path in run.PINS:
            for case, status in (('missing', 'UNKNOWN'), ('modified', 'STOP')):
                with self.subTest(path=path, case=case), tempfile.TemporaryDirectory() as temp:
                    def read_fixture(file):
                        if file != ROOT / path:
                            return original(file)
                        if case == 'missing':
                            raise FileNotFoundError(path)
                        return original(file) + b' '

                    output = Path(temp) / 'out'
                    with patch.object(Path, 'read_bytes', read_fixture), self.assertRaises(run.Refusal) as caught:
                        run.build(ROOT, output)
                    self.assertEqual(caught.exception.status, status)
                    self.assertIn(path, str(caught.exception))
                    self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
