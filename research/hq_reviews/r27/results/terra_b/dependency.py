"""Отдельные условные оценки зависимости, не снимающие исходный STOP"""

import window


PFE = 'CUSIP.717081103'


def _one_term(catalog, signal, session, sid):
    found = [r for r in catalog.terms if (r['signal'], r['date'], r['security_id']) == (signal, session, sid)]
    raw = [r for r in catalog.events if (r['signal'], r['date'], r['security_id']) == (signal, session, sid)]
    if (len(found) != 1 or found[0]['original_status'] != 'STOP' or len(raw) != 1
            or raw[0]['event_type'] != 'dividends' or raw[0]['cash_failure'] != 'True' or raw[0]['usability'] != 'STOP'):
        raise window.Stop('dependency', 'missing_original_stopped_term', signal=signal, date=session, security_id=sid)
    return found[0]


def _queue(catalog, model, signal, checkpoint_payload, checkpoint_sha, session):
    doc = window.restore_checkpoint(catalog, model, checkpoint_payload, checkpoint_sha)
    sessions = catalog.sessions.get(signal, ())
    if session not in sessions:
        raise window.Stop('dependency', 'event_outside_signal_window', model=model, signal=signal, date=session)
    index = sessions.index(session)
    previous = sessions[index - 1] if index else signal
    if doc['asof'] != previous:
        raise window.Stop('dependency', 'queue_not_at_previous_session', model=model, signal=signal,
                          date=session, expected=previous, actual=doc['asof'])
    open_rows = [r for r in doc['ledger_state']['rights'] if r['status'] == 'OPEN']
    if any(r['scheduled_date'] < session for r in open_rows):
        raise window.Stop('dependency', 'old_right_overdue', model=model, date=session)
    return doc, open_rows


def cash_dependency(catalog, model, signal, session, sid, checkpoint_payload, checkpoint_sha,
                    date_proof_payload, date_proof_sha, positions_provider, position_pins):
    """Только новое начисление, старые права остаются в неизменном снимке"""
    term = _one_term(catalog, signal, session, sid)
    doc, old = _queue(catalog, model, signal, checkpoint_payload, checkpoint_sha, session)
    proof = window.pinned_document(date_proof_payload, date_proof_sha, 'date_proof')
    required = {'model', 'signal', 'date', 'security_id', 'scope', 'complete', 'evidence_ref', 'possible_dates',
                'basis_complete', 'cash_only', 'basis_evidence_ref', 'links_complete', 'linked_ids', 'links_evidence_ref'}
    if (set(proof) != required or proof['model'] != model or proof['signal'] != signal or proof['date'] != session
            or proof['security_id'] != sid or proof['scope'] != doc['scope'] or proof['complete'] is not True
            or proof['basis_complete'] is not True or proof['cash_only'] is not True or proof['links_complete'] is not True):
        raise window.Stop('dependency', 'incomplete_date_domain', model=model, signal=signal, date=session, security_id=sid)
    for field in ('evidence_ref', 'basis_evidence_ref', 'links_evidence_ref'):
        window.evidence(proof[field])
    linked = proof['linked_ids']
    if (not isinstance(linked, list) or not linked or any(not isinstance(x, str) or not x for x in linked)
            or len(set(linked)) != len(linked) or sid not in linked):
        raise window.Stop('dependency', 'incomplete_linked_securities', model=model, signal=signal, date=session, security_id=sid)
    dates = proof['possible_dates']
    if (not isinstance(dates, list) or not dates or any(not isinstance(d, str) for d in dates)
            or len(set(dates)) != len(dates) or session not in dates):
        raise window.Stop('dependency', 'missing_possible_date', model=model, signal=signal, date=session, security_id=sid)
    if term['alternative_date'] and term['alternative_date'] not in dates:
        raise window.Stop('dependency', 'missing_alternative_date', model=model, signal=signal, date=session, security_id=sid)
    if doc['scope'] != 'SYNTHETIC' and any(d > session for d in dates):
        raise window.Stop('dependency', 'future_positions_not_permitted', model=model, signal=signal, date=session, security_id=sid)
    for day in dates:
        if day not in catalog.sessions[signal]:
            raise window.Stop('dependency', 'date_outside_window', model=model, signal=signal, date=day, security_id=sid)
        try:
            payload, _ = positions_provider(day)
        except window.Stop:
            raise
        except (KeyError, OSError, TypeError, ValueError) as error:
            raise window.Stop('positions', 'position_provider_unavailable', model=model, signal=signal,
                              date=day, security_id=sid) from error
        pin = position_pins.get(day) if isinstance(position_pins, dict) else None
        inv = window.position_document(payload, pin, model, day, doc['scope'], catalog.universe[signal])
        for related_sid in linked:
            if related_sid not in inv['positions'] or not isinstance(inv['positions'][related_sid], dict):
                raise window.Stop('dependency', 'missing_explicit_position', model=model, signal=signal, date=day, security_id=related_sid)
            pos = inv['positions'][related_sid]
            if type(pos.get('quantity')) is not int or pos['quantity'] != 0:
                raise window.Stop('dependency', 'position_not_proven_zero', model=model, signal=signal, date=day, security_id=related_sid)
    return dict(decision='NO_NEW_RIGHT_CONDITIONAL', source_status='STOP', date_status=term['date_status'],
                scope=doc['scope'], old_open=len(old), old_positive=sum(catalog.ledger.money(r['amount_usd']) > 0 for r in old),
                old_zero=sum(catalog.ledger.money(r['amount_usd']) == 0 for r in old),
                payments_due=sum(r['scheduled_date'] == session for r in old), checkpoint_sha256=checkpoint_sha,
                actual_position='UNKNOWN', cash_available='UNKNOWN')


def pfe_dependency(catalog, model, session, checkpoint_payload, checkpoint_sha,
                   positions_payload, positions_sha, proof_payload, proof_sha):
    """Отделить cash-ноль от иных прав только в доказанной полной описи"""
    if session != '2020-11-17':
        raise window.Stop('pfe', 'wrong_basis_event_date', model=model, date=session, security_id=PFE)
    raw = [r for r in catalog.events if (r['signal'], r['date'], r['security_id']) == ('2020-10-30', session, PFE)]
    if len(raw) != 1 or raw[0]['event_type'] != 'splits' or raw[0]['basis_failure'] != 'True' or raw[0]['usability'] != 'STOP':
        raise window.Stop('pfe', 'missing_original_stopped_basis', model=model, date=session, security_id=PFE)
    doc, old = _queue(catalog, model, '2020-10-30', checkpoint_payload, checkpoint_sha, session)
    positions = window.position_document(positions_payload, positions_sha, model, session, doc['scope'], catalog.universe['2020-10-30'])
    proof = window.pinned_document(proof_payload, proof_sha, 'pfe_proof')
    required = {'model', 'date', 'scope', 'source_status', 'links_complete', 'basis_complete', 'rights_complete',
                'noncash_absent', 'links_evidence_ref', 'basis_evidence_ref', 'rights_evidence_ref',
                'queue_sha256', 'positions_sha256', 'links', 'claims'}
    if (set(proof) != required or proof['model'] != model or proof['date'] != session or proof['scope'] != doc['scope']
            or proof['source_status'] != 'STOP' or proof['queue_sha256'] != checkpoint_sha or proof['positions_sha256'] != positions_sha
            or any(proof[k] is not True for k in ('links_complete', 'basis_complete', 'rights_complete', 'noncash_absent'))):
        raise window.Stop('pfe', 'incomplete_or_unbound_proof', model=model, date=session, security_id=PFE)
    for name in ('links_evidence_ref', 'basis_evidence_ref', 'rights_evidence_ref'):
        window.evidence(proof[name])
    links, claims = proof['links'], proof['claims']
    if not isinstance(links, dict) or not isinstance(claims, dict) or links.get(PFE) != 'RELATED':
        raise window.Stop('pfe', 'unknown_relatedness', model=model, date=session, security_id=PFE)
    if any(v not in ('RELATED', 'UNRELATED') for v in links.values()):
        raise window.Stop('pfe', 'unknown_relatedness', model=model, date=session, security_id=PFE)
    relevant = {sid for sid, relation in links.items() if relation == 'RELATED'}
    if not relevant or any(sid not in positions['positions'] for sid in relevant):
        raise window.Stop('pfe', 'missing_affected_position', model=model, date=session, security_id=PFE)
    if any(sid not in links for sid in positions['positions']) or any(r['security_id'] not in links for r in old):
        raise window.Stop('pfe', 'incomplete_relation_inventory', model=model, date=session, security_id=PFE)
    for sid in relevant:
        p = positions['positions'][sid]
        if not isinstance(p, dict) or type(p.get('quantity')) is not int or p['quantity'] != 0:
            raise window.Stop('pfe', 'affected_position_not_zero', model=model, date=session, security_id=sid)
    related = [r for r in old if r['security_id'] in relevant]
    dividend = [r for r in catalog.events if (r['signal'], r['date'], r['security_id']) ==
                ('2020-10-30', '2020-11-05', PFE)]
    audit = [r for r in related if r['security_id'] == PFE and r['origin'] == '2020-11-05']
    if (len(dividend) != 1 or dividend[0]['event_type'] != 'dividends' or len(audit) != 1
            or audit[0]['scheduled_date'] != dividend[0]['scheduled_date']
            or catalog.ledger.money(audit[0]['per_share_usd']) != catalog.ledger.money(dividend[0]['cash_per_share_usd'])):
        raise window.Stop('pfe', 'missing_or_changed_zero_cash_audit', model=model, date=session, security_id=PFE)
    keys = {'|'.join((r['model'], r['security_id'], r['origin'])) for r in related}
    if set(claims) != keys:
        raise window.Stop('pfe', 'incomplete_claim_inventory', model=model, date=session, security_id=PFE)
    for r in related:
        key = '|'.join((r['model'], r['security_id'], r['origin']))
        if claims[key] != 'FIXED_CASH_ONLY' or r['quantity_before'] != 0 or catalog.ledger.money(r['amount_usd']) != 0:
            raise window.Stop('pfe', 'positive_unknown_or_noncash_right', model=model, date=session, security_id=r['security_id'])
    return dict(decision='MODEL_ZERO_CASH_ONLY_CONDITIONAL', source_status='STOP', scope=doc['scope'],
                preserved_open=len(old), related_zero_cash=len(related), checkpoint_sha256=checkpoint_sha,
                actual_position='UNKNOWN', actual_rights='UNKNOWN', cash_available='UNKNOWN')
