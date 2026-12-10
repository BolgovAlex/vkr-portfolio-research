"""Run the frozen S09 policies with dated Nasdaq quantity limits."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from decimal import localcontext
from functools import partial
from hashlib import sha256
from itertools import zip_longest
import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from research.mop_dynamic_policy.nominal_backtest import run as nominal
from research.mop_dynamic_policy.nominal_backtest.partial_replay import engine, verify_ledger


HERE = Path(__file__).resolve().parent
NOMINAL = HERE.parent / 'result.json'
RISK = HERE.parent / 'slippage_sensitivity/result.json'
VOLUMES = HERE.parent / 'cross_capacity/execution_inputs/result.json'
BRANCHES = ('historical_standard', 'boosted_standard', 'boosted_risk_10bp')
DENOMINATORS = {'uncapped': None, '0.01%': 10_000, '0.1%': 1_000}
FIELDS = ('accounting', 'daily', 'submitted', 'fills', 'signals', 'summary', 'forecast', 'method', 'order_policy')


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def execution_dates(inputs):
    return {signal: pd.Timestamp(batch.next_scheduled_session.iloc[0]).date() for signal, batch in inputs[2].items()}


def execution_caps(volumes, denominator):
    if denominator is None:
        return {}
    return {(day, issue): volume // denominator
            for day, sizes in volumes.items() for issue, volume in sizes.items()}


def replay(branch, study, inputs, settings, caps):
    driver = nominal.replay_targets
    recorded = {}

    def record(*args, **kwargs):
        trace, accounting, daily, signals = result = driver(*args, **kwargs)
        status, orders, fills, _ = trace
        status = dict(status)
        fill_order_numbers = status.pop('fill_order_numbers')
        recorded.update(execution_status=status, fill_order_numbers=fill_order_numbers,
                        accounting=accounting, daily=daily, submitted=orders,
                        fills=fills, signals={str(day): state for day, state in signals.items()})
        return result

    risk = branch == 'boosted_risk_10bp'
    spec = nominal.BRANCHES['boosted_risk' if risk else branch]
    try:
        with (patch.object(nominal, 'replay_targets', record),
              patch.object(nominal.s09.ENGINE, 'replay', partial(engine.replay, execution_caps=caps)),
              patch.object(nominal.s09.VERIFIER, 'reconcile', partial(verify_ledger.reconcile, execution_caps=caps))):
            result = nominal.run_branch(branch, spec, study, inputs, settings,
                                        objective_slippage_bps=10 if risk else None)
    except RuntimeError:
        if not recorded.get('execution_status', {}).get('unknown'):
            raise
        return recorded
    if [row['date'] for row in result['daily']] != list(inputs[3]):
        raise ValueError(f'{branch}: дневные отметки отличаются от календаря прогона')
    return result | {field: recorded[field] for field in ('execution_status', 'fill_order_numbers')}


def assert_reference(branch, reference, full, prefix):
    for field in FIELDS:
        if field not in full or encoded(full[field]) != encoded(reference[field]):
            raise ValueError(f'{branch}: исходная книга расходится по {field}')
    if encoded(prefix['summary']) != encoded(reference['prefix_summary']):
        raise ValueError(f'{branch}: исходный префикс расходится с сохраненной квитанцией')


def passes_before_cap(inputs, day, issue, quantity, limit):
    marks, actions, _, _, _, _, halts, trading, _, _ = inputs
    key = day, issue
    action = actions.get(day, {}).get(issue)
    if key in halts or key not in trading or (action and (action.basis_failure or action.cash_failure or action.split_ratio != 1)):
        return False
    stamp = pd.Timestamp(day), issue
    if stamp not in marks.index:
        return False
    close = marks.at[stamp, 'nominal_close_candidate_usd']
    if pd.isna(close):
        return False
    price = nominal.D(str(close))
    return price <= limit if quantity > 0 else price >= limit


def quantity_changes(book, dates, volumes, caps, inputs):
    fills = {(day, number): (issue, quantity, price, fee)
             for number, (day, issue, quantity, price, fee) in zip(book['fill_order_numbers'], book['fills'], strict=True)}
    remaining_caps = dict(caps)
    completed = date.fromisoformat(book['execution_status']['last_completed_session'])
    limited, repeated = [], []
    known = unknown = zeros = 0
    for signal, _, orders in book['submitted']:
        day = dates[signal]
        if day > completed:
            continue
        counts = Counter(issue for issue, _, _ in orders)
        for number, (issue, requested, limit) in enumerate(orders, start=1):
            key = day, issue
            volume = volumes[day].get(issue)
            known += int(volume is not None)
            unknown += int(volume is None)
            fill_issue, filled, price, fee = fills.pop((day, number), (issue, 0, None, 0))
            if fill_issue != issue:
                raise ValueError(f'{day} {number}: исполнение сопоставлено с другим выпуском')
            available = remaining_caps.get(key)
            capped = False
            if available is not None:
                if abs(filled) > available:
                    raise ValueError(f'{day} {issue}: исполнение превысило остаток капа')
                remaining_caps[key] -= int(abs(filled))
                if abs(requested) > available:
                    capped = bool(filled) or (available == 0 and passes_before_cap(inputs, day, issue, requested, limit))
                    if capped and abs(filled) != available:
                        raise ValueError(f'{day} {issue}: исполненное количество расходится с капом')
            if capped or counts[issue] > 1:
                row = {'signal_date': signal, 'execution_date': day, 'security_id': issue,
                       'closing_cross_shares': volume, 'cap_shares': available, 'signed_submitted_shares': int(requested),
                       'signed_filled_shares': int(filled), 'limit_usd': limit, 'price_usd': price, 'fee_usd': fee}
                if counts[issue] > 1:
                    row.update(order_number=number, cap_remaining_shares=remaining_caps.get(key))
                    repeated.append(row)
                if capped:
                    zeros += int(not filled)
                    limited.append(row)
    if fills:
        raise ValueError('Найдены исполнения без поданной строки в отчете')
    if zeros != book['execution_status']['refusals'].get('auction_capacity_exhausted', 0):
        raise ValueError('Нулевые исполнения по капу расходятся с журналом отказов')
    output = {'submitted_with_known_volume': known, 'submitted_with_unknown_volume': unknown, 'limited_orders': limited}
    if repeated:
        output['repeated_orders'] = repeated
    return output


def changed_batches(reference, book):
    def by_issue(orders):
        result = defaultdict(list)
        for issue, qty, limit in orders:
            result[issue].append([int(qty), limit])
        return result

    changed = {}
    for (day, _, before), (paired_day, _, after) in zip(reference['submitted'], book['submitted']):
        if day != paired_day:
            raise ValueError('Расходятся даты решений')
        base, capped = by_issue(before), by_issue(after)
        delta = {}
        for issue in base.keys() | capped.keys():
            original, limited = base[issue], capped[issue]
            multiple = max(len(original), len(limited)) > 1
            for occurrence, (left, right) in enumerate(zip_longest(original, limited), start=1):
                if left != right:
                    delta[f'{issue}#{occurrence}' if multiple else issue] = [left, right]
        if delta:
            changed[str(day)] = delta
    return changed


def first_pair(book, dates):
    signals = list(dates)[:2]
    states = {str(day): {field: book['signals'][str(day)][field] for field in
              ('positions', 'nav_usd', 'settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd')}
              for day in signals if str(day) in book['signals']}
    return {'signal_states': states, 'execution_marks': [row for row in book['daily']
                                                       if row['date'] in {dates[day] for day in signals}]}


def causal_probe(branch, study, prefix_inputs, prefix_settings, volumes, second_day, baseline):
    zero_volumes = {**volumes, second_day: dict.fromkeys(volumes[second_day], 0)}
    zero = replay(branch, study, prefix_inputs, prefix_settings, execution_caps(zero_volumes, DENOMINATORS['0.01%']))
    for field in ('signals', 'submitted'):
        if zero[field] != baseline[field]:
            raise ValueError(f'{branch}: будущий объем изменил {field} до второй сессии исполнения')
    for field in ('daily', 'fills'):
        def before(book):
            return [row for row in book[field] if (row['date'] if field == 'daily' else row[0]) < second_day]
        if before(zero) != before(baseline):
            raise ValueError(f'{branch}: будущий объем изменил {field} до второй сессии исполнения')
    previous_fills = [row for row in baseline['fills'] if row[0] == second_day]
    zero_fills = [row for row in zero['fills'] if row[0] == second_day]
    return {'mutated_day': second_day, 'q_volumes_set_to_zero': len(zero_volumes[second_day]),
            'first_execution_and_first_two_decisions_equal': True,
            'second_execution_changed': previous_fills != zero_fills,
            'second_execution_fills': {'original_volume': previous_fills, 'zero_volume': zero_fills},
            'independent_accounting': {'original_volume': baseline['accounting'], 'zero_volume': zero['accounting']},
            'missing_input': zero['execution_status']['unknown']}


def duplicate_order_regression(inputs, settings, volumes, first_execution):
    tape, plan = nominal.gate.through(inputs, settings, first_execution)
    issue = 'CUSIP.22160K105'
    caps = {(first_execution, issue): 8}
    limit = nominal.D('308.61')
    policy = 'duplicate_cost_orders'
    results = {}
    for count in (2, 3):
        orders = ((issue, nominal.D(5), limit),) * count
        with (localcontext() as context,
              patch.object(engine.legacy, 'order_batch', return_value=orders),
              patch.object(verify_ledger.legacy, 'recalculate_orders', return_value=orders)):
            context.prec = 40
            trace = engine.replay(plan, tape, start=date.fromisoformat(plan['first_session']), policy=policy,
                                  bps=plan['commission_bps_per_side'], execution_caps=caps)
            accounting, daily = verify_ledger.reconcile({'name': policy}, plan, tape, trace, {}, execution_caps=caps)
        status, submitted, fills, _ = trace
        book = {'execution_status': status, 'submitted': submitted, 'fills': fills,
                'fill_order_numbers': status['fill_order_numbers']}
        report = quantity_changes(book, execution_dates(tape), volumes, caps, tape)
        rows = report['repeated_orders']
        updated = tuple((row['security_id'], row['signed_filled_shares'], row['limit_usd']) for row in rows
                        if row['signed_filled_shares'])
        signal, universe_count, _ = submitted[0]
        delta = changed_batches(book, {'submitted': [(signal, universe_count, updated)]})[str(signal)]
        expected = {f'{issue}#2': [[5, limit], [3, limit]], f'{issue}#3': [[5, limit], None]}
        if count == 2:
            del expected[f'{issue}#3']
        if ([(row['order_number'], row['signed_filled_shares'], row['cap_remaining_shares']) for row in rows]
                != [(1, 5, 3), (2, 3, 0)] + ([(3, 0, 0)] if count == 3 else [])
                or [row[-1] for row in fills] != list(map(nominal.D, ('0.437235', '0.262341')))
                or nominal.D(accounting['fees_usd']) != nominal.D('0.699576')
                or nominal.D(accounting['maximum_nav_error_usd']) != 0
                or daily[-1]['settled_cash_usd'] != nominal.D('97667.380424')
                or status['refusals'].get('auction_capacity_exhausted', 0) != count - 2
                or [row['order_number'] for row in report['limited_orders']] != list(range(2, count + 1))
                or delta != expected):
            raise ValueError(f'{count} одинаковые заявки COST: расходится исполнение или отчет')
        results[str(count)] = {'accounting': accounting, 'execution_state': daily[-1],
                               'refusals': status['refusals'], 'order_differences': delta, **report}
    return results


def calculate():
    references = nominal.load_json(NOMINAL)['branches'] | {'boosted_risk_10bp': nominal.load_json(RISK)['branch']}
    study = nominal.study_scenarios()
    inputs, settings, windows, settings_file, rule_file = nominal.common_inputs()
    prefix_inputs, prefix_settings = nominal.gate.through(inputs, settings, nominal.PREFIX)
    if (list(study) != list(inputs[2]) or len(inputs[2]) != 12 or len(inputs[3]) != 254
            or any(set(data[0]) - set(windows[day][0]) for day, data in study.items())):
        raise ValueError('Не совпали календарь или составы исходного номинального опыта')
    dates = execution_dates(inputs)
    first_signal = str(next(iter(dates)))
    second_execution = list(dates.values())[1]
    volumes = {date.fromisoformat(day): rows for day, rows in nominal.load_json(VOLUMES)['closing_cross_shares'].items()}
    if (set(volumes) != set(dates.values()) or any(type(value) is not int or value < 0
                                                   for rows in volumes.values() for value in rows.values())):
        raise ValueError('Объемы CrossStats расходятся с календарем или контрактом количества')
    books, causal = {}, {}
    for branch in BRANCHES:
        baseline = replay(branch, study, inputs, settings, {})
        baseline_prefix = replay(branch, study, prefix_inputs, prefix_settings, {})
        assert_reference(branch, references[branch], baseline, baseline_prefix)
        results = {}
        for label, denominator in DENOMINATORS.items():
            caps = execution_caps(volumes, denominator)
            if denominator is None:
                book, prefix = baseline, baseline_prefix
            else:
                book = replay(branch, study, inputs, settings, caps)
                prefix = replay(branch, study, prefix_inputs, prefix_settings, caps)
            nominal.verify_prefix(book, prefix)
            if (baseline['signals'][first_signal] != book['signals'][first_signal]
                    or baseline['submitted'][0] != book['submitted'][0]):
                raise ValueError(f'{branch}: объем на исполнении изменил исходное решение')
            if label == '0.01%':
                causal[branch] = causal_probe(branch, study, prefix_inputs, prefix_settings,
                                              volumes, second_execution, prefix)
            results[label] = {
                'accounting': book['accounting'], 'summary': book.get('summary'), 'execution_status': book['execution_status'],
                'trace_sha256': {field: sha256(encoded(book[field]).encode()).hexdigest()
                                 for field in ('daily', 'submitted', 'fills', 'signals')},
                'changed_batches': changed_batches(baseline, book), 'first_prefix': first_pair(prefix, dates),
                **quantity_changes(book, dates, volumes, caps, inputs),
            }
        books[branch] = results
    if not any(row['second_execution_changed'] for row in causal.values()):
        raise ValueError('Подмена объема на второй сессии не изменила ни одного исполнения')
    if not any(r['limited_orders'] and r['changed_batches'] for b in books.values() for r in b.values()):
        raise ValueError('Не обнаружены одновременно усечение и изменение следующих пакетов')
    return {'books': books, 'causality': causal, 'uncapped_matches_saved': True,
            'duplicate_order_regression': duplicate_order_regression(inputs, settings, volumes, dates[next(iter(dates))]),
            'inputs': nominal.frozen_receipts((NOMINAL, RISK, VOLUMES, nominal.FORECAST, nominal.RANKS,
                                              nominal.s09.PROTOCOL, settings_file, rule_file, *inputs[-1],
                                              nominal.released.ADMISSIONS, nominal.released.BARS,
                                              nominal.released.WINDOWS, nominal.released.MANIFEST)),
            'code': [nominal.file_info(path) for path in (HERE / 'run.py', HERE / 'engine.py', HERE / 'verify_ledger.py',
                                                         Path(nominal.__file__))],
            'protocol': nominal.file_info(HERE / 'PROTOCOL.md')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    payload = json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n'
    if args.check:
        if payload != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Денежный счет с ограничением объема расходится с result.json\n')
        print('Девять книг, независимый денежный счет и причинная проверка совпали с result.json')
    else:
        args.output.write_text(payload, encoding='utf-8')


if __name__ == '__main__':
    main()
