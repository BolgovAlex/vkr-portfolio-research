#!/usr/bin/env python3
"""Отрицательные и граничные пробы D22, без внешних зависимостей"""
import argparse
import copy
import csv
from datetime import date
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import run_d22 as d


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def must_reject(function, message):
    try:
        function()
    except (ValueError, AssertionError):
        return
    raise AssertionError('not rejected: ' + message)


def row_bytes(rows):
    out = io.StringIO(newline='')
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    raw = d.load_inputs()
    events = d.rows(raw['events.csv'])
    windows = d.rows(raw['windows.csv'])
    dates = d.rows(raw['calendar.csv'])
    cal = d.Calendar(dates)
    output, summary = d.calculate(raw)
    checks = {}

    # Изменение в предполагаемую дату ex учитывается только после ее сдвига
    qty, after = d.positions(0, [4, -1, 2, -3, 5, -1, 999])
    check(qty == {-3: 0, -2: 4, -1: 3, 0: 5, 1: 2, 2: 7, 3: 6}, 'strict ex and shifts')
    check(after == 1005, 'p3 counted only after the last hypothetical ex')
    checks['strict_ex_and_both_shift_directions'] = 'PASS'
    unknown_qty, _ = d.positions(0, [None, 0, 0, 0, 0, 0, 0])
    check(unknown_qty[-3] == 0 and all(unknown_qty[k] is None for k in range(-2, 4)), 'unknown is not zero')
    qty, after = d.positions(0, [0, 0, 0, 0, 0, 0, None])
    check(all(qty[k] == 0 for k in d.SHIFTS) and after is None, 'p3 unknown is after all shifts')
    checks['zero_unknown_and_p3_boundary'] = 'PASS'

    first = events[0]
    key = (first['security_id'], first['ex_date_queue'], 'A')
    def scenarios_with_opening(value):
        trial = copy.deepcopy(windows)
        target = next(x for x in trial if (x['security_id'], x['ex_date'], x['series']) == key)
        target['opening_units'] = value
        for field in d.CHANGE_FIELDS:
            target[field] = '0'
        _, scenarios, _ = d.assess_windows(events, trial, cal)
        return [r for r in scenarios if (r['security_id'], r['ex_date_queue'], r['series']) == key]
    zeros = scenarios_with_opening('0')
    missing = scenarios_with_opening('UNKNOWN')
    check(len(zeros) == len(missing) == 7, 'synthetic window count')
    check(all(r['units_before_assumed_ex'] == '0' and r['conditional_gross_usd'] == '0.0000' for r in zeros), 'explicit zero')
    check(all(r['units_before_assumed_ex'] == 'UNKNOWN' and r['conditional_gross_usd'] == 'UNKNOWN' and r['unknown_reason'] == 'INPUT_UNKNOWN' for r in missing), 'missing opening')
    checks['zero_vs_unknown_window'] = 'PASS'

    broken = dates[:100] + dates[101:]
    must_reject(lambda: d.Calendar(broken), 'calendar gap')
    check(cal.shifted(cal.trading[0], -1) is None and cal.shifted(cal.trading[-1], 1) is None, 'calendar edge')
    check(cal.comparison(cal.days[0])[3] == 'NO_PRIOR_SESSION', 'record at calendar start')
    check(cal.payment_dates('2019-01-01') == (None, None, 'OUTSIDE_CALENDAR'), 'payment beyond calendar')
    checks['calendar_gap_and_history_boundaries'] = 'PASS'

    check(cal.payment_dates('2020-03-01') == ('2020-03-02', '2020-03-03', 'OK'), 'FE Sunday')
    check(cal.payment_dates('2020-12-20') == ('2020-12-21', '2020-12-22', 'OK'), 'D Sunday')
    check(all(x['first_trade_open_after_settlement'] > x['first_settlement_on_or_after_scheduled'] for x in output['payment_calendar.csv'] if x['calendar_status'] == 'OK'), 'open strictly after settlement')
    check(all(x['payment_interpretation'] == 'ASSUME_PAYMENT_ON_DEADLINE_NOT_EARLIEST' for x in output['payment_calendar.csv'] if x['scheduled_pay_qualifier'] == 'ON_OR_BEFORE'), 'deadline qualifier')
    check(all(x['account_credit_time'] == x['account_available_time'] == x['account_available_amount'] == 'UNKNOWN' for x in output['payment_calendar.csv']), 'account remains unknown')
    checks['sunday_deadline_and_cash_unknown'] = 'PASS'

    # В отдельной временной копии вызывается тот же --check, что в инструкции повтора
    with tempfile.TemporaryDirectory(prefix='d22-negative-') as tmp:
        clone = Path(tmp)
        target = clone / 'research' / 'dividends' / 'd22'
        target.mkdir(parents=True)
        for source in d.HERE.iterdir():
            if source.is_file() and (source.suffix in ('.csv', '.json') or source.name in ('run_d22.py', 'PROTOCOL.md')):
                shutil.copyfile(source, target / source.name)
        hq = clone / 'research' / 'hq_reviews' / 'r17'
        hq.mkdir(parents=True)
        for name in d.EXPECTED:
            dest = target / 'task.txt' if name == 'HQ_REVIEW_R17.md' else hq / name
            dest.write_bytes(raw[name])
        command = [sys.executable, '-B', str(target / 'run_d22.py'), '--check']
        def run():
            return subprocess.run(command, capture_output=True, text=True, timeout=30)
        initial = run()
        check(initial.returncode == 0, 'temporary clean copy does not pass: ' + initial.stderr)
        payments_file = target / 'payment_calendar.csv'
        original = payments_file.read_bytes()
        payments = list(csv.DictReader(io.StringIO(original.decode())))
        scenario = next(x for x in output['scenarios.csv'] if x['shift_sessions'] == 0 and x['conditional_gross_usd'] not in ('0.0000', 'UNKNOWN'))
        index = next(i for i, x in enumerate(payments) if x['security_id'] == scenario['security_id'] and x['ex_date_queue'] == scenario['ex_date_queue'])
        substitutions = {
            'unconfirmed_cash_zero': ('account_available_amount', '0'),
            'unconfirmed_cash_planned_amount': ('account_available_amount', scenario['conditional_gross_usd']),
            'unconfirmed_credit_planned_date': ('account_credit_time', payments[index]['scheduled_pay_date']),
        }
        for name, (field, value) in substitutions.items():
            altered = copy.deepcopy(payments)
            altered[index][field] = value
            payments_file.write_bytes(row_bytes(altered))
            failed = run()
            check(failed.returncode != 0 and 'output mismatch payment_calendar.csv' in failed.stderr, name + ' substitution accepted')
            payments_file.write_bytes(original)
            checks[name] = 'REJECTED_AS_EXPECTED'
        check(run().returncode == 0, 'temporary copy after restoration')

    check(summary['events'] == 30 and summary['windows'] == 120 and summary['scenarios'] == 840, 'full cardinality')
    check(summary['standard_ex_matches'] == 30 and summary['simple_ex_matches'] == 28 and summary['other_venue_known'] == 26 and summary['other_venue_matches'] == 26, 'calendar comparison')
    check(summary['zero_units_scenarios'] == 283 and summary['unknown_scenarios'] == 0, 'scenario status count')
    check(len(output['pair_witnesses.csv']) == 180, 'pair witnesses')
    for r in output['calendar_comparison.csv']:
        expected = 'UNKNOWN' if 'UNKNOWN' in (r['conditional_standard_ex'], r['other_venue_ex']) else ('YES' if r['conditional_standard_ex'] == r['other_venue_ex'] else 'NO')
        check(r['standard_matches_other'] == expected, 'direct standard versus other')
    checks['coverage_and_direct_comparison'] = 'PASS'

    result = {'status': 'PASS', 'checks': checks}
    payload = (json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    report = d.HERE / 'negative_controls.json'
    if args.write:
        report.write_bytes(payload)
    else:
        check(report.read_bytes() == payload, 'negative control report differs')
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
