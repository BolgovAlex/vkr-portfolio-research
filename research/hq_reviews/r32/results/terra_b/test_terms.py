"""Изолированные проверки посессионного поставщика условий R32"""

import ast
import copy
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import terms
import run as build


PFE = 'CUSIP.717081103'
VRSK = 'CUSIP.92345Y106'
DTE = 'CUSIP.233331107'
MRK = 'CUSIP.58933Y105'
T = 'CUSIP.00206R102'
GIS = 'CUSIP.370334104'
VZ = 'CUSIP.92343V104'
ED = 'CUSIP.209115104'
MANIFEST_SHA = '42409eeb182286f75e16ae873ee6438e0e73b10e2b0fb550a5f613c44accf45c'
PFE_SOURCE_SHA = '1f448390b200e5edeab44d527ea5b5872da79f85ccc7372dacb47d8c31f17709'
PACK_PATH = ROOT / 'research/hq_reviews/r31/results/sol_2/source.py'
PACK_SHA = '3618a43f17adca0fcb0715bc34cddd3706e4bc151e4af1d2c47048eb46666e39'
FIXTURES_PATH = ROOT / 'research/hq_reviews/r29/results/terra_b/fixtures29.py'
FIXTURES_SHA = '01fc11c2fab454008f619140bcd314a85e80832ac050d33cd80cf6c212f3cb1f'
WINDOW_PATH = ROOT / 'research/hq_reviews/r27/results/terra_b/window.py'
WINDOW_SHA = '4e5892bdef8792f5557b9fe30da7bfe7624da1d1f740838a708b1da1541692fe'


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def pinned_pack():
    raw = PACK_PATH.read_bytes()
    if (sha(raw) != PACK_SHA or sha(FIXTURES_PATH.read_bytes()) != FIXTURES_SHA
            or sha(WINDOW_PATH.read_bytes()) != WINDOW_SHA):
        raise AssertionError('исходные модули теста не совпали с закрепленной ревизией')
    tree = ast.parse(raw.decode('utf-8'), filename=str(PACK_PATH))
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'pack']
    if len(functions) != 1:
        raise AssertionError('функция pack отсутствует или повторяется')
    scope = {'encode': encode}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(PACK_PATH), 'exec'), scope)
    return scope['pack']


pack = pinned_pack()
from research.hq_reviews.r27.results.terra_b.window import Stop, base_gate
from research.hq_reviews.r29.results.terra_b import fixtures29


def csv_rows(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream))


def independent_expected(signal, date, events):
    accepted, blocked = [], []
    for row in events:
        try:
            base_gate(row)
        except Stop:
            blocked.append((row['security_id'], row['event_type']))
        else:
            accepted.append(dict(security_id=row['security_id'], origin=date, known_on=date,
                                 planned=row['scheduled_date'], per_share=row['cash_per_share_usd']))
    return pack(signal, date, sorted(accepted, key=lambda row: row['security_id'])), blocked


class TermsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest_path = ROOT / 'research/hq_reviews/r32/source_days.csv'
        if sha(manifest_path.read_bytes()) != MANIFEST_SHA:
            raise AssertionError('опись дней не совпала с исходной ревизией')
        manifest = csv_rows(manifest_path)
        prepared = build.prepare_inputs(build.Pins(ROOT))
        if [dict(item, records=str(item['records'])) for item, _ in prepared] != manifest:
            raise AssertionError('подготовка дней не совпала с закрепленной описью')
        cls.days = {(row['signal'], row['date']): (row, payload) for row, payload in prepared}
        if len(cls.days) != len(prepared):
            raise AssertionError('повтор даты в описи')
        schedule = csv_rows(ROOT / 'research/hq_reviews/r29/inputs/slots.csv')
        cls.slots = {(row['path'], row['model'], row['signal']): row for row in schedule}

    def inputs(self, signal, date, *, path='nominal', model='H'):
        row, data = self.days[(signal, date)]
        return dict(slot=copy.deepcopy(self.slots[(path, model, signal)]), date=date,
                    source_day=data, source_sha256=row['source_sha256'])

    def stopped(self, arguments):
        with self.assertRaises(terms.TermsStop) as caught:
            terms.provide(**arguments)
        error = caught.exception
        self.assertEqual(error.status, 'STOP')
        self.assertIsInstance(error.reason, str)
        self.assertTrue(error.reason)
        self.assertIsInstance(error.key, dict)
        self.assertEqual(error.key.get('date'), arguments['date'])
        for field in ('path', 'model', 'signal'):
            value = arguments['slot'].get(field, 'UNKNOWN')
            self.assertEqual(error.key.get(field), value if isinstance(value, str) else 'UNKNOWN')
        self.assertEqual(error.last_closed_date, 'UNKNOWN')
        return error

    def test_all_35_days_match_independent_r31_format_and_r27_gate(self):
        records = allowed = blocked_count = empty = 0
        for (signal, date), (row, data) in sorted(self.days.items()):
            with self.subTest(signal=signal, date=date):
                document = json.loads(data)
                self.assertEqual((document['signal'], document['date']), (signal, date))
                self.assertEqual(len(document['events']), int(row['records']))
                self.assertEqual(sha(data), row['source_sha256'])
                expected, blocked = independent_expected(signal, date, document['events'])
                actual = terms.provide(**self.inputs(signal, date))
                self.assertEqual(set(actual), {'terms', 'blocked'})
                self.assertIs(type(actual['terms']), bytes)
                self.assertEqual(actual, dict(terms=expected, blocked=blocked))
                self.assertTrue(all(isinstance(key, tuple) and len(key) == 2 for key in actual['blocked']))
                out = json.loads(actual['terms'])
                self.assertEqual((out['scope'], out['authorization'], out['complete']),
                                 ('SOURCE', 'NOT_GRANTED', True))
                records += len(document['events'])
                allowed += len(out['terms'])
                blocked_count += len(actual['blocked'])
                empty += not document['events']
        self.assertEqual((len(self.days), records, allowed, blocked_count, empty), (35, 33, 19, 14, 17))
        self.assertEqual(sum(r['example'] == 'SHORT' for r, _ in self.days.values()), 22)
        self.assertEqual(sum(r['example'] == 'EVENT_ONLY' for r, _ in self.days.values()), 13)

    def test_june_allowed_right_and_two_original_blocks(self):
        output = terms.provide(**self.inputs('2020-05-29', '2020-06-12'))
        self.assertEqual(output['blocked'], [(DTE, 'dividends'), (MRK, 'dividends')])
        actual = json.loads(output['terms'])['terms']
        self.assertEqual(actual, [dict(security_id=VRSK, origin='2020-06-12', known_on='2020-06-12',
                                      planned='2020-06-30', per_share='0.27')])

    def test_t_ambiguous_date_is_blocked_and_alternative_absence_is_not_empty(self):
        args = self.inputs('2020-09-30', '2020-10-08')
        output = terms.provide(**args)
        self.assertEqual(output['blocked'], [(T, 'dividends')])
        actual = {row['security_id']: row for row in json.loads(output['terms'])['terms']}
        self.assertEqual(set(actual), {GIS, VZ})
        self.assertEqual((actual[GIS]['per_share'], actual[VZ]['per_share']), ('0.51', '0.6275'))
        self.assertEqual((actual[GIS]['planned'], actual[VZ]['planned']), ('2020-11-02', '2020-11-02'))
        self.assertNotIn(('2020-09-30', '2020-10-09'), self.days)
        args['date'] = '2020-10-09'
        args['source_day'] = b''
        args['source_sha256'] = ''
        error = self.stopped(args)
        self.assertEqual(error.reason, 'source_day_not_in_manifest')

    def test_pfe_basis_stays_blocked_and_old_right_is_not_touched(self):
        pfe_terms = ROOT / 'research/hq_reviews/r31/results/terra_b/output/dependencies.csv'
        self.assertEqual(sha(pfe_terms.read_bytes()), PFE_SOURCE_SHA)
        ref = [row for row in csv_rows(pfe_terms) if row['security_id'] == PFE and row['date'] == '2020-11-17']
        self.assertEqual(len(ref), 1)
        self.assertEqual((ref[0]['old_right_origin'], ref[0]['old_right_per_prior_share'], ref[0]['old_right_planned']),
                         ('2020-11-05', '0.38', '2020-12-01'))
        ctx = fixtures29._context(ROOT)
        made = ctx.bundle.fixtures.synthetic_right(ctx.bundle.catalog, '2020-10-30', '2020-11-05',
                                                    '2020-11-16', PFE, '0.38', '2020-12-01', 2)
        queue = made['checkpoint']
        before = sha(queue)
        output = terms.provide(**self.inputs('2020-10-30', '2020-11-17'))
        self.assertEqual(output['blocked'], [(PFE, 'splits')])
        actual = json.loads(output['terms'])['terms']
        self.assertEqual(actual, [dict(security_id=ED, origin='2020-11-17', known_on='2020-11-17',
                                      planned='2020-12-15', per_share='0.765')])
        self.assertEqual(sha(queue), before)
        rights = json.loads(queue)['ledger_state']['rights']
        old = [row for row in rights if row['security_id'] == PFE and row['origin'] == '2020-11-05']
        self.assertEqual(len(old), 1)
        self.assertEqual((old[0]['status'], old[0]['amount_usd'], old[0]['scheduled_date']),
                         ('OPEN', '0.76', '2020-12-01'))
        self.assertNotIn(('2020-10-30', '2020-11-05'), self.days)

    def test_valid_empty_day_differs_from_missing_or_empty_bytes(self):
        args = self.inputs('2019-12-31', '2020-01-03')
        out = terms.provide(**args)
        self.assertEqual(out['blocked'], [])
        self.assertEqual(json.loads(out['terms'])['terms'], [])
        args['source_day'] = b''
        self.stopped(args)
        args['source_sha256'] = sha(b'')
        self.stopped(args)

    def test_valid_slot_for_other_model_or_path_uses_same_day_input(self):
        first = terms.provide(**self.inputs('2020-05-29', '2020-06-12'))
        for path, model in (('nominal', 'B'), ('nominal', 'M'), ('zero', 'H')):
            with self.subTest(path=path, model=model):
                self.assertEqual(terms.provide(**self.inputs('2020-05-29', '2020-06-12', path=path, model=model)), first)

    def test_full_slot_and_external_hash_cannot_be_substituted(self):
        original = self.inputs('2020-05-29', '2020-06-12')
        for field, value in (('path', 'zero'), ('model', 'M'), ('authorization', 'GRANTED'), ('slot', '999')):
            with self.subTest(field=field):
                changed = copy.deepcopy(original)
                changed['slot'][field] = value
                self.stopped(changed)
        for bad in (None, '', '0' * 64, original['source_sha256'].upper(), sha(original['source_day'] + b' ')):
            with self.subTest(hash=bad):
                changed = copy.deepcopy(original)
                changed['source_sha256'] = bad
                self.stopped(changed)

    def test_metadata_tampering_is_rejected_before_provider_is_loaded(self):
        read_bytes = Path.read_bytes
        for target in ('source_days.csv', 'slots.csv'):
            with self.subTest(target=target):
                def altered(path):
                    raw = read_bytes(path)
                    return raw + b' ' if path.name == target else raw
                with patch.object(Path, 'read_bytes', altered):
                    with self.assertRaises(terms.TermsStop) as caught:
                        terms._load_metadata()
                self.assertEqual(caught.exception.reason, 'pinned_metadata_hash_mismatch')

    def test_rehashed_omissions_duplicates_or_changed_terms_are_rejected(self):
        args = self.inputs('2020-05-29', '2020-06-12')
        original = json.loads(args['source_day'])
        mutations = []
        missing = copy.deepcopy(original)
        missing['events'].pop()
        mutations.append(missing)
        duplicate = copy.deepcopy(original)
        duplicate['events'].append(copy.deepcopy(duplicate['events'][-1]))
        mutations.append(duplicate)
        rate = copy.deepcopy(original)
        next(row for row in rate['events'] if row['security_id'] == VRSK)['cash_per_share_usd'] = '0.28'
        mutations.append(rate)
        planned = copy.deepcopy(original)
        next(row for row in planned['events'] if row['security_id'] == VRSK)['scheduled_date'] = '2020-07-01'
        mutations.append(planned)
        wrong_day = copy.deepcopy(original)
        wrong_day['date'] = '2020-06-11'
        mutations.append(wrong_day)
        wrong_row_day = copy.deepcopy(original)
        wrong_row_day['events'][0]['date'] = '2020-06-11'
        mutations.append(wrong_row_day)
        reversed_rows = copy.deepcopy(original)
        reversed_rows['events'].reverse()
        mutations.append(reversed_rows)
        for changed in mutations:
            with self.subTest(payload=changed):
                altered = dict(args, source_day=encode(changed))
                altered['source_sha256'] = sha(altered['source_day'])
                self.stopped(altered)

    def test_malformed_or_noncanonical_document_is_not_accepted(self):
        args = self.inputs('2019-12-31', '2020-01-03')
        variants = [args['source_day'] + b' ', b'', b'not-json',
                    b'{"date":"2020-01-03","date":"2020-01-03","events":[],"signal":"2019-12-31"}']
        for raw in variants:
            with self.subTest(raw=raw):
                self.stopped(dict(args, source_day=raw, source_sha256=sha(raw)))

    def test_artificial_independent_pin_still_requires_valid_unambiguous_day(self):
        args = self.inputs('2020-05-29', '2020-06-12')
        original = json.loads(args['source_day'])
        altered = []
        wrong_document_date = copy.deepcopy(original)
        wrong_document_date['date'] = '2020-06-11'
        altered.append(('document_date', wrong_document_date, 3))
        wrong_row_date = copy.deepcopy(original)
        wrong_row_date['events'][0]['date'] = '2020-06-11'
        altered.append(('row_date', wrong_row_date, 3))
        incomplete = copy.deepcopy(original)
        incomplete['events'].pop()
        altered.append(('incomplete', incomplete, 3))
        duplicated = copy.deepcopy(original)
        duplicated['events'].append(copy.deepcopy(duplicated['events'][-1]))
        altered.append(('duplicated', duplicated, 4))
        reversed_rows = copy.deepcopy(original)
        reversed_rows['events'].reverse()
        altered.append(('reordered', reversed_rows, 3))
        bad_flags = copy.deepcopy(original)
        bad_flags['events'][0]['cash_failure'] = False
        altered.append(('not_string_flag', bad_flags, 3))
        missing_field = copy.deepcopy(original)
        missing_field['events'][0].pop('cash_failure')
        altered.append(('missing_field', missing_field, 3))
        extra_field = copy.deepcopy(original)
        extra_field['events'][0]['extra'] = 'unexpected'
        altered.append(('extra_field', extra_field, 3))
        bad_rate = copy.deepcopy(original)
        next(row for row in bad_rate['events'] if row['security_id'] == VRSK)['cash_per_share_usd'] = '0.28'
        altered.append(('disputed_rate', bad_rate, 3))
        nan_rate = copy.deepcopy(original)
        next(row for row in nan_rate['events'] if row['security_id'] == VRSK).update(
            cash_per_share_usd='NaN', source_cash_usd='NaN')
        altered.append(('invalid_rate', nan_rate, 3))
        bad_plan = copy.deepcopy(original)
        next(row for row in bad_plan['events'] if row['security_id'] == VRSK)['scheduled_date'] = '2020-06-11'
        altered.append(('plan_before_right', bad_plan, 3))
        bad_source = copy.deepcopy(original)
        next(row for row in bad_source['events'] if row['security_id'] == VRSK)['source_status'] = 'UNKNOWN'
        altered.append(('source_status', bad_source, 3))
        for label, payload, record_count in altered:
            with self.subTest(case=label):
                raw = encode(payload)
                metadata = dict(terms._DAYS)
                metadata[('2020-05-29', '2020-06-12')] = (record_count, sha(raw), 'EVENT_ONLY')
                with patch.object(terms, '_DAYS', metadata):
                    self.stopped(dict(args, source_day=raw, source_sha256=sha(raw)))
        raw = b'{"date":"2020-06-12","date":"2020-06-12","events":[],"signal":"2020-05-29"}'
        metadata = dict(terms._DAYS)
        metadata[('2020-05-29', '2020-06-12')] = (0, sha(raw), 'EVENT_ONLY')
        with patch.object(terms, '_DAYS', metadata):
            self.stopped(dict(args, source_day=raw, source_sha256=sha(raw)))

    def test_artificial_independent_pin_never_promotes_a_stopped_event(self):
        args = self.inputs('2020-05-29', '2020-06-12')
        original = json.loads(args['source_day'])
        for field, value in (('event_type', 'splits'), ('basis_failure', 'True'),
                             ('cash_failure', 'True'), ('usability', 'STOP'), ('usability', 'UNKNOWN')):
            with self.subTest(field=field, value=value):
                document = copy.deepcopy(original)
                row = next(row for row in document['events'] if row['security_id'] == VRSK)
                row[field] = value
                raw = encode(document)
                metadata = dict(terms._DAYS)
                metadata[('2020-05-29', '2020-06-12')] = (3, sha(raw), 'EVENT_ONLY')
                with patch.object(terms, '_DAYS', metadata):
                    result = terms.provide(**dict(args, source_day=raw, source_sha256=sha(raw)))
                self.assertEqual(result['blocked'], [(DTE, 'dividends'), (MRK, 'dividends'), (VRSK, row['event_type'])])
                self.assertEqual(json.loads(result['terms'])['terms'], [])

    def test_removed_future_day_files_are_not_read_by_provider(self):
        cutoff = '2020-01-09'
        with tempfile.TemporaryDirectory(prefix='r32-terra-b-day-test-') as name:
            directory = Path(name)
            paths = {}
            for (signal, date), (_, data) in self.days.items():
                target = directory / (signal + '_' + date + '.json')
                target.write_bytes(data)
                paths[(signal, date)] = target
            future = [path for (_, date), path in paths.items() if date > cutoff]
            for path in future:
                path.unlink()
            self.assertTrue(future)
            self.assertTrue(all(not path.exists() for path in future))
            signal = '2019-12-31'
            current = paths[(signal, cutoff)].read_bytes()
            row, _ = self.days[(signal, cutoff)]
            args = dict(slot=copy.deepcopy(self.slots[('nominal', 'H', signal)]), date=cutoff,
                        source_day=current, source_sha256=row['source_sha256'])
            with (patch('builtins.open', side_effect=AssertionError('чтение файла внутри provide')),
                  patch.object(Path, 'read_bytes', side_effect=AssertionError('чтение файла внутри provide')),
                  patch.object(os, 'open', side_effect=AssertionError('чтение файла внутри provide'))):
                out = terms.provide(**args)
            expected, blocked = independent_expected(signal, cutoff, json.loads(current)['events'])
            self.assertEqual(out, dict(terms=expected, blocked=blocked))


if __name__ == '__main__':
    unittest.main()
