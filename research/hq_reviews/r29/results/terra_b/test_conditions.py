"""Изолированные проверки привязки условий R29 Terra B к доказательствам."""

import base64
import copy
import csv
import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

import conditions
import barrier_probe
import fixtures29
import run as build


DTE = 'CUSIP.233331107'
ETR = 'CUSIP.29364G103'
MRK = 'CUSIP.58933Y105'
PFE = 'CUSIP.717081103'
T = 'CUSIP.00206R102'
VRSK = 'CUSIP.92345Y106'

# Отдельный ожидаемый перечень исходных остановок, включая разрыв базы PFE
EXPECTED = {
    ('2020-02-28', '2020-03-13', DTE, 'dividends'),
    ('2020-03-31', '2020-04-08', T, 'dividends'),
    ('2020-04-30', '2020-05-06', ETR, 'dividends'),
    ('2020-05-29', '2020-06-12', DTE, 'dividends'),
    ('2020-05-29', '2020-06-12', MRK, 'dividends'),
    ('2020-06-30', '2020-07-09', T, 'dividends'),
    ('2020-07-31', '2020-08-12', ETR, 'dividends'),
    ('2020-08-31', '2020-09-14', MRK, 'dividends'),
    ('2020-08-31', '2020-09-18', DTE, 'dividends'),
    ('2020-09-30', '2020-10-08', T, 'dividends'),
    ('2020-10-30', '2020-11-10', ETR, 'dividends'),
    ('2020-10-30', '2020-11-17', PFE, 'splits'),
    ('2020-11-30', '2020-12-14', MRK, 'dividends'),
    ('2020-11-30', '2020-12-18', DTE, 'dividends'),
}
KEY = ('model', 'signal', 'date', 'security_id', 'type', 'origin')
REQUIRED = ('path', *KEY, 'source_status', 'action', 'action_status',
            'reason', 'scope', 'queue_sha256', 'proof_sha256')


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':')).encode('utf-8')


def edit_evidence(args, edit, *, pin=True):
    """Для части проб фиксируем измененный пакет заново и проверяем его смысл."""
    changed = copy.deepcopy(args)
    document = json.loads(changed['evidence'])
    edit(document)
    changed['evidence'] = encode(document)
    if pin:
        changed['evidence_sha256'] = sha(changed['evidence'])
    return changed


def keys(rows):
    return {tuple(row[field] for field in KEY) for row in rows}


def expected_keys(signal, day):
    return {('H', s, d, sid, kind, d) for s, d, sid, kind in EXPECTED
            if (s, d) == (signal, day)}


def invoke(args):
    return conditions.resolve(ROOT, args['slot'], args['before'], args['result'],
                              args['evidence'], args['evidence_sha256'])


class ConditionsTests(unittest.TestCase):
    def case(self, signal='2020-02-28', day='2020-03-13', **kwargs):
        return fixtures29.case(ROOT, signal, day, **kwargs)

    def test_failed_build_preserves_stop_and_does_not_overwrite_existing_output(self):
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / 'new'
            with redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    build.safe_main(['run.py', str(ROOT / 'absent'), str(target)])
            failure = json.loads((target / 'STOP.json').read_bytes())
            self.assertEqual((failure['status'], failure['reason'], failure['actual_cash_available']),
                             ('STOP', 'root_does_not_match_script', 'UNKNOWN'))
            self.assertIn(sha((target / 'STOP.json').read_bytes()), (target / 'output.sha256').read_text())
            self.assertNotIn(str(ROOT), (target / 'STOP.json').read_text())
            (target / 'sentinel').write_text('unchanged')
            with redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    build.safe_main(['run.py', str(ROOT), str(target)])
            self.assertEqual((target / 'sentinel').read_text(), 'unchanged')

    def assert_denied(self, args, expected):
        try:
            rows = invoke(args)
        except conditions.ConditionError:
            return
        self.assertIsInstance(rows, list)
        self.assertTrue(rows, 'поврежденный пакет не должен исчезать как пустой результат')
        self.assertEqual(keys(rows), expected)
        self.assertEqual(len(rows), len(expected), 'ключи не должны повторяться')
        for row in rows:
            self.assertEqual(row['source_status'], 'STOP')
            self.assertIn(row['action_status'], {'STOP', 'UNKNOWN'})
            self.assertNotEqual(row['action'], 'SKIP_NEW_ACCRUAL_CONDITIONAL')
            self.assertTrue(row['reason'])

    def assert_conditional(self, rows, expected, before, path='nominal'):
        self.assertEqual(keys(rows), expected)
        self.assertEqual(len(rows), len(expected))
        for row in rows:
            self.assertTrue(all(isinstance(row.get(field), str) for field in REQUIRED))
            self.assertEqual(row['path'], path)
            self.assertEqual(row['source_status'], 'STOP')
            self.assertEqual(row['action'], 'SKIP_NEW_ACCRUAL_CONDITIONAL')
            self.assertEqual(row['action_status'], 'CONDITIONAL')
            self.assertEqual(row['scope'], 'SYNTHETIC')
            self.assertEqual(row['queue_sha256'], before)
            self.assertEqual(len(row['proof_sha256']), 64)
            self.assertTrue(row['reason'])

    def test_all_original_keys_in_ten_windows(self):
        self.assertEqual(len(EXPECTED), 14)
        self.assertEqual(len({signal for signal, _, _, _ in EXPECTED}), 10)
        observed = set()
        for signal, day in sorted({(s, d) for s, d, _, _ in EXPECTED}):
            with self.subTest(signal=signal, day=day):
                args = self.case(signal, day)
                rows = invoke(args)
                expected = expected_keys(signal, day)
                self.assertEqual(keys(rows), expected)
                self.assertEqual(len(rows), len(expected))
                observed.update((r['signal'], r['date'], r['security_id'], r['type'])
                                for r in rows)
                if day == '2020-11-17':
                    row, = rows
                    self.assertEqual((row['security_id'], row['source_status'],
                                      row['action'], row['action_status']),
                                     (PFE, 'STOP', 'STOP', 'STOP'))
                else:
                    self.assert_conditional(rows, expected, args['before'])
        self.assertEqual(observed, EXPECTED)

    def test_incorrect_session_reports_the_actual_next_source_key(self):
        args = self.case('2020-08-31', '2020-09-14')
        altered = edit_evidence(args, lambda packet: packet.update(session='2020-09-18'))
        rows = invoke(altered)
        self.assertEqual(keys(rows), expected_keys('2020-08-31', '2020-09-14'))
        self.assertTrue(all(row['action_status'] == 'STOP' and row['reason'] == 'not_the_next_session' for row in rows))

    def test_pinned_source_initialization_errors_use_public_exception(self):
        args = self.case('2020-05-29', '2020-06-12')
        original = Path.read_bytes
        for target in ('research/hq_reviews/r28/inputs/handoff.sha256',
                       'research/hq_reviews/r25/results/terra_b/final/events.csv'):
            with self.subTest(path=target):
                def altered(path):
                    payload = original(path)
                    return payload + b'\n' if path == ROOT / target else payload
                with patch.object(Path, 'read_bytes', altered):
                    with self.assertRaises(conditions.ConditionError) as caught:
                        invoke(args)
                self.assertEqual(caught.exception.reason, 'pinned_source_initialization_failed')
                self.assertIn(target, str(caught.exception))

    def test_baseline_supported_event_is_replayed_without_fake_condition(self):
        context = conditions.Context(ROOT)
        bundle, c, f = context.bundle, context.bundle.catalog, context.bundle.fixtures
        signal, day, sid = '2019-12-31', '2020-01-02', 'CUSIP.871829107'
        slot = next(s for s in context.slots if (s['path'], s['model'], s['signal']) == ('nominal', 'H', signal))
        cp, before = f.fresh(c, 'H', signal)
        pos = f.positions('H', 'SYNTHETIC', {day: {sid: 1}}, catalog=c)
        phase = f.phase('H', 'SYNTHETIC')
        pos_bytes, pos_sha = pos(day)
        phase_bytes, phase_sha = phase(day)
        result = context.producer.process_window(bundle, 'H', signal, day, cp, before, pos, phase,
                        position_pins={day: pos_sha}, phase_pins={day: phase_sha}, accept_fixed_tape=True)
        self.assertEqual(result['status'], 'CONDITIONAL')
        event, = result['events']
        term, = result['event_terms']
        self.assertEqual((event['security_id'], event['amount_usd'], term['per_share'], term['planned']),
                         (sid, '0.45', '0.45', '2020-01-24'))
        packet = dict(format=conditions.FORMAT, slot=slot, scope='SYNTHETIC', mode='BASELINE', session=day,
                      queue_sha256=before, checkpoint_b64=base64.b64encode(cp).decode('ascii'),
                      calendar_sha256=c.calendar.sha256, position_b64=base64.b64encode(pos_bytes).decode('ascii'),
                      position_pins={day: pos_sha}, phase_b64=base64.b64encode(phase_bytes).decode('ascii'),
                      phase_sha256=phase_sha, proofs=[], future_rule=None)
        evidence = conditions.encode_packet(packet)
        self.assertEqual(conditions.resolve(ROOT, slot, before, result, evidence, sha(evidence)), [])
        changed = copy.deepcopy(result)
        changed['events'][0]['amount_usd'] = '0'
        with self.assertRaises(conditions.ConditionError):
            conditions.resolve(ROOT, slot, before, changed, evidence, sha(evidence))

    def test_two_flags_and_normal_vrsk_are_atomic(self):
        signal, day = '2020-05-29', '2020-06-12'
        qty = {day: {VRSK: 3}}
        args = self.case(signal, day, quantities=qty)
        rows = invoke(args)
        self.assert_conditional(rows, expected_keys(signal, day), args['before'])
        self.assertEqual(args['result']['status'], 'CONDITIONAL')
        events = [event for event in args['result']['events']
                  if event['security_id'] == VRSK]
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]['type'], events[0]['amount_usd']),
                         ('dividend_entitlement', '0.81'))
        terms = [term for term in args['result']['event_terms']
                 if term['security_id'] == VRSK]
        self.assertEqual(len(terms), 1)
        self.assertEqual(terms[0]['planned'], '2020-06-30')

        for kwargs in ({'quantities': {day: {VRSK: 3, MRK: 1}}},
                       {'quantities': qty, 'omitted': {MRK}}):
            with self.subTest(kwargs=kwargs):
                blocked = self.case(signal, day, **kwargs)
                self.assertEqual(blocked['result']['status'], 'STOP')
                self.assertIsNone(blocked['result']['checkpoint'])
                self.assertEqual(blocked['result']['events'], [])
                self.assert_denied(blocked, expected_keys(signal, day))

    def test_existing_hq_consumer_keeps_both_source_stops(self):
        signal, day = '2020-05-29', '2020-06-12'
        args = self.case(signal, day, quantities={day: {VRSK: 3}})
        context = conditions.Context(ROOT)
        report = barrier_probe.probe(context, args, invoke(args))
        self.assertEqual((report['outcome'], report['reason'], report['blocked_keys']),
                         ('STOP', 'invalid_event_condition', 2))
        self.assertEqual((report['ordinary_amount_usd'], report['ordinary_plan'], report['actual_cash']),
                         ('0.81', '2020-06-30', 'UNKNOWN'))
        self.assertTrue(all('research/hq_reviews/' + name in context.input_versions() for name in barrier_probe.FILES))

    def test_positive_unknown_and_missing_proof_cannot_authorize(self):
        expected = expected_keys('2020-02-28', '2020-03-13')
        for value in (1, None):
            with self.subTest(quantity=value):
                args = self.case(quantities={'2020-03-13': {DTE: value}})
                self.assert_denied(args, expected)
        missing = self.case(omitted={DTE})
        self.assert_denied(missing, expected)

    def test_scope_and_outer_sha_are_enforced(self):
        args = self.case()
        expected = expected_keys('2020-02-28', '2020-03-13')
        for scope in ('ARCHIVE', 'REAL', 'UNKNOWN', ''):
            with self.subTest(scope=scope):
                self.assert_denied(edit_evidence(args, lambda x: x.update(scope=scope)), expected)
        wrong_hash = copy.deepcopy(args)
        wrong_hash['evidence_sha256'] = '0' * 64
        self.assert_denied(wrong_hash, expected)
        unpinned = edit_evidence(args, lambda x: x.update(scope='ARCHIVE'), pin=False)
        self.assert_denied(unpinned, expected)
        wrong_before = copy.deepcopy(args)
        wrong_before['before'] = '0' * 64
        self.assert_denied(wrong_before, expected)
        duplicate = copy.deepcopy(args)
        duplicate['evidence'] = duplicate['evidence'].replace(
            b'"scope":"SYNTHETIC"', b'"scope":"REAL","scope":"SYNTHETIC"', 1)
        self.assertNotEqual(duplicate['evidence'], args['evidence'])
        duplicate['evidence_sha256'] = sha(duplicate['evidence'])
        self.assert_denied(duplicate, expected)

    def test_baseline_keeps_both_source_stops_without_reading_positions(self):
        signal, day = '2020-05-29', '2020-06-12'
        args = self.case(signal, day)
        context = conditions.Context(ROOT)
        cp = base64.b64decode(json.loads(args['evidence'])['checkpoint_b64'])
        def must_not_read(_):
            self.fail('источник останавливается до чтения позиции и фазы')
        args['result'] = context.producer.process_window(
            context.bundle, 'H', signal, day, cp, args['before'], must_not_read, must_not_read,
            position_pins={}, phase_pins={}, accept_fixed_tape=True, enable_synthetic_zero=False,
            proofs={}, proof_pins={})
        def baseline(doc):
            doc.update(mode='BASELINE', position_b64='', position_pins={}, phase_b64='',
                       phase_sha256='', proofs=[], future_rule=None)
        args = edit_evidence(args, baseline)
        rows = invoke(args)
        self.assertEqual(keys(rows), expected_keys(signal, day))
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual((row['source_status'], row['action'], row['action_status']),
                             ('STOP', 'STOP', 'STOP'))
        self.assertIsNone(args['result']['checkpoint'])
        self.assertEqual(args['result']['events'], [])

    def test_full_slot_book_and_path_are_bound(self):
        args = self.case()
        expected = expected_keys('2020-02-28', '2020-03-13')
        path = ROOT / 'research/hq_reviews/r29/inputs/slots.csv'
        self.assertEqual(sha(path.read_bytes()),
                         '02b4bb1ce2a4c2d861cbd2fcb30c787b4e1897aa6e83f401de5d4636132d6fd3')
        with path.open(newline='', encoding='utf-8') as stream:
            slots = list(csv.DictReader(stream))
        for path_name, model, signal in (
            ('zero', 'H', '2020-02-28'),
            ('nominal', 'B', '2020-02-28'),
            ('nominal', 'H', '2020-03-31'),
        ):
            with self.subTest(path=path_name, model=model, signal=signal):
                changed = copy.deepcopy(args)
                changed['slot'] = next(s for s in slots if
                    (s['path'], s['model'], s['signal']) == (path_name, model, signal))
                if path_name == 'zero':
                    self.assertEqual(changed['slot']['forecast_sha256'],
                                     args['slot']['forecast_sha256'])
                    zero = self.case(path='zero')
                    self.assertEqual(zero['before'], args['before'])
                    self.assertEqual(zero['result']['checkpoint_sha256'],
                                     args['result']['checkpoint_sha256'])
                self.assert_denied(changed, expected)
        changed = copy.deepcopy(args)
        changed['slot']['sessions'] = '1'
        self.assert_denied(changed, expected)

    def test_valid_other_books_and_zero_path(self):
        signal, day = '2020-02-28', '2020-03-13'
        for path, model in (('nominal', 'B'), ('nominal', 'M'), ('zero', 'H')):
            with self.subTest(path=path, model=model):
                args = self.case(signal, day, path=path, model=model)
                expected = {(model, signal, day, DTE, 'dividends', day)}
                self.assert_conditional(invoke(args), expected, args['before'], path=path)

    def test_result_is_replayed_and_not_trusted(self):
        signal, day = '2020-05-29', '2020-06-12'
        args = self.case(signal, day, quantities={day: {VRSK: 3}})
        expected = expected_keys(signal, day)
        variants = []
        changed = copy.deepcopy(args)
        changed['result']['events'][0]['amount_usd'] = '0'
        variants.append(('event amount', changed))
        changed = copy.deepcopy(args)
        changed['result']['event_terms'][0]['planned'] = '2020-07-01'
        variants.append(('event term', changed))
        changed = copy.deepcopy(args)
        changed['result']['checkpoint'] += b' '
        variants.append(('checkpoint', changed))
        changed = copy.deepcopy(args)
        changed['result']['conditions'][0]['action'] = 'STOP'
        variants.append(('action', changed))
        changed = copy.deepcopy(args)
        changed['result']['status'] = 'STOP'
        variants.append(('status', changed))
        changed = copy.deepcopy(args)
        changed['result']['conditions'] = changed['result']['conditions'][:-1]
        variants.append(('missing key', changed))
        changed = copy.deepcopy(args)
        changed['result']['conditions'].append(copy.deepcopy(changed['result']['conditions'][0]))
        variants.append(('duplicate key', changed))
        changed = copy.deepcopy(args)
        conflict = copy.deepcopy(changed['result']['conditions'][0])
        conflict['action'] = 'STOP'
        changed['result']['conditions'].append(conflict)
        variants.append(('conflicting key', changed))
        for label, variant in variants:
            with self.subTest(change=label):
                self.assert_denied(variant, expected)

    def test_result_hash_binds_events_and_rejects_spoofed_equality(self):
        signal, day = '2020-05-29', '2020-06-12'
        args = self.case(signal, day, quantities={day: {VRSK: 3}})
        rows = invoke(args)
        self.assertEqual({row['result_sha256'] for row in rows}, {conditions.result_sha256(args['result'])})
        changed = copy.deepcopy(args['result'])
        changed['events'][0]['amount_usd'] = '0'
        self.assertNotEqual(conditions.result_sha256(changed), rows[0]['result_sha256'])
        class Forged(dict):
            def __eq__(self, _):
                return True
            def __ne__(self, _):
                return False
        forged = dict(args, result=Forged(changed))
        self.assert_denied(forged, expected_keys(signal, day))

    def test_missing_duplicate_and_conflicting_evidence_keys(self):
        signal, day = '2020-05-29', '2020-06-12'
        args = self.case(signal, day)
        expected = expected_keys(signal, day)
        def duplicate(doc):
            doc['proofs'].append(copy.deepcopy(doc['proofs'][0]))
        def conflict(doc):
            item = copy.deepcopy(doc['proofs'][0])
            item['planned_date'] = '2020-01-02'
            doc['proofs'].append(item)
        for label, edit in (
            ('missing', lambda d: d['proofs'].pop()),
            ('duplicate', duplicate),
            ('conflict', conflict),
        ):
            with self.subTest(change=label):
                self.assert_denied(edit_evidence(args, edit), expected)

    def test_same_day_error_is_attributed_to_its_own_security(self):
        signal, day = '2020-05-29', '2020-06-12'
        args = self.case(signal, day)
        def mrk_item(doc):
            return next(item for item in doc['proofs'] if item['key'][3] == MRK)
        def wrong_plan(doc):
            mrk_item(doc)['planned_date'] = '2020-07-08'
        def wrong_hash(doc):
            mrk_item(doc)['r28_evidence_sha256'] = '0' * 64
        def duplicate(doc):
            doc['proofs'].append(copy.deepcopy(mrk_item(doc)))
        for edit, reason in ((wrong_plan, 'candidate_plan_or_date_domain_mismatch'),
                             (wrong_hash, 'r28_proof_hash_mismatch'), (duplicate, 'duplicate_condition_key')):
            with self.subTest(reason=reason):
                rows = invoke(edit_evidence(args, edit))
                by_sid = {row['security_id']: row for row in rows}
                self.assertEqual(set(by_sid), {DTE, MRK})
                self.assertEqual(by_sid[MRK]['reason'], reason)
                self.assertEqual(by_sid[DTE]['reason'], 'day_stopped_due_to_other_condition')
                self.assertTrue(all(row['action_status'] == 'STOP' for row in rows))

    def test_same_day_result_condition_error_is_attributed(self):
        signal, day = '2020-05-29', '2020-06-12'
        original = self.case(signal, day)
        for variant in ('changed', 'missing', 'duplicate'):
            with self.subTest(variant=variant):
                args = copy.deepcopy(original)
                records = args['result']['conditions']
                index = next(i for i, row in enumerate(records) if row['security_id'] == MRK)
                if variant == 'changed':
                    records[index]['action'] = 'STOP'
                elif variant == 'missing':
                    records.pop(index)
                else:
                    records.append(copy.deepcopy(records[index]))
                by_sid = {row['security_id']: row for row in invoke(args)}
                self.assertEqual(by_sid[MRK]['reason'], 'r28_result_condition_mismatch')
                self.assertEqual(by_sid[DTE]['reason'], 'day_stopped_due_to_other_condition')
                self.assertTrue(all(row['action_status'] == 'STOP' for row in by_sid.values()))

    def test_multiple_same_day_proof_errors_are_all_preserved(self):
        args = self.case('2020-05-29', '2020-06-12')
        for reverse in (False, True):
            def damage(packet):
                dte = next(item for item in packet['proofs'] if item['key'][3] == DTE)
                mrk = next(item for item in packet['proofs'] if item['key'][3] == MRK)
                dte['r28_evidence_sha256'] = '0' * 64
                mrk['planned_date'] = '2020-07-08'
                if reverse:
                    packet['proofs'].reverse()
            with self.subTest(reverse=reverse):
                by_sid = {row['security_id']: row for row in invoke(edit_evidence(args, damage))}
                self.assertEqual(by_sid[DTE]['reason'], 'r28_proof_hash_mismatch')
                self.assertEqual(by_sid[MRK]['reason'], 'candidate_plan_or_date_domain_mismatch')
                self.assertTrue(all(row['action_status'] == 'STOP' for row in by_sid.values()))

    def test_payload_semantics_are_checked_even_after_repinning(self):
        args = self.case()
        expected = expected_keys('2020-02-28', '2020-03-13')
        def change_position(doc):
            pos = json.loads(base64.b64decode(doc['position_b64']))
            pos['positions'][DTE]['quantity'] = 1
            payload = encode(pos)
            doc['position_b64'] = base64.b64encode(payload).decode('ascii')
            doc['position_pins'][doc['session']] = sha(payload)
        def change_checkpoint(doc):
            payload = base64.b64decode(doc['checkpoint_b64']) + b' '
            doc['checkpoint_b64'] = base64.b64encode(payload).decode('ascii')
        def change_inner_proof(doc):
            proof = doc['proofs'][0]
            payload = base64.b64decode(proof['r28_evidence_b64']) + b' '
            proof['r28_evidence_b64'] = base64.b64encode(payload).decode('ascii')
        def change_phase(doc):
            payload = base64.b64decode(doc['phase_b64']) + b' '
            doc['phase_b64'] = base64.b64encode(payload).decode('ascii')
        for label, edit in (
            ('calendar', lambda d: d.update(calendar_sha256='0' * 64)),
            ('position', change_position),
            ('checkpoint', change_checkpoint),
            ('phase', change_phase),
            ('inner proof', change_inner_proof),
            ('plan', lambda d: d['proofs'][0].update(planned_date='2020-01-02')),
            ('amount', lambda d: d['proofs'][0].update(candidate_amount_usd='999')),
            ('unit', lambda d: d['proofs'][0].update(unit='EUR')),
        ):
            with self.subTest(change=label):
                self.assert_denied(edit_evidence(args, edit), expected)

    def test_old_open_right_is_preserved_and_accounted_for(self):
        context = conditions.Context(ROOT)
        signal, day = '2020-02-28', '2020-03-13'
        for due in ('2020-03-13', '2020-03-16'):
            with self.subTest(due=due):
                previous = context.bundle.fixtures.synthetic_right(
                    context.bundle.catalog, signal, '2020-03-02', '2020-03-12',
                    DTE, '0.5', due, 1)
                before, = json.loads(previous['checkpoint'])['ledger_state']['rights']
                args = self.case(signal, day, checkpoint=previous['checkpoint'])
                self.assert_conditional(invoke(args), expected_keys(signal, day), args['before'])
                result = args['result']
                self.assertEqual(result['status'], 'CONDITIONAL')
                after, = json.loads(result['checkpoint'])['ledger_state']['rights']
                for field in ('model', 'security_id', 'origin', 'per_share_usd', 'amount_usd',
                              'quantity_before', 'scheduled_date', 'source_signature', 'cash_available'):
                    self.assertEqual(after[field], before[field])
                self.assertEqual(after['cash_available'], 'UNKNOWN')
                if due == day:
                    self.assertEqual((after['status'], after['paid_date']), ('PAID_CONDITIONAL', day))
                    payment, = result['events']
                    self.assertEqual((payment['type'], payment['origin'], payment['amount_usd']),
                                     ('dividend_payment', '2020-03-02', '0.5'))
                    self.assertEqual(result['event_terms'][0]['planned'], due)
                    altered = copy.deepcopy(args)
                    altered['result']['events'] = []
                    self.assert_denied(altered, expected_keys(signal, day))
                else:
                    self.assertEqual(after, before)
                    self.assertEqual(result['events'], [])

    def test_pfe_zero_cash_does_not_resolve_basis(self):
        context = conditions.Context(ROOT)
        signal, day = '2020-10-30', '2020-11-17'
        for quantity in (0, 1):
            with self.subTest(quantity=quantity):
                previous = context.bundle.fixtures.synthetic_right(
                    context.bundle.catalog, signal, '2020-11-05', '2020-11-16',
                    PFE, '0.38', '2020-12-01', quantity)
                right, = json.loads(previous['checkpoint'])['ledger_state']['rights']
                self.assertEqual((right['status'], right['quantity_before'], right['scheduled_date']),
                                 ('OPEN', quantity, '2020-12-01'))
                if quantity == 0:
                    self.assertEqual(right['amount_usd'], '0')
                args = self.case(signal, day, checkpoint=previous['checkpoint'])
                rows = invoke(args)
                self.assertEqual(keys(rows), expected_keys(signal, day))
                row, = rows
                self.assertEqual((row['security_id'], row['source_status'], row['action'],
                                  row['action_status']), (PFE, 'STOP', 'STOP', 'STOP'))
                self.assertIsNone(args['result']['checkpoint'])
                self.assertEqual(args['result']['events'], [])

    def test_t_future_position_needs_a_prior_known_rule(self):
        signal, day = '2020-09-30', '2020-10-08'
        expected = expected_keys(signal, day)
        good = self.case(signal, day, rule_kind='KNOWN_RULE')
        self.assert_conditional(invoke(good), expected, good['before'])
        for kind in ('NONE', 'FUTURE_OBSERVATION'):
            with self.subTest(rule_kind=kind):
                self.assert_denied(self.case(signal, day, rule_kind=kind), expected)
        for label, edit in (
            ('missing alternative', lambda d: d['proofs'][0].update(possible_dates=[day])),
            ('rule known late', lambda d: d['future_rule'].update(known_at='2020-10-09')),
            ('rule stops early', lambda d: d['future_rule'].update(through=day)),
            ('incomplete rule', lambda d: d['future_rule'].update(complete=False)),
            ('changed inventory', lambda d: d['future_rule'].update(inventory_sha256='0' * 64)),
            ('changed alternative pin', lambda d: d['position_pins'].update({'2020-10-09': '0' * 64})),
            ('rule allows changes', lambda d: d['future_rule'].update(position_changes=[{'date': day}])),
            ('omitted security', lambda d: d['future_rule'].update(security_ids=[])),
            ('wrong path', lambda d: d['future_rule'].update(path='zero')),
        ):
            with self.subTest(change=label):
                self.assert_denied(edit_evidence(good, edit), expected)


if __name__ == '__main__':
    unittest.main(verbosity=2)
