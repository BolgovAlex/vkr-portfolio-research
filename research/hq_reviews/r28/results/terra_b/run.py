#!/usr/bin/env python3
"""Воспроизводимая проверка Terra B R28 на закрепленных и искусственных входах"""

import argparse
import csv
import hashlib
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any


HERE = Path('research/hq_reviews/r28/results/terra_b')
R25 = 'research/hq_reviews/r25'
R26 = 'research/hq_reviews/r26'
R27 = 'research/hq_reviews/r27'
EVENT_FIELDS = ('model', 'date', 'security_id', 'type', 'origin', 'amount_usd')
RIGHT_FIELDS = ('model', 'security_id', 'origin', 'scheduled_date', 'amount_usd')
TERM_FIELDS = ('model', 'date', 'security_id', 'type', 'origin', 'planned', 'per_share')
GATE_FIELDS = ('model', 'signal', 'date', 'security_id', 'event_type', 'origin', 'symbol',
               'possible_stock_model_feature', 'state_scope', 'asof', 'queue_sha256',
               'position_pins', 'phase_pin', 'proof_sha256', 'source_status', 'source_reason',
               'baseline_action', 'baseline_reason', 'baseline_checkpoint', 'baseline_poison_accessed', 'zero_assessment', 'zero_action',
               'zero_status', 'zero_checkpoint', 'positive_action', 'unknown_action',
               'incomplete_action', 'reason', 'unblock', 'actual_cash')
ISSUE_FIELDS = ('section', 'model', 'signal', 'date', 'security_id', 'event_type', 'origin',
                'status', 'reason')
LIMIT_FIELDS = ('signal', 'date', 'security_id', 'event_type', 'status', 'reason', 'unblock')


class CheckError(Exception):
    def __init__(self, reason, **key):
        super().__init__(reason)
        self.reason, self.key = reason, key


def require(condition, reason, **key):
    if not condition:
        raise CheckError(reason, **key)


def write_csv(out, name, rows, fields):
    with (out / name).open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def canonical(rows, fields):
    numeric = {'amount_usd', 'per_share'}
    return Counter(tuple(Decimal(str(row[field])) if field in numeric else str(row[field])
                         for field in fields) for row in rows)


def issue(section, error, **key):
    combined = dict(getattr(error, 'key', {}))
    combined.update(key)
    reason = getattr(error, 'reason', None)
    if not isinstance(reason, str) or '/' in reason or '\\' in reason:
        reason = type(error).__name__
    return dict(section=section, status='STOP', reason=reason, **{
        field: combined.get(field, '') for field in ISSUE_FIELDS[1:7]})


def module_from_script(root):
    path = root / HERE / 'r28_terra_b.py'
    spec = importlib.util.spec_from_file_location('r28_terra_b', path)
    if spec is None or spec.loader is None:
        raise CheckError('module_loader_unavailable')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def result_record(result, key):
    records = [r for r in result['conditions']
               if tuple(r[field] for field in ('model', 'signal', 'date', 'security_id', 'event_type', 'origin')) == key]
    require(len(records) == 1, 'missing_or_duplicate_condition', **dict(zip(GATE_FIELDS[:6], key)))
    return records[0]


def source_groups(bundle):
    c, w = bundle.catalog, bundle.window
    stopped = []
    for row in c.events:
        try:
            w.base_gate(row)
        except w.Stop:
            stopped.append(row)
    require(len(stopped) == 14 and len({r['signal'] for r in stopped}) == 10,
            'source_flag_inventory_mismatch')
    cash = [r for r in stopped if r['event_type'] == 'dividends' and r['cash_failure'] == 'True']
    basis = [r for r in stopped if r['event_type'] == 'splits' and r['security_id'] == bundle.dependency.PFE]
    require(len(cash) == 13 and len(basis) == 1, 'source_flag_kind_mismatch')
    features = defaultdict(list)
    for row in c.cash_checks:
        features[(row['signal'], row['date'], row['security_id'])].append(row)
    require(len(features) == 13 and len(c.cash_checks) == 26, 'cash_flag_control_mismatch')
    groups = defaultdict(list)
    for row in stopped:
        groups[(row['signal'], row['date'])].append(row)
        if row in cash:
            items = features[(row['signal'], row['date'], row['security_id'])]
            require(len(items) == 2 and {r['isolated_quantity'] for r in items} == {'0', '1'}
                    and len({r['possible_stock'] for r in items}) == 1
                    and all(r['gate'] == 'STOP' and r['reason'] == 'CASH_FAILURE_BEFORE_QUANTITY' for r in items),
                    'cash_flag_control_mismatch', signal=row['signal'], date=row['date'], security_id=row['security_id'])
    together = groups[('2020-05-29', '2020-06-12')]
    require(len(together) == 2 and {r['security_id'] for r in together}
            == {'CUSIP.233331107', 'CUSIP.58933Y105'}, 'simultaneous_inventory_mismatch')
    return groups, features


def limitations(bundle, output):
    groups, _ = source_groups(bundle)
    rows = []
    terms = {(r['signal'], r['date'], r['security_id']): r for r in bundle.catalog.terms}
    for (signal, day), events in sorted(groups.items()):
        for event in events:
            key = dict(signal=signal, date=day, security_id=event['security_id'], event_type=event['event_type'])
            unblock = ('подтвердить базу, связанные выпуски и права' if event['event_type'] == 'splits'
                       else 'подтвердить дату, сумму, единицу и право')
            rows.append(dict(**key, status='STOP', reason=event['source_status'], unblock=unblock))
            rows.append(dict(**key, status='UNKNOWN', reason='actual_cash_available',
                             unblock='получить проводки и правила доступности счета'))
            term = terms.get((signal, day, event['security_id']))
            if term and term['date_status'].startswith('UNKNOWN'):
                rows.append(dict(**key, status='UNKNOWN', reason=term['date_status'],
                                 unblock='подтвердить дату события в США'))
            if event['security_id'] == bundle.dependency.PFE:
                rows.append(dict(**key, status='UNKNOWN', reason='actual_linked_rights_and_positions',
                                 unblock='получить полную опись счета и связей'))
    rows.append(dict(signal='', date='', security_id='', event_type='', status='UNKNOWN',
                     reason='source_completeness', unblock='подтвердить полноту событий для счета'))
    write_csv(output, 'source_limitations.csv', rows, LIMIT_FIELDS)
    return rows


def synthetic_case(module, bundle, signal, day, rows, variant, checkpoint=None,
                   by_date_override=None, omit_alternative=False):
    c, w, f = bundle.catalog, bundle.window, bundle.fixtures
    model = 'H'
    if checkpoint is None:
        cp, cp_sha = f.empty_before(c, model, signal, day)
    else:
        cp, cp_sha = checkpoint, w.sha(checkpoint)
    terms = {(r['signal'], r['date'], r['security_id']): r for r in c.terms}
    dates = {day}
    for row in rows:
        if row['event_type'] == 'dividends':
            term = terms[(signal, day, row['security_id'])]
            if term['alternative_date']:
                dates.add(term['alternative_date'])
    value = {'zero': 0, 'positive': 1, 'unknown': None, 'incomplete': 0}[variant]
    by_date = {d: {row['security_id']: value for row in rows} for d in dates}
    for date, entries in (by_date_override or {}).items():
        by_date[date].update(entries)
    pos = f.positions(model, 'SYNTHETIC', by_date, catalog=c)
    phase = f.phase(model, 'SYNTHETIC')
    position_pins = f.anchors(pos, sorted(dates))
    phase_pins = f.anchors(phase, [day])
    proofs, proof_pins = {}, {}
    for row in rows:
        key = module.event_key(model, row)
        if row['event_type'] == 'dividends':
            term = terms[(signal, day, row['security_id'])]
            possible_dates = [day] + ([term['alternative_date']]
                                      if term['alternative_date'] and not omit_alternative else [])
            raw, _ = f.date_proof(model, 'SYNTHETIC', signal, day, row['security_id'], possible_dates)
            if variant == 'incomplete':
                doc = json.loads(raw)
                doc['links_complete'] = False
                raw = w.encode(doc)
        else:
            sid = bundle.dependency.PFE
            raw, _ = f.pfe_proof(model, day, cp_sha, position_pins[day], {sid: 'RELATED'},
                                 {f'H|{sid}|2020-11-05': 'FIXED_CASH_ONLY'}, catalog=c,
                                 **({'rights_complete': False} if variant == 'incomplete' else {}))
        payload, pin = module.make_evidence(bundle, key, cp_sha, position_pins, raw)
        proofs[key], proof_pins[key] = payload, pin
    result = module.process_window(bundle, model, signal, day, cp, cp_sha, pos, phase,
                                   position_pins=position_pins, phase_pins=phase_pins,
                                   accept_fixed_tape=True, enable_synthetic_zero=True,
                                   proofs=proofs, proof_pins=proof_pins)
    return result, cp, cp_sha, position_pins, phase_pins, proof_pins


def pfe_checkpoint(bundle):
    c, w, f = bundle.catalog, bundle.window, bundle.fixtures
    sid = bundle.dependency.PFE
    result = f.synthetic_right(c, '2020-10-30', '2020-11-05', '2020-11-16', sid,
                               '0.38', '2020-12-01', 0)
    cp = result['checkpoint']
    doc = w.restore_checkpoint(c, 'H', cp, w.sha(cp))
    rights = c.ledger.open_rights(doc['ledger_state'], c.calendar)
    relevant = [r for r in rights if r['security_id'] == sid and r['origin'] == '2020-11-05']
    require(len(relevant) == 1 and Decimal(relevant[0]['amount_usd']) == 0
            and relevant[0]['scheduled_date'] == '2020-12-01', 'pfe_zero_right_missing')
    return cp, relevant[0]


def gates(module, bundle, output, issues):
    c, w, f = bundle.catalog, bundle.window, bundle.fixtures
    groups, features = source_groups(bundle)
    pfe_cp, pfe_right = pfe_checkpoint(bundle)
    terms = {(r['signal'], r['date'], r['security_id']): r for r in c.terms}
    rows_out = []
    for (signal, day), rows in sorted(groups.items()):
        base_key = dict(model='H', signal=signal, date=day)
        try:
            cp, cp_sha = f.empty_before(c, 'H', signal, day)
            touched = []
            def poison(_):
                touched.append(True)
                raise AssertionError('position_or_phase_access_before_gate')
            baseline = module.process_window(bundle, 'H', signal, day, cp, cp_sha, poison, poison,
                                             position_pins={}, phase_pins={}, accept_fixed_tape=True)
            require(baseline['status'] == 'STOP' and baseline['checkpoint'] is None,
                    'baseline_did_not_stop', **base_key)
            require(not touched, 'baseline_accessed_poison', **base_key)
            use_pfe = len(rows) == 1 and rows[0]['event_type'] == 'splits'
            outcomes = {v: synthetic_case(module, bundle, signal, day, rows, v, pfe_cp if use_pfe else None)
                        for v in ('zero', 'positive', 'unknown', 'incomplete')}
            for row in rows:
                key = module.event_key('H', row)
                try:
                    b = result_record(baseline, key)
                    z, zcp, zpin, ppos, pphase, pproof = outcomes['zero']
                    zr = result_record(z, key)
                    negative = {v: result_record(outcomes[v][0], key) for v in ('positive', 'unknown', 'incomplete')}
                    is_pfe = row['event_type'] == 'splits'
                    feature_key = (signal, day, row['security_id'])
                    feature_rows = features.get(feature_key, [])
                    term = terms.get(feature_key)
                    expected_action = 'STOP' if is_pfe else 'SKIP_NEW_ACCRUAL_CONDITIONAL'
                    expected_assessment = 'MODEL_ZERO_CASH_ONLY_CONDITIONAL' if is_pfe else 'NO_NEW_RIGHT_CONDITIONAL'
                    day_index = c.sessions[signal].index(day)
                    previous = c.sessions[signal][day_index - 1] if day_index else signal
                    require(b['action'] == 'STOP' and b['source_status'] == 'STOP'
                            and zr['source_status'] == 'STOP' and zr['action'] == expected_action
                            and zr['assessment'] == expected_assessment and zr['asof'] == previous,
                            'unexpected_gate_decision', **dict(zip(GATE_FIELDS[:6], key)))
                    require(all(negative[v]['action'] == 'STOP' and outcomes[v][0]['checkpoint'] is None
                                for v in negative), 'negative_gate_did_not_stop', **dict(zip(GATE_FIELDS[:6], key)))
                    require((z['status'] == 'STOP' and z['checkpoint'] is None) if is_pfe
                            else (z['status'] == 'CONDITIONAL' and z['checkpoint'] is not None),
                            'zero_checkpoint_mismatch', **dict(zip(GATE_FIELDS[:6], key)))
                    rows_out.append(dict(zip(GATE_FIELDS[:6], key)) | dict(
                        symbol=term['symbol'] if term else 'PFE',
                        possible_stock_model_feature=feature_rows[0]['possible_stock'] if feature_rows else 'NOT_APPLICABLE',
                        state_scope='INDEPENDENT_SYNTHETIC_PREVIOUS_SESSION', asof=zr['asof'], queue_sha256=zpin,
                        position_pins=';'.join(f'{d}={ppos[d]}' for d in sorted(ppos)), phase_pin=pphase[day],
                        proof_sha256=pproof[key], source_status=zr['source_status'], source_reason=row['source_status'],
                        baseline_action=b['action'], baseline_reason=b['reason'],
                        baseline_checkpoint='NONE' if baseline['checkpoint'] is None else 'PRESENT',
                        baseline_poison_accessed='YES' if touched else 'NO',
                        zero_assessment=zr['assessment'], zero_action=zr['action'], zero_status=z['status'],
                        zero_checkpoint='NONE' if z['checkpoint'] is None else 'PRESENT',
                        positive_action=negative['positive']['action'], unknown_action=negative['unknown']['action'],
                        incomplete_action=negative['incomplete']['action'], reason=zr['reason'],
                        unblock=('подтвердить базу, связи и права' if is_pfe else
                                 'подтвердить дату, сумму, единицу, право и доступность'), actual_cash='UNKNOWN'))
                except Exception as error:
                    issues.append(issue('gates', error, **dict(zip(GATE_FIELDS[:6], key))))
        except Exception as error:
            for row in rows:
                key = module.event_key('H', row)
                issues.append(issue('gates', error, **dict(zip(GATE_FIELDS[:6], key))))
        finally:
            write_csv(output, 'gates.csv', rows_out, GATE_FIELDS)
    require(len(rows_out) == 14, 'incomplete_gate_output')
    same_day = [r for r in rows_out if (r['signal'], r['date']) == ('2020-05-29', '2020-06-12')]
    require(len(same_day) == 2 and len({r['queue_sha256'] for r in same_day}) == 1
            and len({r['asof'] for r in same_day}) == 1, 'simultaneous_state_mismatch')
    return rows_out, pfe_right


def archive(module, bundle, output):
    c, w, f = bundle.catalog, bundle.window, bundle.fixtures
    helper = bundle.archive_helpers()
    positions, init_ref, prefix_ref = helper.initial_archive(c)
    prefixes, collected, checkpoints = {}, {}, {}
    for model in c.ledger.MODELS:
        cp, pin = f.fresh(c, model, '2019-12-31', 'ARCHIVE', init_ref)
        pos = f.positions(model, 'ARCHIVE', positions[model], evidence_ref='R25_PREFIX_HOLDINGS_FILLS_PINNED')
        phase = f.phase(model, 'ARCHIVE', prefix_ref)
        days = c.sessions['2019-12-31']
        first = module.process_window(bundle, model, '2019-12-31', '2020-01-31', cp, pin, pos, phase,
                                      position_pins=f.anchors(pos, positions[model]),
                                      phase_pins=f.anchors(phase, days), accept_fixed_tape=True)
        require(first['status'] == 'CONDITIONAL', 'archive_prefix_stop', model=model, signal='2019-12-31')
        prefixes[model] = first
        checkpoints[(model, 'prefix')] = first['checkpoint']
    full_checks = helper.read(c, f'{R26}/results/terra_a/output/full_checks.csv')
    require(len(full_checks) == 64 and all(r['match'] == 'PASS' for r in full_checks), 'full_phase_proof_incomplete')
    full_ref = f"R26_FULL_PHASE:{c.used[f'{R26}/results/terra_a/output/full_checks.csv']}"
    require(not helper.read(c, 'research/hq_reviews/r21/market/2020-01-31/events.csv'), 'unexpected_second_source')
    for model in c.ledger.MODELS:
        first = prefixes[model]
        pos2 = f.positions(model, 'ARCHIVE', {}, evidence_ref='ARCHIVE_NOT_USED')
        phase2 = f.phase(model, 'ARCHIVE', full_ref)
        second = module.process_window(bundle, model, '2020-01-31', '2020-02-03', first['checkpoint'],
                                       w.sha(first['checkpoint']), pos2, phase2, position_pins={},
                                       phase_pins=f.anchors(phase2, ['2020-02-03']), accept_fixed_tape=True)
        require(second['status'] == 'CONDITIONAL', 'archive_full_stop', model=model, signal='2020-01-31')
        collected[model] = (first, second)
        checkpoints[(model, 'full')] = second['checkpoint']
    checks = []
    for scope in ('prefix', 'full'):
        events, terms, rights = [], [], []
        for model in c.ledger.MODELS:
            first, second = collected[model]
            events += first['events'] + (second['events'] if scope == 'full' else [])
            terms += first['event_terms'] + (second['event_terms'] if scope == 'full' else [])
            cp = checkpoints[(model, scope)]
            doc = w.restore_checkpoint(c, model, cp, w.sha(cp))
            rights += c.ledger.open_rights(doc['ledger_state'], c.calendar)
        for kind, actual, fields in (('events', events, EVENT_FIELDS), ('open_rights', rights, RIGHT_FIELDS),
                                     ('event_terms', terms, TERM_FIELDS)):
            controls = [('R27', bundle.csv(f'{R27}/results/terra_b/output/archive_{scope}_{kind}.csv'))]
            if kind != 'event_terms':
                controls.append(('R25', helper.read(c, f'{R25}/pilot/nominal/{scope}/{kind}.csv')))
            for source, control in controls:
                passed = canonical(actual, fields) == canonical(control, fields)
                checks.append(dict(scope=scope, kind=kind, source=source, actual=len(actual),
                                   reference=len(control), status='PASS' if passed else 'STOP'))
            write_csv(output, f'archive_{scope}_{kind}.csv', actual, fields)
        write_csv(output, 'archive_checks.csv', checks, ('scope', 'kind', 'source', 'actual', 'reference', 'status'))
    require(all(r['status'] == 'PASS' for r in checks), 'archive_control_mismatch')
    require([(r['actual']) for r in checks if r['source'] == 'R25'] == [21, 9, 24, 6], 'archive_count_mismatch')
    return checks


def old_right(module, bundle):
    c, w, f = bundle.catalog, bundle.window, bundle.fixtures
    model, sid, signal, day = 'H', 'CUSIP.233331107', '2020-02-28', '2020-03-13'
    original = f.synthetic_right(c, signal, '2020-03-02', '2020-03-12', sid, '0.5', day, 1)
    row = next(r for r in c.source_rows(signal, day) if r['security_id'] == sid and r['cash_failure'] == 'True')
    result, cp, pin, _, _, _ = synthetic_case(module, bundle, signal, day, [row], 'zero', original['checkpoint'])
    record = result_record(result, module.event_key(model, row))
    paid = [r for r in result['events'] if r['type'] == 'dividend_payment' and r['security_id'] == sid
            and r['origin'] == '2020-03-02']
    require(result['status'] == 'CONDITIONAL' and record['action'] == 'SKIP_NEW_ACCRUAL_CONDITIONAL'
            and len(paid) == 1 and Decimal(paid[0]['amount_usd']) == Decimal('0.5'), 'old_right_payment_missing',
            model=model, signal=signal, date=day, security_id=sid)
    doc = w.restore_checkpoint(c, model, result['checkpoint'], w.sha(result['checkpoint']))
    still_open = [r for r in c.ledger.open_rights(doc['ledger_state'], c.calendar)
                  if r['security_id'] == sid and r['origin'] == '2020-03-02']
    require(not still_open, 'paid_right_remained_open')
    return [dict(model=model, signal=signal, date=day, security_id=sid, origin='2020-03-02',
                 old_amount_usd=paid[0]['amount_usd'], old_payment='AFTER_TRADE_PHASE',
                 new_action=record['action'], source_status=record['source_status'],
                 source_completeness=result['source_completeness'], actual_cash=result['actual_cash_available'],
                 prior_queue_sha256=pin)]


def t_dependency_cases(module, bundle):
    c = bundle.catalog
    signal, day, alternative, sid = '2020-09-30', '2020-10-08', '2020-10-09', 'CUSIP.00206R102'
    row = next(r for r in c.source_rows(signal, day) if r['security_id'] == sid and r['cash_failure'] == 'True')
    key = module.event_key('H', row)
    cases = [('BOTH_ZERO', 0, False, 'SKIP_NEW_ACCRUAL_CONDITIONAL'),
             ('ALTERNATIVE_POSITIVE', 1, False, 'STOP'),
             ('MISSING_ALTERNATIVE', 0, True, 'STOP')]
    out = []
    for name, quantity, omit, expected in cases:
        result, _, _, _, _, _ = synthetic_case(module, bundle, signal, day, [row], 'zero',
                                                by_date_override={alternative: {sid: quantity}},
                                                omit_alternative=omit)
        record = result_record(result, key)
        require(record['action'] == expected and (result['checkpoint'] is not None) == (expected != 'STOP'),
                't_alternative_gate_mismatch', model='H', signal=signal, date=day, security_id=sid)
        out.append(dict(case=name, model='H', signal=signal, date=day, alternative_date=alternative,
                        security_id=sid, quantity_08=0, quantity_09=quantity,
                        complete_date_domain='NO' if omit else 'YES', source_status=record['source_status'],
                        action=record['action'], reason=record['reason'], actual_cash='UNKNOWN'))
    return out


def mrk_carry(module, bundle):
    c, w, f = bundle.catalog, bundle.window, bundle.fixtures
    model, signal, origin, end = 'H', '2020-11-30', '2020-12-14', '2020-12-30'
    sid, next_flag = 'CUSIP.58933Y105', '2020-12-18'
    source = next(r for r in c.source_rows(signal, origin) if r['security_id'] == sid)
    try:
        w.base_gate(source)
    except w.Stop:
        source_stop = True
    else:
        source_stop = False
    require(source_stop, 'mrk_source_stop_missing')
    artificial = f.synthetic_right(c, signal, origin, origin, sid, '0.65', '2021-01-08', 1)
    cp = artificial['checkpoint']
    pos = f.positions(model, 'SYNTHETIC', {}, catalog=c)
    phase = f.phase(model, 'SYNTHETIC')
    before = [d for d in c.sessions[signal] if origin < d <= '2020-12-17']
    first = module.process_window(bundle, model, signal, '2020-12-17', cp, w.sha(cp), pos, phase,
                                  position_pins=f.anchors(pos, before), phase_pins=f.anchors(phase, before),
                                  accept_fixed_tape=True)
    require(first['status'] == 'CONDITIONAL', 'mrk_carry_before_stop')
    row = next(r for r in c.source_rows(signal, next_flag) if r['cash_failure'] == 'True')
    skipped, _, _, _, _, _ = synthetic_case(module, bundle, signal, next_flag, [row], 'zero', first['checkpoint'])
    record = result_record(skipped, module.event_key(model, row))
    require(skipped['status'] == 'CONDITIONAL' and record['action'] == 'SKIP_NEW_ACCRUAL_CONDITIONAL',
            'mrk_carry_conditional_skip_failed')
    after = [d for d in c.sessions[signal] if next_flag < d <= end]
    last = module.process_window(bundle, model, signal, end, skipped['checkpoint'], w.sha(skipped['checkpoint']),
                                 pos, phase, position_pins=f.anchors(pos, after),
                                 phase_pins=f.anchors(phase, after), accept_fixed_tape=True)
    require(last['status'] == 'CONDITIONAL', 'mrk_carry_after_stop')
    doc = w.restore_checkpoint(c, model, last['checkpoint'], w.sha(last['checkpoint']))
    rights = [r for r in c.ledger.open_rights(doc['ledger_state'], c.calendar)
              if r['security_id'] == sid and r['origin'] == origin]
    require(len(rights) == 1 and Decimal(rights[0]['amount_usd']) == Decimal('0.65')
            and rights[0]['scheduled_date'] == '2021-01-08', 'mrk_late_right_missing')
    return [dict(model=model, signal=signal, origin=origin, security_id=sid, asof=end,
                 amount_usd=rights[0]['amount_usd'], scheduled_date=rights[0]['scheduled_date'],
                 right_status='SYNTHETIC_OPEN', source_status='STOP',
                 later_flag_date=next_flag, later_action=record['action'],
                 next_year_observation='NOT_READ', actual_cash='UNKNOWN')]


def auxiliaries(bundle, output):
    helper, c = bundle.archive_helpers(), bundle.catalog
    t = helper.t_comparison(c)
    write_csv(output, 't_comparison.csv', t, tuple(t[0]))
    mrk = helper.mrk_case(c)
    write_csv(output, 'mrk_case.csv', mrk, tuple(mrk[0]))
    return t, mrk


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=False, exist_ok=False)
    output, issues = args.output, []
    module, bundle = None, None
    summary = dict(status='STOP', status_scope='WORK_CHECKS', source_status='UNKNOWN',
                   python=sys.version.split()[0], python_implementation=sys.implementation.name,
                   source_event_count=0, source_flags=0, windows=0,
                   scope='US_DEVELOPMENT_2019-12-31_TO_2020-12-30',
                   source_completeness='UNKNOWN', actual_cash_available='UNKNOWN',
                   exceptions='SYNTHETIC_ONLY', search='NOT_RUN', trades='NOT_CREATED', annual_run='NOT_RUN',
                   note='Source STOP and real account UNKNOWN remain unchanged')
    try:
        module = module_from_script(args.root)
        require(Path(__file__).resolve() == (args.root / HERE / 'run.py').resolve(), 'root_script_mismatch')
        bundle = module.Bundle(args.root)
        summary['source_event_count'] = len(bundle.catalog.events)
        sections = (
            ('limitations', lambda: limitations(bundle, output)),
            ('gates', lambda: gates(module, bundle, output, issues)),
            ('archive', lambda: archive(module, bundle, output)),
            ('old_right', lambda: old_right(module, bundle)),
            ('t_dependency', lambda: t_dependency_cases(module, bundle)),
            ('mrk_carry', lambda: mrk_carry(module, bundle)),
            ('auxiliaries', lambda: auxiliaries(bundle, output)),
        )
        for name, run in sections:
            try:
                value: Any = run()
                if name == 'limitations':
                    summary['source_status'] = 'STOP' if any(r['status'] == 'STOP' for r in value) else 'UNKNOWN'
                    summary['source_limitations'] = dict(sorted(Counter(r['status'] for r in value).items()))
                elif name == 'gates':
                    rows, right = value
                    summary['source_flags'] = len(rows)
                    summary['windows'] = len({r['signal'] for r in rows})
                    pfe = dict(right, asof='2020-11-16', per_share_usd='0.38',
                               scope='SYNTHETIC', source_status='STOP', action='STOP',
                               checkpoint_after_event='NONE', actual_cash='UNKNOWN')
                    write_csv(output, 'pfe_zero_right.csv', [pfe], RIGHT_FIELDS + (
                        'asof', 'per_share_usd', 'scope', 'source_status', 'action',
                        'checkpoint_after_event', 'actual_cash'))
                elif name in ('old_right', 't_dependency', 'mrk_carry'):
                    write_csv(output, name + '.csv', value, tuple(value[0]))
            except Exception as error:
                issues.append(issue(name, error))
        if not issues:
            summary['status'] = 'PASS_CONDITIONAL_SYNTHETIC_AND_ARCHIVE'
    except Exception as error:
        issues.append(issue('initialization', error))
    finally:
        write_csv(output, 'issues.csv', issues, ISSUE_FIELDS)
        versions = bundle.input_versions() if bundle is not None else {}
        for name in ('run.py', 'r28_terra_b.py'):
            path = HERE / name
            try:
                versions[str(path)] = hashlib.sha256((args.root / path).read_bytes()).hexdigest()
            except OSError:
                pass
        write_csv(output, 'input_versions.csv', [dict(path=p, sha256=h) for p, h in sorted(versions.items())],
                  ('path', 'sha256'))
        (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + '\n',
                                             encoding='utf-8')
        files = sorted(p for p in output.iterdir() if p.is_file() and p.name != 'output_hashes.csv')
        write_csv(output, 'output_hashes.csv',
                  [dict(file=p.name, sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in files],
                  ('file', 'sha256'))
    return 0 if summary['status'] == 'PASS_CONDITIONAL_SYNTHETIC_AND_ARCHIVE' else 1


if __name__ == '__main__':
    raise SystemExit(main())
