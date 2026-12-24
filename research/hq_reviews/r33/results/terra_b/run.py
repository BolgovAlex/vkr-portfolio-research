"""Учет прав трех фиксированных книг за 04-28.02 без оценки и торгов"""

import builtins
import csv
import hashlib
import importlib.util
import io
import json
import sys
import types
from bisect import bisect_left, bisect_right
from collections import namedtuple
from datetime import date
from fractions import Fraction
from pathlib import Path

R33 = 'research/hq_reviews/r33'
HANDOFF = f'{R33}/inputs/handoff.sha256'
HANDOFF_SHA = 'e6c009091715352bb81fa3e74c3220ea08adb58f7c7228aa972456b3cc0a4a2d'
KIT = f'{R33}/inputs/kit.csv'
FEBRUARY = f'{R33}/inputs/february.csv'
PREPARE = f'{R33}/february.py'
PREPARE_SHA = '038391590bcfaa9adcf8b75e80ab5521c4259c55afca49c1fde9dc3a859a5192'
BALANCES = f'{R33}/inputs/balances.csv'
SLOTS = 'research/hq_reviews/r29/inputs/slots.csv'
ACCOUNT_LEDGER = 'research/hq_reviews/r26/results/sol_2/month_ledger.py'
BUNDLE = 'research/hq_reviews/r28/results/terra_b/r28_terra_b.py'
R32_MANIFEST = 'research/hq_reviews/r32/source_days.csv'
R32_MANIFEST_SHA = '42409eeb182286f75e16ae873ee6438e0e73b10e2b0fb550a5f613c44accf45c'
R32_PROVIDER = 'research/hq_reviews/r32/results/terra_b/terms.py'
TEST_PACK = 'research/hq_reviews/r31/results/sol_2/source.py'
TEST_WINDOW = 'research/hq_reviews/r27/results/terra_b/window.py'
SESSIONS = 'research/hq_reviews/r25/inputs/sessions.csv'
SETTLEMENT = 'research/hq_reviews/r27/inputs/settlement.csv'
OPENING, SIGNAL, LAST = '2020-02-03', '2020-01-31', '2020-02-28'
PFE = 'CUSIP.717081103'
FE = 'CUSIP.337932107'
LMT = 'CUSIP.539830109'
PAYX = 'CUSIP.704326107'


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


class RightsStop(ValueError):
    """Переход остановлен до выдачи новой очереди"""

    status = 'STOP'

    def __init__(self, reason, key, last_closed_date):
        self.reason, self.key, self.last_closed_date = reason, dict(key), last_closed_date
        super().__init__(f'{reason}: {self.key}; last_closed_date={last_closed_date}')


def index(rows, fields):
    result = {}
    for row in rows:
        key = tuple(row[name] for name in fields)
        require(key not in result, 'duplicate_key:' + '|'.join(key))
        result[key] = row
    return result


class Pins:
    """Внешняя опись R33 и проверка прочитанных источников"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.pins = {HANDOFF: HANDOFF_SHA, PREPARE: PREPARE_SHA, R32_MANIFEST: R32_MANIFEST_SHA}
        self.used = {}
        for line in self.read(HANDOFF).decode('utf-8').splitlines():
            digest, path = line.split('  ', 1)
            self.pin(path, digest)
        for row in self.csv(KIT):
            self.pin(row['path'], row['sha256'])

    def pin(self, path, digest):
        require(isinstance(path, str) and not Path(path).is_absolute() and '..' not in Path(path).parts,
                'invalid_pin_path')
        require(isinstance(digest, str) and len(digest) == 64 and all(c in '0123456789abcdef' for c in digest),
                'invalid_pin_hash')
        require(path not in self.pins or self.pins[path] == digest, 'conflicting_pin:' + path)
        self.pins[path] = digest

    def read(self, path):
        path = str(path)
        require(path in self.pins, 'unlisted_input:' + path)
        raw = (self.root / path).read_bytes()
        require(sha(raw) == self.pins[path], 'input_hash_mismatch:' + path)
        self.used[path] = self.pins[path]
        return raw

    def csv(self, path):
        with io.StringIO(self.read(path).decode('utf-8'), newline='') as stream:
            reader = csv.DictReader(stream, strict=True)
            require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), 'invalid_csv_header')
            rows = list(reader)
            require(all(None not in row and None not in row.values() for row in rows), 'invalid_csv_row')
            return rows

    def module(self, name, path):
        raw = self.read(path)
        module = types.ModuleType(name)
        module.__file__ = str(self.root / path)
        sys.modules[name] = module
        exec(compile(raw, path, 'exec'), module.__dict__)
        return module


def prepare(pins):
    """Выполнить проверенный february.py с техническими импортами без соседних ролей"""
    def rows(name):
        path = Path(name)
        if path.is_absolute():
            path = path.resolve().relative_to(pins.root)
        return pins.csv(str(path))

    def check(value, *parts):
        if not value:
            raise ValueError(parts)

    def no_emit(*args):
        raise ValueError('emit_not_used_in_preparation')

    snapshots = namedtuple('Snapshots', 'account queue')
    pin = namedtuple('SnapshotPin', 'path model signal slot date account_sha256 queue_sha256')
    helpers = types.SimpleNamespace(rows=rows, emit=no_emit, digest=sha, require=check, index=index)
    contract = types.SimpleNamespace(encode=encode)
    bridge = types.SimpleNamespace(Snapshots=snapshots, SnapshotPin=pin)
    real_import = builtins.__import__

    def exact_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 0 and name == 'research.hq_reviews.r31.chain':
            return helpers
        if level == 0 and name == 'research.hq_reviews.r31.results.astra.contract':
            return contract
        if level == 0 and name == 'research.hq_reviews.r30.results.sol_2.bridge':
            return bridge
        return real_import(name, globals, locals, fromlist, level)

    raw = pins.read(PREPARE)
    module = types.ModuleType('r33_confined_february')
    module.__file__ = str(pins.root / PREPARE)
    module.__dict__['__builtins__'] = dict(vars(builtins), __import__=exact_import)
    saved_path = sys.path[:]
    try:
        exec(compile(raw, PREPARE, 'exec'), module.__dict__)
    finally:
        sys.path[:] = saved_path
    return module


def own_provider(root):
    path = root / R33 / 'results/terra_b/terms.py'
    spec = importlib.util.spec_from_file_location('r33_terra_b_terms', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _account_ledger(pins):
    return pins.module('r33_pinned_r26_sol2_ledger', ACCOUNT_LEDGER)


def _bundle(pins):
    module = pins.module('r33_pinned_r28_terra_b', BUNDLE)
    bundle = module.Bundle(pins.root)
    for path, digest in bundle.input_versions().items():
        require(path in pins.pins and pins.pins[path] == digest, 'ledger_input_pin_mismatch:' + path)
        pins.used[path] = digest
    return bundle


def account_calendar(pins, ledger):
    """Проверить даты расчетов существующих продаж без проведения сделок"""
    sessions = tuple(row['date'] for row in pins.csv(SESSIONS) if row['date'] <= LAST)
    require(len(sessions) == len(set(sessions)) and sessions == tuple(sorted(sessions)), 'calendar_sessions_mismatch')
    rules = {}
    for row in pins.csv(SETTLEMENT):
        execution = row['execution']
        if execution > OPENING:
            continue
        due, on, after = row['t_plus_2'], row['first_on_or_after'], row['strictly_after']
        require(execution in sessions and execution < due <= on < after <= LAST
                and (on, after) == (sessions[bisect_left(sessions, due)], sessions[bisect_right(sessions, due)])
                and row['account_cash'] == 'UNKNOWN' and execution not in rules, 'settlement_rule_mismatch')
        rules[execution] = ledger.Settlement(due, on, after)
    return ledger.Calendar(sessions, rules)


def verify_pair(bundle, account_ledger, calendar, model, account_payload, account_sha, queue, queue_sha):
    """Проверить два полных исходных снимка и согласованность прав"""
    require(sha(account_payload) == account_sha and sha(queue) == queue_sha, 'opening_pair_hash_mismatch:' + model)
    account_doc = json.loads(account_payload)
    require(encode(account_doc) == account_payload, 'account_not_canonical:' + model)
    account = account_ledger.restore(account_doc, calendar)
    require(account.model == model and account.as_of == OPENING and account.complete is True
            and account.mode == account_ledger.AFTER, 'opening_account_scope_mismatch:' + model)
    c, w = bundle.catalog, bundle.window
    queue_doc = w.restore_checkpoint(c, model, queue, queue_sha)
    require(queue_doc['scope'] == 'ARCHIVE' and queue_doc['asof'] == OPENING, 'opening_queue_scope_mismatch:' + model)
    opened = {(r['security_id'], r['origin']): r for r in queue_doc['ledger_state']['rights'] if r['status'] == 'OPEN'}
    ledger_open = {right.key: right for right in account.rights}
    require(opened.keys() == ledger_open.keys(), 'opening_rights_key_mismatch:' + model)
    for key, right in opened.items():
        other = ledger_open[key]
        require((other.planned, other.amount) == (right['scheduled_date'], Fraction(right['amount_usd'])),
                'opening_rights_amount_or_plan_mismatch:' + model)
    paid = {(r['security_id'], r['origin']) for r in queue_doc['ledger_state']['rights']
            if r['status'] == 'PAID_CONDITIONAL'}
    require(paid == set(account.paid_rights), 'opening_paid_rights_mismatch:' + model)
    require(len(opened) == 2 and len(paid) == 3, 'opening_rights_count_mismatch:' + model)
    held = dict(account.positions)
    required = set(c.universe[SIGNAL])
    require(required and set(held).issubset(required), 'opening_position_outside_universe:' + model)
    # Отсутствие записи означает ноль только после полной валидации счета
    positions = {sid: held.get(sid, 0) for sid in required | set(held)}
    return account, queue_doc, positions


def _current_rows(bundle, signal, day, raw, packet):
    doc = json.loads(raw)
    require(encode(doc) == raw and (doc['signal'], doc['date']) == (signal, day), 'source_day_mismatch')
    source = sorted((dict(row) for row in bundle.catalog.source_rows(signal, day)),
                    key=lambda row: (row['security_id'], row['event_type']))
    require(doc['events'] == source and not packet['blocked'], 'source_or_blocked_day_mismatch')
    terms_doc = json.loads(packet['terms'])
    require(encode(terms_doc) == packet['terms'] and set(terms_doc) ==
            {'signal', 'date', 'authorization', 'scope', 'complete', 'terms'}
            and (terms_doc['signal'], terms_doc['date'], terms_doc['authorization'], terms_doc['scope'],
                 terms_doc['complete']) == (signal, day, 'NOT_GRANTED', 'SOURCE', True), 'terms_packet_mismatch')
    expected = [dict(security_id=r['security_id'], origin=day, known_on=day,
                     planned=r['scheduled_date'], per_share=r['cash_per_share_usd']) for r in source]
    require(terms_doc['terms'] == expected, 'terms_not_equal_to_current_source')
    return source


def _right_key(right):
    return right['security_id'], right['origin']


def _sum_open(doc):
    rows = [r for r in doc['ledger_state']['rights'] if r['status'] == 'OPEN']
    return len(rows), sum((Fraction(r['amount_usd']) for r in rows), Fraction(0))


def _audit_transition(before, after, events, day, source, positions):
    old = {_right_key(r): r for r in before['ledger_state']['rights']}
    new = {_right_key(r): r for r in after['ledger_state']['rights']}
    additions = [e for e in events if e['type'] == 'dividend_entitlement']
    paid = [e for e in events if e['type'] == 'dividend_payment']
    expected_new = {(r['security_id'], day) for r in source}
    require(len(old) == len(before['ledger_state']['rights']) and len(new) == len(after['ledger_state']['rights'])
            and set(new) == set(old) | expected_new and not (set(old) & expected_new), 'right_key_transition_mismatch')
    require(len(additions) == len(expected_new) and {(_right_key(e)) for e in additions} == expected_new,
            'entitlement_keys_mismatch')
    expected_paid = {key for key, r in old.items() if r['status'] == 'OPEN' and r['scheduled_date'] == day}
    require(len(paid) == len(expected_paid) and {_right_key(e) for e in paid} == expected_paid,
            'payment_keys_or_repetition_mismatch')
    for key, right in old.items():
        expected = dict(right)
        if key in expected_paid:
            expected.update(status='PAID_CONDITIONAL', paid_date=day)
        require(new[key] == expected, 'old_right_changed:' + '|'.join(key))
    for row in source:
        key = (row['security_id'], day)
        right = new[key]
        qty = positions[row['security_id']]
        require(right['quantity_before'] == qty and right['scheduled_date'] == row['scheduled_date']
                and Fraction(right['per_share_usd']) == Fraction(row['cash_per_share_usd'])
                and Fraction(right['amount_usd']) == qty * Fraction(row['cash_per_share_usd'])
                and right['status'] == 'OPEN' and right['actual_credit'] == right['cash_available'] == 'UNKNOWN',
                'new_right_mismatch:' + '|'.join(key))
    for event in additions + paid:
        require(Fraction(event['amount_usd']) == Fraction(new[_right_key(event)]['amount_usd']),
                'emitted_amount_mismatch')
    _, a = _sum_open(before)
    _, b = _sum_open(after)
    require(b == a + sum((Fraction(e['amount_usd']) for e in additions), Fraction(0))
            - sum((Fraction(e['amount_usd']) for e in paid), Fraction(0)), 'rights_conservation_mismatch')
    return additions, paid


def process_day(bundle, provider, slot, day, source_day, source_sha, queue, queue_sha, positions):
    """Один переход очереди, проверяя вход прежде использования полной ленты R27"""
    key = {name: slot.get(name, 'UNKNOWN') if isinstance(slot, dict) else 'UNKNOWN'
           for name in ('path', 'model', 'signal')}
    key['date'], last = day, 'UNKNOWN'
    try:
        c, w = bundle.catalog, bundle.window
        fields = provider._PREVIOUS.SLOT_FIELDS
        require(isinstance(slot, dict) and set(slot) == set(fields)
                and all(isinstance(slot[name], str) for name in fields)
                and slot.get('slot') in provider.ALLOWED_SLOTS
                and slot['model'] == provider.ALLOWED_SLOTS[slot['slot']]
                and slot['path'] == 'nominal' and slot['signal'] == SIGNAL
                and provider._PREVIOUS._SLOTS.get(slot['slot']) == tuple(slot[name] for name in fields),
                'slot_not_in_r33_schedule')
        before = w.restore_checkpoint(c, slot['model'], queue, queue_sha)
        days = c.sessions[slot['signal']]
        require(before['scope'] == 'ARCHIVE' and before['asof'] in days
                and OPENING <= before['asof'] <= LAST, 'queue_outside_r33_scope')
        last = before['asof']
        require(days.index(before['asof']) + 1 < len(days)
                and days[days.index(before['asof']) + 1] == day, 'not_the_next_session')
        result = provider.provide(slot, day, source_day, source_sha)
        require(set(result) == {'terms', 'blocked'}, 'provider_result_schema')
        source = _current_rows(bundle, slot['signal'], day, source_day, result)
        pos = w.encode(dict(model=slot['model'], date=day, complete=True, scope='ARCHIVE',
                            evidence_ref='R33_COMPLETE_ACCOUNT_FIXED_HOLDINGS',
                            positions={sid: {'quantity': positions[sid]} for sid in sorted(positions)}))
        phase = w.encode(dict(model=slot['model'], date=day, complete=True, scope='ARCHIVE',
                              evidence_ref='R33_NO_NEW_TRADES_FIXED_HOLDINGS'))
        position_pin, phase_pin = sha(pos), sha(phase)
        def positions_at(date_requested):
            require(date_requested == day, 'noncurrent_position_requested')
            return pos, position_pin
        def phase_at(date_requested):
            require(date_requested == day, 'noncurrent_phase_requested')
            return phase, phase_pin
        result = w.process_window(c, slot['model'], slot['signal'], day, queue, queue_sha, positions_at, phase_at,
                                  position_pins={day: position_pin}, phase_pins={day: phase_pin}, accept_fixed_tape=True)
        require(result['status'] == 'CONDITIONAL' and result['checkpoint'] is not None
                and len(result['history']) == 1 and result['history'][0]['date'] == day
                and result['actual_cash_available'] == 'UNKNOWN', 'rights_transition_stopped:' + day)
        next_queue = result['checkpoint']
        after = w.restore_checkpoint(c, slot['model'], next_queue, sha(next_queue))
        require(after['asof'] == day and after['scope'] == before['scope'] == 'ARCHIVE', 'invalid_next_queue')
        additions, paid = _audit_transition(before, after, result['events'], day, source, positions)
        return next_queue, after, additions, paid
    except (ValueError, KeyError, TypeError, OSError) as error:
        detail = getattr(error, 'key', {})
        if isinstance(detail, dict):
            key.update({name: detail[name] for name in ('security_id', 'origin', 'event_type', 'scheduled_date')
                        if name in detail})
        raise RightsStop(getattr(error, 'reason', str(error)), key, last) from error


def write(path, rows):
    require(rows and all(tuple(r) == tuple(rows[0]) for r in rows), 'inconsistent_output:' + path.name)
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def payment_row(model, day, previous, source_sha, before_sha, after_sha, doc, additions, paid, ledger):
    count, value = _sum_open(doc)
    return dict(model=model, date=day, previous_date=previous, source_sha256=source_sha,
                queue_before_sha256=before_sha, queue_after_sha256=after_sha,
                new_right_count=len(additions), new_right_usd=ledger.decimal_text(sum(
                    (Fraction(e['amount_usd']) for e in additions), Fraction(0))),
                new_right_keys='|'.join(e['security_id'] + ':' + e['origin'] for e in additions),
                payment_count=len(paid), payment_usd=ledger.decimal_text(sum(
                    (Fraction(e['amount_usd']) for e in paid), Fraction(0))),
                payment_keys='|'.join(e['security_id'] + ':' + e['origin'] for e in paid),
                open_right_count=count, open_right_usd=ledger.decimal_text(value),
                scope='ARCHIVE_MODEL_CONDITIONAL', status='OPENING_ONLY' if day == OPENING else 'CONDITIONAL',
                actual_credit='UNKNOWN', cash_available='UNKNOWN')


def negative_check(case, bundle, provider, slot, day, source_day, source_sha, queue, positions, reason, last):
    """Зафиксировать отказ без нового снимка и с прежней очередью"""
    before = sha(queue)
    try:
        process_day(bundle, provider, slot, day, source_day, source_sha, queue, before, positions)
    except RightsStop as error:
        require(error.reason == reason and error.last_closed_date == last and sha(queue) == before,
                'negative_control_mismatch:' + case)
        return dict(case=case, path=slot['path'], model=slot['model'], signal=slot['signal'], date=day,
                    status=error.status, reason=error.reason, last_closed_date=error.last_closed_date,
                    queue_sha_before=before, queue_sha_after=sha(queue), new_snapshot='NOT_ISSUED',
                    actual_credit='UNKNOWN', cash_available='UNKNOWN')
    raise ValueError('negative_control_unexpectedly_passed:' + case)


def _right_rows(model, initial_open, final_doc):
    rows = []
    weekdays = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
    for right in final_doc['ledger_state']['rights']:
        key = _right_key(right)
        if key not in initial_open and not OPENING < right['origin'] <= LAST:
            continue
        signature = dict(right['source_signature'])
        planned = right['scheduled_date']
        rows.append(dict(model=model, security_id=right['security_id'], symbol=signature.get('source_symbol', ''),
                         origin=right['origin'], quantity_before=right['quantity_before'],
                         per_share_usd=right['per_share_usd'], amount_usd=right['amount_usd'],
                         planned_date=planned, planned_weekday=weekdays[date.fromisoformat(planned).weekday()],
                         entry='OPEN_AT_2020_02_03' if key in initial_open else 'NEW_IN_WINDOW',
                         status_at_2020_02_28=right['status'], paid_date=right['paid_date'],
                         source_admission='SOURCE_CONDITIONAL', scope='ARCHIVE_MODEL_CONDITIONAL',
                         actual_credit=right['actual_credit'], cash_available=right['cash_available']))
    return sorted(rows, key=lambda row: (row['origin'], row['security_id']))


def calculate(root):
    """Сформировать покнижные результаты без движения счетов и повторного решения"""
    root = Path(root).resolve()
    require(Path(__file__).resolve().parents[5] == root, 'repository_root_mismatch')
    pins = Pins(root)
    for path in (R32_MANIFEST, R32_PROVIDER, TEST_PACK, TEST_WINDOW):
        pins.read(path)
    provider = own_provider(root)
    meta = pins.csv(FEBRUARY)
    require(len(meta) == 19 and meta[0]['date'] == OPENING and meta[-1]['date'] == LAST
            and sum(int(r['source_records']) for r in meta) == 7, 'february_manifest_mismatch')
    index(meta, ('date',))
    slot_rows = pins.csv(SLOTS)
    slots = {r['model']: r for r in slot_rows if r['path'] == 'nominal' and r['signal'] == SIGNAL}
    require({m: slots[m]['slot'] for m in 'HBM'} == {'H': '4', 'B': '5', 'M': '6'}, 'wrong_slots')
    balances = index(pins.csv(BALANCES), ('model', 'signal'))
    february = prepare(pins)
    account_ledger = _account_ledger(pins)
    calendar = account_calendar(pins, account_ledger)
    bundle = _bundle(pins)
    books = {}
    for model in 'HBM':
        account_path, queue_path = f'{R33}/inputs/{model}.account.json', f'{R33}/inputs/{model}.queue.json'
        account_raw, queue = pins.read(account_path), pins.read(queue_path)
        pair, pin = february.load(model, pins.root / R33 / 'inputs')
        reference = balances[(model, SIGNAL)]
        require(pair.account == account_raw and pair.queue == queue and
                (pin.path, pin.model, pin.signal, pin.slot, pin.date, pin.account_sha256, pin.queue_sha256) ==
                ('nominal', model, SIGNAL, slots[model]['slot'], OPENING,
                 reference['account_sha256'], reference['queue_sha256']), 'opening_pair_binding_mismatch:' + model)
        account, queue_doc, positions = verify_pair(bundle, account_ledger, calendar, model, account_raw,
                                                     reference['account_sha256'], queue, reference['queue_sha256'])
        initial_open = {_right_key(r) for r in queue_doc['ledger_state']['rights'] if r['status'] == 'OPEN'}
        books[model] = dict(queue=queue, doc=queue_doc, positions=positions, initial_open=initial_open,
                            account_sha256=sha(account_raw))
    payments, negatives, visited = [], [], []
    documents, last_confirmed = iter(february.documents()), 'UNKNOWN'
    for row in meta:
        day = row['date']
        key = dict(path='nominal', model='ALL', signal=SIGNAL, date=day)
        try:
            document = next(documents)
        except StopIteration as error:
            raise RightsStop('missing_day_document', key, last_confirmed) from error
        except (ValueError, KeyError, TypeError, OSError) as error:
            raise RightsStop('day_document_unavailable', key, last_confirmed) from error
        if not isinstance(document, (tuple, list)) or len(document) != 3:
            raise RightsStop('invalid_day_document', key, last_confirmed)
        document_day, source, prices = document
        if document_day != day:
            raise RightsStop('missing_or_out_of_order_day_document', key, last_confirmed)
        if ((row['signal'], row['date'], row['authorization']) != (SIGNAL, day, 'NOT_GRANTED')
                or not isinstance(source, bytes) or not isinstance(prices, bytes)
                or sha(source) != row['source_sha256'] or sha(prices) != row['prices_sha256']):
            raise RightsStop('document_hash_mismatch', key, last_confirmed)
        # Ценовой документ проверен по хешу и не используется в учете прав
        visited.append(day)
        for model in 'HBM':
            book = books[model]
            if day == OPENING:
                require(row['role'] == 'OPENING_ONLY' and not json.loads(source)['events'], 'invalid_opening_day')
                payments.append(payment_row(model, day, '', row['source_sha256'], sha(book['queue']),
                                            sha(book['queue']), book['doc'], [], [], bundle.catalog.ledger))
                continue
            require(row['role'] == 'FIXED_HOLDINGS', 'invalid_holdings_day')
            previous, old_queue = book['doc']['asof'], book['queue']
            if model == 'H' and day == '2020-02-04':
                negatives.append(negative_check('missing_day_document', bundle, provider, slots[model], day,
                                                b'', row['source_sha256'], old_queue, book['positions'],
                                                'source_day_hash_mismatch', OPENING))
            if model == 'H' and day == '2020-02-06':
                changed = json.loads(source)
                next(item for item in changed['events'] if item['security_id'] == FE)['cash_per_share_usd'] = '0.40'
                altered = encode(changed)
                negatives.append(negative_check('changed_rate_rehashed', bundle, provider, slots[model], day,
                                                altered, sha(altered), old_queue, book['positions'],
                                                'source_day_independent_pin_mismatch', previous))
            next_queue, after, additions, paid = process_day(bundle, provider, slots[model], day, source,
                                                             row['source_sha256'], old_queue, sha(old_queue),
                                                             book['positions'])
            payments.append(payment_row(model, day, previous, row['source_sha256'], sha(old_queue), sha(next_queue),
                                        after, additions, paid, bundle.catalog.ledger))
            book.update(queue=next_queue, doc=after)
            if model == 'H' and day == '2020-02-20':
                negatives.append(negative_check('repeat_payx_payment_day', bundle, provider, slots[model], day,
                                                source, row['source_sha256'], next_queue, book['positions'],
                                                'not_the_next_session', day))
        last_confirmed = day
    require(visited == [r['date'] for r in meta] and len(visited) == 19 and len(payments) == 57
            and len(negatives) == 3,
            'not_all_days_processed')
    rights = []
    for model in 'HBM':
        book = books[model]
        own = _right_rows(model, book['initial_open'], book['doc'])
        require(len(own) == 9 and sum(r['entry'] == 'OPEN_AT_2020_02_03' for r in own) == 2
                and sum(r['entry'] == 'NEW_IN_WINDOW' for r in own) == 7, 'rights_count_mismatch:' + model)
        require(_sum_open(book['doc']) == (6, {'H': Fraction('86.30'), 'B': Fraction('23.75'),
                                               'M': Fraction('82.40')}[model]), 'final_open_rights_mismatch:' + model)
        fe = [r for r in own if r['security_id'] == FE and r['origin'] == '2020-02-06']
        lmt = [r for r in own if r['security_id'] == LMT and r['origin'] == LAST]
        require(len(fe) == len(lmt) == 1 and fe[0]['planned_date'] == '2020-03-01'
                and fe[0]['planned_weekday'] == 'Sunday' and fe[0]['status_at_2020_02_28'] == 'OPEN'
                and bundle.catalog.calendar._days.get('2020-03-01') == (False, False)
                and lmt[0]['amount_usd'] == '0', 'boundary_event_mismatch:' + model)
        rights.extend(own)
    for path, digest in bundle.input_versions().items():
        require(path in pins.pins and pins.pins[path] == digest, 'ledger_input_pin_mismatch:' + path)
        pins.used[path] = digest
    return dict(rights=rights, payments=payments, negative=negatives, input_versions=dict(sorted(pins.used.items())))


def main(root, output):
    result = calculate(root)
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    write(out / 'rights.csv', result['rights'])
    write(out / 'payments.csv', result['payments'])
    write(out / 'negative.csv', result['negative'])
    write(out / 'input_versions.csv', [dict(path=p, sha256=v) for p, v in result['input_versions'].items()])
    files = sorted(path for path in out.iterdir() if path.is_file() and path.name != 'output.sha256')
    (out / 'output.sha256').write_text(''.join(f'{sha(path.read_bytes())}  {path.name}\n' for path in files), encoding='utf-8')
    print('PASS: 3 книги, 18 сессий, 27 прав, факт зачисления и расходуемости UNKNOWN')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT OUTPUT_DIRECTORY')
    main(sys.argv[1], sys.argv[2])
