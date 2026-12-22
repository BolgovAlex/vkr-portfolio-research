"""Изолированные данные проверок, не реальные состояния счета"""

import window


def fresh(catalog, model, signal, scope='SYNTHETIC', evidence_ref=None):
    if scope != 'SYNTHETIC' and signal != '2019-12-31':
        raise window.Stop('fixture', 'noninitial_empty_archive_state', model=model, signal=signal)
    catalog.calendar.require_trading_session(signal)
    ref = evidence_ref or f'{scope}_INITIAL_COMPLETE_RIGHTS'
    state = catalog.ledger.new_state(True, ref, catalog.calendar)
    state['last_closed_date'] = signal
    payload = window.checkpoint(catalog, model, state, scope, True, ref)
    return payload, window.sha(payload)


def empty_before(catalog, model, signal, session):
    """Искусственная полная очередь на предыдущей закрытой сессии"""
    days = catalog.sessions[signal]
    index = days.index(session)
    previous = days[index - 1] if index else signal
    ref = 'SYNTHETIC_EMPTY_COMPLETE_QUEUE_ASOF_PREVIOUS_SESSION'
    state = catalog.ledger.new_state(True, ref, catalog.calendar)
    state['last_closed_date'] = previous
    payload = window.checkpoint(catalog, model, state, 'SYNTHETIC', True, ref)
    return payload, window.sha(payload)


def positions(model, scope, by_date, evidence_ref=None, catalog=None):
    def provide(session):
        entries = dict(by_date.get(session, {}))
        if catalog is not None and scope == 'SYNTHETIC':
            signals = [s for s, days in catalog.sessions.items() if session in days]
            if len(signals) != 1:
                raise window.Stop('fixture', 'ambiguous_session', date=session)
            entries = {**{sid: 0 for sid in catalog.universe[signals[0]]}, **entries}
        data = dict(model=model, date=session, complete=True, scope=scope,
                    evidence_ref=evidence_ref or f'{scope}_COMPLETE_PRETRADE_POSITIONS',
                    positions={sid: {'quantity': q} for sid, q in entries.items()})
        payload = window.encode(data)
        return payload, window.sha(payload)
    return provide


def phase(model, scope, evidence_ref=None):
    def provide(session):
        payload = window.encode(dict(model=model, date=session, complete=True, scope=scope,
                                     evidence_ref=evidence_ref or f'{scope}_COMPLETED_TRADE_PHASE'))
        return payload, window.sha(payload)
    return provide


def anchors(provider, dates):
    """Только для заранее построенных искусственных или закрепленных архивных входов"""
    return {day: provider(day)[1] for day in dates}


def date_proof(model, scope, signal, session, sid, dates):
    payload = window.encode(dict(model=model, signal=signal, date=session, security_id=sid, scope=scope,
                                 complete=True, evidence_ref=f'{scope}_COMPLETE_DATE_DOMAIN', possible_dates=dates,
                                 basis_complete=True, cash_only=True, basis_evidence_ref=f'{scope}_COMPLETE_CASH_BASIS',
                                 links_complete=True, linked_ids=[sid], links_evidence_ref=f'{scope}_COMPLETE_LINKS'))
    return payload, window.sha(payload)


def synthetic_right(catalog, signal, origin, end, sid, rate, due, quantity, model='H'):
    cp, pin = fresh(catalog, model, signal)
    row = window.synthetic_row(signal, origin, sid, rate, due)
    pos = positions(model, 'SYNTHETIC', {origin: {sid: quantity}}, catalog=catalog)
    done = phase(model, 'SYNTHETIC')
    days = [d for d in catalog.sessions[signal] if d <= end]
    result = window.process_window(catalog, model, signal, end, cp, pin,
                                   pos, done, position_pins=anchors(pos, [origin]),
                                   phase_pins=anchors(done, days), synthetic_rows=[row])
    if result['status'] != 'CONDITIONAL':
        raise window.Stop('fixture', 'synthetic_right_failed', model=model, date=origin, security_id=sid)
    return result


def pfe_proof(model, session, checkpoint_sha, positions_sha, links_value, claims_value, catalog=None, **changes):
    if catalog is not None:
        links_value = {**{sid: 'UNRELATED' for sid in catalog.universe['2020-10-30']}, **links_value}
    data = dict(model=model, date=session, scope='SYNTHETIC', source_status='STOP',
                links_complete=True, basis_complete=True, rights_complete=True, noncash_absent=True,
                links_evidence_ref='SYNTHETIC_COMPLETE_LINKS', basis_evidence_ref='SYNTHETIC_COMPLETE_BASES',
                rights_evidence_ref='SYNTHETIC_COMPLETE_RIGHTS', queue_sha256=checkpoint_sha,
                positions_sha256=positions_sha, links=links_value, claims=claims_value)
    data.update(changes)
    payload = window.encode(data)
    return payload, window.sha(payload)
