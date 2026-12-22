#!/usr/bin/env python3
"""Сборка проверок Terra B без новых сделок и годового пути"""

import csv
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dependency
import fixtures
import window


REVISION = 'b12496b98e1b77ac84e141ae7253bd4adc5ce3cb'
R25 = 'research/hq_reviews/r25'
R26 = 'research/hq_reviews/r26'
EVENT_FIELDS = 'model date security_id type origin amount_usd'.split()
META_FIELDS = 'model date security_id type origin planned per_share'.split()
RIGHT_FIELDS = 'model security_id origin scheduled_date amount_usd'.split()
ISSUE_FIELDS = 'model signal date security_id status action reason unblock'.split()
GATE_FIELDS = ('signal date security_id symbol possible_stock baseline_q0 baseline_q1 before_quantity '
               'synthetic_zero synthetic_positive synthetic_unknown incomplete_queue date_status alternative_date '
               'amount_usd scheduled_date unit book_admission source_status actual_cash '
               'zero_requirements old_rights_policy').split()


def write(path, fields, data):
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(data)


def read(catalog, path):
    return window.csv_rows(catalog.read(path))


def add_issue(issues, status, action, reason, unblock, model='', signal='', day='', security=''):
    issues.append(dict(model=model, signal=signal, date=day, security_id=security, status=status,
                       action=action, reason=reason, unblock=unblock))


def exact(data, fields):
    return Counter(tuple(Decimal(r[f]) if f == 'amount_usd' else r[f] for f in fields) for r in data)


def process(catalog, model, signal, end, cp, pin, pos, phase, **options):
    asof = window.pinned_document(cp, pin, 'checkpoint')['asof']
    days = [d for d in catalog.sessions[signal] if asof < d <= end]
    synthetic = options.get('synthetic_rows')
    tape = catalog.events if synthetic is None else synthetic
    grouped = defaultdict(list)
    for row in tape:
        if row.get('signal') == signal and row.get('date') in days:
            grouped[row['date']].append(row)
    safe_dates = []
    for day, group in grouped.items():
        try:
            for row in group:
                window.base_gate(row)
            safe_dates.append(day)
        except window.Stop:
            pass
    return window.process_window(catalog, model, signal, end, cp, pin, pos, phase,
                                 position_pins=fixtures.anchors(pos, safe_dates),
                                 phase_pins=fixtures.anchors(phase, days), **options)


def cash(catalog, model, signal, session, sid, cp, pin, proof, proof_pin, provider):
    dates = window.pinned_document(proof, proof_pin, 'date_proof')['possible_dates']
    return dependency.cash_dependency(catalog, model, signal, session, sid, cp, pin, proof, proof_pin,
                                      provider, fixtures.anchors(provider, dates))


def source_row(catalog, signal, session, sid):
    found = [r for r in catalog.events if (r['signal'], r['date'], r['security_id']) == (signal, session, sid)]
    if len(found) != 1:
        raise window.Stop('source', 'missing_or_duplicate_event', signal=signal, date=session, security_id=sid)
    return found[0]


def initial_archive(catalog):
    universe = [r for r in read(catalog, f'{R25}/inputs/universe.csv') if r['signal'] == '2019-12-31' and r['active'] == '1']
    active = {r['security_id'] for r in universe}
    holdings = [r for r in read(catalog, f'{R25}/pilot/nominal/prefix/holdings.csv') if r['signal'] == '2019-12-31']
    initial = {(r['model'], r['security_id']): int(r['held_shares']) for r in holdings}
    states = [r for r in read(catalog, f'{R25}/pilot/nominal/prefix/state.csv') if r['signal'] == '2019-12-31']
    if (len(active) != 16 or len(universe) != 16 or len(initial) != len(holdings) or
            set(initial) != {(m, sid) for m in catalog.ledger.MODELS for sid in active} or any(initial.values()) or
            len(states) != 3 or {r['model'] for r in states} != set(catalog.ledger.MODELS) or
            any(Decimal(r['rights_usd']) != 0 for r in states) or
            'без начальных позиций, требований и сумм к расчету' not in catalog.read(f'{R25}/PLAN.md').decode('utf-8')):
        raise window.Stop('archive', 'initial_inventory_not_proven')
    fills = read(catalog, f'{R25}/pilot/nominal/prefix/fills.csv')
    if (len(fills) != 30 or len({(r['model'], r['signal'], r['execution'], r['security_id']) for r in fills}) != 30
            or any(r['signal'] != '2019-12-31' or not '2019-12-31' < r['execution'] <= '2020-01-31'
                   or (r['model'], r['security_id']) not in initial for r in fills)):
        raise window.Stop('archive', 'prefix_fills_not_complete')
    recorded = read(catalog, f'{R26}/results/terra_b/output/pretrade_inputs.csv')
    if len(recorded) != 15:
        raise window.Stop('archive', 'pretrade_count_mismatch')
    by_model_date = defaultdict(dict)
    for r in recorded:
        if not '2019-12-31' < r['date'] <= '2020-01-31':
            raise window.Stop('archive', 'pretrade_outside_prefix')
        key = (r['model'], r['security_id'])
        if key not in initial:
            raise window.Stop('archive', 'pretrade_missing_initial_key', model=r['model'], security_id=r['security_id'])
        actual = initial[key] + sum(int(f['archived_fill']) for f in fills
                                    if (f['model'], f['security_id']) == key and f['execution'] < r['date'])
        if actual != int(r['quantity_before']) or r['lot_ref'] != 'UNKNOWN':
            raise window.Stop('archive', 'pretrade_quantity_mismatch', model=r['model'], date=r['date'], security_id=r['security_id'])
        if r['security_id'] in by_model_date[(r['model'], r['date'])]:
            raise window.Stop('archive', 'duplicate_pretrade_key')
        by_model_date[(r['model'], r['date'])][r['security_id']] = actual
    by_model = {}
    for model in catalog.ledger.MODELS:
        by_date = {}
        for m, date in by_model_date:
            if m == model:
                by_date[date] = {sid: initial[(model, sid)] + sum(int(f['archived_fill']) for f in fills
                                  if f['model'] == model and f['security_id'] == sid and f['execution'] < date)
                                 for sid in catalog.universe['2019-12-31']}
        by_model[model] = by_date
    r21 = read(catalog, 'research/hq_reviews/r21/market/2019-12-31/events.csv')
    r25 = [r for r in catalog.events if r['signal'] == '2019-12-31']
    source = {(r['date'], r['security_id']): r for r in r25}
    if len(r21) != len(source) or len(r21) != 5:
        raise window.Stop('archive', 'r21_source_count_mismatch')
    for r in r21:
        x = source[(r['date'], r['security_id'])]
        if Decimal(r['per_share_usd']) != Decimal(x['cash_per_share_usd']) or r['scheduled_date'] != x['scheduled_date']:
            raise window.Stop('archive', 'r21_source_mismatch', date=r['date'], security_id=r['security_id'])
    checks = read(catalog, f'{R26}/results/terra_a/output/prefix_checks.csv')
    if len(checks) != 30 or any(r['match'] != 'PASS' or r['signal'] != '2019-12-31' for r in checks):
        raise window.Stop('archive', 'prefix_phase_proof_incomplete')
    return by_model, f'R25_PLAN_STATE:{catalog.used[f"{R25}/PLAN.md"]}', f'R26_PREFIX_PHASE:{catalog.used[f"{R26}/results/terra_a/output/prefix_checks.csv"]}'


def archive(catalog, output):
    positions, init_ref, prefix_ref = initial_archive(catalog)
    first, first_meta, first_cp, status_rows = [], [], {}, []
    for model in catalog.ledger.MODELS:
        cp, pin = fixtures.fresh(catalog, model, '2019-12-31', 'ARCHIVE', init_ref)
        result = process(catalog, model, '2019-12-31', '2020-01-31', cp, pin,
                                       fixtures.positions(model, 'ARCHIVE', positions[model], evidence_ref='R25_PREFIX_HOLDINGS_FILLS_PINNED'),
                                       fixtures.phase(model, 'ARCHIVE', prefix_ref), accept_fixed_tape=True)
        if result['status'] != 'CONDITIONAL':
            raise window.Stop('archive', 'prefix_window_stop', model=model, detail=str(result['stop']))
        first.extend(result['events'])
        first_meta.extend(result['event_terms'])
        first_cp[model] = result['checkpoint']
        status_rows.append(dict(model=model, scope='prefix', status=result['status'],
                                source_completeness=result['source_completeness'], actual_cash=result['actual_cash_available']))
    second_source = read(catalog, 'research/hq_reviews/r21/market/2020-01-31/events.csv')
    if second_source:
        raise window.Stop('archive', 'unexpected_events_before_03feb')
    full_checks = read(catalog, f'{R26}/results/terra_a/output/full_checks.csv')
    if len(full_checks) != 64 or any(r['match'] != 'PASS' for r in full_checks):
        raise window.Stop('archive', 'full_phase_proof_incomplete')
    full_ref = f'R26_FULL_PHASE:{catalog.used[f"{R26}/results/terra_a/output/full_checks.csv"]}'
    all_events, all_meta, full_cp = list(first), list(first_meta), {}
    for model in catalog.ledger.MODELS:
        cp = first_cp[model]
        result = process(catalog, model, '2020-01-31', '2020-02-03', cp, window.sha(cp),
                                       fixtures.positions(model, 'ARCHIVE', {}, evidence_ref='ARCHIVE_NOT_USED'),
                                       fixtures.phase(model, 'ARCHIVE', full_ref), accept_fixed_tape=True)
        if result['status'] != 'CONDITIONAL':
            raise window.Stop('archive', 'second_window_stop', model=model, detail=str(result['stop']))
        all_events.extend(result['events'])
        all_meta.extend(result['event_terms'])
        full_cp[model] = result['checkpoint']
        status_rows.append(dict(model=model, scope='full', status=result['status'],
                                source_completeness=result['source_completeness'], actual_cash=result['actual_cash_available']))
    opened = {}
    checkpoint_rows = []
    for name, items in [('prefix', first_cp), ('full', full_cp)]:
        opened[name] = []
        for model, payload in items.items():
            doc = window.restore_checkpoint(catalog, model, payload, window.sha(payload))
            opened[name].extend(catalog.ledger.open_rights(doc['ledger_state'], catalog.calendar))
            filename = f'{name}_{model}_checkpoint.json'
            (output / filename).write_bytes(payload)
            checkpoint_rows.append(dict(file=filename, model=model, asof=doc['asof'], sha256=window.sha(payload)))
    checks = []
    for scope, kind, actual, fields in [('prefix', 'events', first, EVENT_FIELDS), ('prefix', 'open_rights', opened['prefix'], RIGHT_FIELDS),
                                         ('full', 'events', all_events, EVENT_FIELDS), ('full', 'open_rights', opened['full'], RIGHT_FIELDS)]:
        control = read(catalog, f'{R25}/pilot/nominal/{scope}/{kind}.csv')
        a, b = exact(actual, fields), exact(control, fields)
        match = a == b and len(a) == len(actual) and len(b) == len(control)
        checks.append(dict(scope=scope, kind=kind, actual=len(actual), reference=len(control), status='PASS' if match else 'STOP'))
        if not match:
            raise window.Stop('archive', 'saved_control_mismatch', scope=scope, kind=kind)
    return dict(prefix_events=first, full_events=all_events, prefix_open=opened['prefix'], full_open=opened['full'],
                prefix_meta=first_meta, full_meta=all_meta, checks=checks, statuses=status_rows, checkpoints=checkpoint_rows)


def gates(catalog):
    grouped = defaultdict(list)
    for r in catalog.cash_checks:
        grouped[(r['signal'], r['date'], r['security_id'])].append(r)
    if len(grouped) != 13 or len(catalog.cash_checks) != 26:
        raise window.Stop('gates', 'wrong_cash_flag_count')
    terms = {(r['signal'], r['date'], r['security_id']): r for r in catalog.terms}
    out = []
    class Poison(dict):
        touched = False
        def __contains__(self, key):
            self.touched = True
            raise AssertionError('quantity was read')
        def __getitem__(self, key):
            self.touched = True
            raise AssertionError('quantity was read')
    for (signal, session, sid), checks in sorted(grouped.items()):
        if ({r['isolated_quantity'] for r in checks} != {'0', '1'} or
                len({r['possible_stock'] for r in checks}) != 1 or
                any(r['gate'] != 'STOP' or r['reason'] != 'CASH_FAILURE_BEFORE_QUANTITY' for r in checks)):
            raise window.Stop('gates', 'hq_baseline_mismatch', signal=signal, date=session, security_id=sid)
        raw, term = source_row(catalog, signal, session, sid), terms[(signal, session, sid)]
        try:
            window.base_gate(raw)
            base = 'MISSED'
        except window.Stop:
            base = 'STOP'
        state = catalog.ledger.new_state(True, 'SYNTHETIC_PROOF', catalog.calendar)
        state['last_closed_date'] = signal
        poison = Poison()
        event = window.ledger_event(raw, catalog.windows[signal]['end'], 'ARCHIVE')
        try:
            catalog.ledger.accrue_before_trades(state, session, ['H'], poison, [event], catalog.calendar)
            before_quantity = 'MISSED'
        except catalog.ledger.Stop:
            before_quantity = 'YES' if not poison.touched else 'NO'
        if base != 'STOP' or before_quantity != 'YES':
            raise window.Stop('gates', 'base_gate_not_before_quantity', signal=signal, date=session, security_id=sid)
        observed = []
        for quantity in (0, 1):
            try:
                catalog.ledger.accrue_before_trades(state, session, ['H'],
                    {('H', sid): {'quantity': quantity, 'complete': True, 'evidence_ref': 'SYNTHETIC'}},
                    [event], catalog.calendar)
                observed.append('MISSED')
            except catalog.ledger.Stop:
                observed.append('STOP')
        if observed != ['STOP', 'STOP']:
            raise window.Stop('gates', 'quantity_baseline_mismatch', signal=signal, date=session, security_id=sid)
        cp, pin = fixtures.empty_before(catalog, 'H', signal, session)
        dates = [session] + ([term['alternative_date']] if term['alternative_date'] else [])
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', signal, session, sid, dates)
        zero_provider = fixtures.positions('H', 'SYNTHETIC', {d: {sid: 0} for d in dates}, catalog=catalog)
        assessed = cash(catalog, 'H', signal, session, sid, cp, pin, proof, proof_pin, zero_provider)
        def rejected(value, bad_queue=False):
            payload = cp
            if bad_queue:
                doc = json.loads(cp)
                doc['queue_complete'] = False
                payload = window.encode(doc)
            try:
                provider = fixtures.positions('H', 'SYNTHETIC', {d: {sid: value} for d in dates}, catalog=catalog)
                cash(catalog, 'H', signal, session, sid, payload, window.sha(payload), proof, proof_pin, provider)
                return 'MISSED'
            except window.Stop:
                return 'STOP'
        out.append(dict(signal=signal, date=session, security_id=sid, symbol=checks[0]['symbol'],
                        possible_stock=checks[0]['possible_stock'], baseline_q0=observed[0], baseline_q1=observed[1],
                        before_quantity=before_quantity, synthetic_zero=assessed['decision'],
                        synthetic_positive=rejected(1), synthetic_unknown=rejected(None), incomplete_queue=rejected(0, True),
                        date_status=term['date_status'], alternative_date=term['alternative_date'],
                        amount_usd=term['amount_usd'], scheduled_date=term['scheduled_date'], unit=term['unit'],
                        book_admission=term['book_admission'], source_status='STOP', actual_cash='UNKNOWN',
                        zero_requirements='полная опись и доказанный ноль на всех возможных датах, подтвержденный вид и очередь',
                        old_rights_policy='сохранить все старые права, оплату проводить отдельно после торгов'))
    return out


def old_right_case(catalog):
    sid, signal, session = 'CUSIP.233331107', '2020-02-28', '2020-03-13'
    old = fixtures.synthetic_right(catalog, signal, '2020-03-02', '2020-03-12', sid, '0.5', session, 1)
    cp, pin = old['checkpoint'], window.sha(old['checkpoint'])
    proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', signal, session, sid, [session])
    assessed = cash(catalog, 'H', signal, session, sid, cp, pin, proof, proof_pin,
                                         fixtures.positions('H', 'SYNTHETIC', {session: {sid: 0}}, catalog=catalog))
    follow = process(catalog, 'H', signal, session, cp, pin, fixtures.positions('H', 'SYNTHETIC', {}, catalog=catalog),
                                  fixtures.phase('H', 'SYNTHETIC'), synthetic_rows=[])
    paid = [r for r in follow['events'] if r['type'] == 'dividend_payment']
    if (assessed['old_positive'], assessed['payments_due'], len(paid), follow['status']) != (1, 1, 1, 'CONDITIONAL'):
        raise window.Stop('dependency', 'old_right_not_preserved', signal=signal, date=session, security_id=sid)
    return [dict(scenario='SYNTHETIC_ZERO_WITH_OLD_POSITIVE', signal=signal, date=session, security_id=sid,
                 new_entitlement='NO_NEW_RIGHT_CONDITIONAL', old_origin=paid[0]['origin'], old_amount=paid[0]['amount_usd'],
                 old_payment='AFTER_TRADE_PHASE', checkpoint_unchanged='YES' if assessed['checkpoint_sha256'] == pin else 'NO',
                 source_status='STOP', actual_cash='UNKNOWN')]


def pfe_cases(catalog, output):
    sid, signal, origin, event_date = dependency.PFE, '2020-10-30', '2020-11-05', '2020-11-17'
    raw_dividend, raw_basis = source_row(catalog, signal, origin, sid), source_row(catalog, signal, event_date, sid)
    if (raw_dividend['cash_per_share_usd'], raw_dividend['scheduled_date'], raw_basis['usability']) != ('0.38', '2020-12-01', 'STOP'):
        raise window.Stop('pfe', 'source_pfe_mismatch')
    try:
        window.base_gate(raw_basis)
        baseline = 'MISSED'
    except window.Stop:
        baseline = 'STOP'
    original = fixtures.synthetic_right(catalog, signal, origin, '2020-11-16', sid, '0.38', '2020-12-01', 0)
    cp, cp_sha = original['checkpoint'], window.sha(original['checkpoint'])
    pos, pos_sha = fixtures.positions('H', 'SYNTHETIC', {event_date: {sid: 0}}, catalog=catalog)(event_date)
    links, claims = {sid: 'RELATED'}, {f'H|{sid}|{origin}': 'FIXED_CASH_ONLY'}
    proof, proof_sha = fixtures.pfe_proof('H', event_date, cp_sha, pos_sha, links, claims, catalog=catalog)
    result = dependency.pfe_dependency(catalog, 'H', event_date, cp, cp_sha, pos, pos_sha, proof, proof_sha)
    payloads = {'pfe_zero_checkpoint.json': cp, 'pfe_zero_positions.json': pos, 'pfe_zero_proof.json': proof}
    for name, payload in payloads.items():
        (output / name).write_bytes(payload)
    proof_hashes = [dict(file=name, sha256=window.sha(payload), scope='SYNTHETIC_ONLY') for name, payload in sorted(payloads.items())]
    context = [dict(signal=signal, date=event_date, security_id=sid, origin=origin,
                    cash_per_share_usd=raw_dividend['cash_per_share_usd'], scheduled_date=raw_dividend['scheduled_date'],
                    source_grade=raw_dividend['cash_source_grade'], zero_cash_records=result['related_zero_cash'],
                    source_status='STOP', proof_scope='SYNTHETIC_ONLY', actual_position='UNKNOWN', actual_rights='UNKNOWN')]
    out = [dict(case='BASELINE_REAL_SOURCE', expected='STOP', observed=baseline, scope='FIXED_SOURCE',
                source_status='STOP', old_record='UNKNOWN', actual_position='UNKNOWN'),
           dict(case='COMPLETE_SYNTHETIC_ZERO_CASH', expected='MODEL_ZERO_CASH_ONLY_CONDITIONAL',
                observed=result['decision'], scope='SYNTHETIC', source_status='STOP',
                old_record='PRESERVED_ZERO_OPEN', actual_position='UNKNOWN')]
    variants = [
        ('UNKNOWN_LINK', {sid: 'UNKNOWN'}, claims, {}, {sid: 0}),
        ('INCOMPLETE_LINKS', links, claims, {'links_complete': False}, {sid: 0}),
        ('INCOMPLETE_BASES', links, claims, {'basis_complete': False}, {sid: 0}),
        ('INCOMPLETE_RIGHTS', links, claims, {'rights_complete': False}, {sid: 0}),
        ('NONCASH_POSSIBLE', links, claims, {'noncash_absent': False}, {sid: 0}),
        ('UNKNOWN_QUANTITY', links, claims, {}, {sid: None}),
        ('OTHER_AFFECTED_POSITIVE', {sid: 'RELATED', 'CHILD': 'RELATED'}, claims, {}, {sid: 0, 'CHILD': 1}),
        ('ZERO_AMOUNT_NONCASH_TYPE', links, {f'H|{sid}|{origin}': 'NONCASH'}, {}, {sid: 0}),
        ('MISSING_OLD_RIGHT', links, {}, {}, {sid: 0}),
    ]
    for name, relation, claim, changes, values in variants:
        p, ps = fixtures.positions('H', 'SYNTHETIC', {event_date: values}, catalog=catalog)(event_date)
        proof, proof_sha = fixtures.pfe_proof('H', event_date, cp_sha, ps, relation, claim, catalog=catalog, **changes)
        try:
            dependency.pfe_dependency(catalog, 'H', event_date, cp, cp_sha, p, ps, proof, proof_sha)
            observed = 'MISSED'
        except window.Stop:
            observed = 'STOP'
        out.append(dict(case=name, expected='STOP', observed=observed, scope='SYNTHETIC',
                        source_status='STOP', old_record='PRESERVED_ZERO_OPEN', actual_position='UNKNOWN'))
    positive = fixtures.synthetic_right(catalog, signal, origin, '2020-11-16', sid, '0.38', '2020-12-01', 1)
    pcp, psha = positive['checkpoint'], window.sha(positive['checkpoint'])
    p, ps = fixtures.positions('H', 'SYNTHETIC', {event_date: {sid: 0}}, catalog=catalog)(event_date)
    proof, proof_sha = fixtures.pfe_proof('H', event_date, psha, ps, links, claims, catalog=catalog)
    try:
        dependency.pfe_dependency(catalog, 'H', event_date, pcp, psha, p, ps, proof, proof_sha)
        observed = 'MISSED'
    except window.Stop:
        observed = 'STOP'
    out.append(dict(case='POSITIVE_OLD_RIGHT', expected='STOP', observed=observed, scope='SYNTHETIC',
                    source_status='STOP', old_record='PRESERVED_POSITIVE_OPEN', actual_position='UNKNOWN'))
    if any(r['expected'] != r['observed'] for r in out):
        raise window.Stop('pfe', 'synthetic_gate_mismatch')
    return out, context, proof_hashes


def t_comparison(catalog):
    term = next(r for r in catalog.terms if (r['signal'], r['date'], r['security_id']) == ('2020-09-30', '2020-10-08', 'CUSIP.00206R102'))
    if (term['date_status'], term['alternative_date'], term['book_admission']) != ('UNKNOWN_CONFLICT', '2020-10-09', 'STOP_PENDING_ADMISSION'):
        raise window.Stop('t', 'conflict_not_preserved')
    sid, signal, result = term['security_id'], term['signal'], []
    for scenario, quantities in [('ONE_HELD_BOTH', {'2020-10-08': 1, '2020-10-09': 1}),
                                 ('ONE_SOLD_AFTER_08', {'2020-10-08': 1, '2020-10-09': 0})]:
        versions = {}
        for origin in ('2020-10-08', '2020-10-09'):
            cp, pin = fixtures.fresh(catalog, 'H', signal)
            row = window.synthetic_row(signal, origin, sid, term['amount_usd'], term['scheduled_date'])
            positions = fixtures.positions('H', 'SYNTHETIC', {origin: {sid: quantities[origin]}}, catalog=catalog)
            first = process(catalog, 'H', signal, '2020-10-30', cp, pin, positions,
                                          fixtures.phase('H', 'SYNTHETIC'), synthetic_rows=[row])
            if first['status'] != 'CONDITIONAL':
                raise window.Stop('t', 'synthetic_october_stop', detail=str(first['stop']))
            cp2 = first['checkpoint']
            second = process(catalog, 'H', '2020-10-30', '2020-11-02', cp2, window.sha(cp2),
                                           fixtures.positions('H', 'SYNTHETIC', {}, catalog=catalog),
                                           fixtures.phase('H', 'SYNTHETIC'), synthetic_rows=[])
            if second['status'] != 'CONDITIONAL':
                raise window.Stop('t', 'synthetic_payment_stop', detail=str(second['stop']))
            history = {r['date']: r for r in first['history'] + second['history']}
            versions[origin] = history
        for day in ('2020-10-08', '2020-10-09', '2020-11-02'):
            a, b = versions['2020-10-08'][day], versions['2020-10-09'][day]
            right_a = sum((catalog.ledger.money(r['amount_usd']) for r in a['open_rights']), start=catalog.ledger.money('0'))
            right_b = sum((catalog.ledger.money(r['amount_usd']) for r in b['open_rights']), start=catalog.ledger.money('0'))
            paid_a = sum((catalog.ledger.money(r['amount_usd']) for r in a['events'] if r['type'] == 'dividend_payment'), start=catalog.ledger.money('0'))
            paid_b = sum((catalog.ledger.money(r['amount_usd']) for r in b['events'] if r['type'] == 'dividend_payment'), start=catalog.ledger.money('0'))
            result.append(dict(scenario=scenario, date=day, q_before_08=quantities['2020-10-08'], q_before_09=quantities['2020-10-09'],
                               delta_right_usd=catalog.ledger.decimal_text(right_a - right_b),
                               delta_paid_usd=catalog.ledger.decimal_text(paid_a - paid_b),
                               delta_component_usd=catalog.ledger.decimal_text(right_a - right_b + paid_a - paid_b),
                               source_status='STOP', date_usa='UNKNOWN', actual_cash='UNKNOWN', scope='SYNTHETIC'))
    control = read(catalog, f'{window.ROOT27}/inputs/october.csv')
    expected = {(r['scenario'], r['date']): r for r in control}
    for r in result:
        e = expected[(r['scenario'], r['date'])]
        if any(Decimal(r[k]) != Decimal(e[k]) for k in ('delta_right_usd', 'delta_paid_usd', 'delta_component_usd')):
            raise window.Stop('t', 'saved_sensitivity_mismatch', date=r['date'])
    return result


def mrk_case(catalog):
    term = next(r for r in catalog.terms if (r['signal'], r['date'], r['security_id']) == ('2020-11-30', '2020-12-14', 'CUSIP.58933Y105'))
    if (term['amount_usd'], term['scheduled_date'], term['book_admission']) != ('0.65', '2021-01-08', 'STOP_PENDING_ADMISSION'):
        raise window.Stop('mrk', 'candidate_status_mismatch')
    result = fixtures.synthetic_right(catalog, term['signal'], term['date'], '2020-12-30', term['security_id'],
                                      term['amount_usd'], term['scheduled_date'], 1)
    doc = window.restore_checkpoint(catalog, 'H', result['checkpoint'], window.sha(result['checkpoint']))
    rights = catalog.ledger.open_rights(doc['ledger_state'], catalog.calendar)
    if len(rights) != 1 or rights[0]['scheduled_date'] != '2021-01-08' or rights[0]['amount_usd'] != '0.65':
        raise window.Stop('mrk', 'late_right_not_preserved')
    return [dict(scenario='SYNTHETIC_ONE_SHARE', signal=term['signal'], date=term['date'], security_id=term['security_id'],
                 amount_usd=rights[0]['amount_usd'], scheduled_date=rights[0]['scheduled_date'], right_status='OPEN',
                 source_status='STOP', next_year_observation='NOT_READ', actual_cash='UNKNOWN')]


def isolated_windows(catalog):
    out = []
    for signal in sorted(catalog.windows)[2:]:
        session, sid = catalog.sessions[signal][0], catalog.universe[signal][0]
        cp, pin = fixtures.fresh(catalog, 'H', signal)
        row = window.synthetic_row(signal, session, sid, '0.01', session)
        result = process(catalog, 'H', signal, session, cp, pin,
                                       fixtures.positions('H', 'SYNTHETIC', {session: {sid: 0}}, catalog=catalog),
                                       fixtures.phase('H', 'SYNTHETIC'), synthetic_rows=[row])
        if result['status'] != 'CONDITIONAL' or len(result['events']) != 2 or any(Decimal(r['amount_usd']) != 0 for r in result['events']):
            raise window.Stop('fixture', 'isolated_window_failed', signal=signal)
        out.append(dict(signal=signal, first_session=session, model='H', cash_input_usd='100000',
                        positions='ZERO_COMPLETE_SYNTHETIC', queue='EMPTY_COMPLETE_SYNTHETIC',
                        zero_events=len(result['events']), status='PASS', scope='INDEPENDENT_SYNTHETIC'))
    return out


def main(root, output):
    output.mkdir(parents=True, exist_ok=False)
    issues = []
    tables = {
        'gates.csv': (GATE_FIELDS, []),
        'archive_prefix_events.csv': (EVENT_FIELDS, []), 'archive_full_events.csv': (EVENT_FIELDS, []),
        'archive_prefix_open_rights.csv': (RIGHT_FIELDS, []), 'archive_full_open_rights.csv': (RIGHT_FIELDS, []),
        'archive_prefix_event_terms.csv': (META_FIELDS, []), 'archive_full_event_terms.csv': (META_FIELDS, []),
        'archive_checks.csv': ('scope kind actual reference status'.split(), []),
        'archive_status.csv': ('model scope status source_completeness actual_cash'.split(), []),
        'checkpoint_hashes.csv': ('file model asof sha256'.split(), []),
        'old_right_case.csv': ('scenario signal date security_id new_entitlement old_origin old_amount old_payment checkpoint_unchanged source_status actual_cash'.split(), []),
        'pfe_cases.csv': ('case expected observed scope source_status old_record actual_position'.split(), []),
        'pfe_context.csv': ('signal date security_id origin cash_per_share_usd scheduled_date source_grade zero_cash_records source_status proof_scope actual_position actual_rights'.split(), []),
        'pfe_proof_hashes.csv': ('file sha256 scope'.split(), []),
        't_comparison.csv': ('scenario date q_before_08 q_before_09 delta_right_usd delta_paid_usd delta_component_usd source_status date_usa actual_cash scope'.split(), []),
        'mrk_case.csv': ('scenario signal date security_id amount_usd scheduled_date right_status source_status next_year_observation actual_cash'.split(), []),
        'isolated_windows.csv': ('signal first_session model cash_input_usd positions queue zero_events status scope'.split(), []),
    }
    try:
        catalog = window.Catalog(root)
    except (window.Stop, OSError, ValueError) as error:
        add_issue(issues, 'STOP', 'catalog', str(error), 'восстановить закрепленные входы')
        catalog = None
    def part(name, function):
        if catalog is None:
            return None
        try:
            return function()
        except (window.Stop, catalog.ledger.Stop, ValueError, KeyError, TypeError, ArithmeticError, OSError) as error:
            add_issue(issues, 'STOP', name, str(error), 'исправить источник или повторить проверку')
            return None
    if catalog is not None:
        archive_result = part('archive', lambda: archive(catalog, output))
        if archive_result is not None:
            for key, file in [('prefix_events', 'archive_prefix_events.csv'), ('full_events', 'archive_full_events.csv'),
                              ('prefix_open', 'archive_prefix_open_rights.csv'), ('full_open', 'archive_full_open_rights.csv'),
                              ('prefix_meta', 'archive_prefix_event_terms.csv'), ('full_meta', 'archive_full_event_terms.csv'),
                              ('checks', 'archive_checks.csv'), ('statuses', 'archive_status.csv'), ('checkpoints', 'checkpoint_hashes.csv')]:
                tables[file] = (tables[file][0], archive_result[key])
        pfe_result = part('pfe', lambda: pfe_cases(catalog, output))
        if pfe_result is not None:
            for name, data in zip(('pfe_cases.csv', 'pfe_context.csv', 'pfe_proof_hashes.csv'), pfe_result):
                tables[name] = (tables[name][0], data)
        for name, file, function in [('gates', 'gates.csv', lambda: gates(catalog)),
                                     ('old_right', 'old_right_case.csv', lambda: old_right_case(catalog)),
                                     ('t', 't_comparison.csv', lambda: t_comparison(catalog)),
                                     ('mrk', 'mrk_case.csv', lambda: mrk_case(catalog)),
                                     ('isolated', 'isolated_windows.csv', lambda: isolated_windows(catalog))]:
            data = part(name, function)
            if data is not None:
                tables[file] = (tables[file][0], data)
        for t in catalog.terms:
            add_issue(issues, 'STOP', 'accrual', 'исходный денежный флаг не снят', 'подтвердить дату, сумму, единицу и отдельный допуск',
                      signal=t['signal'], day=t['date'], security=t['security_id'])
            add_issue(issues, 'UNKNOWN', 'cash_availability', 'фактическая доступность денег не установлена', 'получить проводки и правила счета',
                      signal=t['signal'], day=t['date'], security=t['security_id'])
            if t['date_status'].startswith('UNKNOWN'):
                add_issue(issues, 'UNKNOWN', 'event_date', 'выведенная или конфликтная дата T', 'подтвердить дату США',
                          signal=t['signal'], day=t['date'], security=t['security_id'])
        add_issue(issues, 'STOP', 'basis', 'исходная база PFE не подтверждена', 'подтвердить полную связь, основания и права',
                  signal='2020-10-30', day='2020-11-17', security=dependency.PFE)
        add_issue(issues, 'UNKNOWN', 'source_completeness', 'разреженный источник не доказывает отсутствие события',
                  'подтвердить полноту на исследуемом счете')
    counts = {}
    for name, (fields, data) in tables.items():
        write(output / name, fields, data)
        counts[name.removesuffix('.csv')] = len(data)
    write(output / 'issues.csv', ISSUE_FIELDS, issues)
    input_rows = [dict(path=p, sha256=h) for p, h in sorted(catalog.used.items())] if catalog else []
    write(output / 'input_versions.csv', ['path', 'sha256'], input_rows)
    counts['issues'] = dict(sorted(Counter(r['status'] for r in issues).items()))
    summary = dict(source_revision=REVISION, python=sys.version.split()[0], counts=counts,
                   source_status='STOP' if any(r['status'] == 'STOP' for r in issues) else 'UNKNOWN')
    (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    write(output / 'output_hashes.csv', ['file', 'sha256'],
          [dict(file=p.name, sha256=window.sha(p.read_bytes())) for p in sorted(output.iterdir()) if p.is_file()])
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py ROOT_DIR NEW_OUTPUT_DIR')
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
