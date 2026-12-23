"""Независимая проверка условий одного дня для потребителя R29"""

import base64
import binascii
import csv
import hashlib
import io
import json
import types
from datetime import date
from pathlib import Path

R29 = 'research/hq_reviews/r29'
R28_MODULE = 'research/hq_reviews/r28/results/terra_b/r28_terra_b.py'
HANDOFF = f'{R29}/inputs/handoff.sha256'
HANDOFF_SHA = 'b597201d0266ebdeae7ab86e6bfbb68ef3e90669f6a39d13968f8d4679927317'
FORMAT = 'R29_TERRA_B_EVIDENCE_V1'
PFE = 'CUSIP.717081103'
PACKET_FIELDS = {'format', 'slot', 'scope', 'mode', 'session', 'queue_sha256', 'checkpoint_b64',
                 'calendar_sha256', 'position_b64', 'position_pins', 'phase_b64', 'phase_sha256',
                 'proofs', 'future_rule'}
PROOF_FIELDS = {'key', 'r28_evidence_b64', 'r28_evidence_sha256', 'planned_date', 'possible_dates',
                'candidate_amount_usd', 'unit', 'related_cash_planned_date', 'related_cash_per_share_usd'}
RULE_FIELDS = {'kind', 'path', 'model', 'signal', 'known_at', 'start', 'through', 'inventory_sha256',
               'security_ids', 'complete', 'position_changes'}


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def encode_packet(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _wire(value):
    if value is None:
        return ['none']
    if type(value) is bytes:
        return ['bytes', base64.b64encode(value).decode('ascii')]
    if type(value) in (str, bool, int):
        return [type(value).__name__, value]
    if type(value) is list:
        return ['list', [_wire(item) for item in value]]
    if type(value) is dict and all(type(key) is str for key in value):
        return ['dict', [[key, _wire(value[key])] for key in sorted(value)]]
    raise ConditionError('non_plain_r28_result')


def result_sha256(value):
    """Зафиксировать события, условия, статусы и снимок одним точным SHA"""
    return sha(encode_packet(_wire(value)))


class ConditionError(ValueError):
    """Невозможно безопасно определить или проверить условие"""

    def __init__(self, reason, **key):
        self.reason, self.key = reason, key
        super().__init__(f'{reason}: {key}')


def _unique_pairs(items):
    value = {}
    for key, item in items:
        if key in value:
            raise ConditionError('duplicate_json_key', field=key)
        value[key] = item
    return value


def _json(payload):
    try:
        value = json.loads(payload.decode('utf-8'), object_pairs_hook=_unique_pairs,
                           parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (UnicodeError, ValueError, TypeError) as error:
        raise ConditionError('invalid_evidence_json') from error
    if not isinstance(value, dict):
        raise ConditionError('evidence_not_object')
    return value


def _b64(value, name):
    try:
        if not isinstance(value, str):
            raise ValueError('not a string')
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError, TypeError) as error:
        raise ConditionError('invalid_base64', field=name) from error


def _iso(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


class Context:
    """Расписание и модули из независимо закрепленных байтов"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.pins = {HANDOFF: HANDOFF_SHA}
        self.used, self.cache = {}, {}
        for line in self.read(HANDOFF).decode('utf-8').splitlines():
            digest, path = line.split('  ', 1)
            self._pin(path, digest)
        for row in self.csv(f'{R29}/inputs/kit.csv'):
            self._pin(row['path'], row['sha256'])
        self.slots = self.csv(f'{R29}/inputs/slots.csv')
        if (len(self.slots) != 72 or len({row['slot'] for row in self.slots}) != 72
                or any(row['authorization'] != 'NOT_GRANTED' for row in self.slots)):
            raise ConditionError('invalid_schedule')
        self._producer = self._bundle = None

    def _pin(self, path, expected):
        if path in self.pins and self.pins[path] != expected:
            raise ConditionError('conflicting_input_hash', path=path)
        self.pins[path] = expected

    def read(self, path):
        if path not in self.pins or Path(path).is_absolute() or '..' in Path(path).parts:
            raise ConditionError('unlisted_input', path=path)
        if path not in self.cache:
            try:
                payload = (self.root / path).read_bytes()
            except OSError as error:
                raise ConditionError('input_unavailable', path=path) from error
            if sha(payload) != self.pins[path]:
                raise ConditionError('input_hash_mismatch', path=path)
            self.cache[path], self.used[path] = payload, self.pins[path]
        return self.cache[path]

    def csv(self, path):
        with io.StringIO(self.read(path).decode('utf-8'), newline='') as stream:
            return list(csv.DictReader(stream))

    def bind_slot(self, slot):
        if not isinstance(slot, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in slot.items()):
            raise ConditionError('invalid_slot')
        found = [row for row in self.slots if row['slot'] == slot.get('slot')]
        if len(found) != 1 or found[0] != slot:
            raise ConditionError('slot_not_in_pinned_schedule', path=slot.get('path', ''),
                                 model=slot.get('model', ''), signal=slot.get('signal', ''))
        return dict(found[0])

    @property
    def producer(self):
        if self._producer is None:
            payload = self.read(R28_MODULE)
            module = types.ModuleType('r29_pinned_terra_b_r28')
            module.__file__ = str(self.root / R28_MODULE)
            exec(compile(payload, R28_MODULE, 'exec'), module.__dict__)
            self._producer = module
        return self._producer

    @property
    def bundle(self):
        if self._bundle is None:
            self._bundle = self.producer.Bundle(self.root)
            for path, digest in self._bundle.input_versions().items():
                if path in self.pins and self.pins[path] != digest:
                    raise ConditionError('conflicting_input_hash', path=path)
        return self._bundle

    @property
    def window(self):
        return self.bundle.window

    def input_versions(self):
        return dict(sorted({**self.used, **(self._bundle.input_versions() if self._bundle else {})}.items()))


def _flagged(bundle, signal, session):
    rows = []
    for row in bundle.catalog.source_rows(signal, session):
        try:
            bundle.window.base_gate(row)
        except bundle.window.Stop:
            rows.append(row)
    return rows


def _output(slot, row, before, proof_sha, scope, action, status, reason, event_proof_sha='', result_sha=''):
    return dict(path=slot['path'], model=slot['model'], signal=slot['signal'], date=row['date'],
                security_id=row['security_id'], type=row['event_type'], origin=row['date'],
                source_status='STOP', action=action, action_status=status, reason=reason,
                scope=scope, queue_sha256=before, proof_sha256=event_proof_sha,
                evidence_sha256=proof_sha, result_sha256=result_sha, actual_cash='UNKNOWN')


def _reject(slot, rows, before, proof_sha, scope, reason, affected=None):
    if not rows:
        raise ConditionError(reason, path=slot['path'], model=slot['model'], signal=slot['signal'])
    def row_reason(row):
        key = (slot['model'], slot['signal'], row['date'], row['security_id'], row['event_type'], row['date'])
        if isinstance(affected, dict):
            return affected.get(key, 'day_stopped_due_to_other_condition')
        if affected is None or affected == key or isinstance(affected, set) and key in affected:
            return reason
        return 'day_stopped_due_to_other_condition'
    return [_output(slot, row, before, proof_sha, scope, 'STOP', 'STOP', row_reason(row)) for row in rows]


def _plan(bundle, row):
    cat = bundle.catalog
    if row['event_type'] == 'dividends':
        found = [r for r in cat.terms if (r['signal'], r['date'], r['security_id']) ==
                 (row['signal'], row['date'], row['security_id'])]
        if len(found) != 1 or found[0]['original_status'] != 'STOP':
            raise ConditionError('missing_stopped_terms', date=row['date'], security_id=row['security_id'])
        term = found[0]
        dates = [row['date']] + ([term['alternative_date']] if term['alternative_date'] else [])
        return dict(planned_date=term['scheduled_date'], possible_dates=dates,
                    candidate_amount_usd=term['amount_usd'], unit=term['unit'],
                    related_cash_planned_date='', related_cash_per_share_usd='')
    if row['event_type'] == 'splits' and row['security_id'] == PFE:
        cash = [r for r in cat.events if (r['signal'], r['date'], r['security_id'], r['event_type']) ==
                ('2020-10-30', '2020-11-05', PFE, 'dividends')]
        if len(cash) != 1:
            raise ConditionError('missing_pfe_cash_source', date=row['date'], security_id=PFE)
        return dict(planned_date='', possible_dates=[row['date']], candidate_amount_usd='', unit='',
                    related_cash_planned_date=cash[0]['scheduled_date'], related_cash_per_share_usd=cash[0]['cash_per_share_usd'])
    raise ConditionError('unsupported_source_event', date=row['date'], security_id=row['security_id'])


def _positions(bundle, slot, packet, asof, needed):
    w, cat = bundle.window, bundle.catalog
    session = packet['session']
    raw = _b64(packet['position_b64'], 'position_b64')
    pins = packet['position_pins']
    if not isinstance(pins, dict) or set(pins) != set(needed) or session not in pins:
        raise ConditionError('position_pin_domain_mismatch')
    current = w.position_document(raw, pins[session], slot['model'], session, packet['scope'], cat.universe[slot['signal']])
    values, documents = {session: raw}, {session: current}
    later = [day for day in needed if day > session]
    if any(not _iso(day) or day not in cat.sessions[slot['signal']] or day < session for day in needed):
        raise ConditionError('invalid_possible_date')
    rule = packet['future_rule']
    if later:
        if (not isinstance(rule, dict) or set(rule) != RULE_FIELDS
                or rule['kind'] != 'SYNTHETIC_UNCHANGED_INVENTORY_V1'
                or packet['scope'] != 'SYNTHETIC' or rule['path'] != slot['path']
                or rule['model'] != slot['model'] or rule['signal'] != slot['signal']
                or not _iso(rule['known_at']) or not slot['signal'] <= rule['known_at'] <= asof
                or rule['start'] != session or not _iso(rule['through'])
                or rule['through'] not in cat.sessions[slot['signal']] or rule['through'] < max(later)
                or rule['inventory_sha256'] != pins[session] or rule['complete'] is not True
                or rule['position_changes'] != [] or rule['security_ids'] != sorted(current['positions'])):
            raise ConditionError('missing_or_invalid_known_invariance_rule')
        for day in later:
            derived = dict(current, date=day)
            payload = w.encode(derived)
            documents[day] = w.position_document(payload, pins[day], slot['model'], day,
                                                  packet['scope'], cat.universe[slot['signal']])
            values[day] = payload
    elif rule is not None:
        raise ConditionError('unexpected_future_rule')
    return values, documents


def resolve(root, slot, before, result, evidence, evidence_sha256):
    """Проверить все исходные условия одной следующей сессии"""
    ctx = Context(root)
    slot = ctx.bind_slot(slot)
    if not isinstance(evidence, bytes) or not isinstance(evidence_sha256, str) or len(evidence_sha256) != 64:
        raise ConditionError('missing_independent_evidence_hash', path=slot['path'], model=slot['model'], signal=slot['signal'])
    if sha(evidence) != evidence_sha256:
        raise ConditionError('evidence_hash_mismatch', path=slot['path'], model=slot['model'], signal=slot['signal'])
    packet = _json(evidence)
    if (set(packet) != PACKET_FIELDS or packet['format'] != FORMAT or packet['slot'] != slot
            or packet['mode'] not in ('BASELINE', 'SYNTHETIC_ZERO')
            or packet['scope'] not in ('SYNTHETIC', 'ARCHIVE', 'EXTERNAL')):
        raise ConditionError('evidence_slot_scope_or_schema_mismatch', path=slot['path'], model=slot['model'], signal=slot['signal'])
    try:
        bundle, producer = ctx.bundle, ctx.producer
    except ConditionError:
        raise
    except (ValueError, OSError, KeyError, TypeError) as error:
        error_key = getattr(error, 'key', {})
        raise ConditionError('pinned_source_initialization_failed', path=slot['path'], model=slot['model'],
                             signal=slot['signal'], source_path=error_key.get('path', ''),
                             source_reason=getattr(error, 'reason', str(error))) from error
    w, cat = bundle.window, bundle.catalog
    day = packet['session']
    if not isinstance(day, str) or day not in cat.sessions[slot['signal']]:
        raise ConditionError('session_outside_slot', path=slot['path'], model=slot['model'], signal=slot['signal'])
    rows = _flagged(bundle, slot['signal'], day)

    def reject(reason, affected=None):
        return _reject(slot, rows, before if isinstance(before, str) else '', evidence_sha256,
                       packet['scope'], reason, affected)

    try:
        cp = _b64(packet['checkpoint_b64'], 'checkpoint_b64')
        if not isinstance(before, str) or len(before) != 64 or packet['queue_sha256'] != before or sha(cp) != before:
            return reject('queue_hash_mismatch')
        document = w.restore_checkpoint(cat, slot['model'], cp, before)
        if document['scope'] != packet['scope'] or packet['calendar_sha256'] != cat.calendar.sha256:
            return reject('queue_scope_or_calendar_mismatch')
        days = cat.sessions[slot['signal']]
        if document['asof'] == slot['signal']:
            next_day = days[0]
        elif document['asof'] in days and days.index(document['asof']) + 1 < len(days):
            next_day = days[days.index(document['asof']) + 1]
        else:
            return reject('queue_not_in_slot_or_no_next_session')
        if day != next_day:
            actual_rows = _flagged(bundle, slot['signal'], next_day)
            return _reject(slot, actual_rows, before, evidence_sha256, packet['scope'], 'not_the_next_session')
        if packet['mode'] == 'SYNTHETIC_ZERO' and packet['scope'] != 'SYNTHETIC':
            return reject('synthetic_exception_not_permitted')
        if not isinstance(packet['proofs'], list):
            return reject('invalid_proof_inventory')
        expected = {producer.event_key(slot['model'], row): row for row in rows}
        proofs, proof_pins, inner_docs = {}, {}, {}
        proof_errors, seen = {}, set()

        def proof_error(key, reason):
            proof_errors.setdefault(key, []).append(reason)

        needed = {day}
        if not isinstance(packet['position_pins'], dict):
            return reject('invalid_position_pins')
        for item in packet['proofs']:
            if not isinstance(item, dict):
                return reject('invalid_proof_record')
            raw_key = item.get('key')
            key = tuple(raw_key) if isinstance(raw_key, list) and all(isinstance(part, str) for part in raw_key) else ()
            if key not in expected:
                return reject('unknown_condition_key')
            if key in seen:
                proof_error(key, 'duplicate_condition_key')
                continue
            seen.add(key)
            if set(item) != PROOF_FIELDS:
                proof_error(key, 'invalid_proof_record')
                continue
            try:
                plan = _plan(bundle, expected[key])
            except ConditionError as error:
                proof_error(key, error.reason)
                continue
            if any(item[name] != value for name, value in plan.items()):
                proof_error(key, 'candidate_plan_or_date_domain_mismatch')
                continue
            try:
                raw = _b64(item['r28_evidence_b64'], 'r28_evidence_b64')
                proof_sha = item['r28_evidence_sha256']
                if not isinstance(proof_sha, str) or sha(raw) != proof_sha:
                    proof_error(key, 'r28_proof_hash_mismatch')
                    continue
                inner, inner_sha = producer._unpack_evidence(bundle, key, before, packet['position_pins'], raw, proof_sha)
                inner_doc = w.pinned_document(inner, inner_sha, 'r27_evidence')
            except (ConditionError, w.Stop, KeyError, TypeError, ValueError) as error:
                proof_error(key, getattr(error, 'reason', 'invalid_r28_proof'))
                continue
            if expected[key]['event_type'] == 'dividends':
                if inner_doc.get('possible_dates') != plan['possible_dates']:
                    proof_error(key, 'r27_possible_date_domain_mismatch')
                    continue
                needed.update(plan['possible_dates'])
            proofs[key], proof_pins[key], inner_docs[key] = raw, proof_sha, inner_doc
        if proof_errors:
            return reject('invalid_condition_evidence',
                          {key: '|'.join(dict.fromkeys(reasons)) for key, reasons in proof_errors.items()})
        if packet['mode'] == 'BASELINE':
            if proofs or packet['future_rule'] is not None:
                return reject('baseline_must_not_include_exception')
            if packet['position_b64']:
                positions, documents = _positions(bundle, slot, packet, document['asof'], [day])
            elif packet['position_pins']:
                return reject('position_pin_without_position')
            else:
                positions = {}
        else:
            positions, documents = _positions(bundle, slot, packet, document['asof'], sorted(needed))
        phase = _b64(packet['phase_b64'], 'phase_b64') if packet['phase_b64'] else b''
        if phase:
            w.phase_document(phase, packet['phase_sha256'], slot['model'], day, packet['scope'])
        elif packet['phase_sha256']:
            return reject('phase_pin_without_phase')

        def position_provider(session):
            if session not in positions:
                raise w.Stop('positions', 'missing_pinned_position', model=slot['model'], date=session)
            return positions[session], packet['position_pins'][session]

        def phase_provider(session):
            if session != day or not phase:
                raise w.Stop('trade_phase', 'missing_pinned_phase', model=slot['model'], date=session)
            return phase, packet['phase_sha256']

        reproduced = producer.process_window(bundle, slot['model'], slot['signal'], day, cp, before,
                        position_provider, phase_provider, position_pins=dict(packet['position_pins']),
                        phase_pins={day: packet['phase_sha256']} if phase else {}, accept_fixed_tape=True,
                        enable_synthetic_zero=packet['mode'] == 'SYNTHETIC_ZERO', proofs=proofs, proof_pins=proof_pins)
        records = reproduced['conditions']
        actual = {}
        for rec in records:
            key = tuple(rec.get(name) for name in ('model', 'signal', 'date', 'security_id', 'event_type', 'origin'))
            if key not in expected or key in actual:
                return reject('result_condition_keys_mismatch')
            actual[key] = rec
        if set(actual) != set(expected):
            return reject('result_condition_keys_mismatch')
        if type(result) is not dict or type(result.get('conditions')) is not list:
            return reject('r28_result_mismatch')
        supplied, conflicts = {}, set()
        for rec in result['conditions']:
            if type(rec) is not dict:
                return reject('r28_result_mismatch')
            key = tuple(rec.get(name) for name in ('model', 'signal', 'date', 'security_id', 'event_type', 'origin'))
            if any(type(part) is not str for part in key) or key not in expected:
                return reject('r28_result_mismatch')
            if key in supplied:
                conflicts.add(key)
            else:
                supplied[key] = rec
        conflicts.update(set(expected) - set(supplied))
        for key in set(actual) & set(supplied):
            if result_sha256(supplied[key]) != result_sha256(actual[key]):
                conflicts.add(key)
        if conflicts:
            return reject('r28_result_condition_mismatch', conflicts)
        reproduced_sha = result_sha256(reproduced)
        if result_sha256(result) != reproduced_sha:
            return reject('r28_result_mismatch')
        if not rows and reproduced['status'] != 'CONDITIONAL':
            raise ConditionError('window_stopped_without_source_condition', path=slot['path'],
                                 model=slot['model'], signal=slot['signal'], date=day)
        out = []
        for key, row in expected.items():
            rec = actual[key]
            action = rec['action']
            conditional = action == 'SKIP_NEW_ACCRUAL_CONDITIONAL' and reproduced['status'] == 'CONDITIONAL'
            if conditional:
                inner = inner_docs.get(key, {})
                linked = inner.get('linked_ids')
                if (packet['scope'] != 'SYNTHETIC' or key not in proofs or not isinstance(linked, list) or not linked
                        or any(inner.get(name) is not True for name in ('complete', 'basis_complete', 'cash_only', 'links_complete'))
                        or any(sid not in documents[d]['positions'] or documents[d]['positions'][sid]['quantity'] != 0
                               for d in inner['possible_dates'] for sid in linked)):
                    return reject('independent_zero_verification_failed', key)
            out.append(_output(slot, row, before, evidence_sha256, packet['scope'], action,
                               'CONDITIONAL' if conditional else 'STOP', rec['reason'], proof_pins.get(key, ''), reproduced_sha))
        return out
    except (ConditionError, w.Stop, cat.ledger.Stop, KeyError, TypeError, ValueError, OSError) as error:
        return reject(getattr(error, 'reason', 'invalid_or_incomplete_evidence'))
