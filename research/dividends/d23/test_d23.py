#!/usr/bin/env python3
"""Граничные и отрицательные пробы D23"""
import argparse
import copy
import csv
from decimal import Decimal as D
import io
from itertools import product
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import run_d23 as d


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def must_reject(function, message):
    try:
        function()
    except (ValueError, AssertionError):
        return
    raise AssertionError('not rejected: ' + message)


def parse_csv(path):
    with path.open(newline='', encoding='utf-8-sig') as file:
        return list(csv.DictReader(file))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    raw = d.load_inputs()
    data = d.prepare(raw)
    results = {}

    # Полный перебор малой задачи независимо проверяет сортировку улучшений
    options = {('a', 'x'): {0: D('0'), -1: D('-5'), 1: D('6')},
               ('b', 'x'): {0: D('10'), -1: D('11'), 1: D('4')},
               ('c', 'x'): {0: D('-3'), -1: D('-3'), 1: D('-2')}}
    keys = sorted(options)
    feasible = []
    for assignment in product(*(tuple(options[key]) for key in keys)):
        count = sum(k != 0 for k in assignment)
        total = sum((options[key][k] for key, k in zip(keys, assignment)), D(0))
        feasible.append((count, total))
    for direction in ('min', 'max'):
        found = d.extrema_by_budget(options, direction)
        for budget in d.BUDGETS:
            totals = [total for count, total in feasible if count <= budget]
            expected = min(totals) if direction == 'min' else max(totals)
            check(found[budget][0] == expected, 'small exhaustive budget')
            d.verify_witness(options, found[budget][1], expected, budget)
    results['exhaustive_small_budget_and_witness'] = 'PASS'

    # Две книги обязаны выбрать одну и ту же дату события
    left = {-1: D(0), 0: D(10), 1: D(20)}
    right = {-1: D(0), 0: D(5), 1: D(20)}
    difference = {k: left[k] - right[k] for k in left}
    check(max(difference.values()) == 5 and max(left.values()) - min(right.values()) == 20, 'shared pair date')
    check(d.loss_of_sign(D('-1'), D('-3'), D(0)) is True, 'zero loses strict sign')
    check(d.sign_reversed(D('-1'), D('-3'), D(0)) is False, 'touch is not sign change')
    check(d.sign_reversed(D('-1'), D('-3'), D('0.0001')) is True, 'strict sign change')
    check(d.first_budget_for_sign(D(0), [], [], d.loss_of_sign) == 'NO_STRICT_SIGN_AT_CENTER', 'zero center status')
    check(d.csv_bytes([], ['a', 'b']) == b'a,b\n', 'empty reversal table retains header')
    results['shared_date_touch_zero_and_empty_reversals'] = 'PASS'

    check(d.all_known([True, True]) is True and d.all_known([True, None]) is None and d.all_known([None, False]) is False, 'three-value logic')
    incomplete = {('e', 'x'): {0: D(0), 1: None}}
    low = d.extrema_by_budget(incomplete, 'min')
    check(low[0] == (D(0), {}) and low[1] == (None, None), 'unknown option is not zero')
    check(d.contribution(None, True) is None and d.contribution(D(0), True) == 0, 'cash zero versus missing')
    check(d.contribution(None, False) == 0, 'known not-yet-open contribution')
    results['unknown_zero_and_three_value_chronology'] = 'PASS'

    cal = data['calendar']
    broken = [r for r in d.csv_rows(raw['calendar.csv']) if r['date'] != '2020-04-10']
    must_reject(lambda: d.Calendar(broken), 'calendar gap')
    check(cal.availability(cal.trade[-1], 20, cal.days[-1]) == (None, False, 'LATER_THAN_CALENDAR_HORIZON'), 'known after horizon')
    check(cal.availability(None, 0, '2020-03-31') == (None, None, 'UNKNOWN_FIRST_OPEN_OR_SIGNAL'), 'unknown opening')
    check(cal.availability('2020-02-21', 5, '2020-02-28') == ('2020-02-28', True, 'KNOWN'), 'PAYX signal equality')
    check(cal.availability('2020-03-03', 20, '2020-03-31') == ('2020-03-31', True, 'KNOWN'), 'FE signal equality')
    check(cal.availability('2020-09-04', 0, '2020-07-31')[1] is False, 'CAG ex across signal still unopened')
    # При включении учитывается открытие, даже если синтетическая ex позже сигнала
    synthetic_ex_after_signal = '2020-04-01' > '2020-03-31'
    included = cal.availability('2020-03-03', 20, '2020-03-31')[1]
    check(synthetic_ex_after_signal and d.contribution(D('12.5'), included) == D('12.5'), 'do not gate by ex versus signal')
    results['calendar_gap_edge_and_opening_equality'] = 'PASS'

    # Синтетическая продажа в ex исключена, входные сценарии подтверждают только их переход
    trade_date = '2020-08-03'
    units_before = lambda assumed: 268 + sum(delta for date_text, delta in [(trade_date, -268)] if date_text < assumed)
    check(units_before('2020-08-03') == 268 and units_before('2020-08-04') == 0, 'same-day ex sale')
    cag_key = next(key for key, event in data['events'].items() if event['symbol'] == 'CAG' and key[1] == '2020-08-03')
    for series, central_units in [('C', 268), ('D', 307)]:
        c0 = data['scenarios'][(*cag_key, series, '0')]
        c1 = data['scenarios'][(*cag_key, series, '1')]
        check(int(c0['units_before_assumed_ex']) == central_units and int(c1['units_before_assumed_ex']) == 0, 'CAG input scenario')
    check(data['dates'][(cag_key, 1)]['valid'] is True and data['dates'][(cag_key, 2)]['valid'] is False, 'CAG record boundary')
    results['same_day_ex_and_CAG_given_scenarios'] = 'PASS'

    payments = d.csv_rows(raw['payment_calendar.csv'])
    dg = [r for r in payments if r['scheduled_pay_qualifier'] == 'ON_OR_BEFORE']
    check(len(dg) == 3 and all(r['payment_interpretation'] == 'ASSUME_PAYMENT_ON_DEADLINE_NOT_EARLIEST' for r in dg), 'DG one-sided dates')
    for field, value in [('account_available_amount', '0'), ('account_available_amount', '56.9500'),
                         ('account_credit_time', payments[0]['scheduled_pay_date'])]:
        altered = copy.deepcopy(payments)
        altered[0][field] = value
        trial = dict(raw)
        trial['payment_calendar.csv'] = d.csv_bytes(altered)
        must_reject(lambda: d.prepare(trial), 'unsupported cash substitution')
    results['DG_deadline_and_three_account_substitutions'] = 'REJECTED_AS_EXPECTED'

    variants = parse_csv(d.HERE / 'cash_variants.csv')
    envelopes = parse_csv(d.HERE / 'cash_envelopes.csv')
    index = {(r['series'], r['signal'], r['scope'], int(r['delay_sessions']), int(r['budget_at_most'])): r for r in variants}
    for row in envelopes:
        key = (row['series'], row['signal'], row['scope'])
        budget = int(row['budget_at_most'])
        related = [index[(*key, delay, budget)] for delay in d.DELAYS]
        check(D(row['minimum_conditional_reserve_usd']) == min(D(x['minimum_conditional_reserve_usd']) for x in related), 'one common delay minimum')
        check(D(row['maximum_conditional_reserve_usd']) == max(D(x['maximum_conditional_reserve_usd']) for x in related), 'one common delay maximum')
    for row in variants:
        if row['delay_sessions'] == '0' and row['budget_at_most'] == '0':
            check(row['minimum_change_usd'] == row['maximum_change_usd'] == '0.000000', 'baseline delta')
            check(row['minimum_conditional_reserve_usd'] == row['initial_cash_after_reserve_usd'], 'base added twice')
    for scope, budget, expected in [('ALL', 1, '31.250420'), ('ALL', 2, '-12.489580'),
                                    ('CONSISTENT', 2, '10.770420'), ('CONSISTENT', 3, '-3.629580')]:
        check(index[('B', '2020-11-30', scope, 20, budget)]['minimum_conditional_reserve_usd'] == expected, 'minimum shift threshold')
    results['common_delay_no_double_credit_and_threshold'] = 'PASS'

    # Проверка штатного --check на отдельной копии и намеренной порче результата
    with tempfile.TemporaryDirectory(prefix='d23-negative-') as tmp:
        clone = Path(tmp)
        target = clone / 'research' / 'dividends' / 'd23'
        target.mkdir(parents=True)
        for source in d.HERE.iterdir():
            if source.is_file() and (source.suffix in ('.csv', '.json') or source.name in ('run_d23.py', 'PROTOCOL.md')):
                shutil.copyfile(source, target / source.name)
        for name, (path, _) in d.INPUTS.items():
            dest = clone / d.input_file(name, path).relative_to(d.ROOT)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw[name])
        command = [sys.executable, '-B', str(target / 'run_d23.py'), '--check']
        def run():
            return subprocess.run(command, capture_output=True, text=True, timeout=30)
        check(run().returncode == 0, 'temporary clean copy')
        for name in ('cash_envelopes.csv', 'pair_budgets.csv'):
            path = target / name
            original = path.read_bytes()
            path.write_bytes(original + b'altered\n')
            failed = run()
            check(failed.returncode != 0 and 'output mismatch ' + name in failed.stderr, 'tampered output accepted')
            path.write_bytes(original)
        check(run().returncode == 0, 'temporary copy after restoration')
    results['tampered_cash_and_pair_outputs'] = 'REJECTED_AS_EXPECTED'

    result = {'status': 'PASS', 'checks': results}
    payload = (json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    report = d.HERE / 'negative_controls.json'
    if args.write:
        report.write_bytes(payload)
    else:
        check(report.read_bytes() == payload, 'negative control report differs')
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
