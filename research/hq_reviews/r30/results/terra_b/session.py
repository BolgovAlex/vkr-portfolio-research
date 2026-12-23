"""Переход очереди прав на одну сессию R30, без доступа к сделкам"""

import base64
import csv
import hashlib
import io
import re
import types
from pathlib import Path

HANDOFF = 'research/hq_reviews/r30/inputs/handoff.sha256'
HANDOFF_SHA = 'f1e57357f978a690301b17e930c627850f42e6bcb6ec2d59f38f263276807a2a'
KIT = 'research/hq_reviews/r30/inputs/kit.csv'
CONDITIONS = 'research/hq_reviews/r29/results/terra_b/conditions.py'
DAY_FIELDS = {'slot', 'date', 'previous_date', 'account_sha256', 'queue_sha256',
              'positions_sha256', 'phase_sha256'}
HASH = re.compile(r'[0-9a-f]{64}\Z')


class SessionStop(ValueError):
    """Вход не принят, до зависимого перехода снимок не выдается"""

    status = 'STOP'

    def __init__(self, reason, key, last_closed_date=''):
        self.reason = reason
        self.key = dict(key)
        self.last_closed_date = last_closed_date
        super().__init__(f'{reason}: {self.key}; last_closed_date={last_closed_date}')


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def _b64(payload):
    return base64.b64encode(payload).decode('ascii')


def _hash(value):
    return isinstance(value, str) and HASH.fullmatch(value) is not None


def _load(root):
    """R29 загружается только после проверки описи R30 и своих входов"""
    root = Path(root).resolve()
    handoff = (root / HANDOFF).read_bytes()
    if sha(handoff) != HANDOFF_SHA:
        raise ValueError('r30_handoff_hash_mismatch')
    pins = {}
    for line in handoff.decode('utf-8').splitlines():
        value, path = line.split('  ', 1)
        if not _hash(value) or path in pins:
            raise ValueError('invalid_r30_handoff')
        pins[path] = value
    raw_kit = (root / KIT).read_bytes()
    if sha(raw_kit) != pins.get(KIT):
        raise ValueError('r30_kit_hash_mismatch')
    for row in csv.DictReader(io.StringIO(raw_kit.decode('utf-8'), newline='')):
        path, value = row['path'], row['sha256']
        if (not _hash(value) or Path(path).is_absolute() or '..' in Path(path).parts
                or path in pins and pins[path] != value):
            raise ValueError('invalid_or_conflicting_r30_pin')
        pins[path] = value
    raw = (root / CONDITIONS).read_bytes()
    if sha(raw) != pins.get(CONDITIONS):
        raise ValueError('r29_conditions_hash_mismatch')
    module = types.ModuleType('r30_pinned_terra_b_conditions')
    module.__file__ = str(root / CONDITIONS)
    exec(compile(raw, CONDITIONS, 'exec'), module.__dict__)
    ctx = module.Context(root)
    for path in pins.keys() & ctx.pins.keys():
        if pins[path] != ctx.pins[path]:
            raise ValueError('r29_r30_pin_conflict: ' + path)
    return module, ctx


def _baseline_packet(c, slot, document, queue, positions, phase, scope, calendar_sha):
    date = document['date']
    return dict(format=c.FORMAT, slot=slot, scope=scope, mode='BASELINE', session=date,
                queue_sha256=document['queue_sha256'], checkpoint_b64=_b64(queue),
                calendar_sha256=calendar_sha, position_b64=_b64(positions),
                position_pins={date: document['positions_sha256']}, phase_b64=_b64(phase),
                phase_sha256=document['phase_sha256'], proofs=[], future_rule=None)


def step(root, slot, day, day_sha256, queue, positions, phase, *, synthetic=False,
         proof=None, proof_sha256=None):
    """Проверить привязанный вызывающей стороной день и провести одну сессию

    proof и proof_sha256 - отдельно закрепленные байты и SHA пакета R29 для
    искусственного исключения. Самоподписанный SHA ответа не является допуском
    """
    key = {name: slot.get(name, '') if isinstance(slot, dict) else ''
           for name in ('path', 'model', 'signal')}
    key['date'] = 'UNKNOWN'
    last = 'UNKNOWN'
    try:
        c, ctx = _load(root)
        slot = ctx.bind_slot(slot)
        if type(synthetic) is not bool:
            raise ValueError('invalid_synthetic_mode')
        if not isinstance(day, bytes) or not _hash(day_sha256) or sha(day) != day_sha256:
            raise ValueError('day_hash_mismatch_or_missing_pin')
        document = c._json(day)
        if set(document) != DAY_FIELDS or c.encode_packet(document) != day or document['slot'] != slot:
            raise ValueError('day_schema_canonical_or_slot_mismatch')
        date = document['date']
        key['date'] = date if isinstance(date, str) else 'UNKNOWN'
        if any(not _hash(document[name]) for name in ('account_sha256', 'queue_sha256')):
            raise ValueError('invalid_day_hash_field')
        if not isinstance(queue, bytes) or sha(queue) != document['queue_sha256']:
            raise ValueError('queue_sha256_mismatch')

        bundle, w, producer = ctx.bundle, ctx.window, ctx.producer
        for path, digest in ctx.input_versions().items():
            if path in ctx.pins and ctx.pins[path] != digest:
                raise ValueError('conflicting_input_hash')
        cat = bundle.catalog
        cp = w.restore_checkpoint(cat, slot['model'], queue, document['queue_sha256'])
        previous = cp['asof']
        if document['previous_date'] != previous:
            raise ValueError('previous_date_or_queue_mismatch')
        days = cat.sessions[slot['signal']]
        if previous == slot['signal']:
            next_day = days[0]
        elif previous in days and days.index(previous) + 1 < len(days):
            next_day = days[days.index(previous) + 1]
        else:
            raise ValueError('queue_not_in_slot_or_no_next_session')
        last = previous
        if date != next_day:
            raise ValueError('not_the_next_session')
        for field, raw in (('positions_sha256', positions), ('phase_sha256', phase)):
            if not _hash(document[field]):
                raise ValueError('invalid_day_hash_field')
            if not isinstance(raw, bytes) or sha(raw) != document[field]:
                raise ValueError(field + '_mismatch')
        scope = cp['scope']
        w.position_document(positions, document['positions_sha256'], slot['model'], date, scope,
                            cat.universe[slot['signal']])
        w.phase_document(phase, document['phase_sha256'], slot['model'], date, scope)
        overdue = [right for right in cp['ledger_state']['rights']
                   if right['status'] == 'OPEN' and right['scheduled_date'] < date]
        if overdue:
            first = overdue[0]
            key.update(security_id=first['security_id'], origin=first['origin'],
                       scheduled_date=first['scheduled_date'])
            raise ValueError('overdue_open_right')

        if synthetic:
            if scope != 'SYNTHETIC':
                raise ValueError('synthetic_exception_not_permitted')
            if not isinstance(proof, bytes) or not _hash(proof_sha256) or sha(proof) != proof_sha256:
                raise ValueError('independent_proof_hash_mismatch_or_missing')
            packet = c._json(proof)
            if (set(packet) != c.PACKET_FIELDS or packet['format'] != c.FORMAT
                    or packet['slot'] != slot or packet['scope'] != scope
                    or packet['mode'] != 'SYNTHETIC_ZERO' or packet['session'] != date
                    or packet['queue_sha256'] != document['queue_sha256']
                    or packet['calendar_sha256'] != cat.calendar.sha256
                    or c._b64(packet['checkpoint_b64'], 'checkpoint_b64') != queue
                    or c._b64(packet['position_b64'], 'position_b64') != positions
                    or c._b64(packet['phase_b64'], 'phase_b64') != phase
                    or packet['phase_sha256'] != document['phase_sha256']
                    or not isinstance(packet['position_pins'], dict)
                    or packet['position_pins'].get(date) != document['positions_sha256']
                    or not isinstance(packet['proofs'], list)):
                raise ValueError('independent_proof_binding_mismatch')
            expected = {producer.event_key(slot['model'], row): row
                        for row in c._flagged(bundle, slot['signal'], date)}
            proofs, proof_pins, needed = {}, {}, {date}
            for record in packet['proofs']:
                if not isinstance(record, dict) or set(record) != c.PROOF_FIELDS:
                    raise ValueError('invalid_proof_record')
                raw_key = record['key']
                if not isinstance(raw_key, list) or not all(isinstance(part, str) for part in raw_key):
                    raise ValueError('invalid_proof_key')
                event_key = tuple(raw_key)
                if event_key not in expected or event_key in proofs:
                    raise ValueError('unknown_or_duplicate_proof_key')
                plan = c._plan(bundle, expected[event_key])
                if any(record[name] != value for name, value in plan.items()):
                    raise ValueError('candidate_plan_or_date_domain_mismatch')
                evidence = c._b64(record['r28_evidence_b64'], 'r28_evidence_b64')
                pin = record['r28_evidence_sha256']
                if not _hash(pin) or sha(evidence) != pin:
                    raise ValueError('r28_proof_hash_mismatch')
                proofs[event_key], proof_pins[event_key] = evidence, pin
                if expected[event_key]['event_type'] == 'dividends':
                    needed.update(plan['possible_dates'])
            raw_positions, _ = c._positions(bundle, slot, packet, last, sorted(needed))
            evidence, evidence_sha = proof, proof_sha256
        else:
            if proof is not None or proof_sha256 is not None:
                raise ValueError('proof_requires_synthetic_mode')
            packet = _baseline_packet(c, slot, document, queue, positions, phase, scope, cat.calendar.sha256)
            evidence = c.encode_packet(packet)
            evidence_sha = sha(evidence)
            proofs, proof_pins, raw_positions = {}, {}, {date: positions}

        def position_provider(session):
            if session not in raw_positions:
                raise w.Stop('positions', 'missing_pinned_position', model=slot['model'], date=session)
            return raw_positions[session], packet['position_pins'][session]

        def phase_provider(session):
            if session != date:
                raise w.Stop('trade_phase', 'wrong_session', model=slot['model'], date=session)
            return phase, document['phase_sha256']

        result = producer.process_window(bundle, slot['model'], slot['signal'], date, queue,
                                         document['queue_sha256'], position_provider, phase_provider,
                                         position_pins=dict(packet['position_pins']),
                                         phase_pins={date: document['phase_sha256']},
                                         accept_fixed_tape=True, enable_synthetic_zero=synthetic,
                                         proofs=proofs, proof_pins=proof_pins)
        flagged = c._flagged(bundle, slot['signal'], date)
        if result['status'] == 'STOP' and not flagged:
            return dict(result=result, evidence=None, evidence_sha256=None)
        checks = c.resolve(root, slot, document['queue_sha256'], result, evidence, evidence_sha)
        if (len(checks) != len(flagged)
                or any(row['result_sha256'] != c.result_sha256(result) for row in checks)
                or result['status'] == 'CONDITIONAL' and any(row['action_status'] != 'CONDITIONAL' for row in checks)):
            raise ValueError('independent_condition_or_result_verification_failed')
        return dict(result=result, evidence=evidence, evidence_sha256=evidence_sha)
    except SessionStop:
        raise
    except (ValueError, KeyError, TypeError, OSError, IndexError, AttributeError) as error:
        detail = getattr(error, 'key', {})
        if isinstance(detail, dict):
            key.update({name: detail[name] for name in ('security_id', 'origin', 'scheduled_date', 'event_type')
                        if name in detail})
        raise SessionStop(getattr(error, 'reason', str(error)), key, last) from error
