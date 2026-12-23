"""Отдельные искусственные состояния для проверки интерфейса R29 Terra B"""

import base64
import importlib.util
import json
from pathlib import Path


def _context(root):
    # Явная загрузка соседнего модуля работает и при запуске Python с -I
    spec = importlib.util.spec_from_file_location('r29_terra_b_conditions', Path(__file__).with_name('conditions.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Context(root)


def _one(rows, label):
    rows = list(rows)
    if len(rows) != 1:
        raise ValueError(f'{label}: ожидается ровно одна строка')
    return rows[0]


def _b64(payload):
    return base64.b64encode(payload).decode('ascii')


def _pfe_source(catalog, signal, day, sid):
    audit = _one((r for r in catalog.pfe if r['case'] == 'ISOLATED_ZERO'
                  and r['security_id'] == sid and r['basis_event'] == day), 'pfe_audit')
    cash = _one((r for r in catalog.events if r['signal'] == signal and r['date'] == audit['origin']
                 and r['security_id'] == sid and r['event_type'] == 'dividends'), 'pfe_cash')
    if (audit['quantity'] != '0' or audit['amount_usd'] != '0' or audit['gate'] != 'STOP'
            or audit['scheduled_date'] != cash['scheduled_date']):
        raise ValueError('pfe_audit: противоречивый исходный пример')
    return audit, cash


def case(root, signal, day, *, path='nominal', model='H', quantities=None, checkpoint=None,
         omitted=None, rule_kind='KNOWN_RULE'):
    """Вернуть все входы одного вызова resolve на искусственном состоянии

    quantities: дата -> security_id -> количество, None означает неизвестное значение
    checkpoint: байты полного снимка или пара (байты, SHA)
    omitted: идентификаторы бумаг или полные ключи, для которых не передавать proof
    """
    if rule_kind not in ('KNOWN_RULE', 'NONE', 'FUTURE_OBSERVATION'):
        raise ValueError('неизвестный вид правила')
    ctx = _context(root)
    bundle, producer, w = ctx.bundle, ctx.producer, ctx.window
    c, f = bundle.catalog, bundle.fixtures
    slot = dict(_one((s for s in ctx.slots if (s['path'], s['model'], s['signal']) == (path, model, signal)), 'slot'))
    if day not in c.sessions[signal]:
        raise ValueError('сессия отсутствует в окне сигнала')

    failed = []
    for row in c.source_rows(signal, day):
        try:
            w.base_gate(row)
        except w.Stop:
            failed.append(row)

    terms = {}
    dates = {day}
    pfe_audits = {}
    for row in failed:
        sid = row['security_id']
        if row['event_type'] == 'dividends':
            term = _one((t for t in c.terms if (t['signal'], t['date'], t['security_id']) ==
                         (signal, day, sid)), 'cash_term')
            possible = [term['candidate_date']]
            if term['alternative_date']:
                possible.append(term['alternative_date'])
            if not all(possible) or len(set(possible)) != len(possible) or day not in possible:
                raise ValueError('противоречивые возможные даты')
            terms[sid] = (term, possible)
            dates.update(possible)
        elif row['event_type'] == 'splits' and sid == bundle.dependency.PFE:
            pfe_audits[sid] = _pfe_source(c, signal, day, sid)
        else:
            raise ValueError('неподдерживаемая исходная блокировка')
    if not dates.issubset(c.sessions[signal]):
        raise ValueError('возможная дата вне окна сигнала')

    if checkpoint is None and pfe_audits:
        sid, (audit, cash) = _one(pfe_audits.items(), 'pfe')
        old = f.synthetic_right(c, signal, audit['origin'], c.sessions[signal][c.sessions[signal].index(day) - 1],
                                sid, cash['cash_per_share_usd'], audit['scheduled_date'], 0, model=model)
        cp = old['checkpoint']
        before = w.sha(cp)
    elif checkpoint is None:
        cp, before = f.empty_before(c, model, signal, day)
    elif isinstance(checkpoint, tuple):
        cp, before = checkpoint
        if w.sha(cp) != before:
            raise ValueError('SHA снимка очереди не совпадает')
    else:
        cp = checkpoint
        before = w.sha(cp)
    cp_doc = w.restore_checkpoint(c, model, cp, before)
    day_index = c.sessions[signal].index(day)
    previous = c.sessions[signal][day_index - 1] if day_index else signal
    if cp_doc['scope'] != 'SYNTHETIC' or cp_doc['asof'] != previous:
        raise ValueError('нужен искусственный снимок на предыдущую сессию')

    quantities = {} if quantities is None else {d: dict(values) for d, values in quantities.items()}
    if set(quantities) - dates:
        raise ValueError('позиции заданы для лишней даты')
    raw_positions = f.positions(model, 'SYNTHETIC', quantities, catalog=c)
    current, _ = raw_positions(day)
    position_docs = {day: current}
    future_dates = sorted(d for d in dates if d > day)
    if any(d < day for d in dates):
        raise ValueError('прошлая альтернативная дата не поддерживается')
    for date in future_dates:
        if rule_kind == 'KNOWN_RULE':
            doc = json.loads(current)
            for sid, value in quantities.get(date, {}).items():
                if sid not in doc['positions'] or doc['positions'][sid]['quantity'] != value:
                    raise ValueError('будущая позиция противоречит правилу неизменности')
            doc['date'] = date
            position_docs[date] = w.encode(doc)
        else:
            # Используется только для подготовки результата R28 с отрицательным пакетом
            position_docs[date], _ = raw_positions(date)

    position_pins = {date: w.sha(payload) for date, payload in position_docs.items()}
    phase = f.phase(model, 'SYNTHETIC')
    phase_bytes, phase_sha = phase(day)
    phase_pins = {day: phase_sha}

    def positions(date):
        return position_docs[date], position_pins[date]

    rule = None
    if future_dates and rule_kind != 'NONE':
        inventory = json.loads(current)
        rule = dict(kind='SYNTHETIC_UNCHANGED_INVENTORY_V1' if rule_kind == 'KNOWN_RULE' else 'FUTURE_OBSERVATION',
                    path=path, model=model, signal=signal,
                    known_at=previous if rule_kind == 'KNOWN_RULE' else future_dates[-1], start=day,
                    through=future_dates[-1], inventory_sha256=position_pins[day],
                    security_ids=sorted(inventory['positions']), complete=True, position_changes=[])

    omitted = set() if omitted is None else set(omitted)
    proofs, proof_pins, proof_records = {}, {}, []
    for row in failed:
        key = producer.event_key(model, row)
        sid = row['security_id']
        if sid in omitted or key in omitted:
            continue
        if row['event_type'] == 'dividends':
            term, possible = terms[sid]
            inner, _ = f.date_proof(model, 'SYNTHETIC', signal, day, sid, possible)
            planned, candidate, unit = term['scheduled_date'], term['amount_usd'], term['unit']
            related_date, related_amount = '', ''
        else:
            audit, cash = pfe_audits[sid]
            possible = [day]
            inner, _ = f.pfe_proof(model, day, before, position_pins[day], {sid: 'RELATED'},
                                   {f'{model}|{sid}|{audit["origin"]}': 'FIXED_CASH_ONLY'}, catalog=c)
            planned = candidate = unit = ''
            related_date, related_amount = audit['scheduled_date'], cash['cash_per_share_usd']
        proof, pin = producer.make_evidence(bundle, key, before, position_pins, inner)
        proofs[key], proof_pins[key] = proof, pin
        proof_records.append(dict(key=list(key), r28_evidence_b64=_b64(proof), r28_evidence_sha256=pin,
                                  planned_date=planned, possible_dates=possible, candidate_amount_usd=candidate,
                                  unit=unit, related_cash_planned_date=related_date,
                                  related_cash_per_share_usd=related_amount))

    result = producer.process_window(bundle, model, signal, day, cp, before, positions, phase,
                                     position_pins=position_pins, phase_pins=phase_pins, accept_fixed_tape=True,
                                     enable_synthetic_zero=True, proofs=proofs, proof_pins=proof_pins)
    packet = dict(format='R29_TERRA_B_EVIDENCE_V1', slot=slot, scope='SYNTHETIC', mode='SYNTHETIC_ZERO',
                  session=day, queue_sha256=before, checkpoint_b64=_b64(cp), calendar_sha256=c.calendar.sha256,
                  position_b64=_b64(current), position_pins=position_pins, phase_b64=_b64(phase_bytes),
                  phase_sha256=phase_sha, proofs=proof_records, future_rule=rule)
    evidence = w.encode(packet)
    return dict(slot=slot, before=before, result=result, evidence=evidence, evidence_sha256=w.sha(evidence))
