"""Проверки источников, стопа и независимости права от остатка акций"""

import csv
import hashlib
import io
import json
import tempfile
import types
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
run = types.ModuleType('r43_sol_3_run_test')
run.__file__ = str(HERE / 'run.py')
exec(compile((HERE / 'run.py').read_bytes(), run.__file__, 'exec'), run.__dict__)

FIELDS = (
    'model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256', 'security_id', 'origin',
    'planned_date', 'amount_usd', 'action', 'actual_credit', 'actual_available',
)
KEY = ('model', 'security_id', 'origin')
FE = ('CUSIP.337932107', '2020-02-06')
AMOUNTS = {'H': '68.25', 'B': '0', 'M': '64.35'}


def decoded(raw):
    return list(csv.DictReader(io.StringIO(raw.decode('utf-8'), newline='')))


def encoded(rows):
    handle = io.StringIO(newline='')
    writer = csv.DictWriter(handle, fieldnames=tuple(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return handle.getvalue().encode('utf-8')


def json_bytes(row):
    return json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def account_with_quantity(files, model, issue, qty):
    path = run.ACCOUNTS[model]
    account = json.loads(files[path])
    account['positions'] = [row for row in account['positions'] if row[0] != issue]
    if qty:
        account['positions'].append([issue, qty])
    del account['sha256']
    account['sha256'] = hashlib.sha256(json_bytes(account)).hexdigest()
    return json_bytes(account)


def with_account_version(files, model, raw, changed_issue, held):
    sha = hashlib.sha256(raw).hexdigest()
    changed = {**files, run.ACCOUNTS[model]: raw}
    for path in (run.TICKETS, run.QUEUE):
        rows = decoded(files[path])
        for row in rows:
            if row['model'] == model:
                row['account_sha256'] = sha
                if path == run.TICKETS and row['security_id'] == changed_issue:
                    row['held'] = str(held)
        changed[path] = encoded(rows)
    return changed


class RightsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = run.read_pinned(ROOT)
        cls.rights, cls.evidence = run.prepare(cls.files)

    def test_exact_contract_and_strict_actions(self):
        self.assertEqual(len(self.rights), 18)
        self.assertEqual(Counter(row['model'] for row in self.rights), {'H': 6, 'B': 6, 'M': 6})
        self.assertEqual(Counter(row['action'] for row in self.rights), {'PRESERVE': 15, 'STOP': 3})
        self.assertEqual(len({tuple(row[field] for field in KEY) for row in self.rights}), 18)
        tickets = {row['model']: tuple(row[field] for field in FIELDS[:5]) for row in decoded(self.files[run.TICKETS])}
        strict = {tuple(row[field] for field in KEY): row for row in decoded(self.files[run.QUEUE]) if row['mode'] == 'STRICT'}
        for row in self.rights:
            self.assertEqual(tuple(row), FIELDS)
            self.assertTrue(all(isinstance(value, str) for value in row.values()))
            self.assertEqual(tuple(row[field] for field in FIELDS[:5]), tickets[row['model']])
            original = strict[tuple(row[field] for field in KEY)]
            for field in ('planned_date', 'amount_usd', 'action', 'account_sha256', 'queue_sha256'):
                self.assertEqual(row[field], original[field])
            self.assertEqual((row['actual_credit'], row['actual_available']), ('UNKNOWN', 'UNKNOWN'))

    def test_only_fe_blocks_before_price_and_later_rights_are_unreached(self):
        stopped = {row['model']: row for row in self.evidence if row['blocks_next_transition'] == 'YES'}
        self.assertEqual(set(stopped), set(AMOUNTS))
        for model, row in stopped.items():
            self.assertEqual((row['security_id'], row['origin']), FE)
            self.assertEqual(row['amount_usd'], AMOUNTS[model])
            self.assertEqual((row['planned_date'], row['first_decision_date'], row['first_decision_phase'], row['decision_status']),
                             ('2020-03-01', '2020-03-02', 'BEFORE_NEXT_SESSION_PRICE', 'STOP'))
            self.assertEqual(row['actual_payment_date'], 'UNKNOWN')
        self.assertEqual({r['issuer_evidence_group'] for r in stopped.values()}, {'CUSIP.337932107/2020-02-06'})
        self.assertEqual(len({r['issuer_evidence_required'] for r in stopped.values()}), 1)
        self.assertEqual(stopped['B']['account_evidence_required'], 'ACCOUNT_ZERO_RIGHT_RECONCILIATION')
        self.assertEqual(stopped['B']['availability_evidence_required'], 'RECONCILE_ZERO_CASH_EFFECT')
        for model in ('H', 'M'):
            self.assertEqual(stopped[model]['account_evidence_required'], 'ACCOUNT_EVENT_RIGHT_AND_CREDIT_DATE_TIME_AMOUNT_CURRENCY')
            self.assertEqual(stopped[model]['availability_evidence_required'], 'ACCOUNT_AVAILABLE_DATE_TIME_AMOUNT_CURRENCY')
        later = [row for row in self.evidence if row['blocks_next_transition'] == 'NO']
        self.assertEqual(len(later), 15)
        for row in later:
            self.assertEqual(row['book_reachability'], 'STOP_2020_03_02')
            self.assertEqual(row['decision_status'], 'NOT_REACHED')
            self.assertEqual(row['first_decision_date'], row['planned_date'])
            self.assertIn(row['first_decision_date'], ('2020-03-10', '2020-03-16', '2020-03-20', '2020-03-27'))

    def test_source_rows_and_complete_account_positions(self):
        accounts = {m: json.loads(self.files[p]) for m, p in run.ACCOUNTS.items()}
        missing_tickets = 0
        for row in self.evidence:
            key = tuple(row[field] for field in KEY)
            for field, mode in (('prior_ref', None), ('strict_ref', 'STRICT')):
                path, line = row[field].split('#L')
                source = decoded(self.files[path])[int(line) - 2]
                self.assertEqual(tuple(source[field] for field in KEY), key)
                if mode:
                    self.assertEqual(source['mode'], mode)
            positions = accounts[row['model']]['positions']
            self.assertEqual(row['quantity_at_signal'], str(dict(positions).get(row['security_id'], 0)))
            path, pointer = row['position_ref'].split('#')
            self.assertEqual(path, run.ACCOUNTS[row['model']])
            if row['ticket_ref'] == 'NO_MATCH':
                missing_tickets += 1
                self.assertEqual(row['position_basis'], 'ABSENT_IN_COMPLETE_ACCOUNT')
                self.assertEqual(pointer, '/positions')
            else:
                self.assertEqual(row['position_basis'], 'POSITION_ROW')
                self.assertEqual(positions[int(pointer.rsplit('/', 1)[1])][0], row['security_id'])
                path, line = row['ticket_ref'].split('#L')
                ticket = decoded(self.files[path])[int(line) - 2]
                self.assertEqual((ticket['model'], ticket['security_id']), (row['model'], row['security_id']))
                self.assertEqual(ticket['held'], row['quantity_at_signal'])
        self.assertEqual(missing_tickets, 13)

    def test_a_position_can_change_even_if_the_ticket_is_absent(self):
        for model, held, quantity_at_origin, ticket_present in (('H', 0, '175', True), ('B', 7, '0', False)):
            with self.subTest(model=model):
                raw = account_with_quantity(self.files, model, FE[0], held)
                with self.assertRaisesRegex(run.Refusal, 'STOP: account:byte_version:'):
                    run.prepare({**self.files, run.ACCOUNTS[model]: raw})
                changed = with_account_version(self.files, model, raw, FE[0], held)
                rights, evidence = run.prepare(changed)
                row = next(r for r in rights if (r['model'], r['security_id'], r['origin']) == (model, *FE))
                proof = next(r for r in evidence if (r['model'], r['security_id'], r['origin']) == (model, *FE))
                self.assertEqual((row['action'], row['amount_usd']), ('STOP', AMOUNTS[model]))
                self.assertEqual((proof['quantity_at_origin'], proof['quantity_at_signal']), (quantity_at_origin, str(held)))
                self.assertEqual(proof['ticket_ref'] != 'NO_MATCH', ticket_present)
                expected_basis = 'POSITION_ROW' if held else 'ABSENT_IN_COMPLETE_ACCOUNT'
                self.assertEqual(proof['position_basis'], expected_basis)

    def test_missing_plan_and_plan_as_payment_are_refused(self):
        changes = (
            ('planned_date', '', 'missing_plan'), ('planned_date', 'UNKNOWN', 'missing_plan'),
            ('payment_date', '2020-03-01', 'unverified_payment_or_availability'),
            ('actual_credit', '2020-03-01', 'unverified_payment_or_availability'),
            ('cash_available_date', '2020-03-01', 'unverified_payment_or_availability'),
            ('cash_available_amount', '68.25', 'unverified_payment_or_availability'),
        )
        for field, value, reason in changes:
            rows = decoded(self.files[run.PRIOR])
            fe = next(r for r in rows if (r['model'], r['security_id'], r['origin']) == ('H', *FE))
            fe[field] = value
            with self.subTest(field=field, value=value), self.assertRaisesRegex(run.Refusal, f'STOP: prior:{reason}:'):
                run.prepare({**self.files, run.PRIOR: encoded(rows)})

    def test_zero_right_cannot_disappear_or_change_stop(self):
        priors = decoded(self.files[run.PRIOR])
        queue = decoded(self.files[run.QUEUE])
        fe = next(row for row in queue if row['mode'] == 'STRICT' and (row['model'], row['security_id'], row['origin']) == ('B', *FE))
        bad = [row.copy() for row in queue]
        next(row for row in bad if row == fe)['action'] = 'PRESERVE'
        for path, rows, reason in (
            (run.QUEUE, bad, 'strict:action_or_effect'),
            (run.QUEUE, [row for row in queue if row != fe], 'rights:coverage'),
            (run.QUEUE, queue + [fe.copy()], 'strict:duplicate_key'),
            (run.PRIOR, [r for r in priors if tuple(r[field] for field in KEY) != ('B', *FE)], 'rights:coverage'),
        ):
            with self.subTest(path=path, reason=reason), self.assertRaisesRegex(run.Refusal, f'STOP: {reason}'):
                run.prepare({**self.files, path: encoded(rows)})

    def test_non_strict_rows_do_not_supply_evidence_or_money(self):
        queue = decoded(self.files[run.QUEUE])
        for row in queue:
            if row['mode'] != 'STRICT':
                row['credit_close_usd'] = '999999'
        self.assertEqual(run.prepare({**self.files, run.QUEUE: encoded(queue)}), (self.rights, self.evidence))

    def test_only_pinned_inputs_read_and_outputs_match(self):
        original = Path.read_bytes
        seen = []
        allowed = {ROOT / path for path in self.files}

        def tracked(path):
            if path.is_relative_to(ROOT):
                self.assertIn(path, allowed)
                seen.append(path)
            return original(path)

        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'out'
            with patch.object(Path, 'read_bytes', tracked):
                run.build(ROOT, out)
            self.assertCountEqual(seen, allowed)
            self.assertEqual(self.files, run.read_pinned(ROOT))
            self.assertEqual(decoded((out / 'rights.csv').read_bytes()), self.rights)
            self.assertEqual(decoded((out / 'evidence.csv').read_bytes()), self.evidence)
            versions = decoded((out / 'input_versions.csv').read_bytes())
            self.assertEqual({row['path']: row['sha256'] for row in versions},
                             {path: hashlib.sha256(raw).hexdigest() for path, raw in self.files.items()})

    def test_missing_or_changed_file_emits_no_partial_result(self):
        original = Path.read_bytes
        for path in self.files:
            for case, status in (('missing', 'UNKNOWN'), ('modified', 'STOP')):
                with self.subTest(path=path, case=case), tempfile.TemporaryDirectory() as temp:
                    def read_fixture(file):
                        if file != ROOT / path:
                            return original(file)
                        if case == 'missing':
                            raise FileNotFoundError(path)
                        return original(file) + b' '

                    out = Path(temp) / 'out'
                    with patch.object(Path, 'read_bytes', read_fixture), self.assertRaises(run.Refusal) as caught:
                        run.build(ROOT, out)
                    self.assertEqual(caught.exception.status, status)
                    self.assertIn(path, str(caught.exception))
                    self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
