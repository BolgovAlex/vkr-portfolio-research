#!/usr/bin/env python3
"""Сборка Terra B: условия, архивный пример и отдельная синтетика"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pyarrow

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ledger
import terms


BASE = 'research/hq_reviews/r26'
R25 = 'research/hq_reviews/r25'
REVISION = '3d83fad28951a0663bb081c5f4fd672ae82658b3'
PINNED = {
    f'{BASE}/inputs/kit.csv': 'd850352843d3996a2265aed5f527f535f7589aef35fa33e34739c164b48e5f3a',
    f'{R25}/pilot/nominal/prefix/fills.csv': 'cc2168c00b4e681e0f1c07f6669771b58e2c832755baf32f28d000a4c934c98e',
    f'{R25}/pilot/nominal/prefix/holdings.csv': 'bfee316f31c35adb6122fbe80aebe7405461557dbb0908147f04129ec7564ee5',
    f'{R25}/pilot/nominal/prefix/state.csv': 'df6b096c64a4f5fba4a8ee039313e56934f7c0514d7d9708f660feba154bb754',
    f'{R25}/PLAN.md': 'ea94810d9cc72bc79b4c9d7778ddfdf747c441164c94c467ddcf1046c5ef749b',
    f'{R25}/pilot/nominal/prefix/events.csv': '47aec51125b1a626ddf5f8c23d3869bdfdf63d72e1723780176429233ae91e11',
    f'{R25}/pilot/nominal/prefix/open_rights.csv': 'dd487a3adcb2128716094e36cf60cecb7fbb80c217ad7bf2a635780c06775f64',
    f'{R25}/pilot/nominal/full/events.csv': 'eec6b048f9637fb028915e7d9a6a9076d3c970cdb52f7f4f75b1f9323bb7e009',
    f'{R25}/pilot/nominal/full/open_rights.csv': '0be6184bd5c1682fc8303c8c715ec942082b6d5138987548617dafcaf510ca1d',
    'research/hq_reviews/r21/market/2019-12-31/events.csv': '3c95c4c23a46157a6124630d20fa9e67c4bcac77cf67c4d2c3fe27ae5e80128a',
    'research/hq_reviews/r21/market/2020-01-31/events.csv': '7d60b6f542b7ff44fefb7c7b278418723f7f0037a954092ba310b159092a3d24',
}
GRID_INPUTS = {f'{R25}/inputs/{x}.csv' for x in ('universe', 'windows', 'sources')}
SOURCE_INPUTS = set(terms.SOURCE_PATHS.values()) | {'research/s04_next/daily_calendar.csv'}
ROLE_INPUTS = {f'{BASE}/inputs/{x}.csv' for x in ('candidates', 'gaps', 'sources')}
OLD_OUTPUTS = {f'{R25}/results/terra_b/final/{x}.csv' for x in ('events', 'settlements')}
OLD_OUTPUTS.add(f'{R25}/results/terra_b/review_addendum/source_repeats.csv')
REQUIRED = set(PINNED) | GRID_INPUTS | SOURCE_INPUTS | ROLE_INPUTS | OLD_OUTPUTS
ISSUES_FIELDS = 'signal date security_id status reason impact unblock'.split()
EVENT_FIELDS = 'model date security_id type origin amount_usd'.split()
OPEN_FIELDS = 'model security_id origin scheduled_date amount_usd'.split()


def rows(path):
    with path.open(encoding='utf-8', newline='') as handle:
        return list(csv.DictReader(handle))


def write(path, fields, data):
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(data)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def issue(issues, status, reason, impact, unblock, signal='', day='', security=''):
    issues.append(dict(signal=signal, date=day, security_id=security, status=status,
                       reason=reason, impact=impact, unblock=unblock))


def check_inputs(root, issues):
    expected = dict(PINNED)
    kit = root / f'{BASE}/inputs/kit.csv'
    if kit.is_file() and sha(kit) == PINNED[f'{BASE}/inputs/kit.csv']:
        expected.update({r['path']: r['sha256'] for r in rows(kit) if r['path'] in REQUIRED})
        source_manifest = root / f'{BASE}/inputs/sources.csv'
        if source_manifest.is_file() and sha(source_manifest) == expected.get(f'{BASE}/inputs/sources.csv'):
            expected.update({r['path']: r['sha256'] for r in rows(source_manifest) if r['path'] in REQUIRED})
        old_source_manifest = root / f'{R25}/inputs/sources.csv'
        if old_source_manifest.is_file() and sha(old_source_manifest) == expected.get(f'{R25}/inputs/sources.csv'):
            expected.update({r['file']: r['sha256'] for r in rows(old_source_manifest) if r['file'] in REQUIRED})
    versions, good, hashes = [], set(), {}
    for path in sorted(REQUIRED):
        actual = sha(root / path) if (root / path).is_file() else 'MISSING'
        want = expected.get(path, 'UNKNOWN')
        status = 'MATCH' if want != 'UNKNOWN' and actual == want else 'STOP'
        versions.append(dict(path=path, expected_sha256=want, actual_sha256=actual, status=status))
        if status == 'MATCH':
            good.add(path)
            hashes[path] = actual
        else:
            issue(issues, 'STOP', f'нет файла или не совпал хеш: {path}',
                  'зависимая часть не запускается', 'восстановить вход из закрепленной ревизии')
    return versions, good, hashes


def source_event(row, end):
    return dict(signal=row['signal'], window_end=end, security_id=row['security_id'], origin=row['date'],
                event_type=row['event_type'], per_share_usd=row['cash_per_share_usd'],
                scheduled_date=row['scheduled_date'], unit='USD_PER_SHARE', admission='SOURCE_CONDITIONAL',
                source_status=row['source_status'], basis_failure=row['basis_failure'] == 'True',
                cash_failure=row['cash_failure'] == 'True', source_symbol=row['source_symbol'],
                v1_security_id=row['v1_security_id'], source_evidence=row['event_evidence'],
                source_grade=row['cash_source_grade'], raw_cash_usd=row['source_cash_usd'],
                raw_split_ratio=row['source_split_ratio'])


def synthetic_event(origin, due, rate, sid, signal, end):
    return dict(signal=signal, window_end=end, security_id=sid, origin=origin, event_type='dividends',
                per_share_usd=rate, scheduled_date=due, unit='USD_PER_SHARE', admission='SYNTHETIC',
                source_status='SYNTHETIC', basis_failure=False, cash_failure=False, source_symbol=sid,
                v1_security_id='SYNTHETIC', source_evidence='SYNTHETIC', source_grade='SYNTHETIC',
                raw_cash_usd=rate, raw_split_ratio='1')


def position(q, lot_ref='UNKNOWN', evidence_ref='SYNTHETIC_KNOWN_POSITION'):
    return dict(quantity=q, complete=True, evidence_ref=evidence_ref, lots=[dict(lot_ref=lot_ref, quantity=q)])


def exact_rows(data, fields):
    return Counter(tuple(Decimal(r[f]) if f == 'amount_usd' else r[f] for f in fields) for r in data)


def short_example(root, calendar):
    universe = [r for r in rows(root / f'{R25}/inputs/universe.csv') if r['signal'] == '2019-12-31' and r['active'] == '1']
    active = {r['security_id'] for r in universe}
    if len(universe) != len(active) or len(active) != 16:
        raise ValueError('нет полной начальной описи 16 активных выпусков')
    initial = [r for r in rows(root / f'{R25}/pilot/nominal/prefix/holdings.csv') if r['signal'] == '2019-12-31']
    seed = {(r['model'], r['security_id']): int(r['held_shares']) for r in initial}
    expected_keys = {(m, sid) for m in ledger.MODELS for sid in active}
    if len(initial) != len(seed) or set(seed) != expected_keys or any(q != 0 for q in seed.values()):
        raise ValueError('нет полной начальной описи нулевых позиций')
    initial_state = [r for r in rows(root / f'{R25}/pilot/nominal/prefix/state.csv') if r['signal'] == '2019-12-31']
    if (len(initial_state) != 3 or {r['model'] for r in initial_state} != set(ledger.MODELS)
            or any(Decimal(r['rights_usd']) != 0 for r in initial_state)
            or 'без начальных позиций, требований и сумм к расчету' not in (root / f'{R25}/PLAN.md').read_text(encoding='utf-8')):
        raise ValueError('не подтверждена пустая начальная опись прав')
    fills = rows(root / f'{R25}/pilot/nominal/prefix/fills.csv')
    fill_keys = {(r['model'], r['signal'], r['execution'], r['security_id']) for r in fills}
    if len(fills) != 30 or len(fill_keys) != len(fills):
        raise ValueError('неполная или повторная опись сохраненных исполнений префикса')
    for r in fills:
        if (r['model'], r['security_id']) not in seed or r['signal'] != '2019-12-31' or not '2019-12-31' < r['execution'] <= '2020-01-31':
            raise ValueError('исполнение вне разрешенного префикса')
        int(r['archived_fill'])
    source = rows(root / 'research/hq_reviews/r21/market/2019-12-31/events.csv')
    if len(source) != 5 or any(not '2019-12-31' < r['date'] <= '2020-01-31' for r in source):
        raise ValueError('неверный список исходных событий R21')
    saved = [r for r in rows(root / f'{R25}/results/terra_b/final/events.csv') if r['signal'] == '2019-12-31']
    saved_by_key = {(r['date'], r['security_id']): r for r in saved}
    if len(saved_by_key) != len(saved) or len(saved) != 5:
        raise ValueError('неверное покрытие событий R25 на первом сигнале')
    input_events = []
    for r in source:
        x = saved_by_key[(r['date'], r['security_id'])]
        if (Decimal(r['per_share_usd']) != Decimal(x['cash_per_share_usd']) or
                r['scheduled_date'] != x['scheduled_date'] or x['usability'] != 'CONDITIONAL'):
            raise ValueError('события R21 и R25 не согласуются')
        input_events.append(source_event(x, '2020-01-31'))
    state, events, pretrade = ledger.new_state(True, 'R25_PLAN_AND_PREFIX_STATE_SHA256_IN_INPUT_VERSIONS', calendar), [], []
    prefix_dates = sorted({e['origin'] for e in input_events} | {e['scheduled_date'] for e in input_events if e['scheduled_date'] <= '2020-01-31'})
    for current in prefix_dates:
        day_events = [e for e in input_events if e['origin'] == current]
        positions = {}
        for e in day_events:
            for model in ledger.MODELS:
                key = (model, e['security_id'])
                if key not in seed:
                    raise ValueError('у события нет начальной позиции в полной описи')
                qty = seed[key] + sum(int(f['archived_fill']) for f in fills
                                      if (f['model'], f['security_id']) == key and f['execution'] < current)
                positions[key] = position(qty, evidence_ref='R25_PREFIX_HOLDINGS_AND_FILLS_SHA256_IN_INPUT_VERSIONS')
                pretrade.append(dict(model=model, date=current, security_id=e['security_id'],
                                     quantity_before=qty, lot_ref='UNKNOWN',
                                     evidence_ref='R25_PREFIX_HOLDINGS_AND_FILLS_SHA256_IN_INPUT_VERSIONS',
                                     basis='начальная опись плюс сохраненные исполнения строго до даты права'))
        state, ent = ledger.accrue_before_trades(state, current, list(ledger.MODELS), positions, day_events, calendar)
        events.extend(ent)
        state, paid = ledger.pay_after_trades(state, current, True, calendar)
        events.extend(paid)
    prefix_events, prefix_state = deepcopy(events), deepcopy(state)
    prefix_open = ledger.open_rights(prefix_state, calendar)
    second = rows(root / 'research/hq_reviews/r21/market/2020-01-31/events.csv')
    if second:
        raise ValueError('сохраненный второй срез R21 неожиданно содержит события')
    state, ent = ledger.accrue_before_trades(state, '2020-02-03', list(ledger.MODELS), {}, [], calendar)
    events.extend(ent)
    state, paid = ledger.pay_after_trades(state, '2020-02-03', True, calendar)
    events.extend(paid)
    return dict(prefix_events=prefix_events, full_events=events, prefix_open=prefix_open,
                full_open=ledger.open_rights(state, calendar), prefix_state=prefix_state, full_state=state,
                pretrade=pretrade)


def compare_short(root, result, issues):
    checks = []
    for scope in ('prefix', 'full'):
        for kind, fields in (('events', EVENT_FIELDS), ('open_rights', OPEN_FIELDS)):
            actual = result[f'{scope}_events' if kind == 'events' else f'{scope}_open']
            control = rows(root / f'{R25}/pilot/nominal/{scope}/{kind}.csv')
            a, b = exact_rows(actual, fields), exact_rows(control, fields)
            ok = a == b and len(a) == len(actual) and len(b) == len(control)
            checks.append(dict(scope=scope, kind=kind, actual=len(actual), reference=len(control),
                               status='MATCH' if ok else 'STOP'))
            if not ok:
                issue(issues, 'STOP', f'расхождение короткого примера {scope}/{kind}',
                      'архивное воспроизведение не подтверждено', 'сверить полный ключ и десятичную сумму')
    return checks


def t_calendar(root):
    t_source = [r for r in rows(root / terms.SOURCE_PATHS['r3'])
                if r['date'] == '2020-10-08' and r['security_id'] == 'CUSIP.00206R102']
    if len(t_source) != 1 or t_source[0]['record_date'] != '2020-10-12':
        raise ValueError('нет подтвержденной сохраненной даты реестра T')
    record_date = t_source[0]['record_date']
    by_sale = {r['sale_date']: r for r in rows(root / f'{R25}/results/terra_b/final/settlements.csv')
               if r['sale_date'] in ('2020-10-07', '2020-10-08')}
    days = {}
    with (root / 'research/s04_next/daily_calendar.csv').open(encoding='utf-8', newline='') as handle:
        for r in csv.DictReader(handle):
            if r['date'] in ('2020-10-09', '2020-10-12', '2020-10-13'):
                days[r['date']] = r
    if set(by_sale) != {'2020-10-07', '2020-10-08'} or set(days) != {'2020-10-09', '2020-10-12', '2020-10-13'}:
        raise ValueError('нет нужных дат расчетного календаря')
    if (by_sale['2020-10-07']['settlement_t_plus_2'], by_sale['2020-10-08']['settlement_t_plus_2']) != ('2020-10-09', '2020-10-13'):
        raise ValueError('не совпала календарная граница T+2')
    if (days['2020-10-12']['xnys_trading_session'], days['2020-10-12']['candidate_standard_equity_settlement_day']) != ('1', '0'):
        raise ValueError('12.10 не является торговым нерасчетным днем')
    return [dict(sale_date=sale, settlement_date=r['settlement_t_plus_2'], record_date=record_date,
                 relation='ON_OR_BEFORE' if r['settlement_t_plus_2'] <= record_date else 'AFTER',
                 trading_2020_10_12='1', settlement_2020_10_12='0', date_usa='UNKNOWN')
            for sale, r in sorted(by_sale.items())]


def t_scenarios(calendar):
    output = []
    for name, quantities in [('ONE_SOLD_AFTER_08', {'2020-10-08': 1, '2020-10-09': 0}),
                             ('ONE_HELD_BOTH', {'2020-10-08': 1, '2020-10-09': 1})]:
        for origin in ('2020-10-08', '2020-10-09'):
            state = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', calendar)
            paid_total = ledger.money('0')
            for current in ('2020-10-08', '2020-10-09', '2020-11-02'):
                events = [synthetic_event(origin, '2020-11-02', '0.52', 'CUSIP.00206R102', '2020-09-30', '2020-10-30')] if current == origin else []
                positions = {('H', 'CUSIP.00206R102'): position(quantities[current], 'SYNTHETIC_LOT')} if events else {}
                state, ent = ledger.accrue_before_trades(state, current, ['H'], positions, events, calendar)
                state, paid = ledger.pay_after_trades(state, current, True, calendar)
                paid_total += sum((ledger.money(r['amount_usd']) for r in paid), start=ledger.money('0'))
                outstanding = sum((ledger.money(r['amount_usd']) for r in ledger.open_rights(state, calendar)), start=ledger.money('0'))
                output.append(dict(scenario=name, assumed_ex=origin, date=current,
                                   quantity_before=quantities.get(current, ''),
                                   new_entitlement=ent[0]['amount_usd'] if ent else '0',
                                   outstanding_right=ledger.decimal_text(outstanding),
                                   conditional_payment=paid[0]['amount_usd'] if paid else '0',
                                   cumulative_conditional_payment=ledger.decimal_text(paid_total),
                                   conditional_nav_component=ledger.decimal_text(outstanding + paid_total),
                                   actual_cash_available='UNKNOWN'))
    return output


def pfe_scenarios(root, calendar):
    source = [r for r in rows(root / f'{R25}/results/terra_b/final/events.csv')
              if (r['signal'], r['date'], r['security_id']) == ('2020-10-30', '2020-11-17', 'CUSIP.717081103')]
    if len(source) != 1 or source[0]['basis_failure'] != 'True' or source[0]['usability'] != 'STOP':
        raise ValueError('неверный исходный статус PFE')
    sid, state = 'CUSIP.717081103', ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', calendar)
    zero = {('H', sid): position(0)}
    qevent = synthetic_event('2020-11-02', '2020-11-27', '0.25', sid, '2020-10-30', '2020-11-30')
    with_zero_right, _ = ledger.accrue_before_trades(state, '2020-11-02', ['H'], zero, [qevent], calendar)
    with_zero_right, _ = ledger.pay_after_trades(with_zero_right, '2020-11-02', True, calendar)
    paid_event = synthetic_event('2020-11-02', '2020-11-06', '0.25', sid, '2020-10-30', '2020-11-30')
    with_paid_right, _ = ledger.accrue_before_trades(state, '2020-11-02', ['H'], zero, [paid_event], calendar)
    with_paid_right, _ = ledger.pay_after_trades(with_paid_right, '2020-11-02', True, calendar)
    with_paid_right, _ = ledger.accrue_before_trades(with_paid_right, '2020-11-06', ['H'], {}, [], calendar)
    with_paid_right, _ = ledger.pay_after_trades(with_paid_right, '2020-11-06', True, calendar)
    cases = [('known_zero_no_rights', state, zero, [sid], True, True, 'SKIP_CONDITIONAL_ON_PROOF'),
             ('positive_position', state, {('H', sid): position(1)}, [sid], True, True, 'STOP'),
             ('unknown_position', state, {}, [sid], True, True, 'STOP'),
             ('unknown_right_inventory', state, zero, [sid], False, True, 'STOP'),
             ('unknown_relation_inventory', state, zero, [sid], True, False, 'STOP'),
             ('open_zero_right', with_zero_right, zero, [sid], True, True, 'STOP'),
             ('conditional_paid_right', with_paid_right, zero, [sid], True, True, 'SKIP_CONDITIONAL_ON_PROOF'),
             ('affected_other_position', state, {**zero, ('H', 'SYNTHETIC_CHILD'): position(1)}, [sid, 'SYNTHETIC_CHILD'], True, True, 'STOP')]
    out = []
    for name, state, positions, related, complete, relations, expected in cases:
        try:
            got = ledger.gate_ambiguous_basis(state, 'H', sid, positions, related, complete, relations, 'SYNTHETIC_RELATION_PROOF', calendar)
        except ledger.Stop:
            got = 'STOP'
        out.append(dict(case=name, expected=expected, observed=got, status='PASS' if got == expected else 'STOP',
                        source_event_status='STOP', actual_position='UNKNOWN'))
    return out


def repeat_scenarios(root, calendar):
    source = rows(root / f'{R25}/results/terra_b/review_addendum/source_repeats.csv')
    groups = defaultdict(list)
    for r in source:
        groups[(r['date'], r['security_id'], r['event_type'])].append(r)
    if len(groups) != 5 or len(source) != 10:
        raise ValueError('неверная опись повторов R25')
    out = []
    for (origin, sid, kind), group in sorted(groups.items()):
        records = [dict(signal=r['signal'], window_end=r['window_end'], security_id=sid, origin=origin,
                        event_type=kind, per_share_usd=r['cash_usd'], scheduled_date=r['payable_on'],
                        unit='USD_PER_SHARE', admission='SOURCE_CONDITIONAL', source_status=r['event_status'],
                        basis_failure=r['basis_failure'] == 'True', cash_failure=r['cash_failure'] == 'True',
                        source_symbol=r['source_symbol'], v1_security_id=r['v1_security_id'],
                        source_evidence=r['event_evidence'], source_grade=r['cash_source_grade'],
                        raw_cash_usd=r['cash_usd'], raw_split_ratio=r['split_ratio']) for r in group]
        pos = {('H', sid): position(1, 'SYNTHETIC_LOT')}
        _, emitted = ledger.accrue_before_trades(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', calendar), origin, ['H'], pos, records, calendar)
        changed = [dict(r) for r in records]
        changed[0]['per_share_usd'] = '999'
        try:
            ledger.accrue_before_trades(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', calendar), origin, ['H'], pos, changed, calendar)
            conflict = 'MISSED'
        except ledger.Stop:
            conflict = 'STOP'
        out.append(dict(date=origin, security_id=sid, event_type=kind, copies=len(group), emitted=len(emitted),
                        conflict=conflict, status='PASS' if len(emitted) == 1 and conflict == 'STOP' else 'STOP'))
    return out


def future_right(root, calendar):
    source = [r for r in rows(root / f'{R25}/results/terra_b/final/events.csv')
              if (r['signal'], r['date'], r['security_id']) == ('2020-11-30', '2020-12-30', 'CUSIP.609207105')]
    if len(source) != 1 or source[0]['usability'] != 'CONDITIONAL' or source[0]['scheduled_date'] != '2021-01-14':
        raise ValueError('неверное контрольное право с поздней выплатой')
    e = source_event(source[0], '2020-12-30')
    state, ent = ledger.accrue_before_trades(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', calendar), e['origin'], ['H'],
                                            {('H', e['security_id']): position(1, 'SYNTHETIC_LOT')}, [e], calendar)
    state, paid = ledger.pay_after_trades(state, e['origin'], True, calendar)
    try:
        ledger.accrue_before_trades(state, '2021-01-04', ['H'], {}, [], calendar)
        boundary = 'MISSED'
    except ledger.Stop:
        boundary = 'STOP'
    right = ledger.open_rights(state, calendar)
    if len(right) != 1 or paid or boundary != 'STOP':
        raise ValueError('право на границе окна не сохранено')
    return [dict(scenario='SYNTHETIC_ONE_SHARE', origin=e['origin'], security_id=e['security_id'],
                 quantity_before=1, amount_usd=ent[0]['amount_usd'], scheduled_date=right[0]['scheduled_date'],
                 right_status='OPEN', later_observation='NOT_READ', actual_cash_available='UNKNOWN', boundary=boundary)]


def main(root, output):
    output.mkdir(parents=True, exist_ok=False)
    issues = []
    versions, good, hashes = check_inputs(root, issues)
    write(output / 'input_versions.csv', 'path expected_sha256 actual_sha256 status'.split(), versions)
    terms_fields = terms.FIELDS
    output_tables = {
        'terms.csv': (terms_fields, []),
        'prefix_events.csv': (EVENT_FIELDS, []), 'full_events.csv': (EVENT_FIELDS, []),
        'prefix_open_rights.csv': (OPEN_FIELDS, []), 'full_open_rights.csv': (OPEN_FIELDS, []),
        'pretrade_inputs.csv': ('model date security_id quantity_before lot_ref evidence_ref basis'.split(), []),
        'short_checks.csv': ('scope kind actual reference status'.split(), []),
        't_calendar.csv': ('sale_date settlement_date record_date relation trading_2020_10_12 settlement_2020_10_12 date_usa'.split(), []),
        't_sensitivity.csv': ('scenario assumed_ex date quantity_before new_entitlement outstanding_right conditional_payment cumulative_conditional_payment conditional_nav_component actual_cash_available'.split(), []),
        'pfe_cases.csv': ('case expected observed status source_event_status actual_position'.split(), []),
        'repeat_cases.csv': ('date security_id event_type copies emitted conflict status'.split(), []),
        'future_right.csv': ('scenario origin security_id quantity_before amount_usd scheduled_date right_status later_observation actual_cash_available boundary'.split(), []),
    }
    def run_part(name, required, fn):
        if not required <= good:
            issue(issues, 'STOP', f'{name}: не все входы подтверждены', 'зависимая часть не построена', 'восстановить закрепленные файлы')
            return None
        try:
            return fn()
        except (ValueError, KeyError, TypeError, ArithmeticError, OSError) as error:
            issue(issues, 'STOP', f'{name}: {error}', 'зависимая часть не подтверждена', 'сверить источник и ключ')
            return None
    term_required = ROLE_INPUTS | set(terms.SOURCE_PATHS.values()) | {f'{R25}/results/terra_b/final/events.csv'}
    term_result = run_part('условия', term_required, lambda: terms.compile_terms(root, hashes))
    if term_result is not None:
        term_rows, term_issues = term_result
        output_tables['terms.csv'] = (terms_fields, term_rows)
        issues.extend(term_issues)
    calendar_path = 'research/s04_next/daily_calendar.csv'
    calendar = run_part('опись торговых сессий', {calendar_path}, lambda: ledger.TradingCalendar(root / calendar_path))
    short_required = {f'{R25}/inputs/universe.csv', f'{R25}/results/terra_b/final/events.csv',
                      f'{R25}/pilot/nominal/prefix/fills.csv', f'{R25}/pilot/nominal/prefix/holdings.csv',
                      f'{R25}/pilot/nominal/prefix/state.csv', f'{R25}/PLAN.md',
                      'research/hq_reviews/r21/market/2019-12-31/events.csv',
                      'research/hq_reviews/r21/market/2020-01-31/events.csv', calendar_path}
    short = run_part('короткий пример', short_required, lambda: short_example(root, calendar))
    if short is not None:
        for key, name in [('prefix_events', 'prefix_events.csv'), ('full_events', 'full_events.csv'),
                          ('prefix_open', 'prefix_open_rights.csv'), ('full_open', 'full_open_rights.csv'),
                          ('pretrade', 'pretrade_inputs.csv')]:
            output_tables[name] = (output_tables[name][0], short[key])
        for key in ('prefix_state', 'full_state'):
            (output / f'{key}.json').write_text(json.dumps(short[key], ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        controls = {f'{R25}/pilot/nominal/{scope}/{kind}.csv' for scope in ('prefix', 'full') for kind in ('events', 'open_rights')}
        checks = run_part('сверка короткого примера', controls, lambda: compare_short(root, short, issues))
        if checks is not None:
            output_tables['short_checks.csv'] = (output_tables['short_checks.csv'][0], checks)
    t_calendar_rows = run_part('календарь T', {f'{R25}/results/terra_b/final/settlements.csv', 'research/s04_next/daily_calendar.csv', terms.SOURCE_PATHS['r3']}, lambda: t_calendar(root))
    if t_calendar_rows is not None:
        output_tables['t_calendar.csv'] = (output_tables['t_calendar.csv'][0], t_calendar_rows)
    scenarios = run_part('синтетика T', {calendar_path}, lambda: t_scenarios(calendar))
    if scenarios is not None:
        output_tables['t_sensitivity.csv'] = (output_tables['t_sensitivity.csv'][0], scenarios)
    for name, filename, required, fn in [
        ('PFE', 'pfe_cases.csv', {f'{R25}/results/terra_b/final/events.csv', calendar_path}, lambda: pfe_scenarios(root, calendar)),
        ('повторы', 'repeat_cases.csv', {f'{R25}/results/terra_b/review_addendum/source_repeats.csv', calendar_path}, lambda: repeat_scenarios(root, calendar)),
        ('позднее право', 'future_right.csv', {f'{R25}/results/terra_b/final/events.csv', calendar_path}, lambda: future_right(root, calendar)),
    ]:
        data = run_part(name, required, fn)
        if data is not None:
            output_tables[filename] = (output_tables[filename][0], data)
            if any(r.get('status') == 'STOP' for r in data):
                issue(issues, 'STOP', f'{name}: синтетическая проверка не прошла', 'модуль не готов', 'исправить и повторить проверку')
    issue(issues, 'STOP', 'PFE: неизвестна база корпоративного события', 'зависимые позиции и права блокируются',
          'доказать полное отсутствие воздействия или подтвердить переход', '2020-10-30', '2020-11-17', 'CUSIP.717081103')
    issue(issues, 'UNKNOWN', 'условная выплата не подтверждает доступную кассу', 'расходуемость средств счета не установлена',
          'получить проводки и правила исследуемого счета')
    counts = {}
    for filename, (fields, data) in output_tables.items():
        write(output / filename, fields, data)
        counts[filename.removesuffix('.csv')] = len(data)
    write(output / 'issues.csv', ISSUES_FIELDS, issues)
    counts['issues'] = dict(sorted(Counter(r['status'] for r in issues).items()))
    summary = dict(source_revision=REVISION, python=sys.version.split()[0], pyarrow=pyarrow.__version__,
                   counts=counts, source_status='STOP' if any(r['status'] == 'STOP' for r in issues) else 'UNKNOWN')
    (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    write(output / 'output_hashes.csv', ['file', 'sha256'],
          [dict(file=p.name, sha256=sha(p)) for p in sorted(output.iterdir()) if p.is_file()])
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py ROOT_DIR NEW_OUTPUT_DIR')
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
