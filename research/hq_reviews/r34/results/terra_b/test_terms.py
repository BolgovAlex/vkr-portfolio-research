"""Изолированные проверки посессионного поставщика Terra B R34"""

import builtins
import copy
import csv
import hashlib
import io
import json
import os
import sys
import types
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import terms

MARCH_SOURCE = 'research/hq_reviews/r34/march.py'
MARCH_SOURCE_SHA = 'ff5020b702f458cc78be5e5d91ee752acbdea3f4bd79814f346aaca40e577027'
SESSIONS = 'research/hq_reviews/r25/inputs/sessions.csv'
SESSIONS_SHA = '9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b'
EVENTS = 'research/hq_reviews/r25/results/terra_b/final/events.csv'
EVENTS_SHA = '1c4354a5dc756bc3ffd093c1dd03cf67be4d31745a3ac142cc2f4fad3ea1e592'
DTE = 'CUSIP.233331107'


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


def prepare_documents():
    """Выполнить sources из закрепленного march.py с техническими импортами"""
    raw = read_pinned(MARCH_SOURCE, MARCH_SOURCE_SHA)
    kit = {row['path']: row['sha256'] for row in csv_data(read_pinned(terms.KIT, terms.INPUT_PINS[terms.KIT]))}
    assert kit[SESSIONS] == SESSIONS_SHA and kit[EVENTS] == EVENTS_SHA

    def rows(name):
        path = Path(name)
        if path.is_absolute():
            path = path.resolve().relative_to(ROOT)
        value = str(path)
        if value == terms.KIT:
            return csv_data(read_pinned(value, terms.INPUT_PINS[value]))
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

    def forbidden(*args, **kwargs):
        raise AssertionError('запись общего файла или повтор февраля запрещены')

    stub_ledger = types.SimpleNamespace(
        ROOT=ROOT, X=Path('research/hq_reviews'), Q=Fraction, LAST=terms.SIGNAL, digest=sha, emit=forbidden,
        february=types.SimpleNamespace(encode=encode), index=index, require=require, rows=rows,
    )
    stub_boundary = types.SimpleNamespace(prepare=forbidden)
    real_import = builtins.__import__

    def exact_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 0 and name == 'research.hq_reviews.r34.boundary':
            return stub_boundary
        if level == 0 and name == 'research.hq_reviews.r34.ledger':
            return stub_ledger
        return real_import(name, globals, locals, fromlist, level)

    module = types.ModuleType('r34_confined_march_test')
    module.__file__ = str(ROOT / MARCH_SOURCE)
    module.__dict__['__builtins__'] = dict(vars(builtins), __import__=exact_import)
    previous_path = sys.path[:]
    try:
        exec(compile(raw, MARCH_SOURCE, 'exec'), module.__dict__)
        return list(module.sources())
    finally:
        sys.path[:] = previous_path


def expected_day(day, events):
    accepted, blocked = [], []
    for row in events:
        allowed = (row['event_type'] == 'dividends' and row['basis_failure'] == 'False'
                   and row['cash_failure'] == 'False' and row['usability'] == 'CONDITIONAL')
        if not allowed:
            blocked.append((row['security_id'], row['event_type']))
        else:
            accepted.append(dict(security_id=row['security_id'], origin=day, known_on=day,
                                 planned=row['scheduled_date'], per_share=row['cash_per_share_usd']))
    packet = dict(signal=terms.SIGNAL, date=day, authorization='NOT_GRANTED', scope='SOURCE',
                  complete=True, terms=accepted)
    return {'terms': encode(packet), 'blocked': blocked}


class TermsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest = csv_data(read_pinned(terms.MARCH, terms.INPUT_PINS[terms.MARCH]))
        prepared = prepare_documents()
        if len(manifest) != 22 or len(prepared) != 22:
            raise AssertionError('неполная мартовская опись')
        cls.days = {}
        for row, (day, source) in zip(manifest, prepared):
            if (day != row['date'] or day in cls.days or sha(source) != row['source_sha256']
                    or len(json.loads(source)['events']) != int(row['events'])):
                raise AssertionError('документ не совпал с независимой описью')
            cls.days[day] = (row, source)
        schedule = csv_data(read_pinned(terms.SLOTS, terms.INPUT_PINS[terms.SLOTS]))
        cls.slots = {row['model']: row for row in schedule
                     if row['path'] == 'nominal' and row['signal'] == terms.SIGNAL}
        cls.schedule = schedule
        if set(cls.slots) != {'H', 'B', 'M'} or {row['slot'] for row in cls.slots.values()} != {'7', '8', '9'}:
            raise AssertionError('неверные слоты трех книг')

    def arguments(self, day, model='H'):
        row, source = self.days[day]
        return dict(slot=copy.deepcopy(self.slots[model]), date=day, source_day=source,
                    source_sha256=row['source_sha256'])

    def stopped(self, arguments):
        with self.assertRaises(terms.TermsStop) as caught:
            terms.provide(**arguments)
        self.assertEqual((caught.exception.status, caught.exception.last_closed_date), ('STOP', 'UNKNOWN'))
        return caught.exception

    def test_all_days_models_and_events_match_independent_source(self):
        self.assertEqual(len(self.days), 22)
        self.assertEqual(sum(int(row['events']) for row, _ in self.days.values()), 10)
        self.assertEqual(list(self.days), sorted(self.days))
        for day, (_, source) in self.days.items():
            events = json.loads(source)['events']
            for model in 'HBM':
                with self.subTest(day=day, model=model):
                    result = terms.provide(**self.arguments(day, model))
                    self.assertEqual(result, expected_day(day, events))
                    packet = json.loads(result['terms'])
                    self.assertTrue(all(set(row) == {'security_id', 'origin', 'known_on', 'planned', 'per_share'}
                                        for row in packet['terms']))

    def test_empty_days_are_explicit_and_require_document(self):
        empty = [day for day, (row, _) in self.days.items() if row['events'] == '0']
        self.assertEqual(len(empty), 14)
        for day in empty:
            result = terms.provide(**self.arguments(day))
            self.assertEqual((json.loads(result['terms'])['terms'], result['blocked']), ([], []))
        for raw, pin in ((b'', ''), (None, self.days[empty[0]][0]['source_sha256']), (b'', sha(b''))):
            arguments = self.arguments(empty[0])
            arguments.update(source_day=raw, source_sha256=pin)
            self.stopped(arguments)

    def test_dte_remains_blocked_without_rate_or_quantity(self):
        day = '2020-03-13'
        for model in 'HBM':
            result = terms.provide(**self.arguments(day, model))
            self.assertEqual(result['blocked'], [(DTE, 'dividends')])
            self.assertEqual(json.loads(result['terms'])['terms'], [])
        row = json.loads(self.days[day][1])['events'][0]
        self.assertEqual((row['security_id'], row['cash_failure'], row['usability'], row['cash_available']),
                         (DTE, 'True', 'STOP', 'UNKNOWN'))

    def test_wrong_slot_or_any_changed_slot_field_stops(self):
        for model in 'HBM':
            for field in self.slots[model]:
                with self.subTest(model=model, field=field):
                    arguments = self.arguments('2020-03-02', model)
                    arguments['slot'][field] += '_altered'
                    self.stopped(arguments)
        wrong_slots = [row for row in self.schedule if row['slot'] in {'4', '10'}]
        for wrong in (None, {}, {'slot': []}, *wrong_slots):
            arguments = self.arguments('2020-03-02')
            arguments['slot'] = wrong
            self.stopped(arguments)

    def test_wrong_or_missing_date_stops(self):
        for day in ('2020-02-28', '2020-03-01', '2020-04-01', '', None):
            with self.subTest(day=day):
                arguments = self.arguments('2020-03-02')
                arguments['date'] = day
                self.stopped(arguments)

    def test_changed_rate_and_rehashed_document_stops(self):
        day = '2020-03-05'
        arguments = self.arguments(day)
        altered = json.loads(arguments['source_day'])
        altered['events'][0]['cash_per_share_usd'] = '999'
        modified = encode(altered)
        for pin in (arguments['source_sha256'], sha(modified)):
            changed = dict(arguments, source_day=modified, source_sha256=pin)
            self.stopped(changed)
        self.stopped(dict(arguments, source_day=arguments['source_day'] + b' '))
        self.stopped(dict(arguments, source_sha256='0' * 64))
        self.stopped(dict(arguments, source_day=self.days['2020-03-06'][1]))

    def test_provider_does_not_open_files(self):
        arguments = self.arguments('2020-03-05')
        expected = expected_day(arguments['date'], json.loads(arguments['source_day'])['events'])
        blocked = AssertionError('чтение файла внутри provide')
        with patch.object(builtins, 'open', side_effect=blocked), patch.object(io, 'open', side_effect=blocked), \
                patch.object(Path, 'open', side_effect=blocked), patch.object(Path, 'read_bytes', side_effect=blocked), \
                patch.object(os, 'open', side_effect=blocked):
            self.assertEqual(terms.provide(**arguments), expected)

    def test_altered_pinned_inputs_fail_initialization(self):
        original = Path.read_bytes
        for target in terms.INPUT_PINS:
            with self.subTest(target=target):
                def tampered(path):
                    raw = original(path)
                    if path == ROOT / target:
                        return raw + b' '
                    return raw

                with patch.object(Path, 'read_bytes', tampered):
                    with self.assertRaises(terms.TermsStop):
                        terms._load_metadata()


if __name__ == '__main__':
    unittest.main()
