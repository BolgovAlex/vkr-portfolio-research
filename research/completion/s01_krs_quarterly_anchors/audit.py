"""Сверка номинальных отметок на всех квартальных сигналах S01."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from research.completion.s01_krs_holdings_anchors.audit import compare
from research.completion.s01_monthly_paths.audit import csv_text, frozen_rosters


HERE = Path(__file__).resolve().parent
QUARTER_MONTHS = {3, 6, 9, 12}


def audit(raw):
    root = HERE.parents[2]
    profiles = json.loads((HERE / 'sources.json').read_text())
    _, months, rosters = frozen_rosters(root)
    quarterly = {signal for signal in months if date.fromisoformat(signal).month in QUARTER_MONTHS}
    if len(quarterly) != 16 or set(profiles) != quarterly:
        raise ValueError('Перечень источников должен покрывать все 16 квартальных сигналов S01')
    admitted = sum(int(row['strict_execution_cash_paths']) > 0 for row in months.values())
    if admitted != 0:
        raise ValueError('Изменилась базовая редакция строгого допуска')

    calendar = root / 'research/completion/m06_settlement_extension/trade_dates.csv'
    with calendar.open(newline='') as stream:
        sessions = [row['trade_date'] for row in csv.DictReader(stream)]
    by_signal, by_issue, totals = [], [], Counter()
    for signal, profile in sorted(profiles.items()):
        if signal != max(day for day in sessions if day <= profile['holdings_as_of']):
            raise ValueError(f'Неверная торговая дата относительно среза KRS: {signal}')
        rows, record = compare(signal, rosters[signal], profile, raw / profile['pdf']['name'], raw / profile['cta']['name'])
        statuses = record['status_counts']
        totals.update(statuses)
        by_issue.extend({key: value for key, value in row.items() if key not in ('nasdaq_price_usd', 'nasdaq_check')}
                        for row in rows)
        by_signal.append({'signal': signal, 'holdings_as_of': profile['holdings_as_of'],
                          'custody_portfolio': profile['portfolio'], 'report_status': profile['status'],
                          'dated_issues': record['roster_size'], 'exact_prices': statuses.get('exact_price_match', 0),
                          'different_prices': statuses.get('different_prices', 0), 'cta_only': statuses.get('cta_only', 0),
                          'krs_only': statuses.get('krs_only', 0), 'missing_both': statuses.get('missing_both', 0),
                          'conflicting_krs_prices': statuses.get('conflicting_krs_prices', 0)})

    return {'signals_checked': len(by_signal), 'total_reserved_signals': len(months), 'issue_signal_rows': len(by_issue),
            'issues_by_observed_price_status': dict(sorted(totals.items())),
            'calendar_sha256': sha256(calendar.read_bytes()).hexdigest(),
            'strict_admitted_months': admitted, 'model_postings_added': 0}, by_signal, by_issue


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result, signals, issues = audit(args.raw)
    artifacts = {'result.json': json.dumps(result, ensure_ascii=False, indent=2) + '\n',
                 'by_signal.csv': csv_text(signals), 'by_issue.csv': csv_text(issues)}
    for name, content in artifacts.items():
        path = HERE / name
        data = content.encode()
        if args.check:
            if path.read_bytes() != data:
                raise SystemExit(f'Изменился результат {name}')
        else:
            path.write_bytes(data)
    print(json.dumps(result, ensure_ascii=False))
