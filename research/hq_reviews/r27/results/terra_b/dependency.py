"""Отдельные условные оценки зависимости, не снимающие исходный STOP"""

import window


PFE = 'CUSIP.717081103'


def _one_term(catalog, signal, session, sid):
    found = [r for r in catalog.terms if (r['signal'], r['date'], r['security_id']) == (signal, session, sid)]
    if len(found) != 1 or found[0]['original_status'] != 'STOP':
        raise window.Stop('dependency', 'missing_original_stopped_term', signal=signal, date=session, security_id=sid)
    return found[0]


def _queue(catalog, model, checkpoint_payload, checkpoint_sha, session):
    doc = window.restore_checkpoint(catalog, model, checkpoint_payload, checkpoint_sha)
    if doc['asof'] >= session:
        raise window.Stop('dependency', 'queue_not_before_event', model=model, date=session)
    open_rows = [r for r in doc['ledger_state']['rights'] if r['status'] == 'OPEN']
    if any(r['scheduled_date'] < session for r in open_rows):
        raise window.Stop('dependency', 'old_right_overdue', model=model, date=session)
    return doc, open_rows


def cash_dependency(catalog, model, signal, session, sid, checkpoint_payload, checkpoint_sha,
                    date_proof_payload, date_proof_sha, positions_provider):
    """Только новое начисление, старые права остаются в неизменном снимке"""
    term = _one_term(catalog, signal, session, sid)
    doc, old = _queue(catalog, model, checkpoint_payload, checkpoint_sha, session)
    proof = window.pinned_document(date_proof_payload, date_proof_sha, 'date_proof')
    required = {'model', 'signal', 'date', 'security_id', 'scope', 'complete', 'evidence_ref', 'possible_dates'}
    if (set(proof) != required or proof['model'] != model or proof['signal'] != signal or proof['date'] != session
            or proof['security_id'] != sid or proof['scope'] != doc['scope'] or proof['complete'] is not True):
        raise window.Stop('dependency', 'incomplete_date_domain', model=model, signal=signal, date=session, security_id=sid)
    window.evidence(proof['evidence_ref'])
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
        payload, pin = positions_provider(day)
        inv = window.position_document(payload, pin, model, day, doc['scope'], catalog.universe[signal])
        if sid not in inv['positions'] or not isinstance(inv['positions'][sid], dict):
            raise window.Stop('dependency', 'missing_explicit_position', model=model, signal=signal, date=day, security_id=sid)
        pos = inv['positions'][sid]
        if type(pos.get('quantity')) is not int or pos['quantity'] != 0:
            raise window.Stop('dependency', 'position_not_proven_zero', model=model, signal=signal, date=day, security_id=sid)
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
    doc, old = _queue(catalog, model, checkpoint_payload, checkpoint_sha, session)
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
