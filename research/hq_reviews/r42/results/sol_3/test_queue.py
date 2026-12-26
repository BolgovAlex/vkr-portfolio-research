"""Проверки очереди, источников и сохранения прав на копии"""

import csv
import hashlib
import io
import json
import sys
import tempfile
import types
import unittest
from collections import Counter
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
run = types.ModuleType('r42_sol_3_run_test')
run.__file__ = str(HERE / 'run.py')
sys.modules[run.__name__] = run
exec(compile((HERE / 'run.py').read_bytes(), run.__file__, 'exec'), run.__dict__)

FIELDS = (
    'model', 'mode', 'security_id', 'origin', 'planned_date', 'amount_usd', 'account_sha256', 'queue_sha256',
    'action', 'credit_close_usd', 'available_today_usd', 'available_next_usd',
)
FE = ('CUSIP.337932107', '2020-02-06')
MODELS = ('H', 'B', 'M')
MODES = ('STRICT', 'KEEP', 'PLAN_CLOSE')
AMOUNTS = {'H': '68.25', 'B': '0', 'M': '64.35'}


def encode_csv(rows):
    handle = io.StringIO(newline='')
    writer = csv.DictWriter(handle, fieldnames=tuple(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return handle.getvalue().encode('utf-8')


def encode_json(row):
    return json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def book_rows(rows, model, mode):
    return [row.copy() for row in rows if (row['model'], row['mode']) == (model, mode)]


class QueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = run.read_pinned(ROOT)
        cls.rights, cls.fe_actions = run.verify_inputs(cls.files)
        cls.rows = run.prepare_queue(cls.rights, cls.fe_actions)

    def test_exact_queue_contract_and_coverage(self):
        prior = {(r['model'], r['security_id'], r['origin']): r
                 for r in run.read_csv(self.files[run.PRIOR], 'prior')}
        self.assertEqual(len(self.rows), 54)
        self.assertEqual(len(prior), 18)
        used = set()
        for row in self.rows:
            self.assertEqual(tuple(row), FIELDS)
            self.assertTrue(all(isinstance(value, str) for value in row.values()))
            model, mode, security_id, origin = (row[field] for field in FIELDS[:4])
            key = model, security_id, origin
            self.assertNotIn((mode, key), used)
            used.add((mode, key))
            self.assertEqual((row['planned_date'], row['amount_usd']),
                             (prior[key]['planned_date'], prior[key]['amount_usd']))
            for version, kind in (('account_sha256', 'account'), ('queue_sha256', 'queue')):
                self.assertEqual(row[version], hashlib.sha256(self.files[f'{run.ARCHIVE}{model}.{kind}.json']).hexdigest())
            expected = ('PRESERVE', '0', '0', '0')
            if (security_id, origin) == FE:
                self.assertEqual(row['amount_usd'], AMOUNTS[model])
                if mode == 'STRICT':
                    expected = ('STOP', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN')
                if mode == 'PLAN_CLOSE':
                    expected = ('CLOSE', AMOUNTS[model], '0', AMOUNTS[model])
            self.assertEqual(tuple(row[field] for field in FIELDS[-4:]), expected)
        self.assertEqual(used, {(mode, key) for mode in MODES for key in prior})
        self.assertEqual(Counter(row['action'] for row in self.rows), {'PRESERVE': 48, 'STOP': 3, 'CLOSE': 3})
        self.assertEqual(sum(row['amount_usd'] == '0' for row in self.rows), 39)

    def test_keep_and_strict_preserve_complete_copy(self):
        for mode, status in (('KEEP', 'CONDITIONAL'), ('STRICT', 'STOP')):
            trial = run.RightsCopy(self.rights, self.fe_actions)
            for model in MODELS:
                with self.subTest(model=model, mode=mode):
                    self.assertEqual(trial.apply_book(model, mode, book_rows(self.rows, model, mode)), status)
                    self.assertEqual(trial.open_rights(), self.rights)

    def test_each_book_closes_once_and_other_books_keep_fe(self):
        trial = run.RightsCopy(self.rights, self.fe_actions)
        surviving = self.rights.copy()
        for model in MODELS:
            with self.subTest(model=model):
                batch = book_rows(self.rows, model, 'PLAN_CLOSE')
                self.assertEqual(trial.apply_book(model, 'PLAN_CLOSE', list(reversed(batch))), 'CONDITIONAL')
                del surviving[(model, *FE)]
                self.assertEqual(trial.open_rights(), surviving)
                with self.assertRaisesRegex(run.Refusal, 'STOP: copy:right_already_closed'):
                    trial.apply_book(model, 'PLAN_CLOSE', batch)
                self.assertEqual(trial.open_rights(), surviving)
        self.assertEqual(len(surviving), 15)
        fresh = run.RightsCopy(self.rights, self.fe_actions)
        for model in reversed(MODELS):
            fresh.apply_book(model, 'PLAN_CLOSE', book_rows(self.rows, model, 'PLAN_CLOSE'))
        self.assertEqual(fresh.open_rights(), surviving)

    def test_same_issue_amount_and_plan_with_different_origin_is_preserved(self):
        rights = self.rights.copy()
        fe_key = ('H', *FE)
        other_key = ('H', 'CUSIP.025537101', '2020-02-07')
        rights.pop(other_key)
        other = replace(rights[fe_key], origin=other_key[2])
        rights[other.key] = other
        rows = run.prepare_queue(rights, self.fe_actions)
        trial = run.RightsCopy(rights, self.fe_actions)
        batch = book_rows(rows, 'H', 'PLAN_CLOSE')
        protected = next(row for row in batch if row['origin'] == other.origin)
        self.assertEqual(protected['action'], 'PRESERVE')
        trial.apply_book('H', 'PLAN_CLOSE', batch)
        self.assertEqual(trial.open_rights(), {key: right for key, right in rights.items() if key != fe_key})

    def test_bad_last_row_or_missing_zero_leaves_entire_rights_copy(self):
        trial = run.RightsCopy(self.rights, self.fe_actions)
        good = book_rows(self.rows, 'B', 'PLAN_CLOSE')
        self.assertEqual((good[0]['action'], good[0]['amount_usd']), ('CLOSE', '0'))
        for changed in (
            good + [good[0].copy()],
            good[1:],
            good[:-1] + [dict(good[-1], action='CLOSE')],
            good[:-1] + [dict(good[-1], queue_sha256=self.rights[('H', *FE)].queue_sha256)],
            good[:-1] + [dict(good[-1], account_sha256=self.rights[('M', *FE)].account_sha256)],
            good[:-1] + [dict(good[-1], available_today_usd='0.01')],
            good[:-1] + [dict(good[-1], amount_usd='0.01')],
            good[:-1] + [dict(good[-1], model='M')],
        ):
            with self.subTest(row_count=len(changed), last=changed[-1]):
                with self.assertRaisesRegex(run.Refusal, 'STOP: copy:'):
                    trial.apply_book('B', 'PLAN_CLOSE', changed)
                self.assertEqual(trial.open_rights(), self.rights)
        trial.apply_book('B', 'PLAN_CLOSE', good)
        self.assertNotIn(('B', *FE), trial.open_rights())

    def test_prior_with_missing_zero_duplicate_or_later_claim_is_refused(self):
        prior = run.read_csv(self.files[run.PRIOR], 'prior')
        b = next(row for row in prior if (row['model'], row['security_id'], row['origin']) == ('B', *FE))
        for case, rows in (
            ('missing_b', [r for r in prior if r != b]),
            ('duplicate_b', prior + [b.copy()]),
            ('later_origin', [dict(r, origin='2020-03-03') if r == b else r for r in prior]),
            ('known_credit', [dict(r, actual_credit='2020-03-02') if r == b else r for r in prior]),
            ('shifted_plan', [dict(r, planned_date='2020-03-02') if r == b else r for r in prior]),
        ):
            with self.subTest(case=case), self.assertRaisesRegex(run.Refusal, 'STOP:'):
                run.verify_inputs({**self.files, run.PRIOR: encode_csv(rows)})

    def test_duplicate_queue_key_even_if_paid_and_missing_b_are_refused(self):
        path = f'{run.ARCHIVE}B.queue.json'
        for case in ('paid_duplicate', 'missing_b'):
            queue = json.loads(self.files[path])
            rows = queue['ledger_state']['rights']
            fe = next(row for row in rows if (row['security_id'], row['origin']) == FE)
            if case == 'paid_duplicate':
                rows.append(dict(fe, status='PAID_CONDITIONAL'))
            else:
                rows.remove(fe)
            raw = encode_json(queue)
            boundary = run.read_csv(self.files[run.BOUNDARY], 'boundary')
            next(r for r in boundary if r['model'] == 'B')['queue_sha256'] = hashlib.sha256(raw).hexdigest()
            with self.subTest(case=case), self.assertRaisesRegex(run.Refusal, 'STOP: (queue:B:duplicate_key|archive:open_keys:B)'):
                run.verify_inputs({**self.files, path: raw, run.BOUNDARY: encode_csv(boundary)})

    def test_r41_false_effect_or_version_is_refused(self):
        for field, value in (('queue_sha256', self.rights[('H', *FE)].queue_sha256),
                             ('claim_usd', '0.01'), ('security_id', 'CUSIP.025537101'),
                             ('status', 'PASS'), ('credit_close_usd', '0.01'), ('available_today_usd', '0.01')):
            rows = run.read_csv(self.files[run.FE_ACTIONS], 'fe_actions')
            row = next(r for r in rows if (r['model'], r['mode']) == ('B', 'PLAN_CLOSE'))
            row[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(run.Refusal, 'STOP: fe_actions:identity_version_or_effect'):
                run.verify_inputs({**self.files, run.FE_ACTIONS: encode_csv(rows)})

    def test_sale_after_origin_preserves_claim_and_invalidates_old_versions(self):
        path = f'{run.ARCHIVE}H.account.json'
        account = json.loads(self.files[path])
        positions = account['positions']
        account['positions'] = [row for row in positions if row[0] != FE[0]]
        self.assertEqual(len(positions) - len(account['positions']), 1)
        del account['sha256']
        account['sha256'] = hashlib.sha256(encode_json(account)).hexdigest()
        changed = {**self.files, path: encode_json(account)}
        with self.assertRaisesRegex(run.Refusal, 'STOP: archive:byte_version:H'):
            run.verify_inputs(changed)
        bound = run.read_csv(self.files[run.BOUNDARY], 'boundary')
        account_sha = hashlib.sha256(changed[path]).hexdigest()
        next(row for row in bound if row['model'] == 'H').update(account_sha256=account_sha,
                                                                 snapshot_sha256=account['sha256'])
        changed[run.BOUNDARY] = encode_csv(bound)
        with self.assertRaisesRegex(run.Refusal, 'STOP: fe_actions:identity_version_or_effect:H'):
            run.verify_inputs(changed)
        actions = run.read_csv(self.files[run.FE_ACTIONS], 'fe_actions')
        for row in actions:
            if row['model'] == 'H':
                row['account_sha256'] = account_sha
        changed[run.FE_ACTIONS] = encode_csv(actions)
        rights, fe_actions = run.verify_inputs(changed)
        expected = {key: replace(right, account_sha256=account_sha) if key[0] == 'H' else right
                    for key, right in self.rights.items()}
        self.assertEqual(rights, expected)
        self.assertEqual(rights[('H', *FE)].amount_usd, '68.25')
        trial = run.RightsCopy(rights, fe_actions)
        with self.assertRaisesRegex(run.Refusal, 'STOP: copy:identity_version_or_effect'):
            trial.apply_book('H', 'PLAN_CLOSE', book_rows(self.rows, 'H', 'PLAN_CLOSE'))
        self.assertEqual(rights, trial.open_rights())
        trial.apply_book('H', 'PLAN_CLOSE', book_rows(run.prepare_queue(rights, fe_actions), 'H', 'PLAN_CLOSE'))
        self.assertNotIn(('H', *FE), trial.open_rights())

    def test_synthetic_state_cannot_substitute_r41_code(self):
        changed = {**self.files, run.R41_CODE: b'raise AssertionError()'}
        with self.assertRaisesRegex(run.Refusal, 'STOP: input_hash_mismatch:'):
            run.verify_inputs(changed)

    def test_input_order_does_not_change_queue(self):
        changed = self.files.copy()
        for path in (run.PRIOR, run.BOUNDARY, run.FE_ACTIONS):
            changed[path] = encode_csv(list(reversed(run.read_csv(self.files[path], path))))
        self.assertEqual(run.prepare_queue(*run.verify_inputs(changed)), self.rows)

    def test_only_pinned_inputs_read_and_csv_matches(self):
        read_bytes = Path.read_bytes
        seen = []
        paths = {ROOT / path for path in self.files}

        def tracked(path):
            if path.is_relative_to(ROOT):
                self.assertIn(path, paths)
                seen.append(path)
            return read_bytes(path)

        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'out'
            with patch.object(Path, 'read_bytes', tracked):
                run.build(ROOT, out)
            self.assertCountEqual(seen, paths)
            self.assertEqual(self.files, run.read_pinned(ROOT))
            with (out / 'queue.csv').open(encoding='utf-8', newline='') as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(tuple(reader.fieldnames), FIELDS)
                self.assertEqual(list(reader), self.rows)
            with (out / 'input_versions.csv').open(encoding='utf-8', newline='') as handle:
                versions = {row['path']: row['sha256'] for row in csv.DictReader(handle)}
            self.assertEqual(versions, {p: hashlib.sha256(raw).hexdigest() for p, raw in self.files.items()})

    def test_missing_and_modified_inputs_fail_before_writing(self):
        read_bytes = Path.read_bytes
        for path in self.files:
            for case, status in (('missing', 'UNKNOWN'), ('modified', 'STOP')):
                with self.subTest(path=path, case=case), tempfile.TemporaryDirectory() as temp:
                    def read_fixture(file):
                        if file != ROOT / path:
                            return read_bytes(file)
                        if case == 'missing':
                            raise FileNotFoundError(path)
                        return read_bytes(file) + b' '

                    out = Path(temp) / 'out'
                    with patch.object(Path, 'read_bytes', read_fixture), self.assertRaises(run.Refusal) as caught:
                        run.build(ROOT, out)
                    self.assertEqual(caught.exception.status, status)
                    self.assertIn(path, str(caught.exception))
                    self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
