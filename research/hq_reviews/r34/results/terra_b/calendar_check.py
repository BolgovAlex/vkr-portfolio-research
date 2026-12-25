"""Изолированная проверка условий марта без движения модельных счетов"""

import csv
import hashlib
import importlib
import io
import json
from pathlib import Path
import sys

R34 = 'research/hq_reviews/r34'
HANDOFF = f'{R34}/inputs/handoff.sha256'
KIT = f'{R34}/inputs/kit.csv'
MARCH = f'{R34}/inputs/march.csv'
SLOTS = 'research/hq_reviews/r29/inputs/slots.csv'
SESSIONS = 'research/hq_reviews/r25/inputs/sessions.csv'
EVENTS = 'research/hq_reviews/r25/results/terra_b/final/events.csv'
SIGNAL = '2020-02-28'
FIXED = {
    HANDOFF: '8f64a38a7e7cb37408bd8d3fcc8863b6bd6a7afb5dca50bbf3892084f6fee9fa',
    MARCH: 'b747a75e64563ff80c48a0d5d2fe5e527291e51be46d8f2689eb3c24bd8cc629',
    f'{R34}/march.py': 'ff5020b702f458cc78be5e5d91ee752acbdea3f4bd79814f346aaca40e577027',
    f'{R34}/boundary.py': '953efbc8fd455be93ebaae163cca548ceaec73e30ef942bc83f493c2e5ff55ab',
    f'{R34}/ledger.py': '1f74fce206cd933816bf4e6f62b7a631b01c5f246a99c3484d56d6a9ff415241',
    'research/hq_reviews/r27/results/astra/sources.py': '962f8e47eca2eb8f2e34ca6dc104acf9ac3355e8d840dedc590df83e574d7320',
    'research/hq_reviews/r27/results/astra/kelly.py': '5b652525b0c0e42389b9528dabed9a58df4f0be36a90b805837d5189ab62c81e',
}
SLOT_MODELS = {'7': 'H', '8': 'B', '9': 'M'}
DTE = 'CUSIP.233331107'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def csv_rows(raw):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
    require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), 'invalid_csv_header')
    data = list(reader)
    require(all(None not in row and None not in row.values() for row in data), 'invalid_csv_row')
    return data


class Pins:
    """Внешняя опись и дополнительные независимые хеши стартовой ревизии"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.expected = dict(FIXED)
        self.used = {}
        handoff = self.read(HANDOFF).decode('utf-8')
        for line in handoff.splitlines():
            digest, path = line.split('  ', 1)
            self.add(path, digest)
        for row in csv_rows(self.read(KIT)):
            self.add(row['path'], row['sha256'])

    def add(self, path, digest):
        require(isinstance(path, str) and path and not Path(path).is_absolute()
                and '..' not in Path(path).parts, 'invalid_pin_path')
        require(isinstance(digest, str) and len(digest) == 64
                and all(c in '0123456789abcdef' for c in digest), 'invalid_pin_hash')
        require(path not in self.expected or self.expected[path] == digest, 'conflicting_pin:' + path)
        self.expected[path] = digest

    def read(self, path):
        require(path in self.expected, 'unlisted_input:' + path)
        raw = (self.root / path).read_bytes()
        require(sha(raw) == self.expected[path], 'input_hash_mismatch:' + path)
        self.used[path] = self.expected[path]
        return raw

    def record_loaded_modules(self):
        own = f'{R34}/results/terra_b/'
        for module in list(sys.modules.values()):
            filename = getattr(module, '__file__', None)
            if not filename:
                continue
            try:
                rel = Path(filename).resolve().relative_to(self.root).as_posix()
            except ValueError:
                continue
            if rel.startswith('research/') and rel.endswith('.py') and not rel.startswith(own):
                self.read(rel)


class CalendarStop(ValueError):
    """Последняя дата относится к документу, а не к закрытию счета"""

    status = 'STOP'

    def __init__(self, reason, date, last_document_date):
        self.reason, self.date, self.last_document_date = reason, date, last_document_date
        super().__init__(f'{reason}: date={date}; last_document_date={last_document_date}')


def generate(root, *, source_factory=None, provider=None):
    """Сверить опись и условия одного документа на каждой из 22 дат"""
    root = Path(root).resolve()
    require(Path.cwd().resolve() == root, 'repository_root_must_be_working_directory')
    pins = Pins(root)
    prior = importlib.import_module('prior')
    require(Path(prior.__file__).resolve() == root / R34 / 'results/terra_b/prior.py', 'prior_module_wrong_root')
    for path, digest in prior.EXTRA_PINS.items():
        pins.add(path, digest)
    entries = csv_rows(pins.read(MARCH))
    schedule = csv_rows(pins.read(SLOTS))
    sessions = [r['date'] for r in csv_rows(pins.read(SESSIONS)) if r['signal'] == SIGNAL]
    pins.read(EVENTS)
    require(len(entries) == len(sessions) == 22 and [r['date'] for r in entries] == sessions
            and sessions == sorted(set(sessions)) and sessions[0] == '2020-03-02'
            and sessions[-1] == '2020-03-31' and sum(int(r['events']) for r in entries) == 10,
            'march_coverage_mismatch')
    require(all(r['signal'] == SIGNAL and r['authorization'] == 'NOT_GRANTED' for r in entries),
            'march_context_mismatch')
    slots = [r for r in schedule if r['slot'] in SLOT_MODELS]
    slots.sort(key=lambda r: r['slot'])
    require([(r['slot'], r['model'], r['path'], r['signal'], r['authorization']) for r in slots]
            == [(n, m, 'nominal', SIGNAL, 'NOT_GRANTED') for n, m in SLOT_MODELS.items()],
            'invalid_slots')
    for path in FIXED:
        pins.read(path)
    original_path = sys.path[:]
    sys.path.insert(0, str(root))
    try:
        march = importlib.import_module('research.hq_reviews.r34.march')
        require(Path(march.__file__).resolve() == root / R34 / 'march.py', 'march_module_wrong_root')
        pins.record_loaded_modules()
        if provider is None:
            provider = importlib.import_module('terms')
        for path, digest in provider.INPUT_PINS.items():
            pins.add(path, digest)
            pins.read(path)
        documents = iter((source_factory or march.sources)())
        output, last_document_date = [], 'UNKNOWN'
        for entry in entries:
            day = entry['date']
            try:
                document = next(documents)
            except StopIteration as error:
                raise CalendarStop('missing_day_document', day, last_document_date) from error
            except (ValueError, KeyError, TypeError, OSError) as error:
                raise CalendarStop('day_document_unavailable', day, last_document_date) from error
            if not isinstance(document, (tuple, list)) or len(document) != 2 or document[0] != day:
                raise CalendarStop('missing_or_out_of_order_day_document', day, last_document_date)
            raw = document[1]
            if not isinstance(raw, bytes) or sha(raw) != entry['source_sha256']:
                raise CalendarStop('day_document_hash_mismatch', day, last_document_date)
            doc = json.loads(raw)
            require(set(doc) == {'signal', 'date', 'events'} and (doc['signal'], doc['date']) == (SIGNAL, day)
                    and len(doc['events']) == int(entry['events']), 'source_document_context_mismatch:' + day)
            packets = [provider.provide(slot, day, raw, entry['source_sha256']) for slot in slots]
            require(all(p == packets[0] and set(p) == {'terms', 'blocked'} for p in packets),
                    'provider_book_mismatch:' + day)
            packet = packets[0]
            term_doc = json.loads(packet['terms'])
            terms = {(r['security_id'], 'dividends'): r for r in term_doc['terms']}
            blocked = set(packet['blocked'])
            events = {(r['security_id'], r['event_type']): r for r in doc['events']}
            require(len(terms) == len(term_doc['terms']) and len(blocked) == len(packet['blocked'])
                    and len(events) == len(doc['events']) and set(terms).isdisjoint(blocked)
                    and set(terms) | blocked == set(events), 'provider_event_coverage_mismatch:' + day)
            account = 'STOP_FE_2020_03_02' if day == '2020-03-02' else 'NOT_REACHED_STOP_FE_2020_03_02'
            base = dict(signal=SIGNAL, date=day, source_sha256=entry['source_sha256'],
                        source_event_count=entry['events'], account_reachability=account,
                        authorization='NOT_GRANTED', actual_credit='UNKNOWN', cash_available='UNKNOWN')
            if not events:
                output.append(dict(**base, row_type='EMPTY_DAY', security_id='', symbol='', event_type='',
                                   source_usability='NO_EVENT', source_status='NO_EVENT',
                                   provider_status='EMPTY', per_share_usd='NOT_APPLICABLE',
                                   planned_date='NOT_APPLICABLE', future_quantity='NOT_APPLICABLE',
                                   future_amount_usd='NOT_APPLICABLE', new_right_created='NO'))
            for key, event in events.items():
                term = terms.get(key)
                if key in blocked:
                    status, rate, planned = 'STOP', 'UNKNOWN', 'UNKNOWN'
                else:
                    require(term['origin'] == term['known_on'] == day
                            and term['per_share'] == event['cash_per_share_usd']
                            and term['planned'] == event['scheduled_date'], 'provider_terms_mismatch:' + day)
                    status, rate, planned = 'CONDITIONAL', term['per_share'], term['planned']
                output.append(dict(**base, row_type='EVENT', security_id=key[0],
                                   symbol=event['source_symbol'], event_type=key[1],
                                   source_usability=event['usability'], source_status=event['source_status'],
                                   provider_status=status, per_share_usd=rate, planned_date=planned,
                                   future_quantity='UNKNOWN', future_amount_usd='UNKNOWN', new_right_created='NO'))
            last_document_date = day
        try:
            next(documents)
        except StopIteration:
            pass
        except (ValueError, KeyError, TypeError, OSError) as error:
            raise CalendarStop('source_tail_unavailable', 'AFTER_2020_03_31', last_document_date) from error
        else:
            raise CalendarStop('unexpected_extra_day_document', 'AFTER_2020_03_31', last_document_date)
        require(sum(r['row_type'] == 'EVENT' for r in output) == 10
                and sum(r['row_type'] == 'EMPTY_DAY' for r in output) == 14
                and sum(r['provider_status'] == 'STOP' for r in output) == 1, 'calendar_coverage_mismatch')
        dte = [r for r in output if r['security_id'] == DTE]
        require(len(dte) == 1 and (dte[0]['date'], dte[0]['source_usability'], dte[0]['provider_status'],
                                   dte[0]['per_share_usd'], dte[0]['planned_date']) ==
                ('2020-03-13', 'STOP', 'STOP', 'UNKNOWN', 'UNKNOWN'), 'dte_source_stop_mismatch')
        return dict(rows=output, input_versions=dict(sorted(pins.used.items())))
    finally:
        sys.path[:] = original_path
