"""Проверки контракта и однократного закрытия отдельной копии права"""

import copy
import csv
import hashlib
import tempfile
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
run = types.ModuleType('r41_sol_3_run_test')
run.__file__ = str(HERE / 'run.py')
exec(compile((HERE / 'run.py').read_bytes(), run.__file__, 'exec'), run.__dict__)

FIELDS = (
    'model', 'mode', 'security_id', 'origin', 'planned_date', 'session', 'account_sha256',
    'queue_sha256', 'status', 'claim_usd', 'claim_delta_close_usd', 'credit_close_usd',
    'available_today_usd', 'available_next_usd',
)
AMOUNTS = {'H': '68.25', 'B': '0', 'M': '64.35'}


class ActionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = [run.read_input(ROOT, path) for path in (run.NOTICES, run.BOUNDARY, run.CASH)]
        cls.notices = {row['model']: row for row in cls.inputs[0]}
        cls.actions = {(row['model'], row['mode']): row for row in run.prepare_actions(*cls.inputs)}

    def test_contract_and_exact_movements(self):
        self.assertEqual(len(self.actions), 9)
        for model, amount in AMOUNTS.items():
            notice = self.notices[model]
            close = '-' + amount if amount != '0' else '0'
            expected = {
                'STRICT': ('STOP', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN'),
                'KEEP': ('CONDITIONAL', '0', '0', '0', '0'),
                'PLAN_CLOSE': ('CONDITIONAL', close, amount, '0', amount),
            }
            for mode, movements in expected.items():
                with self.subTest(model=model, mode=mode):
                    row = self.actions[(model, mode)]
                    self.assertEqual(tuple(row), FIELDS)
                    self.assertTrue(all(isinstance(value, str) for value in row.values()))
                    self.assertEqual((model, mode, 'CUSIP.337932107', '2020-02-06', '2020-03-01', '2020-03-02'),
                                     tuple(row[field] for field in FIELDS[:6]))
                    self.assertEqual(amount, row['claim_usd'])
                    for field in ('account_sha256', 'queue_sha256'):
                        self.assertEqual(notice[field], row[field])
                    self.assertEqual(movements, (row['status'], *(row[field] for field in FIELDS[-4:])))
                    if mode != 'STRICT':
                        self.assertEqual(0, Decimal(row['credit_close_usd']) + Decimal(row['claim_delta_close_usd']))

    def test_each_book_closes_once_including_zero_and_rebuilds_from_original(self):
        for model, amount in AMOUNTS.items():
            with self.subTest(model=model):
                notice = self.notices[model]
                evidence = notice.copy()
                action = self.actions[(model, 'PLAN_CLOSE')]
                trial = run.RightCopy(notice)
                original_copy = run.RightCopy(notice)
                first = trial.apply(action, 'CLOSE')
                self.assertEqual(amount, first['credit_close_usd'])
                self.assertFalse(trial.is_open)
                with self.assertRaisesRegex(run.Refusal, 'STOP: actions:right_already_closed'):
                    trial.apply(action, 'CLOSE')
                self.assertFalse(trial.is_open)
                self.assertTrue(original_copy.is_open)
                self.assertEqual(first, original_copy.apply(action, 'CLOSE'))
                self.assertEqual(evidence, notice)

    def test_keep_and_strict_leave_right_open(self):
        for model in AMOUNTS:
            with self.subTest(model=model):
                trial = run.RightCopy(self.notices[model])
                self.assertEqual('STOP', trial.apply(self.actions[(model, 'STRICT')], 'OPEN')['status'])
                self.assertTrue(trial.is_open)
                self.assertEqual('0', trial.apply(self.actions[(model, 'KEEP')], 'CLOSE')['credit_close_usd'])
                self.assertTrue(trial.is_open)
                trial.apply(self.actions[(model, 'PLAN_CLOSE')], 'CLOSE')
                self.assertFalse(trial.is_open)

    def test_conflicts_cannot_change_minimal_state(self):
        trial = run.RightCopy(self.notices['H'])
        action = self.actions[('H', 'PLAN_CLOSE')]
        variants = {
            'model': 'M',
            'mode': 'KEEP',
            'status': 'PASS',
            'claim_usd': '68.26',
            'claim_delta_close_usd': '-68.26',
            'credit_close_usd': '68.26',
            'queue_sha256': self.notices['B']['queue_sha256'],
            'account_sha256': self.notices['B']['account_sha256'],
            'security_id': 'CUSIP.25746U109',
            'origin': '2020-02-07',
            'planned_date': '2020-03-02',
            'session': '2020-03-03',
            'available_today_usd': '68.25',
            'available_next_usd': '136.50',
        }
        bad_rows = [dict(action, **{field: value}) for field, value in variants.items()]
        bad_rows.append(self.actions[('B', 'PLAN_CLOSE')])
        bad_rows.append({field: value for field, value in action.items() if field != 'queue_sha256'})
        for bad in bad_rows:
            with self.subTest(changed=[f for f in FIELDS if bad.get(f) != action[f]]):
                with self.assertRaisesRegex(run.Refusal, 'STOP: actions:identity_version_or_delta_mismatch'):
                    trial.apply(bad, 'CLOSE')
                self.assertTrue(trial.is_open)
        for phase in ('OPEN', 'NEXT_OPEN'):
            with self.subTest(phase=phase), self.assertRaisesRegex(run.Refusal, 'STOP: actions:requires_close'):
                trial.apply(action, phase)
        self.assertTrue(trial.is_open)
        self.assertEqual('68.25', trial.apply(action, 'CLOSE')['credit_close_usd'])

    def test_missing_zero_book_or_duplicate_is_refused_in_all_inputs(self):
        for index in range(len(self.inputs)):
            for case in ('missing', 'duplicate'):
                with self.subTest(input=index, case=case):
                    inputs = copy.deepcopy(self.inputs)
                    b = next(row for row in inputs[index] if row['model'] == 'B')
                    if case == 'missing':
                        inputs[index].remove(b)
                    else:
                        inputs[index].append(b.copy())
                    with self.assertRaisesRegex(run.Refusal, 'STOP: .*:(incomplete_coverage|unexpected_or_duplicate_key)'):
                        run.prepare_actions(*inputs)

    def test_inconsistent_plan_or_source_evidence_is_refused(self):
        variants = (
            (0, 'claim_usd', '64.36'),
            (0, 'queue_sha256', self.notices['H']['queue_sha256']),
            (0, 'actual_credit', '2020-03-02'),
            (1, 'transition', 'PASS'),
            (1, 'actual_available', '2020-03-02'),
            (2, 'submission', 'PASS'),
            (2, 'delta_today_usd', '64.35'),
            (2, 'delta_next_usd', '128.70'),
        )
        for index, field, value in variants:
            with self.subTest(input=index, field=field):
                inputs = copy.deepcopy(self.inputs)
                row = next(r for r in inputs[index] if r['model'] == 'M'
                           and (index != 2 or r['mode'] == 'PLAN_CLOSE'))
                row[field] = value
                with self.assertRaisesRegex(run.Refusal, 'STOP:'):
                    run.prepare_actions(*inputs)

    def test_order_and_repeat_from_pinned_sources(self):
        before = copy.deepcopy(self.inputs)
        reversed_rows = [list(reversed(rows)) for rows in self.inputs]
        baseline = run.prepare_actions(*self.inputs)
        self.assertEqual(baseline, run.prepare_actions(*reversed_rows))
        self.assertEqual(baseline, run.prepare_actions(*self.inputs))
        self.assertEqual(before, self.inputs)

    def test_csv_and_input_boundary(self):
        paths = {ROOT / path for path in run.PINS}
        before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
        seen = []
        read_bytes = Path.read_bytes

        def tracked(path):
            if path.is_relative_to(ROOT):
                self.assertIn(path, paths)
                seen.append(path)
            return read_bytes(path)

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'out'
            with patch.object(Path, 'read_bytes', tracked):
                run.build(ROOT, output)
            self.assertCountEqual(seen, paths)
            self.assertEqual(before, {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths})
            with (output / 'actions.csv').open(encoding='utf-8', newline='') as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(tuple(reader.fieldnames), FIELDS)
                self.assertEqual(self.actions, {(row['model'], row['mode']): row for row in reader})
            with (output / 'input_versions.csv').open(encoding='utf-8', newline='') as handle:
                self.assertEqual(run.PINS, {row['path']: row['sha256'] for row in csv.DictReader(handle)})
            for line in (output / 'output.sha256').read_text(encoding='utf-8').splitlines():
                digest, name = line.split('  ')
                self.assertEqual(digest, hashlib.sha256((output / name).read_bytes()).hexdigest())

    def test_missing_and_changed_files_emit_no_partial_result(self):
        read_bytes = Path.read_bytes
        for path in run.PINS:
            for case in ('missing', 'changed'):
                with self.subTest(path=path, case=case), tempfile.TemporaryDirectory() as temp:
                    def read_fixture(file):
                        if file != ROOT / path:
                            return read_bytes(file)
                        if case == 'missing':
                            raise FileNotFoundError(path)
                        return read_bytes(file) + b' '

                    with patch.object(Path, 'read_bytes', read_fixture):
                        output = Path(temp) / 'out'
                        with self.assertRaises(run.Refusal) as caught:
                            run.build(ROOT, output)
                        self.assertEqual('UNKNOWN' if case == 'missing' else 'STOP', caught.exception.status)
                        self.assertTrue(caught.exception.reason.endswith(path))
                        self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
