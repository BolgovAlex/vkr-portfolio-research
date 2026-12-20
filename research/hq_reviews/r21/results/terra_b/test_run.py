#!/usr/bin/env python3
"""Синтетические проверки календаря прав и физического префикса"""
import argparse
import csv
from fractions import Fraction
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
RUN = HERE / 'run.py'
PREPARE = HERE / 'prepare.py'
COMPARE = HERE / 'compare.py'
REFERENCE = ROOT / 'research/hq_reviews/r21/all_events.csv'
EVENT_FIELDS = ('model', 'date', 'security_id', 'type', 'origin', 'amount_usd')


def check(value, message):
    if not value:
        raise AssertionError(message)


def load(path):
    with path.open(newline='', encoding='utf-8-sig') as file:
        reader = csv.DictReader(file)
        return reader.fieldnames, list(reader)


def save(path, fields, records):
    with path.open('w', newline='', encoding='utf-8') as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)


def indexed(rows):
    result = {tuple(r[k] for k in EVENT_FIELDS[:-1]): Fraction(r['amount_usd']) for r in rows}
    check(len(result) == len(rows), 'duplicate output key')
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    checks = {}
    with tempfile.TemporaryDirectory(prefix='r21-terra-b-synth-') as tmp:
        root = Path(tmp)
        base = root / 'base'
        prep = subprocess.run([sys.executable, '-I', '-B', str(PREPARE), str(base)], capture_output=True, text=True, timeout=30)
        check(prep.returncode == 0, 'prepare archive: ' + prep.stderr)
        count = [0]

        def case():
            count[0] += 1
            folder = root / ('case' + str(count[0]))
            folder.mkdir()
            source = folder / 'input'
            shutil.copytree(base, source)
            return folder, source

        def invoke(folder, source, expected='PASS'):
            output = folder / 'output'
            p = subprocess.run([sys.executable, '-I', '-B', str(RUN), str(source), str(output)],
                               capture_output=True, text=True, cwd=folder, timeout=30)
            check((p.returncode == 0) == (expected == 'PASS'), 'return code for ' + expected + ': ' + p.stderr)
            summary = json.loads((output / 'summary.json').read_text())
            check(summary['status'] == expected, 'status ' + expected)
            event_name = 'events.csv' if expected == 'PASS' else 'partial_events.csv'
            if expected != 'PASS':
                check(not (output / 'events.csv').exists(), 'partial result presented as accepted')
            fields, events = load(output / event_name)
            check(tuple(fields) == EVENT_FIELDS, 'event schema')
            return p, summary, events, output

        folder, source = case()
        _, summary, full, full_out = invoke(folder, source)
        check((summary['entitlements_known'], summary['payments_known'], summary['zero_amount_events_known']) == (15, 9, 11), 'archive counts')
        check(summary['fill_keys_count'] == 67 and summary['fill_key_coverage'] == 'MATCHED_ARCHIVE_SCOPE', 'full composition')
        expected = indexed(full)
        for model in ('H', 'B', 'M'):
            check(expected[(model, '2020-01-02', 'CUSIP.871829107', 'dividend_entitlement', '2020-01-02')] == 0, 'SYY before purchase')
        check(expected[('B', '2020-01-09', 'CUSIP.92343V104', 'dividend_entitlement', '2020-01-09')] == 0, 'VZ B entitlement')
        check(expected[('B', '2020-02-03', 'CUSIP.92343V104', 'dividend_payment', '2020-01-09')] == 0, 'VZ B payment')
        _, open_rows = load(full_out / 'open_rights.csv')
        check(len(open_rows) == 6 and sum(Fraction(r['amount_usd']) == 0 for r in open_rows) == 3, 'open LNT and PAYX')
        check({r['scheduled_date'] for r in open_rows if r['security_id'] == 'CUSIP.018802108'} == {'2020-02-18'}, 'LNT scheduled')
        check({r['scheduled_date'] for r in open_rows if r['security_id'] == 'CUSIP.704326107'} == {'2020-02-20'}, 'PAYX scheduled')
        checks['archive_zero_and_open_rights'] = 'PASS'

        folder, source = case()
        fields, calendar = load(source / 'calendar.csv')
        save(source / 'calendar.csv', fields, [r for r in calendar if r['date'] <= '2020-01-31'])
        fields, fills = load(source / 'archive_fills.csv')
        save(source / 'archive_fills.csv', fields, [r for r in fills if r['execution'] <= '2020-01-31'])
        shutil.rmtree(source / 'market' / '2020-01-31')
        check(not (source / 'market' / '2020-01-31').exists(), 'future events still present')
        _, prefix_summary, prefix, prefix_out = invoke(folder, source)
        check(prefix_summary['cutoff'] == '2020-01-31' and prefix_summary['fill_keys_count'] == 30, 'prefix composition')
        check(indexed(prefix) == {k: v for k, v in expected.items() if k[1] <= '2020-01-31'}, 'past changed without future')
        check((prefix_summary['entitlements_known'], prefix_summary['payments_known'], prefix_summary['open_rights_known']) == (15, 6, 9), 'prefix counts')
        check({s: prefix_summary['books'][s]['known_unpaid_usd'] for s in ('H', 'B', 'M')} == {'H': '150.64', 'B': '72.54', 'M': '152.49'}, 'prefix unpaid')
        _, prefix_open = load(prefix_out / 'open_rights.csv')
        check(sum(Fraction(r['amount_usd']) == 0 for r in prefix_open) == 4, 'zero open rights')
        check(any(r['scheduled_date'] == '2020-02-03' for r in prefix_open), 'future schedule retained')
        checks['physical_prefix_without_03_feb_or_second_slice'] = 'PASS'

        folder, source = case()
        fields, fills = load(source / 'archive_fills.csv')
        future = next(r for r in fills if r['model'] == 'B' and r['execution'] == '2020-02-03' and r['security_id'] == 'CUSIP.92343V104')
        future['archived_fill'] = 'UNKNOWN'
        save(source / 'archive_fills.csv', fields, fills)
        _, partial_summary, partial, _ = invoke(folder, source, 'UNKNOWN')
        check(partial_summary['first_issue']['field'] == 'archived_fill', 'future unknown issue')
        check({k: v for k, v in indexed(partial).items() if k[1] <= '2020-01-31'} == indexed(prefix), 'future unknown changed past')
        check(len(partial) == 24, 'known rights and payments not preserved')
        checks['future_unknown_preserves_prior_events'] = 'PASS'

        folder, source = case()
        (source / 'market' / '2020-01-31' / 'events.csv').unlink()
        _, missing_summary, partial, _ = invoke(folder, source, 'UNKNOWN')
        check(missing_summary['first_issue']['key']['file'] == 'market/2020-01-31/events.csv' and indexed(partial) == expected, 'missing second slice not empty')
        checks['missing_second_slice_not_zero'] = 'REJECTED_AS_EXPECTED'

        for name in ('missing', 'duplicate', 'removed_key'):
            folder, source = case()
            path = source / 'archive_fills.csv'
            if name == 'missing':
                path.unlink()
            else:
                fields, fills = load(path)
                if name == 'duplicate':
                    fills.append(dict(fills[0]))
                else:
                    fills.pop()
                save(path, fields, fills)
            expected_status = 'STOP' if name == 'duplicate' else 'UNKNOWN'
            _, result, partial, _ = invoke(folder, source, expected_status)
            check((result['entitlements_known'], result['payments_known']) == (3, 3), name + ' first session retained')
            check(all(r['security_id'] == 'CUSIP.871829107' and Fraction(r['amount_usd']) == 0 for r in partial), name + ' invented later rights')
        checks['missing_duplicate_or_removed_fill_retains_safe_first_session'] = 'REJECTED_AS_EXPECTED'

        folder, source = case()
        path = source / 'archive_fills.csv'
        fields, fills = load(path)
        target = next(r for r in fills if r['model'] == 'B' and r['execution'] == '2020-02-03' and r['security_id'] == 'CUSIP.92343V104')
        target['archived_fill'] = '0'
        save(path, fields, fills)
        _, result, actual, _ = invoke(folder, source)
        check(indexed(actual) == expected and result['fill_keys_count'] == 67, 'explicit zero fill')
        fills.remove(target)
        save(path, fields, fills)
        count[0] += 1
        second = root / ('case' + str(count[0]))
        second.mkdir()
        _, result, _, _ = invoke(second, source, 'UNKNOWN')
        check(result['first_issue']['field'] == 'fill_composition', 'removed zero became missing')
        checks['explicit_zero_fill_differs_from_removed_key'] = 'PASS'

        folder, source = case()
        path = source / 'market' / '2019-12-31' / 'events.csv'
        fields, market = load(path)
        next(r for r in market if r['security_id'] == 'CUSIP.871829107')['per_share_usd'] = 'UNKNOWN'
        save(path, fields, market)
        _, result, partial, out = invoke(folder, source, 'UNKNOWN')
        check(len(partial) == 18 and result['first_issue']['field'] == 'per_share_usd', 'zero times unknown')
        _, diagnostics = load(out / 'rights_diagnostics.csv')
        affected = [r for r in diagnostics if r['security_id'] == 'CUSIP.871829107']
        check(len(affected) == 3 and all(r['held_shares'] == '0' and r['amount_usd'] == 'UNKNOWN' for r in affected), 'unknown rate was zeroed')
        checks['unknown_rate_with_zero_position'] = 'REJECTED_AS_EXPECTED'

        folder, source = case()
        path = source / 'archive_fills.csv'
        fields, fills = load(path)
        next(r for r in fills if r['model'] == 'H' and r['execution'] == '2020-01-02' and r['security_id'] == 'CUSIP.256677105')['archived_fill'] = 'UNKNOWN'
        save(path, fields, fills)
        _, result, partial, _ = invoke(folder, source, 'UNKNOWN')
        partial_map = indexed(partial)
        check(len(partial) == 22 and ('H', '2020-01-06', 'CUSIP.256677105', 'dividend_entitlement', '2020-01-06') not in partial_map, 'unknown fill dependent right')
        check(partial_map[('B', '2020-01-06', 'CUSIP.256677105', 'dividend_entitlement', '2020-01-06')] == Fraction('20.48'), 'unrelated book lost')
        checks['unknown_fill_preserves_other_books'] = 'PASS'

        folder, source = case()
        path = source / 'market' / '2019-12-31' / 'events.csv'
        fields, market = load(path)
        next(r for r in market if r['security_id'] == 'CUSIP.871829107')['date'] = '2020-01-04'
        save(path, fields, market)
        _, result, partial, _ = invoke(folder, source, 'STOP')
        check(result['first_issue']['field'] == 'date' and len(partial) == 18, 'weekend ex')
        checks['non_session_ex_is_stop'] = 'REJECTED_AS_EXPECTED'

        folder, source = case()
        path = source / 'market' / '2019-12-31' / 'events.csv'
        fields, market = load(path)
        next(r for r in market if r['security_id'] == 'CUSIP.92343V104')['date'] = '2020-01-02'
        save(path, fields, market)
        _, _, rows, _ = invoke(folder, source)
        mapped = indexed(rows)
        check(all(mapped[(m, '2020-01-02', 'CUSIP.92343V104', 'dividend_entitlement', '2020-01-02')] == 0 for m in ('H', 'B', 'M')), 'ex-day fill was included')
        checks['move_ex_to_trade_day'] = 'PASS'

        folder, source = case()
        path = source / 'market' / '2019-12-31' / 'events.csv'
        fields, market = load(path)
        dg = next(r for r in market if r['security_id'] == 'CUSIP.256677105')
        dg['scheduled_date'] = '2020-02-03'
        save(path, fields, market)
        second = source / 'market' / '2020-01-31' / 'events.csv'
        save(second, fields, [{'date': '2020-02-03', 'security_id': 'CUSIP.256677105', 'per_share_usd': '1/3', 'scheduled_date': '2020-02-03'}])
        _, result, rows, _ = invoke(folder, source)
        mapped = indexed(rows)
        for model in ('H', 'B', 'M'):
            check(mapped[(model, '2020-02-03', 'CUSIP.256677105', 'dividend_entitlement', '2020-02-03')] == Fraction(64, 3), 'sale on ex used')
            check(mapped[(model, '2020-02-03', 'CUSIP.256677105', 'dividend_payment', '2020-01-06')] == Fraction('20.48'), 'first origin lost')
            check(mapped[(model, '2020-02-03', 'CUSIP.256677105', 'dividend_payment', '2020-02-03')] == Fraction(64, 3), 'second origin lost')
        check(len(rows) == 30, 'two rights distinct')
        checks['sale_on_ex_two_origins_same_payment_exact_fraction'] = 'PASS'

        folder, source = case()
        path = source / 'market' / '2019-12-31' / 'events.csv'
        fields, market = load(path)
        next(r for r in market if r['security_id'] == 'CUSIP.256677105')['scheduled_date'] = '2020-01-18'
        save(path, fields, market)
        _, _, rows, _ = invoke(folder, source)
        mapped = indexed(rows)
        check(mapped[('H', '2020-01-18', 'CUSIP.256677105', 'dividend_payment', '2020-01-06')] == Fraction('20.48'), 'weekend scheduled date')
        checks['non_session_payment_stays_on_scheduled_date'] = 'PASS'

        folder, source = case()
        path = source / 'archive_fills.csv'
        fields, fills = load(path)
        for row in fills:
            row['fill_price_usd'] = 'UNKNOWN'
        save(path, fields, fills)
        (source / 'all_events.csv').write_text('poison reference\n')
        _, _, rows, _ = invoke(folder, source)
        check(indexed(rows) == expected, 'unneeded price or reference affected rights')
        checks['unused_prices_and_reference_do_not_affect_output'] = 'PASS'

        altered = root / 'altered.csv'
        fields, rows = load(full_out / 'events.csv')
        target = next(r for r in rows if Fraction(r['amount_usd']) > 0)
        target['amount_usd'] = str(Fraction(target['amount_usd']) + Fraction(1, 1000))
        save(altered, fields, rows)
        p = subprocess.run([sys.executable, '-I', '-B', str(COMPARE), str(altered), str(REFERENCE)], capture_output=True, text=True, timeout=30)
        check(p.returncode != 0 and json.loads(p.stderr)['field'] == 'amount_usd', 'reference substitution undetected')
        checks['separate_reference_substitution'] = 'REJECTED_AS_EXPECTED'

        module = runpy.run_path(str(RUN))
        original_write = Path.write_bytes
        def fail_write(path, payload):
            if path.name == 'rights_diagnostics.csv':
                raise OSError('synthetic write failure')
            return original_write(path, payload)
        failed_output = root / 'failed_write'
        try:
            with patch.object(Path, 'write_bytes', fail_write):
                module['write_outputs'](failed_output, full, [], [], {'status': 'PASS'})
        except module['Problem']:
            pass
        else:
            raise AssertionError('write failure accepted')
        check(not (failed_output / 'events.csv').exists(), 'incomplete accepted events left after I/O error')
        check(json.loads((failed_output / 'summary.json').read_text())['status'] == 'STOP', 'write error status')
        checks['output_io_failure_never_publishes_accepted_events'] = 'REJECTED_AS_EXPECTED'

    report = {'status': 'PASS', 'synthetic_input_cases': count[0], 'checks': checks}
    payload = (json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    target = HERE / 'negative_controls.json'
    if args.write:
        target.write_bytes(payload)
    else:
        check(target.read_bytes() == payload, 'negative control report differs')
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
