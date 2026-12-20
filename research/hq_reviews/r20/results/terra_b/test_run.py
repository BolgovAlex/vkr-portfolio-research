#!/usr/bin/env python3
"""Синтетические проверки публичного интерфейса модуля"""
import argparse
import csv
from fractions import Fraction
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
RUN = HERE / 'run.py'
HEADERS = {
    'calendar.csv': ('date',),
    'rights.csv': ('model', 'date', 'security_id', 'per_share_usd', 'scheduled_date'),
    'overnight.csv': ('model', 'date', 'security_id', 'previous_close', 'held'),
}
CALENDAR = ['2020-01-02', '2020-01-03', '2020-01-06', '2020-01-07']
RIGHT = {'model': 'H', 'date': '2020-01-03', 'security_id': 'CUSIP.TEST', 'per_share_usd': '0.25', 'scheduled_date': '2020-01-07'}
HELD = {'model': 'H', 'date': '2020-01-03', 'security_id': 'CUSIP.TEST', 'previous_close': '2020-01-02', 'held': '10'}


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def write_csv(path, fields, records):
    with path.open('w', encoding='utf-8', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)


def output_rows(path):
    with path.open(encoding='utf-8', newline='') as file:
        reader = csv.DictReader(file)
        check(reader.fieldnames == ['model', 'date', 'security_id', 'type', 'origin', 'amount_usd'], 'output header')
        return list(reader)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    checks = {}
    with tempfile.TemporaryDirectory(prefix='r20-terra-b-synth-') as tmp:
        root = Path(tmp)
        counter = [0]

        def invoke(rights=None, positions=None, calendar=None, extras=None, mutate=None, existing=False):
            counter[0] += 1
            case = root / str(counter[0])
            case.mkdir()
            source = case / 'input'
            source.mkdir()
            destination = case / 'output'
            write_csv(source / 'calendar.csv', HEADERS['calendar.csv'], [{'date': day} for day in (CALENDAR if calendar is None else calendar)])
            write_csv(source / 'rights.csv', HEADERS['rights.csv'], [dict(RIGHT)] if rights is None else rights)
            write_csv(source / 'overnight.csv', HEADERS['overnight.csv'], [dict(HELD)] if positions is None else positions)
            for name, value in (extras or {}).items():
                (source / name).write_bytes(value)
            if mutate:
                mutate(source, case)
            if existing:
                destination.mkdir()
                (destination / 'sentinel').write_text('unchanged')
            process = subprocess.run([sys.executable, '-I', '-B', str(RUN), str(source), str(destination)],
                                     capture_output=True, text=True, cwd=case, timeout=30)
            if process.returncode == 0:
                check(not existing, 'existing output overwritten')
                summary = json.loads(process.stdout)
                result = output_rows(destination / 'expected_events.csv')
                check(sorted(p.name for p in destination.iterdir()) == ['expected_events.csv'], 'extra output files')
                return process, summary, result
            problem = json.loads(process.stderr)
            if existing:
                check((destination / 'sentinel').read_text() == 'unchanged', 'existing output changed')
                check(sorted(p.name for p in destination.iterdir()) == ['sentinel'], 'existing output modified')
            else:
                check(not destination.exists(), 'partial output after rejection')
            return process, problem, []

        process, summary, rows = invoke(positions=[dict(HELD, held='0')])
        check(process.returncode == 0 and len(rows) == 2 and all(Fraction(r['amount_usd']) == 0 for r in rows), 'explicit zero holdings')
        check(summary['entitlements'] == summary['payments'] == 1, 'zero rows preserved')
        process, _, rows = invoke(rights=[dict(RIGHT, per_share_usd='0')])
        check(process.returncode == 0 and len(rows) == 2 and all(Fraction(r['amount_usd']) == 0 for r in rows), 'explicit zero rate')
        checks['explicit_zero_holding_and_rate'] = 'PASS'

        process, _, sale_a = invoke(extras={'archive_fills.csv': b'synthetic sale -10 on ex\n', 'expected_events.csv': b'poison reference\n'})
        process_b, _, sale_b = invoke(extras={'archive_fills.csv': b'synthetic sale -999 on ex\n', 'expected_events.csv': b'other poison\n'})
        check(process.returncode == process_b.returncode == 0 and sale_a == sale_b, 'extra files influence module')
        check(Fraction(sale_a[0]['amount_usd']) == Fraction('2.5') and sale_a[0]['type'] == 'dividend_entitlement', 'sale in ex uses prior close')
        checks['ex_day_sale_and_input_isolation'] = 'PASS'

        rights = [dict(RIGHT, per_share_usd='1/3'), dict(RIGHT, date='2020-01-06', per_share_usd='0.2')]
        positions = [dict(HELD, held='1'), dict(HELD, date='2020-01-06', previous_close='2020-01-03', held='5')]
        process, summary, rows = invoke(rights=rights, positions=positions)
        payments = [r for r in rows if r['type'] == 'dividend_payment']
        check(process.returncode == 0 and summary['entitlements'] == summary['payments'] == 2 and len(rows) == 4, 'two rights coverage')
        check({r['origin'] for r in payments} == {'2020-01-03', '2020-01-06'} and all(r['date'] == '2020-01-07' for r in payments), 'separate common-day payments')
        check({Fraction(r['amount_usd']) for r in payments} == {Fraction(1, 3), Fraction(1)}, 'exact fractions')
        checks['two_rights_same_payment_and_fraction'] = 'PASS'

        process, summary, rows = invoke(rights=[dict(RIGHT, scheduled_date='2020-01-08')])
        check(process.returncode == 0 and len(rows) == 1 and summary['pending_rights'] == 1 and rows[0]['type'] == 'dividend_entitlement', 'payment beyond horizon')
        process, summary, rows = invoke(rights=[dict(RIGHT, scheduled_date='2020-01-07')])
        check(process.returncode == 0 and summary['pending_rights'] == 0 and rows[-1]['date'] == '2020-01-07', 'payment on last date')
        process, summary, rows = invoke(rights=[dict(RIGHT, scheduled_date='2020-01-03')])
        check(process.returncode == 0 and [r['type'] for r in rows] == ['dividend_entitlement', 'dividend_payment'], 'same-day causal order')
        process, summary, rows = invoke(rights=[dict(RIGHT, scheduled_date='2020-01-04')])
        check(process.returncode == 0 and rows[-1]['date'] == '2020-01-04' and rows[-1]['type'] == 'dividend_payment', 'non-session payment stays on scheduled date')
        checks['horizon_boundary_same_day_and_non_session_payment'] = 'PASS'

        extra_position = dict(HELD, security_id='CUSIP.EXTRA', held='UNKNOWN', previous_close='UNKNOWN')
        process, _, rows = invoke(positions=[dict(HELD), extra_position])
        check(process.returncode == 0 and len(rows) == 2 and all(r['security_id'] == 'CUSIP.TEST' for r in rows), 'unrelated unique position')
        process, summary, rows = invoke(rights=[], positions=[extra_position])
        check(process.returncode == 0 and not rows and summary['entitlements'] == 0, 'empty rights with unrelated position')
        checks['unrelated_unique_overnight_positions'] = 'PASS'

        cases = [
            ('missing_rate', {'rights': [dict(RIGHT, per_share_usd='')]}, 'UNKNOWN', 'per_share_usd'),
            ('unknown_rate', {'rights': [dict(RIGHT, per_share_usd='UNKNOWN')]}, 'UNKNOWN', 'per_share_usd'),
            ('missing_quantity', {'positions': [dict(HELD, held='')]}, 'UNKNOWN', 'held'),
            ('missing_overnight', {'positions': []}, 'UNKNOWN', 'overnight'),
            ('no_previous_session', {'calendar': ['2020-01-03', '2020-01-07']}, 'UNKNOWN', 'previous_close'),
            ('ex_not_in_calendar', {'calendar': ['2020-01-02', '2020-01-06', '2020-01-07']}, 'UNKNOWN', 'date'),
            ('wrong_previous_session', {'positions': [dict(HELD, previous_close='2019-12-31')]}, 'STOP', 'previous_close'),
            ('payment_before_ex', {'rights': [dict(RIGHT, scheduled_date='2020-01-02')]}, 'STOP', 'scheduled_date'),
            ('fractional_shares', {'positions': [dict(HELD, held='3/2')]}, 'STOP', 'held'),
            ('negative_shares', {'positions': [dict(HELD, held='-1')]}, 'STOP', 'held'),
            ('negative_rate', {'rights': [dict(RIGHT, per_share_usd='-1/3')]}, 'STOP', 'per_share_usd'),
            ('zero_denominator', {'rights': [dict(RIGHT, per_share_usd='1/0')]}, 'STOP', 'per_share_usd'),
            ('duplicate_right', {'rights': [dict(RIGHT), dict(RIGHT)]}, 'STOP', 'key'),
            ('duplicate_overnight', {'positions': [dict(HELD), dict(HELD)]}, 'STOP', 'key'),
            ('duplicate_calendar', {'calendar': ['2020-01-02', '2020-01-03', '2020-01-03', '2020-01-07']}, 'STOP', 'calendar'),
        ]
        for name, arguments, status, field in cases:
            process, diagnostic, _ = invoke(**arguments)
            check(process.returncode != 0 and diagnostic['status'] == status and diagnostic['field'] == field, name)
            if name in ('missing_rate', 'unknown_rate', 'missing_quantity', 'missing_overnight', 'wrong_previous_session'):
                check(diagnostic['key'] == {'model': 'H', 'date': '2020-01-03', 'security_id': 'CUSIP.TEST'}, name + ' key')
        checks['invalid_missing_duplicate_and_calendar_cases'] = 'REJECTED_AS_EXPECTED'

        process, problem, _ = invoke(existing=True)
        check(process.returncode != 0 and problem['status'] == 'STOP' and problem['field'] == 'output', 'existing output')
        def missing(source, case):
            (source / 'rights.csv').unlink()
        process, problem, _ = invoke(mutate=missing)
        check(process.returncode != 0 and problem['status'] == 'UNKNOWN' and problem['key'] == {'file': 'rights.csv'}, 'missing input file')
        def malformed(source, case):
            (source / 'rights.csv').write_text('model,date,security_id,per_share_usd,scheduled_date\n"broken')
        process, problem, _ = invoke(mutate=malformed)
        check(process.returncode != 0 and problem['status'] == 'STOP' and problem['field'] == 'file', 'malformed CSV')
        def outside(source, case):
            path = source / 'rights.csv'
            payload = path.read_bytes()
            path.unlink()
            external = case / 'outside.csv'
            external.write_bytes(payload)
            path.symlink_to(external)
        process, problem, _ = invoke(mutate=outside)
        check(process.returncode != 0 and problem['status'] == 'STOP' and problem['field'] == 'path', 'outside symlink')
        def local_alias(source, case):
            path = source / 'rights.csv'
            path.rename(source / 'unlisted.csv')
            path.symlink_to('unlisted.csv')
        process, problem, _ = invoke(mutate=local_alias)
        check(process.returncode != 0 and problem['status'] == 'STOP' and problem['field'] == 'path', 'local alias')
        checks['output_integrity_missing_file_malformed_and_path_escape'] = 'REJECTED_AS_EXPECTED'

    report = {'status': 'PASS', 'synthetic_cases': counter[0], 'checks': checks}
    payload = (json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    target = HERE / 'negative_controls.json'
    if args.write:
        target.write_bytes(payload)
    else:
        check(target.read_bytes() == payload, 'negative control report differs')
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
