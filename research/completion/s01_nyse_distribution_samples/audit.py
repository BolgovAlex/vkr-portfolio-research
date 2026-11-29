"""Сверка денежных событий S01 с открытыми образцами корпоративных действий NYSE."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import datetime
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path

from research.completion.s01_48_source_admission import audit as source
from research.completion.s01_dividend_basis import audit as basis


HERE = Path(__file__).resolve().parent
BASE = ('https://ftp.nyse.com/Corporate%20Actions%20Data%20Samples/'
        'CORPORATE%20ACTIONS%20OF%20NYSE%20GROUP%20LISTINGS/')
FILES = (
    'EQY_US_NYSEGROUP_DISTRIBUTIONS_20240522_154500.txt',
    'EQY_US_NYSEGROUP_DISTRIBUTIONS_DELTA_20240522_154500.txt',
    'EQY_US_NYSEGROUP_DISTRIBUTIONS_EXDATE_20240522_230000.txt',
    'EQY_US_NYSEGROUP_DISTRIBUTIONS_SUMMARY_20240522_230000.txt',
    'EQY_US_NYSE-ARCA-MKT_REF_CORPACT_DAILY_20250102.txt',
    'EQY_US_NYSE-ARCA-MKT_REF_CORPACT_DAILY_20250103.txt',
    'EQY_US_NYSE-ARCA-MKT_REF_CORPACT_EXDATE_20250102.txt',
    'EQY_US_NYSE-ARCA-MKT_REF_CORPACT_EXDATE_20250103.txt',
)
FIELDS = ('id', 'venue', 'symbol', 'cusip', 'type', 'ex', 'record', 'pay', 'amount',
          'currency', 'cancelled', 'foreign', 'rate_type')
# Индексы полей из таблиц 1 двух спецификаций NYSE
POSITIONS = {
    43: (0, 1, 2, 3, 9, 13, 14, 15, 16, 23, 39, 8, 24),
    33: (0, 25, 1, 3, 13, 7, 11, 10, 14, 15, 21, 26, None),
}


def parse(body, columns):
    indices = POSITIONS[columns]
    for line, text in enumerate(body.decode('utf-8').splitlines(), 1):
        values = text.split('|')
        if len(values) != columns or not values[0].isdigit():
            raise ValueError(f'Неизвестный формат биржевой строки {line}')
        row = {field: values[index] if index is not None else ''
               for field, index in zip(FIELDS, indices, strict=True)}
        if row['cancelled'] not in ('N', 'Y', ''):
            raise ValueError(f'Неизвестный статус отмены в строке {line}')
        for field in ('ex', 'record', 'pay'):
            if row[field]:
                row[field] = datetime.strptime(row[field], '%m/%d/%Y').date().isoformat()
        yield line, row


def frozen_links():
    root = basis.ROOT
    _, months, rosters = source.panel.monthly_paths.frozen_rosters(root)
    schedules, _ = source.schedules_from_calendar(months)
    groups = source.groups_for_signals(root, months, rosters)
    _, assignments, _ = source.dated_assignments(root, rosters, schedules)
    return assignments, groups


def audit(raw):
    assignments, groups = frozen_links()
    receipts, eligible, linked_states = {}, defaultdict(list), defaultdict(set)
    for name in FILES:
        body = (raw / name).read_bytes()
        columns = 43 if 'NYSEGROUP_DISTRIBUTIONS' in name else 33
        rows = list(parse(body, columns))
        if not rows or len({r['id'] for _, r in rows}) != len(rows):
            raise ValueError(f'Пустая выгрузка или повтор ID внутри {name}')
        receipts[name] = {'url': BASE + name, 'bytes': len(body),
                          'sha256': sha256(body).hexdigest(), 'rows': len(rows),
                          'cancelled_rows': sum(r['cancelled'] == 'Y' for _, r in rows)}
        for line, row in rows:
            if row['venue'] != 'NYSE' or not row['ex']:
                continue
            issue = 'CUSIP.' + row['cusip']
            event = row['ex'], issue
            links = [signal for signal in groups
                     if (route := assignments.get((signal, row['ex']), {}).get(issue))
                     and route[0] == row['symbol'] and route[1] in (None, row['venue'])]
            if not links:
                continue
            amount = Fraction(row['amount']) if row['amount'] else None
            linked_states[event].add((row['id'], row['type'].upper(), row['cancelled'], row['currency'],
                                      row['foreign'], row['rate_type'], row['record'], row['pay'], amount))
            if (row['type'].upper() != 'CASH' or row['cancelled'] != 'N' or row['foreign'] == 'Y'
                    or row['rate_type'] == 'APPROXIMATE' or row['currency'] != 'USD'
                    or amount is None or amount <= 0 or not row['record'] or not row['pay']):
                continue
            if row['record'] > row['pay'] or row['ex'] > row['pay']:
                raise ValueError(f'Несогласованные даты в строке {line} файла {name}')
            eligible[event].append((name, line, row, links))

    baseline_path = basis.HERE / 'cash_terms.csv.gz'
    with gzip.open(baseline_path, 'rt', newline='') as stream:
        baseline = {(r['provider_ex_date'], r['security_id']): r for r in csv.DictReader(stream)}
    comparison = []
    for event, samples in sorted(eligible.items()):
        ex, issue = event
        versions = {(r['id'], r['symbol'], r['record'], r['pay'], Fraction(r['amount']))
                    for _, _, r, _ in samples}
        if len(versions) != 1 or len(linked_states[event]) != 1:
            raise ValueError(f'Нужно отдельно разрешить несколько событий или редакций {event}')
        action, symbol, record, pay, amount = versions.pop()
        original = baseline.get(event)
        if original is None:
            status = 'outside_baseline'
        elif original['record_date'] != record or original['scheduled_pay_date'] != pay:
            status = 'date_difference'
        elif Fraction(original['source_amount_in_event_basis_usd']) != amount:
            status = 'amount_difference'
        else:
            status = 'exact'
        signals = sorted({signal for _, _, _, links in samples for signal in links})
        comparison.append({
            'security_id': issue, 'symbol': symbol, 'ex_date': ex, 'record_date': record,
            'scheduled_pay_date': pay, 'exchange_amount_usd': basis.exact_amount(amount),
            'exchange_event_id': action, 'status': status, 'frozen_signals': ';'.join(signals),
            'pre_signal_matches': sum(issue in groups[signal]['pre_signal'] for signal in signals),
            'baseline_record_date': original['record_date'] if original else '',
            'baseline_scheduled_pay_date': original['scheduled_pay_date'] if original else '',
            'baseline_amount_usd': original['source_amount_in_event_basis_usd'] if original else '',
            'baseline_terms_source': original['terms_source'] if original else '',
            'file_rows': ';'.join(f'{name}:{line}' for name, line, _, _ in samples),
        })
    strict_path = source.panel.monthly_paths.HERE.parent / 'm06_reserved_release_review/by_month.csv'
    strict_rows = basis.csv_rows(strict_path)
    summary = {
        'cash_baseline_sha256': sha256(baseline_path.read_bytes()).hexdigest(),
        'strict_reference': {
            'sha256': sha256(strict_path.read_bytes()).hexdigest(), 'months': len(strict_rows),
            'months_with_any_strict_execution_cash_path': sum(
                int(r['strict_execution_cash_paths']) > 0 for r in strict_rows),
        },
        'files': receipts,
        'raw_rows': sum(r['rows'] for r in receipts.values()),
        'linked_issue_dates': len(linked_states),
        'eligible_cash_observations': sum(map(len, eligible.values())),
        'eligible_unique_issue_dates': len(eligible),
        'eligible_unique_with_pre_signal_match': sum(r['pre_signal_matches'] > 0 for r in comparison),
        'comparison': dict(sorted(Counter(r['status'] for r in comparison).items())),
    }
    return summary, comparison


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    summary, rows = audit(args.raw)
    result = HERE / 'evidence.json'
    comparison = HERE / 'comparison.csv'
    if args.check:
        with comparison.open(newline='') as stream:
            current = [{key: str(value) for key, value in row.items()} for row in rows]
            if list(csv.DictReader(stream)) != current:
                raise SystemExit('Биржевая сверка не совпала с сохраненными строками')
        if json.loads(result.read_text()) != summary:
            raise SystemExit('Квитанция биржевой сверки не совпала')
    else:
        result.write_text(json.dumps(summary, indent=2) + '\n')
        with comparison.open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)
    print(json.dumps({k: v for k, v in summary.items() if k != 'files'}))


if __name__ == '__main__':
    main()
