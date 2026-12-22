"""Одно окно дивидендных прав на закрепленном модуле R26"""

import csv
import hashlib
import io
import json
import types
from copy import deepcopy
from pathlib import Path
from types import MappingProxyType


ROOT27 = 'research/hq_reviews/r27'
ROOT26 = 'research/hq_reviews/r26'
ROOT25 = 'research/hq_reviews/r25'
HANDOFF = f'{ROOT27}/inputs/handoff.sha256'
LEDGER = f'{ROOT26}/results/terra_b/ledger.py'
CALENDAR = 'research/s04_next/daily_calendar.csv'
EVENTS = f'{ROOT25}/results/terra_b/final/events.csv'
WINDOWS = f'{ROOT25}/inputs/windows.csv'
SESSIONS = f'{ROOT25}/inputs/sessions.csv'
UNIVERSE = f'{ROOT25}/inputs/universe.csv'
TERMS = f'{ROOT26}/results/terra_b/output/terms.csv'
CASH_CHECKS = f'{ROOT27}/inputs/cash_checks.csv'
PFE = f'{ROOT27}/inputs/pfe.csv'
PINNED = {
    HANDOFF: '599684859b22049b76c40d5d22c0c2a9520230b4b3cb46f68cdc4acc08bc81a3',
    LEDGER: '25f40430fc030a193ff0fb2c765f96b2c5c966cf4abb51fe75d2549725a823ea',
    CALENDAR: 'ac418f9cb54e62f3a564afd55d7103c262cd6fbeb1862c35b2d7304f6420cdf4',
    f'{ROOT25}/PLAN.md': 'ea94810d9cc72bc79b4c9d7778ddfdf747c441164c94c467ddcf1046c5ef749b',
    'research/hq_reviews/r21/market/2019-12-31/events.csv': '3c95c4c23a46157a6124630d20fa9e67c4bcac77cf67c4d2c3fe27ae5e80128a',
    'research/hq_reviews/r21/market/2020-01-31/events.csv': '7d60b6f542b7ff44fefb7c7b278418723f7f0037a954092ba310b159092a3d24',
}


class Stop(ValueError):
    """Остановка с ключом, действием и причиной"""

    def __init__(self, action, reason, **key):
        self.action, self.reason, self.key = action, reason, key
        super().__init__(f'{action}: {reason}: {key}')


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise Stop('snapshot', 'duplicate_json_key', field=key)
        result[key] = value
    return result


def pinned_document(payload, expected_sha, action):
    if not isinstance(payload, bytes) or not isinstance(expected_sha, str) or len(expected_sha) != 64:
        raise Stop(action, 'missing_independent_sha256')
    if sha(payload) != expected_sha:
        raise Stop(action, 'sha256_mismatch')
    try:
        value = json.loads(payload.decode('utf-8'), object_pairs_hook=_pairs,
                           parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
    except (UnicodeError, ValueError, TypeError) as error:
        raise Stop(action, 'invalid_json') from error
    if not isinstance(value, dict):
        raise Stop(action, 'not_an_object')
    return value


def csv_rows(payload):
    with io.StringIO(payload.decode('utf-8'), newline='') as handle:
        return list(csv.DictReader(handle))


def evidence(value):
    if not isinstance(value, str) or not value.strip() or value.strip().upper() in ('UNKNOWN', 'NONE', 'NULL', 'N/A'):
        raise Stop('proof', 'missing_evidence_reference')
    return value


class FrozenFile:
    def __init__(self, payload):
        self.payload = payload

    def read_bytes(self):
        return self.payload


class Catalog:
    """Все читаемые файлы имеют ожидаемый SHA до разбора тех же байтов"""

    def __init__(self, root):
        self.root = Path(root)
        self.expected = dict(PINNED)
        self.used, self._cache = {}, {}
        handoff = self.read(HANDOFF).decode('utf-8').splitlines()
        for line in handoff:
            digest, path = line.split('  ', 1)
            self._pin(path, digest)
        for row in csv_rows(self.read(f'{ROOT27}/inputs/kit.csv')):
            self._pin(row['path'], row['sha256'])
        for row in csv_rows(self.read(f'{ROOT26}/inputs/kit.csv')):
            self._pin(row['path'], row['sha256'])
        source = self.read(LEDGER)
        self.ledger = types.ModuleType('r26_terra_b_ledger')
        self.ledger.__file__ = LEDGER
        exec(compile(source, LEDGER, 'exec'), self.ledger.__dict__)
        self.calendar = self.ledger.TradingCalendar(FrozenFile(self.read(CALENDAR)))
        self.windows = {r['signal']: MappingProxyType(r) for r in csv_rows(self.read(WINDOWS))}
        sessions = csv_rows(self.read(SESSIONS))
        self.sessions = {s: [r['date'] for r in sessions if r['signal'] == s] for s in self.windows}
        universe = csv_rows(self.read(UNIVERSE))
        self.universe = {s: [r['security_id'] for r in universe if r['signal'] == s] for s in self.windows}
        if len(self.windows) != 12 or len(sessions) != 252 or len(universe) != 490:
            raise Stop('catalog', 'unexpected_grid_size')
        for signal, window in self.windows.items():
            days = self.sessions[signal]
            if (len(days) != int(window['sessions']) or len(days) != len(set(days)) or days != sorted(days)
                    or not days or days[0] != window['execution'] or days[-1] != window['end']):
                raise Stop('catalog', 'session_grid_mismatch', signal=signal)
            if len(self.universe[signal]) != int(window['known']) or len(set(self.universe[signal])) != len(self.universe[signal]):
                raise Stop('catalog', 'security_inventory_mismatch', signal=signal)
        self.events = tuple(MappingProxyType(r) for r in csv_rows(self.read(EVENTS)))
        if len(self.events) != 152:
            raise Stop('catalog', 'unexpected_source_event_count')
        keys = set()
        for r in self.events:
            key = (r['signal'], r['date'], r['security_id'], r['event_type'])
            if (key in keys or r['signal'] not in self.windows or r['date'] not in self.sessions[r['signal']]
                    or not '2019-12-31' < r['date'] <= '2020-12-30'):
                raise Stop('catalog', 'invalid_or_duplicate_source_event', signal=r['signal'], date=r['date'], security_id=r['security_id'])
            keys.add(key)
        self.windows = MappingProxyType(self.windows)
        self.sessions = MappingProxyType({s: tuple(v) for s, v in self.sessions.items()})
        self.universe = MappingProxyType({s: tuple(v) for s, v in self.universe.items()})
        self.terms = tuple(MappingProxyType(r) for r in csv_rows(self.read(TERMS)))
        self.cash_checks = tuple(MappingProxyType(r) for r in csv_rows(self.read(CASH_CHECKS)))
        self.pfe = tuple(MappingProxyType(r) for r in csv_rows(self.read(PFE)))

    def _pin(self, path, digest):
        if path in self.expected and self.expected[path] != digest:
            raise Stop('catalog', 'conflicting_pins', path=path)
        self.expected[path] = digest

    def read(self, path):
        if path not in self.expected or path.startswith('/') or '..' in Path(path).parts:
            raise Stop('source', 'unlisted_input', path=path)
        if path not in self._cache:
            try:
                payload = (self.root / path).read_bytes()
            except OSError as error:
                raise Stop('source', 'unavailable_input', path=path) from error
            actual = sha(payload)
            if actual != self.expected[path]:
                raise Stop('source', 'sha256_mismatch', path=path)
            self._cache[path], self.used[path] = payload, actual
        return self._cache[path]

    def source_rows(self, signal, session):
        return [r for r in self.events if r['signal'] == signal and r['date'] == session]


def _validate_scope_provenance(catalog, model, state, scope):
    for right in state['rights']:
        signature = right['source_signature']
        admission = dict(signature).get('admission')
        if scope == 'SYNTHETIC':
            if admission != 'SYNTHETIC':
                raise Stop('checkpoint', 'non_synthetic_right_in_synthetic_scope', model=model,
                           date=right['origin'], security_id=right['security_id'])
            continue
        matches = []
        for source in catalog.events:
            if (source['date'], source['security_id'], source['event_type']) != (right['origin'], right['security_id'], 'dividends'):
                continue
            try:
                base_gate(source)
            except Stop:
                continue
            event = ledger_event(source, catalog.windows[source['signal']]['end'], scope)
            if catalog.ledger._signature(event) == signature:
                matches.append(source)
        if admission != 'SOURCE_CONDITIONAL' or not matches:
            raise Stop('checkpoint', 'source_provenance_or_scope_mismatch', model=model,
                       date=right['origin'], security_id=right['security_id'])


def checkpoint(catalog, model, state, scope, queue_complete, evidence_ref):
    if model not in catalog.ledger.MODELS or queue_complete is not True or scope not in ('ARCHIVE', 'SYNTHETIC', 'EXTERNAL'):
        raise Stop('checkpoint', 'incomplete_queue_or_scope', model=model)
    evidence(evidence_ref)
    try:
        catalog.ledger._validate_state(state, catalog.calendar)
    except catalog.ledger.Stop as error:
        raise Stop('checkpoint', str(error), model=model) from error
    if state['active_date'] or any(r['model'] != model for r in state['rights']):
        raise Stop('checkpoint', 'active_day_or_other_model', model=model)
    _validate_scope_provenance(catalog, model, state, scope)
    return encode(dict(model=model, asof=state['last_closed_date'], queue_complete=True,
                       evidence_ref=evidence_ref, scope=scope, ledger_state=state))


def restore_checkpoint(catalog, model, payload, expected_sha):
    doc = pinned_document(payload, expected_sha, 'checkpoint')
    if set(doc) != {'model', 'asof', 'queue_complete', 'evidence_ref', 'scope', 'ledger_state'}:
        raise Stop('checkpoint', 'incomplete_checkpoint', model=model)
    if doc['model'] != model or doc['queue_complete'] is not True or doc['scope'] not in ('ARCHIVE', 'SYNTHETIC', 'EXTERNAL'):
        raise Stop('checkpoint', 'model_or_queue_mismatch', model=model)
    evidence(doc['evidence_ref'])
    try:
        catalog.ledger._validate_state(doc['ledger_state'], catalog.calendar)
    except catalog.ledger.Stop as error:
        raise Stop('checkpoint', str(error), model=model) from error
    state = doc['ledger_state']
    if doc['asof'] != state['last_closed_date'] or state['active_date'] or any(r['model'] != model for r in state['rights']):
        raise Stop('checkpoint', 'wrong_date_active_or_other_model', model=model)
    _validate_scope_provenance(catalog, model, state, doc['scope'])
    return doc


def position_document(payload, expected_sha, model, session, scope, required_ids):
    doc = pinned_document(payload, expected_sha, 'positions')
    if set(doc) != {'model', 'date', 'complete', 'evidence_ref', 'scope', 'positions'}:
        raise Stop('positions', 'incomplete_inventory', model=model, date=session)
    if doc['model'] != model or doc['date'] != session or doc['complete'] is not True or doc['scope'] != scope or not isinstance(doc['positions'], dict):
        raise Stop('positions', 'wrong_model_date_scope_or_completeness', model=model, date=session)
    evidence(doc['evidence_ref'])
    if not set(required_ids).issubset(doc['positions']):
        raise Stop('positions', 'incomplete_security_inventory', model=model, date=session)
    for sid, value in doc['positions'].items():
        if (not isinstance(sid, str) or not sid or not isinstance(value, dict)
                or type(value.get('quantity')) is not int or value['quantity'] < 0):
            raise Stop('positions', 'unknown_or_invalid_inventory_quantity', model=model, date=session, security_id=str(sid))
        if 'lots' in value:
            lots = value['lots']
            if (not isinstance(lots, list) or not lots or any(not isinstance(lot, dict) or set(lot) != {'lot_ref', 'quantity'}
                    or not isinstance(lot['lot_ref'], str) or not lot['lot_ref']
                    or type(lot['quantity']) is not int or lot['quantity'] < 0 for lot in lots)
                    or sum(lot['quantity'] for lot in lots) != value['quantity']):
                raise Stop('positions', 'invalid_lot_inventory', model=model, date=session, security_id=sid)
    return doc


def phase_document(payload, expected_sha, model, session, scope):
    doc = pinned_document(payload, expected_sha, 'trade_phase')
    if set(doc) != {'model', 'date', 'complete', 'evidence_ref', 'scope'}:
        raise Stop('trade_phase', 'incomplete_phase_proof', model=model, date=session)
    if doc['model'] != model or doc['date'] != session or doc['complete'] is not True or doc['scope'] != scope:
        raise Stop('trade_phase', 'wrong_model_date_scope_or_incomplete', model=model, date=session)
    evidence(doc['evidence_ref'])
    return doc


def base_gate(row):
    """Базовый STOP не обращается к количеству и не снимает исходный флаг"""
    key = dict(signal=row.get('signal', ''), date=row.get('date', ''), security_id=row.get('security_id', ''))
    if (row.get('event_type') != 'dividends' or row.get('basis_failure') != 'False'
            or row.get('cash_failure') != 'False' or row.get('usability') != 'CONDITIONAL'):
        raise Stop('accrual', 'source_stop_before_quantity', **key)


def ledger_event(row, end, scope):
    synthetic = scope == 'SYNTHETIC'
    return dict(signal=row['signal'], window_end=end, security_id=row['security_id'], origin=row['date'],
                event_type=row['event_type'], per_share_usd=row['cash_per_share_usd'], scheduled_date=row['scheduled_date'],
                unit='USD_PER_SHARE', admission='SYNTHETIC' if synthetic else 'SOURCE_CONDITIONAL',
                source_status='SYNTHETIC' if synthetic else row['source_status'],
                basis_failure=row['basis_failure'] == 'True', cash_failure=row['cash_failure'] == 'True',
                source_symbol=row.get('source_symbol', ''), v1_security_id=row.get('v1_security_id', ''),
                source_evidence=row.get('event_evidence', ''), source_grade=row.get('cash_source_grade', ''),
                raw_cash_usd=row.get('source_cash_usd', ''), raw_split_ratio=row.get('source_split_ratio', ''))


def synthetic_row(signal, session, sid, rate, due):
    return dict(signal=signal, date=session, security_id=sid, event_type='dividends',
                source_status='SYNTHETIC', cash_per_share_usd=rate, source_cash_usd=rate,
                source_split_ratio='1', scheduled_date=due, basis_failure='False', cash_failure='False',
                source_symbol=sid, v1_security_id='SYNTHETIC', event_evidence='SYNTHETIC',
                cash_source_grade='SYNTHETIC', usability='CONDITIONAL')


def process_window(catalog, model, signal, end, checkpoint_payload, checkpoint_sha,
                   positions_provider, phase_provider, *, position_pins, phase_pins,
                   synthetic_rows=None, accept_fixed_tape=False):
    """Одна книга и одно окно, без исполнения заявок и выбора позиций"""
    if model not in catalog.ledger.MODELS or signal not in catalog.windows:
        raise Stop('window', 'unknown_model_or_signal', model=model, signal=signal)
    doc = restore_checkpoint(catalog, model, checkpoint_payload, checkpoint_sha)
    scope = doc['scope']
    if synthetic_rows is None:
        if scope == 'SYNTHETIC' or accept_fixed_tape is not True:
            raise Stop('source', 'fixed_tape_assumption_not_accepted', model=model, signal=signal)
        tape = catalog.events
        coverage = 'UNKNOWN_REAL_WORLD_COMPLETENESS'
    else:
        if scope != 'SYNTHETIC' or not isinstance(synthetic_rows, list):
            raise Stop('source', 'synthetic_scope_mismatch', model=model, signal=signal)
        tape = deepcopy(synthetic_rows)
        coverage = 'SYNTHETIC_ONLY'
    all_days = catalog.sessions[signal]
    if end not in all_days or doc['asof'] < signal or doc['asof'] >= end or (doc['asof'] != signal and doc['asof'] not in all_days):
        raise Stop('window', 'wrong_boundary_or_checkpoint', model=model, signal=signal, date=end)
    days = [d for d in all_days if doc['asof'] < d <= end]
    state, emitted, metadata, history = doc['ledger_state'], [], [], []
    for current in days:
        selected = [r for r in tape if r.get('signal') == signal and r.get('date') == current]
        before = deepcopy(state)
        try:
            for row in selected:
                base_gate(row)
            identities = {(r['date'], r['security_id'], r['event_type']) for r in selected}
            copies = [r for r in tape if (r.get('date'), r.get('security_id'), r.get('event_type')) in identities]
            events = []
            for r in copies:
                if r['signal'] not in catalog.windows:
                    raise Stop('source', 'unknown_source_signal', signal=r['signal'])
                events.append(ledger_event(r, catalog.windows[r['signal']]['end'], scope))
            positions = {}
            if selected:
                payload, _ = positions_provider(current)
                pin = position_pins.get(current) if isinstance(position_pins, dict) else None
                snapshot = position_document(payload, pin, model, current, scope, catalog.universe[signal])
                for sid in {r['security_id'] for r in selected}:
                    if sid not in snapshot['positions']:
                        raise Stop('positions', 'missing_explicit_position', model=model, date=current, security_id=sid)
                    value = deepcopy(snapshot['positions'][sid])
                    if not isinstance(value, dict):
                        raise Stop('positions', 'invalid_position', model=model, date=current, security_id=sid)
                    value['complete'], value['evidence_ref'] = True, snapshot['evidence_ref']
                    positions[(model, sid)] = value
            state, ent = catalog.ledger.accrue_before_trades(state, current, [model], positions, events, catalog.calendar)
            payload, _ = phase_provider(current)
            pin = phase_pins.get(current) if isinstance(phase_pins, dict) else None
            phase_document(payload, pin, model, current, scope)
            state, paid = catalog.ledger.pay_after_trades(state, current, True, catalog.calendar)
            daily = ent + paid
            rights = {(r['model'], r['security_id'], r['origin']): r for r in state['rights']}
            for event in daily:
                right = rights[(event['model'], event['security_id'], event['origin'])]
                metadata.append(dict(model=model, date=current, security_id=event['security_id'], type=event['type'],
                                     origin=event['origin'], planned=right['scheduled_date'], per_share=right['per_share_usd']))
            emitted.extend(daily)
            history.append(dict(date=current, events=daily, open_rights=catalog.ledger.open_rights(state, catalog.calendar)))
        except (Stop, catalog.ledger.Stop, KeyError, TypeError, ValueError, OSError) as error:
            state = before
            stop = error if isinstance(error, Stop) else Stop('window', str(error), model=model, signal=signal, date=current)
            cp = checkpoint(catalog, model, state, scope, True, doc['evidence_ref'])
            key = dict(model=model, signal=signal, date=current, security_id='')
            key.update(stop.key)
            return dict(status='STOP', stop=dict(action=stop.action, reason=stop.reason, **key),
                        checkpoint=cp, events=emitted, event_terms=metadata, history=history,
                        source_completeness=coverage, actual_cash_available='UNKNOWN')
    cp = checkpoint(catalog, model, state, scope, True, doc['evidence_ref'])
    return dict(status='CONDITIONAL', stop={}, checkpoint=cp, events=emitted, event_terms=metadata,
                history=history, source_completeness=coverage, actual_cash_available='UNKNOWN')
