"""Изолированные проверки посессионного поставщика Terra B R33"""

import ast
import builtins
import copy
import csv
import hashlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import terms


MANIFEST = 'research/hq_reviews/r33/inputs/february.csv'
MANIFEST_SHA = '78b4089328dd588e8ed597973db359abcb3c45b0c84fd6e9f9cfb67acc190351'
KIT = 'research/hq_reviews/r33/inputs/kit.csv'
KIT_SHA = 'ec7dc4e46cfd475c53e375b1c78c736aaf08ec10228536f06d964bd34dce9dc6'
SLOTS = 'research/hq_reviews/r29/inputs/slots.csv'
SLOTS_SHA = '02b4bb1ce2a4c2d861cbd2fcb30c787b4e1897aa6e83f401de5d4636132d6fd3'
FEBRUARY = 'research/hq_reviews/r33/february.py'
FEBRUARY_SHA = '038391590bcfaa9adcf8b75e80ab5521c4259c55afca49c1fde9dc3a859a5192'
PACK_PATH = 'research/hq_reviews/r31/results/sol_2/source.py'
PACK_SHA = '3618a43f17adca0fcb0715bc34cddd3706e4bc151e4af1d2c47048eb46666e39'
WINDOW_PATH = 'research/hq_reviews/r27/results/terra_b/window.py'
WINDOW_SHA = '4e5892bdef8792f5557b9fe30da7bfe7624da1d1f740838a708b1da1541692fe'
SIGNAL = '2020-01-31'
COST = 'CUSIP.22160K105'
FE = 'CUSIP.337932107'
LMT = 'CUSIP.539830109'


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def read_pinned(path, pin):
    raw = (ROOT / path).read_bytes()
    if sha(raw) != pin:
        raise AssertionError('исходный файл не совпал с закрепленной ревизией: ' + path)
    return raw


def csv_data(raw):
    with io.StringIO(raw.decode('utf-8'), newline='') as stream:
        return list(csv.DictReader(stream, strict=True))


def pinned_pack():
    raw = read_pinned(PACK_PATH, PACK_SHA)
    read_pinned(WINDOW_PATH, WINDOW_SHA)
    tree = ast.parse(raw.decode('utf-8'), filename=PACK_PATH)
    matches = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'pack']
    if len(matches) != 1:
        raise AssertionError('функция pack отсутствует или повторяется')
    scope = {'encode': encode}
    exec(compile(ast.Module(body=matches, type_ignores=[]), PACK_PATH, 'exec'), scope)
    return scope['pack']


pack = pinned_pack()
from research.hq_reviews.r27.results.terra_b.window import Stop, base_gate


def prepare_documents():
    """Выполнить закрепленный documents с изолированными техническими импортами"""
    raw = read_pinned(FEBRUARY, FEBRUARY_SHA)
    kit = {row['path']: row['sha256'] for row in csv_data(read_pinned(KIT, KIT_SHA))}

    def rows(name):
        path = Path(name)
        if path.is_absolute():
            path = path.resolve().relative_to(ROOT)
        value = str(path)
        if value == KIT:
            return csv_data(read_pinned(KIT, KIT_SHA))
        if value not in kit:
            raise AssertionError('нет закрепленного входа: ' + value)
        return csv_data(read_pinned(value, kit[value]))

    def index(records, fields):
        result = {}
        for item in records:
            key = tuple(item[field] for field in fields)
            if key in result:
                raise AssertionError('повторный исходный ключ')
            result[key] = item
        return result

    def require(value, *details):
        if not value:
            raise AssertionError(str(details))

    def no_emit(*args):
        raise AssertionError('запись общего файла запрещена')

    helpers = types.SimpleNamespace(rows=rows, emit=no_emit, digest=sha, require=require, index=index)
    contract = types.SimpleNamespace(encode=encode)
    bridge = types.SimpleNamespace(Snapshots=object, SnapshotPin=object)
    real_import = builtins.__import__

    def exact_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 0 and name == 'research.hq_reviews.r31.chain':
            return helpers
        if level == 0 and name == 'research.hq_reviews.r31.results.astra.contract':
            return contract
        if level == 0 and name == 'research.hq_reviews.r30.results.sol_2.bridge':
            return bridge
        return real_import(name, globals, locals, fromlist, level)

    module = types.ModuleType('r33_confined_february_test')
    module.__file__ = str(ROOT / FEBRUARY)
    module.__dict__['__builtins__'] = dict(vars(builtins), __import__=exact_import)
    previous_path = sys.path[:]
    try:
        exec(compile(raw, FEBRUARY, 'exec'), module.__dict__)
        return list(module.documents())
    finally:
        sys.path[:] = previous_path


def expected_day(signal, day, events):
    accepted, blocked = [], []
    for row in events:
        try:
            base_gate(row)
        except Stop:
            blocked.append((row['security_id'], row['event_type']))
        else:
            accepted.append(dict(security_id=row['security_id'], origin=day, known_on=day,
                                 planned=row['scheduled_date'], per_share=row['cash_per_share_usd']))
    return {'terms': pack(signal, day, sorted(accepted, key=lambda row: row['security_id'])), 'blocked': blocked}


class TermsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest = csv_data(read_pinned(MANIFEST, MANIFEST_SHA))
        prepared = prepare_documents()
        cls.days = {}
        by_date = {row['date']: row for row in manifest}
        if len(by_date) != 19 or len(prepared) != 19:
            raise AssertionError('неполная или повторная февральская опись')
        for day, source, marks in prepared:
            record = by_date[day]
            if (sha(source) != record['source_sha256'] or sha(marks) != record['prices_sha256']
                    or len(json.loads(source)['events']) != int(record['source_records'])):
                raise AssertionError('документ не совпал с независимой описью')
            cls.days[day] = (record, source)
        schedule = csv_data(read_pinned(SLOTS, SLOTS_SHA))
        cls.slots = {row['model']: row for row in schedule
                     if row['path'] == 'nominal' and row['signal'] == SIGNAL}
        if set(cls.slots) != {'H', 'B', 'M'} or {row['slot'] for row in cls.slots.values()} != {'4', '5', '6'}:
            raise AssertionError('неверные слоты трех книг')
        cls.schedule = schedule

    def arguments(self, day, model='H'):
        record, raw = self.days[day]
        return dict(slot=copy.deepcopy(self.slots[model]), date=day, source_day=raw,
                    source_sha256=record['source_sha256'])

    def stopped(self, arguments):
        with self.assertRaises(terms.TermsStop) as caught:
            terms.provide(**arguments)
        error = caught.exception
        self.assertEqual(error.status, 'STOP')
        self.assertEqual(error.last_closed_date, 'UNKNOWN')
        self.assertEqual(error.key.get('date'), arguments['date'])
        self.assertTrue(error.reason)
        return error

    def test_all_19_days_match_pinned_r27_gate_and_r31_pack(self):
        total, zero_after_open = 0, 0
        for day, (record, raw) in sorted(self.days.items()):
            document = json.loads(raw)
            self.assertEqual((document['signal'], document['date']), (SIGNAL, day))
            expected = expected_day(SIGNAL, day, document['events'])
            for model in 'HBM':
                with self.subTest(day=day, model=model):
                    actual = terms.provide(**self.arguments(day, model))
                    self.assertEqual(set(actual), {'terms', 'blocked'})
                    self.assertIs(type(actual['terms']), bytes)
                    self.assertEqual(actual, expected)
                    packet = json.loads(actual['terms'])
                    self.assertEqual((packet['authorization'], packet['scope'], packet['complete']),
                                     ('NOT_GRANTED', 'SOURCE', True))
                    self.assertEqual(actual['blocked'], [])
            total += len(document['events'])
            if record['role'] == 'FIXED_HOLDINGS' and not document['events']:
                zero_after_open += 1
        self.assertEqual((len(self.days), total, zero_after_open), (19, 7, 12))
        self.assertEqual(sum(r['role'] == 'OPENING_ONLY' for r, _ in self.days.values()), 1)

    def test_opening_is_pinned_empty_input_not_a_new_transition(self):
        record, _ = self.days['2020-02-03']
        self.assertEqual(record['role'], 'OPENING_ONLY')
        packet = terms.provide(**self.arguments('2020-02-03'))
        self.assertEqual(packet['blocked'], [])
        self.assertEqual(json.loads(packet['terms'])['terms'], [])

    def test_two_feb6_events_preserve_weekend_fe_plan(self):
        packet = terms.provide(**self.arguments('2020-02-06'))
        found = {row['security_id']: row for row in json.loads(packet['terms'])['terms']}
        self.assertEqual(set(found), {COST, FE})
        self.assertEqual((found[COST]['per_share'], found[COST]['planned']), ('0.65', '2020-02-21'))
        self.assertEqual((found[FE]['per_share'], found[FE]['planned']), ('0.39', '2020-03-01'))
        self.assertEqual(date.fromisoformat(found[FE]['planned']).weekday(), 6)
        self.assertEqual(packet['blocked'], [])

    def test_signal_day_feb28_retains_lmt_zero_capable_event(self):
        packet = terms.provide(**self.arguments('2020-02-28'))
        self.assertEqual(json.loads(packet['terms'])['terms'], [
            dict(security_id=LMT, origin='2020-02-28', known_on='2020-02-28',
                 planned='2020-03-27', per_share='2.4')])
        self.assertEqual(packet['blocked'], [])

    def test_empty_day_requires_its_own_document_and_pin(self):
        args = self.arguments('2020-02-04')
        self.assertEqual(json.loads(terms.provide(**args)['terms'])['terms'], [])
        for raw, pin in ((b'', ''), (None, args['source_sha256']), (b'', sha(b''))):
            with self.subTest(raw=raw, pin=pin):
                self.stopped(dict(args, source_day=raw, source_sha256=pin))

    def test_outside_manifest_and_unlisted_slot_are_stopped(self):
        args = self.arguments('2020-02-28')
        for day in ('2020-02-29', '2020-03-02', '2020-01-31'):
            with self.subTest(day=day):
                self.stopped(dict(args, date=day, source_day=b'', source_sha256=''))
        for field, value in (('path', 'zero'), ('model', 'M'), ('slot', '999'), ('authorization', 'GRANTED')):
            changed = copy.deepcopy(args)
            changed['slot'][field] = value
            with self.subTest(field=field):
                self.stopped(changed)
        zero = next(row for row in self.schedule if row['path'] == 'zero' and row['model'] == 'H'
                    and row['signal'] == SIGNAL)
        self.stopped(dict(args, slot=zero))
        next_slot = next(row for row in self.schedule if row['path'] == 'nominal' and row['model'] == 'H'
                         and row['signal'] == '2020-02-28')
        self.stopped(dict(args, slot=next_slot))

    def test_nonstring_slot_id_fails_with_structured_key(self):
        for value in (['4'], 4, None):
            args = self.arguments('2020-02-06')
            args['slot']['slot'] = value
            with self.subTest(value=value):
                error = self.stopped(args)
                self.assertEqual(error.reason, 'slot_not_in_r33_schedule')
                self.assertEqual(error.key, dict(path='nominal', model='H', signal=SIGNAL, date='2020-02-06'))

    def test_handoff_and_february_manifest_are_independently_pinned(self):
        read_bytes = Path.read_bytes
        for relative, expected in ((terms.HANDOFF, 'handoff_hash_mismatch'),
                                   (terms.FEBRUARY, 'input_hash_mismatch'),
                                   (terms.KIT, 'input_hash_mismatch'),
                                   (terms.PREVIOUS, 'previous_provider_hash_mismatch'),
                                   ('research/hq_reviews/r32/source_days.csv', 'pinned_input_initialization_failed'),
                                   (terms.SLOTS, 'pinned_input_initialization_failed')):
            with self.subTest(path=relative):
                target = ROOT / relative

                def altered(path):
                    raw = read_bytes(path)
                    return raw + b' ' if path == target else raw

                with patch.object(Path, 'read_bytes', altered):
                    with self.assertRaises(terms.TermsStop) as caught:
                        terms._load_metadata()
                self.assertEqual(caught.exception.reason, expected)

    def test_changed_day_and_self_rehashed_records_do_not_replace_pin(self):
        args = self.arguments('2020-02-06')
        document = json.loads(args['source_day'])
        variants = []
        rate = copy.deepcopy(document)
        next(row for row in rate['events'] if row['security_id'] == FE)['cash_per_share_usd'] = '0.40'
        variants.append(rate)
        plan = copy.deepcopy(document)
        next(row for row in plan['events'] if row['security_id'] == FE)['scheduled_date'] = '2020-03-02'
        variants.append(plan)
        omitted = copy.deepcopy(document)
        omitted['events'].pop()
        variants.append(omitted)
        repeated = copy.deepcopy(document)
        repeated['events'].append(copy.deepcopy(repeated['events'][0]))
        variants.append(repeated)
        reversed_rows = copy.deepcopy(document)
        reversed_rows['events'].reverse()
        variants.append(reversed_rows)
        wrong_document_day = copy.deepcopy(document)
        wrong_document_day['date'] = '2020-02-07'
        variants.append(wrong_document_day)
        wrong_row_day = copy.deepcopy(document)
        wrong_row_day['events'][0]['date'] = '2020-02-07'
        variants.append(wrong_row_day)
        for value in variants:
            raw = encode(value)
            with self.subTest(value=value):
                self.stopped(dict(args, source_day=raw, source_sha256=sha(raw)))
        for raw in (args['source_day'] + b' ', b'not-json',
                    b'{"date":"2020-02-06","date":"2020-02-06","events":[],"signal":"2020-01-31"}'):
            with self.subTest(raw=raw):
                self.stopped(dict(args, source_day=raw, source_sha256=sha(raw)))

    def test_future_day_files_physically_removed_and_no_provider_file_reads(self):
        cutoff = '2020-02-14'
        with tempfile.TemporaryDirectory(prefix='r33-terra-b-day-test-') as name:
            directory = Path(name)
            files = {}
            for day, (_, raw) in self.days.items():
                path = directory / (day + '.json')
                path.write_bytes(raw)
                files[day] = path
            later = [path for day, path in files.items() if day > cutoff]
            for path in later:
                path.unlink()
            self.assertTrue(later)
            self.assertTrue(all(not path.exists() for path in later))
            record, _ = self.days[cutoff]
            current = files[cutoff].read_bytes()
            args = dict(slot=copy.deepcopy(self.slots['H']), date=cutoff,
                        source_day=current, source_sha256=record['source_sha256'])
            with (patch('builtins.open', side_effect=AssertionError('чтение файла внутри provide')),
                  patch.object(Path, 'read_bytes', side_effect=AssertionError('чтение файла внутри provide')),
                  patch.object(os, 'open', side_effect=AssertionError('чтение файла внутри provide'))):
                actual = terms.provide(**args)
            self.assertEqual(actual, expected_day(SIGNAL, cutoff, json.loads(current)['events']))


if __name__ == '__main__':
    unittest.main()
