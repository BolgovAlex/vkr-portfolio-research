"""Закрытая диагностика спорных прав и изолированные примеры R31"""

import csv
import hashlib
import io
import types
from pathlib import Path

R31 = 'research/hq_reviews/r31'
HANDOFF = f'{R31}/inputs/handoff.sha256'
HANDOFF_SHA = '73ca0e889c876fa0aef321aada6b7b651fa779b351fda84981caf149b4843bc9'
KIT = f'{R31}/inputs/kit.csv'
EVENTS = f'{R31}/inputs/events.csv'
SESSION = 'research/hq_reviews/r30/results/terra_b/session.py'
PFE = 'CUSIP.717081103'
T = 'CUSIP.00206R102'
KEY = ('model', 'signal', 'date', 'security_id', 'event_type', 'origin')


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


class PolicyStop(ValueError):
    """Нельзя привязать диагностику к исходной книге или ключу"""

    status = 'STOP'

    def __init__(self, reason, key=None, last_closed_date='UNKNOWN'):
        self.reason = reason
        self.key = {} if key is None else dict(key)
        self.last_closed_date = last_closed_date
        super().__init__(f'{reason}: {self.key}; last_closed_date={last_closed_date}')


class Context:
    """Опись R31 и независимо закрепленная реализация учета R30"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.pins = {HANDOFF: HANDOFF_SHA}
        self.used, self.cache = {}, {}
        for line in self.read(HANDOFF).decode('utf-8').splitlines():
            digest, path = line.split('  ', 1)
            self._pin(path, digest)
        for row in self.csv(KIT):
            self._pin(row['path'], row['sha256'])
        for path in ('research/hq_reviews/r30/inputs/handoff.sha256',
                     'research/hq_reviews/r30/inputs/kit.csv',
                     'research/hq_reviews/r29/results/terra_b/conditions.py'):
            self.read(path)
        raw = self.read(SESSION)
        self.session = types.ModuleType('r31_pinned_r30_terra_b')
        self.session.__file__ = str(self.root / SESSION)
        exec(compile(raw, SESSION, 'exec'), self.session.__dict__)
        self.conditions, self.prior = self.session._load(self.root)
        for path in self.pins.keys() & self.prior.pins.keys():
            if self.pins[path] != self.prior.pins[path]:
                raise PolicyStop('r31_r29_pin_conflict', {'source_path': path})

    def _pin(self, path, digest):
        if (not isinstance(path, str) or Path(path).is_absolute() or '..' in Path(path).parts
                or not isinstance(digest, str) or len(digest) != 64
                or any(c not in '0123456789abcdef' for c in digest)):
            raise PolicyStop('invalid_input_pin', {'source_path': str(path)})
        if path in self.pins and self.pins[path] != digest:
            raise PolicyStop('conflicting_input_pin', {'source_path': path})
        self.pins[path] = digest

    def read(self, path):
        if path not in self.pins:
            raise PolicyStop('unlisted_input', {'source_path': path})
        if path not in self.cache:
            try:
                raw = (self.root / path).read_bytes()
            except OSError as error:
                raise PolicyStop('input_unavailable', {'source_path': path}) from error
            if sha(raw) != self.pins[path]:
                raise PolicyStop('input_hash_mismatch', {'source_path': path})
            self.cache[path], self.used[path] = raw, self.pins[path]
        return self.cache[path]

    def csv(self, path):
        return list(csv.DictReader(io.StringIO(self.read(path).decode('utf-8'), newline='')))

    def input_versions(self):
        return dict(sorted({**self.used, **self.prior.input_versions()}.items()))

    def keys(self, slot, date):
        """Сопоставить строки штаба с исходными флагами только данной сессии"""
        c, bundle = self.conditions, self.prior.bundle
        if date not in bundle.catalog.sessions[slot['signal']]:
            raise PolicyStop('date_outside_slot', {'path': slot['path'], 'model': slot['model'],
                                                   'signal': slot['signal'], 'date': date})
        sources = c._flagged(bundle, slot['signal'], date)
        current = [r for r in self.csv(EVENTS) if r['signal'] == slot['signal'] and r['date'] == date]
        by_sid = {r['security_id']: r for r in current}
        if (len(by_sid) != len(current) or len(current) != len(sources)
                or set(by_sid) != {r['security_id'] for r in sources}
                or any(r['source_event'] != 'STOP' or r['authorization'] != 'NONE' for r in current)):
            raise PolicyStop('source_flag_inventory_mismatch', {'path': slot['path'], 'model': slot['model'],
                                                                 'signal': slot['signal'], 'date': date})
        result = []
        for row in sources:
            reference = by_sid[row['security_id']]
            if row['event_type'] not in ('dividends', 'splits') or (row['event_type'] == 'splits') != (row['security_id'] == PFE):
                raise PolicyStop('unsupported_source_event', {'date': date, 'security_id': row['security_id']})
            result.append((row, reference))
        return result


def _missing(row, quantity):
    if row['security_id'] == PFE:
        need = ['природа и база события', 'полная связь выпусков',
                'полнота старых денежных и неденежных прав', 'позиции связанных выпусков']
        if quantity == 'UNKNOWN':
            need.append('полный подтвержденный снимок позиций до торгов')
        return need
    if quantity == 'UNKNOWN':
        return ['полный подтвержденный снимок позиций до торгов', 'проверенная очередь и торговая фаза']
    if quantity > 0:
        return ['подтвержденные дата права, ставка и единица', 'отдельный допуск начисления',
                'количество до торгов на каждой возможной дате', 'допущенная цена для оценки позиции']
    need = ['независимое подтверждение денежной природы и базы события',
            'полная опись связанных выпусков и нуля по каждому из них']
    if row['security_id'] == T and row['date'] == '2020-10-08':
        need.append('отдельное доказательство нуля также на 09.10 без будущего наблюдения')
    return need


def _pfe_old_check(catalog, slot, sources, queue_doc):
    if not any(row['security_id'] == PFE for row, _ in sources):
        return 'NOT_APPLICABLE', ''
    if queue_doc is None:
        return 'UNKNOWN', ''
    reference = [row for row in catalog.events if (row['signal'], row['date'], row['security_id'], row['event_type'])
                 == ('2020-10-30', '2020-11-05', PFE, 'dividends')]
    if len(reference) != 1 or reference[0]['usability'] != 'CONDITIONAL':
        raise PolicyStop('pfe_old_source_missing_or_ambiguous',
                         {'model': slot['model'], 'signal': slot['signal'], 'security_id': PFE})
    old = [right for right in queue_doc['ledger_state']['rights']
           if (right['model'], right['security_id'], right['origin']) == (slot['model'], PFE, '2020-11-05')]
    if not old:
        return 'MISSING_FROM_QUEUE', 'pfe_prior_right_missing_from_queue'
    if (len(old) != 1 or old[0]['status'] != 'OPEN'
            or old[0]['scheduled_date'] != reference[0]['scheduled_date']
            or catalog.ledger.money(old[0]['per_share_usd']) != catalog.ledger.money(reference[0]['cash_per_share_usd'])):
        return 'DIFFERS_FROM_PINNED_SOURCE', 'pfe_prior_right_terms_mismatch'
    return 'MATCHES_PINNED_TERMS', ''


def _rows(slot, sources, *, quantity_doc=None, queue_doc=None, position_sha='', reason='',
          pfe_check='UNKNOWN', pfe_reason=''):
    old = 'UNKNOWN'
    if queue_doc is not None:
        old = []
        for right in queue_doc['ledger_state']['rights']:
            if right['status'] == 'OPEN':
                old.append({name: right[name] for name in
                            ('model', 'security_id', 'origin', 'scheduled_date', 'quantity_before', 'amount_usd')})
    rows = []
    for row, _ in sources:
        quantity = 'UNKNOWN' if quantity_doc is None else quantity_doc['positions'][row['security_id']]['quantity']
        is_pfe = row['security_id'] == PFE
        missing = _missing(row, quantity)
        if is_pfe and pfe_reason:
            missing.append('сверить сохраненную запись PFE 05.11 с закрепленным источником')
        if reason:
            missing.append('подтвердить вход дня: ' + reason)
        rows.append(dict(path=slot['path'], model=slot['model'], signal=slot['signal'], date=row['date'],
                         security_id=row['security_id'], event_type=row['event_type'], origin=row['date'],
                         source_status='STOP', dependency_status='UNKNOWN' if quantity == 'UNKNOWN' else 'STOP',
                         quantity=quantity, quantity_date=row['date'],
                         quantity_scope=quantity_doc['scope'] if quantity_doc is not None else 'UNKNOWN',
                         quantity_proof_sha256=position_sha if quantity_doc is not None else '',
                         quantity_evidence_ref=quantity_doc['evidence_ref'] if quantity_doc is not None else '',
                         old_open_rights=old,
                         old_rights_scope=queue_doc['scope'] if queue_doc is not None else 'UNKNOWN',
                         old_rights_status='QUEUE_VALIDATED_LINKS_UNKNOWN' if queue_doc is not None else 'UNKNOWN',
                         pfe_prior_right_check=pfe_check if is_pfe else 'NOT_APPLICABLE',
                         pfe_source_known_by_session='UNKNOWN' if is_pfe else 'NOT_APPLICABLE',
                         related_securities_status='UNKNOWN',
                         candidate_amount_usd='UNKNOWN', alternative_date='UNKNOWN', planned_date='UNKNOWN',
                         terms_known_by_session='UNKNOWN', actual_cash='UNKNOWN',
                         missing_data=missing, reason=reason or (pfe_reason if is_pfe else '')))
    return rows


def _bound_day(ctx, slot, date, day, day_sha256):
    s, c = ctx.session, ctx.conditions
    if not isinstance(day, bytes) or not s._hash(day_sha256) or sha(day) != day_sha256:
        raise ValueError('day_hash_mismatch_or_missing_pin')
    document = c._json(day)
    if (set(document) != s.DAY_FIELDS or c.encode_packet(document) != day
            or document['slot'] != slot):
        raise ValueError('day_schema_canonical_or_slot_mismatch')
    if document['date'] != date:
        raise ValueError('day_date_mismatch')
    return document


def classify(root, slot, date, queue, positions, phase, day, day_sha256):
    """Закрытая диагностика, которая не возвращает состояние для продолжения"""
    failure_key = {name: slot.get(name, 'UNKNOWN') if isinstance(slot, dict)
                   and isinstance(slot.get(name), str) else 'UNKNOWN' for name in ('path', 'model', 'signal')}
    failure_key['date'] = date if isinstance(date, str) else 'UNKNOWN'
    try:
        ctx = Context(root)
        slot = ctx.prior.bind_slot(slot)
        sources = ctx.keys(slot, date)
    except (ValueError, KeyError, TypeError) as error:
        detail = getattr(error, 'key', {})
        if isinstance(detail, dict):
            failure_key.update(detail)
        raise PolicyStop(getattr(error, 'reason', 'invalid_slot_or_date'), failure_key,
                         getattr(error, 'last_closed_date', 'UNKNOWN')) from error
    result = dict(mode='CLOSED', authorization='NOT_GRANTED', account_action='STOP', key=dict(failure_key),
                  input_scope='UNKNOWN',
                  input_status='STOP', last_closed_date='UNKNOWN', conditions=[], reason='')
    document = None
    try:
        document = _bound_day(ctx, slot, date, day, day_sha256)
        response = ctx.session.step(ctx.root, slot, day, day_sha256, queue, positions, phase)
        window = response['result']
        if sources:
            expected = {(slot['model'], slot['signal'], r['date'], r['security_id'], r['event_type'], r['date'])
                        for r, _ in sources}
            actual = {tuple(r.get(name) for name in KEY) for r in window['conditions']}
            if (window['status'] != 'STOP' or window['checkpoint'] is not None or actual != expected
                    or len(window['conditions']) != len(expected)
                    or any(r['source_status'] != 'STOP' or r['action'] != 'STOP' for r in window['conditions'])):
                raise ValueError('baseline_stop_or_condition_inventory_mismatch')
        elif window['status'] == 'STOP':
            result.update(last_closed_date=window['last_closed_date'])
            raise ValueError(window['stop'].get('reason', 'window_stopped'))
        w, cat = ctx.prior.window, ctx.prior.bundle.catalog
        queue_doc = w.restore_checkpoint(cat, slot['model'], queue, document['queue_sha256'])
        position_doc = w.position_document(positions, document['positions_sha256'], slot['model'], date,
                                           queue_doc['scope'], cat.universe[slot['signal']])
        pfe_check, pfe_reason = _pfe_old_check(cat, slot, sources, queue_doc)
        result.update(input_status='STOP' if pfe_reason else 'VALID',
                      account_action='STOP' if sources else 'NO_DECISION', input_scope=queue_doc['scope'],
                      last_closed_date=queue_doc['asof'], reason=pfe_reason,
                      conditions=_rows(slot, sources, quantity_doc=position_doc, queue_doc=queue_doc,
                                       position_sha=document['positions_sha256'], pfe_check=pfe_check,
                                       pfe_reason=pfe_reason))
        if pfe_reason:
            result['key'].update(security_id=PFE, event_type='splits', origin=date)
    except (ValueError, KeyError, TypeError, OSError) as error:
        result['reason'] = getattr(error, 'reason', str(error))
        last = getattr(error, 'last_closed_date', result['last_closed_date']) or 'UNKNOWN'
        result['last_closed_date'] = last
        detail = getattr(error, 'key', {})
        if isinstance(detail, dict):
            result['key'].update({name: detail[name] for name in
                                  ('security_id', 'origin', 'event_type', 'scheduled_date') if name in detail})
        queue_doc = position_doc = None
        if document is not None and last != 'UNKNOWN':
            try:
                w, cat = ctx.prior.window, ctx.prior.bundle.catalog
                restored = w.restore_checkpoint(cat, slot['model'], queue, document['queue_sha256'])
                days, asof = cat.sessions[slot['signal']], restored['asof']
                next_day = days[0] if asof == slot['signal'] else days[days.index(asof) + 1]
                if asof == last == document['previous_date'] and next_day == date:
                    queue_doc = restored
                    try:
                        position_doc = w.position_document(positions, document['positions_sha256'], slot['model'],
                                                           date, restored['scope'], cat.universe[slot['signal']])
                    except (ValueError, KeyError, TypeError):
                        pass
            except (ValueError, KeyError, TypeError, IndexError):
                pass
        pfe_check, pfe_reason = _pfe_old_check(ctx.prior.bundle.catalog, slot, sources, queue_doc)
        result['input_scope'] = queue_doc['scope'] if queue_doc is not None else 'UNKNOWN'
        result['conditions'] = _rows(slot, sources, quantity_doc=position_doc, queue_doc=queue_doc,
                                     position_sha=document['positions_sha256'] if position_doc is not None else '',
                                     reason=result['reason'], pfe_check=pfe_check, pfe_reason=pfe_reason)
    return result


def illustrate(root, slot, date, queue, positions, phase, day, day_sha256, *, evidence, evidence_sha256):
    """Проверить отдельные искусственные доказательства без передачи снимка"""
    base = classify(root, slot, date, queue, positions, phase, day, day_sha256)
    out = dict(mode='TEST_ONLY', authorization='NOT_GRANTED', account_action='STOP', key=dict(base['key']),
               input_scope=base['input_scope'],
               last_closed_date=base['last_closed_date'], test_results=[], reason='')
    checks = [dict(**{name: row[name] for name in ('path', *KEY, 'source_status', 'quantity',
                                                    'quantity_scope', 'quantity_proof_sha256', 'old_open_rights',
                                                    'old_rights_scope', 'pfe_prior_right_check')},
                   diagnostic_status='UNKNOWN' if row['quantity'] == 'UNKNOWN' else 'STOP',
                   reason=base['reason'], assessment='', actual_cash='UNKNOWN')
              for row in base['conditions']]
    out['test_results'] = checks
    if base['input_status'] != 'VALID':
        out['reason'] = base['reason']
        return out
    try:
        ctx = Context(root)
        c, prior, session = ctx.conditions, ctx.prior, ctx.session
        slot = prior.bind_slot(slot)
        doc = _bound_day(ctx, slot, date, day, day_sha256)
        w, bundle = prior.window, prior.bundle
        cat, producer, dep = bundle.catalog, prior.producer, bundle.dependency
        cp = w.restore_checkpoint(cat, slot['model'], queue, doc['queue_sha256'])
        if cp['scope'] != 'SYNTHETIC':
            raise ValueError('test_only_requires_synthetic_scope')
        if not isinstance(evidence, bytes) or not session._hash(evidence_sha256) or sha(evidence) != evidence_sha256:
            raise ValueError('independent_evidence_hash_mismatch_or_missing')
        packet = c._json(evidence)
        if (set(packet) != c.PACKET_FIELDS or packet['format'] != c.FORMAT or packet['slot'] != slot
                or packet['mode'] != 'SYNTHETIC_ZERO' or packet['scope'] != 'SYNTHETIC' or packet['session'] != date
                or packet['queue_sha256'] != doc['queue_sha256'] or packet['calendar_sha256'] != cat.calendar.sha256
                or c._b64(packet['checkpoint_b64'], 'checkpoint_b64') != queue
                or c._b64(packet['position_b64'], 'position_b64') != positions
                or c._b64(packet['phase_b64'], 'phase_b64') != phase
                or packet['phase_sha256'] != doc['phase_sha256']
                or not isinstance(packet['position_pins'], dict)
                or packet['position_pins'].get(date) != doc['positions_sha256']
                or not isinstance(packet['proofs'], list)):
            raise ValueError('evidence_binding_mismatch')
        expected = {producer.event_key(slot['model'], row): row for row in c._flagged(bundle, slot['signal'], date)}
        proofs, needed = {}, {date}
        for record in packet['proofs']:
            if not isinstance(record, dict) or set(record) != c.PROOF_FIELDS:
                raise ValueError('invalid_proof_record')
            raw_key = record['key']
            if not isinstance(raw_key, list) or not all(isinstance(part, str) for part in raw_key):
                raise ValueError('invalid_proof_key')
            key = tuple(raw_key)
            if key not in expected or key in proofs:
                raise ValueError('unknown_or_duplicate_proof_key')
            plan = c._plan(bundle, expected[key])
            if any(record[name] != value for name, value in plan.items()):
                raise ValueError('candidate_plan_or_date_domain_mismatch')
            raw = c._b64(record['r28_evidence_b64'], 'r28_evidence_b64')
            pin = record['r28_evidence_sha256']
            if not session._hash(pin) or sha(raw) != pin:
                raise ValueError('r28_proof_hash_mismatch')
            inner, inner_sha = producer._unpack_evidence(bundle, key, doc['queue_sha256'], packet['position_pins'], raw, pin)
            inner_doc = w.pinned_document(inner, inner_sha, 'r27_evidence')
            if expected[key]['event_type'] == 'dividends':
                if inner_doc.get('possible_dates') != plan['possible_dates']:
                    raise ValueError('r27_possible_date_domain_mismatch')
                needed.update(plan['possible_dates'])
            proofs[key] = (inner, inner_sha)
        raw_positions, _ = c._positions(bundle, slot, packet, cp['asof'], sorted(needed))

        def position_provider(session_date):
            if session_date not in raw_positions:
                raise w.Stop('positions', 'missing_pinned_position', model=slot['model'], date=session_date)
            return raw_positions[session_date], packet['position_pins'][session_date]

        for item in checks:
            key = tuple(item[name] for name in KEY)
            if key not in proofs:
                item['reason'] = 'missing_independent_event_proof'
                continue
            inner, inner_sha = proofs[key]
            try:
                if item['event_type'] == 'dividends':
                    assessment = dep.cash_dependency(cat, slot['model'], slot['signal'], date, item['security_id'],
                                                     queue, doc['queue_sha256'], inner, inner_sha,
                                                     position_provider, dict(packet['position_pins']))
                    item.update(diagnostic_status='NO_NEW_CASH_CONDITIONAL', reason='synthetic_zero_only',
                                assessment=assessment['decision'])
                else:
                    assessment = dep.pfe_dependency(cat, slot['model'], date, queue, doc['queue_sha256'],
                                                    positions, doc['positions_sha256'], inner, inner_sha)
                    item.update(diagnostic_status='STOP', reason='basis_event_stays_stopped',
                                assessment=assessment['decision'])
            except (ValueError, KeyError, TypeError, OSError) as error:
                item['reason'] = getattr(error, 'reason', str(error))
    except (ValueError, KeyError, TypeError, OSError) as error:
        out['reason'] = getattr(error, 'reason', str(error))
        for item in checks:
            item['diagnostic_status'] = 'STOP'
            item['reason'] = out['reason']
    return out
