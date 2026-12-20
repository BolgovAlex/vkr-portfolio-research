#!/usr/bin/env python3
"""Граничные и отрицательные пробы R19 Terra B"""
import argparse
import copy
import csv
from decimal import Decimal as D
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import run_cash as d


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def must_reject(function, message):
    try:
        function()
    except (d.StopError, AssertionError):
        return
    raise AssertionError('not rejected: ' + message)


def read_csv(path):
    with path.open(newline='', encoding='utf-8-sig') as file:
        return list(csv.DictReader(file))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    raw = d.load_inputs()
    checks = {}

    check(d.deficit_flag([D(0), D(1), D(2)]) is False, 'zero is not deficit')
    check(d.deficit_flag([D(0), None, D(1)]) is None, 'unknown is not zero')
    check(d.deficit_flag([None, D('-0.000001'), D(0)]) is True, 'known deficit despite unknown')
    check(d.first_deficit([False, False, True])[0] == 2, 'first deficit')
    partial = d.first_deficit([False, None, True])
    check(partial[0] == 'UNKNOWN' and partial[1] == 2, 'unknown earlier budget')
    check(d.first_deficit([False, None, False])[0] == 'UNKNOWN', 'no false guarantee')
    checks['zero_unknown_and_first_budget'] = 'PASS'

    event = ('CUSIP.110122108', '2020-07-02')
    duplicate = '{"CUSIP.110122108@2020-07-02":-1,"CUSIP.110122108@2020-07-02":1}'
    must_reject(lambda: d.parse_vector(duplicate, 2, {event}, 'test', ('x',)), 'duplicate event key')
    check(d.csv_bytes([], d.WITNESS_BOOK_FIELDS).count(b'\n') == 1, 'empty witness book schema')
    check(d.csv_bytes([], d.WITNESS_EVENT_FIELDS).count(b'\n') == 1, 'empty witness event schema')
    checks['one_shift_per_event_and_empty_witness_tables'] = 'PASS'

    data = d.prepare(raw)
    key = ('B', '2020-11-30', 'ALL', '20', '2')
    data['variants'][key]['maximum_shift_witness'] = 'UNKNOWN'
    verified, audit = d.validate_variants(data)
    check(verified[key]['lower'] == D('-12.489580') and verified[key]['upper'] is None, 'preserve known lower')
    check(verified[key]['lower_status'] == 'COMPLETE' and verified[key]['status'] == 'PARTIAL', 'separate edge status')
    _, cells, _, _, _ = d.grid_analysis(data, verified)
    selected = next(row for row in cells if row['signal'] == '2020-11-30' and row['delay_sessions'] == 20 and row['scope'] == 'ALL')
    check(selected['first_deficit_budget'] == 2 and audit['upper_bounds_verified'] == 8927, 'known lower still used')
    checks['partial_maximum_preserves_known_lower'] = 'PASS'

    variants = d.rows(raw['cash_variants.csv'])
    changed = copy.deepcopy(variants)
    target = next(row for row in changed if (row['series'], row['signal'], row['scope'], row['delay_sessions'], row['budget_at_most']) == key)
    target['minimum_change_usd'] = '-300.877501'
    trial = dict(raw, **{'cash_variants.csv': d.csv_bytes(changed)})
    saved, stop = d.calculate(trial)
    check(stop['status'] == 'STOP' and stop['first_difference']['field'] == 'minimum change', 'first reference difference')
    check(stop['first_difference']['key'] == list(key) and stop['dependent_grid'] == 'NOT_COMPUTED', 'stop key and dependent grid')
    check(set(saved) == {'book_baselines.csv'} and len(saved['book_baselines.csv']) == 36, 'preserve 36 independent rows')
    checks['first_reference_difference_stops_dependent_grid'] = 'REJECTED_AS_EXPECTED'

    changed = copy.deepcopy(variants)
    target = next(row for row in changed if (row['series'], row['signal'], row['scope'], row['delay_sessions'], row['budget_at_most']) == ('B', '2020-11-30', 'ALL', '20', '1'))
    target['minimum_shift_witness'] = 'UNKNOWN'
    partial_rows, partial_status = d.calculate(dict(raw, **{'cash_variants.csv': d.csv_bytes(changed)}))
    cell = next(row for row in partial_rows['first_deficit.csv'] if row['signal'] == '2020-11-30' and row['delay_sessions'] == 20 and row['scope'] == 'ALL')
    check(partial_status['status'] == 'UNKNOWN' and cell['first_deficit_budget'] == 'UNKNOWN' and cell['known_upper_bound_on_first'] == 2, 'partial threshold')
    checks['partial_earlier_budget_remains_unknown'] = 'PASS'

    witnesses = read_csv(d.HERE / 'shared_witness_books.csv')
    consistent = {row['policy']: row for row in witnesses if row['scope'] == 'CONSISTENT'}
    check({s: r['shared_vector_reserve_usd'] for s, r in consistent.items()} == {'B': '-3.629580', 'H': '9682.267071', 'M': '8311.576890'}, 'shared vector effects')
    check(len({row['same_shared_vector'] for row in consistent.values()}) == 1, 'same vector all books')
    check(consistent['H']['attains_own_individual_minimum'] == 'NO' and consistent['M']['attains_own_individual_minimum'] == 'NO', 'independent minima not simultaneous')
    check(all(row['spendable_account_funds_usd'] == row['reserved_purchase_requirement_usd'] == 'UNKNOWN' for row in witnesses), 'cash requirement unavailable')
    control = read_csv(d.HERE / 'control_B_2020_11_30.csv')
    b0 = next(row for row in control if row['scope'] == 'ALL' and row['delay_sessions'] == '20' and row['budget_at_most'] == '0')
    check((b0['archive_cash_after_reserve_usd'], b0['base_conditional_accumulated_usd'], b0['minimum_change_usd'], b0['minimum_conditional_reserve_usd']) == ('288.387920', '650.895000', '-209.437500', '78.950420'), 'B budget zero')
    checks['shared_vector_distinct_minima_and_B_budget_zero'] = 'PASS'

    # Реальный STOP запускается только в отдельной временной копии
    with tempfile.TemporaryDirectory(prefix='r19-cash-stop-') as tmp:
        clone = Path(tmp)
        target_dir = clone / 'research' / 'hq_reviews' / 'r19' / 'results' / 'terra_b'
        target_dir.mkdir(parents=True)
        for name in ('run_cash.py', 'PROTOCOL.md', 'inputs.json', *d.OUTPUT_NAMES):
            shutil.copyfile(d.HERE / name, target_dir / name)
        for name, (path, _) in d.INPUTS.items():
            dest = clone / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw[name])
        original = {name: (target_dir / name).read_bytes() for name in d.OUTPUT_NAMES}
        command = [sys.executable, '-B', str(target_dir / 'run_cash.py')]
        baseline = subprocess.run(command + ['--check'], capture_output=True, text=True, timeout=30)
        check(baseline.returncode == 0, 'temporary clean copy')
        bad_input = clone / d.INPUTS['cash_variants.csv'][0]
        bad_input.write_bytes(bad_input.read_bytes() + b'\n')
        stopped = subprocess.run(command + ['--write'], capture_output=True, text=True, timeout=30)
        check(stopped.returncode == 2, 'hash mismatch must stop')
        status = json.loads((target_dir / 'status.json').read_text())
        check(status['status'] == 'STOP' and status['first_difference']['key'] == 'cash_variants.csv' and status['first_difference']['field'] == 'sha256', 'stop identifies first mismatch')
        check(status['independent_cash_rows_saved'] == 36 and len(read_csv(target_dir / 'book_baselines.csv')) == 36, 'known cash retained')
        check(not any((target_dir / name).exists() for name in d.OUTPUT_NAMES if name not in ('status.json', 'book_baselines.csv')), 'stale dependent output in current directory')
        snapshots = [p for p in (target_dir / 'retained_on_stop').iterdir() if p.is_dir()]
        check(len(snapshots) == 1, 'one archived previous snapshot')
        check(all((snapshots[0] / name).read_bytes() == payload for name, payload in original.items()), 'prior output bytes preserved')
        repeated = subprocess.run(command + ['--check'], capture_output=True, text=True, timeout=30)
        check(repeated.returncode == 2 and json.loads(repeated.stdout)['status'] == 'STOP', 'STOP reproduces')
    checks['STOP_archives_prior_outputs_and_preserves_known_cash'] = 'REJECTED_AS_EXPECTED'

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
