"""Сопоставить наблюдения CTA и Historical NOCP по тикеру и дате."""

from argparse import ArgumentParser
import csv
from decimal import Decimal
from gzip import open as gzip_open
from hashlib import file_digest
from io import StringIO
import json
from pathlib import Path

from research.stages.s02.public_window_2026.november_preflight.price_probe import CTA_ALIASES


NOCP_SHA256 = '3877b65ca3c8d251525bc02a21da3791c807e9ac0be81b29112d72dda4fbb00f'


def compare(cta_dir, nasdaq_path):
    report = json.loads((cta_dir / 'cta_result.json').read_bytes())
    if report['status_counts'] != {'verified': report['calendar_sessions']} or report['as_of_session'] != '2026-12-01':
        raise ValueError('Нужны все сводки CTA проверяемого отрезка')
    days = {row['date'] for row in report['daily_source_observations'] if row['date'] <= '2026-11-30'}
    universe = set(report['target_symbols'])
    panel, overlap = {}, []
    with gzip_open(cta_dir / 'cta_marks.csv.gz', 'rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != report['uncompressed_csv_sha256']:
            raise ValueError('Изменилась локальная таблица CTA')
    with gzip_open(cta_dir / 'cta_marks.csv.gz', 'rt', newline='') as stream:
        for row in csv.DictReader(stream):
            if row['date'] in days and row['primary_close_usd']:
                key = (row['date'], row['symbol'])
                if key in panel or row['symbol'] not in universe:
                    raise ValueError(f'Некорректный ключ CTA {key}')
                panel[key] = row
    observed = set()
    known_conflicts = set()
    with nasdaq_path.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != NOCP_SHA256:
            raise ValueError('Изменился исходный снимок NOCP')
    with nasdaq_path.open(newline='') as stream:
        for row in csv.DictReader(stream):
            key = row['session'], CTA_ALIASES.get(row['ticker'], row['ticker'])
            if key in observed or key[0] not in days or key[1] not in universe:
                raise ValueError(f'Некорректный ключ NOCP {key}')
            observed.add(key)
            if row['listing_check'] == 'before_documented_nasdaq_listing':
                known_conflicts.add(key)
            if key in panel:
                official = panel[key]
                cta_amount = Decimal(official['primary_close_usd'])
                nocp_amount = Decimal(row['returned_close_usd'])
                overlap.append({'date': key[0], 'symbol': key[1], 'cta_primary_market': official['cta_primary_market'],
                                'cta_source_line': official['primary_source_line'], 'cta_close_usd': str(cta_amount),
                                'nocp_returned_usd': str(nocp_amount), 'nocp_minus_cta_usd': str(nocp_amount - cta_amount),
                                'listing_check': row['listing_check']})
    exact = sum(Decimal(row['nocp_minus_cta_usd']) == 0 for row in overlap)
    cells = len(days) * len(universe)
    return {'first_session': min(days), 'last_session': max(days), 'calendar_mark_dates': len(days),
            'target_symbols': len(universe), 'possible_symbol_dates': cells, 'cta_primary_marks': len(panel),
            'nocp_reported_prices': len(observed), 'both_sources': len(overlap), 'exact_price_matches': exact,
            'different_prices': len(overlap) - exact, 'cta_only': len(panel.keys() - observed),
            'nocp_only': len(observed - panel.keys()), 'neither_source': cells - len(panel.keys() | observed),
            'published_before_documented_nasdaq_listing': len(known_conflicts),
            'historical_primary_identity_proven_for_whole_panel': False, 'individual_order_outcomes': 0,
            'annual_risk_evaluated': False}, sorted(overlap, key=lambda row: (row['date'], row['symbol']))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--cta', type=Path, required=True)
    parser.add_argument('--nasdaq', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    report, overlap = compare(args.cta, args.nasdaq)
    table = StringIO(newline='')
    writer = csv.DictWriter(table, fieldnames=list(overlap[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(overlap)
    files = {'overlap.json': json.dumps(report, indent=2) + '\n', 'overlap.csv': table.getvalue()}
    for name, value in files.items():
        path = args.out / name
        if args.check:
            if path.read_bytes() != value.encode():
                raise ValueError(f'Изменилась сверка {name}')
        else:
            path.write_bytes(value.encode())
    print(report)


if __name__ == '__main__':
    main()
