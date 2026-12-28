"""Извлечь номинальные дневные отметки CTA в замороженном календаре М05."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date
from gzip import compress, decompress
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

from research.stages.s02.public_window_2026.november_preflight.price_probe import CTA_ALIASES
from tools.data_foundation.sources_cta_summary import parse_summary

from .nocp import expected_sessions, reference_universe


URL = 'https://ftp.nyse.com/cts_summary_files/'
EVENT_SYMBOLS = {'WAT', 'FDXF', 'MBGL', 'VYLR', 'SKYD.WSw', 'SKYD.WS'}


def day_marks(folder, day, symbols):
    name = f"CTA.Summary.EODSUM.{day.replace('-', '')}.csv"
    receipt_path = folder / f'{name}.json'
    if not receipt_path.exists():
        return {'date': day, 'status': 'not_attempted'}, []
    receipt = json.loads(receipt_path.read_bytes())
    if (receipt['day'], receipt['url']) != (day, URL + name):
        raise ValueError(f'Чужая квитанция CTA {day}')
    if not receipt.get('body_sha256'):
        return {'date': day, 'status': 'source_unavailable', 'capture_status': receipt.get('message')}, []
    body = decompress((folder / f'{name}.gz').read_bytes())
    if (len(body), sha256(body).hexdigest(), body.count(b'\n') - 3) != (
            receipt['file_bytes'], receipt['body_sha256'], receipt['messages']):
        raise ValueError(f'Исходный файл CTA отличается от квитанции {day}')
    if body.rstrip(b'\r\n').rsplit(b'\n',1)[-1] != f"total {receipt['messages']}".encode():
        raise ValueError(f'Не совпал итоговый счетчик CTA {day}')
    source = body.replace(b'\nFractionalConsolidatedEODSummary,', b'\nConsolidatedEODSummary,')
    source = source.replace(b'\nFractionalParticipantEODSummary,', b'\nParticipantEODSummary,')
    rows, _, _, schema = parse_summary(source, symbols, date.fromisoformat(day))
    reported = []
    counts = Counter()
    for row in rows:
        local, common = row['cta_primary_close_usd'], row['cta_consolidated_close_usd']
        if (common is not None and common <= 0) or (local is not None and local <= 0):
            raise ValueError(f"Неожиданная цена CTA {day} {row['source_symbol']}")
        if local is not None:
            counts['primary'] += 1
        elif common is not None:
            counts['consolidated_without_primary'] += 1
        else:
            continue
        reported.append({'date': day, 'symbol': row['source_symbol'], 'cta_primary_market': row['cta_primary_listing_market'],
                         'primary_open_usd': row['cta_primary_open_usd'], 'primary_close_usd': local,
                         'cta_consolidated_close_usd': common, 'primary_source_line': row['cta_primary_source_line'],
                         'consolidated_source_line': row['cta_consolidated_source_line'],
                         'primary_shares': row['cta_primary_volume'], 'primary_trans_time': row['cta_primary_time']})
    return {'date': day, 'status': 'verified', 'file': name, 'schema': schema, 'body_sha256': receipt['body_sha256'],
            'source_acquisition': receipt['acquisition'], 'source_archived_at_utc': receipt['archived_at_utc'],
            'source_last_modified': receipt.get('last_modified'), 'source_date_banner': receipt['date_banner'],
            'source_messages': receipt['messages'], 'primary': counts['primary'],
            'consolidated_without_primary': counts['consolidated_without_primary'],
            'neither_positive': len(symbols)-len(reported)}, reported


def audit(raw, november_plan):
    days = expected_sessions(raw / 'plan.json')
    candidates = reference_universe(november_plan)
    symbols = {CTA_ALIASES.get(ticker, ticker) for ticker in candidates} | EVENT_SYMBOLS
    daily, quotes = [], []
    counts = Counter()
    for day in days:
        receipt, marks = day_marks(raw, day, symbols)
        quotes.extend(marks)
        daily.append(receipt)
        counts[receipt['status']] += 1
    primary_markets = Counter(row['cta_primary_market'] for row in quotes if row['primary_close_usd'] is not None)
    return {'calendar_sessions': len(days), 'opening_mark_session': days[0], 'as_of_session': days[-1],
            'completed_transitions': len(days) - 1, 'target_transitions': 252,
            'target_symbols': sorted(symbols), 'target_symbol_count': len(symbols),
            'candidate_ticker_count_before_event_additions': len(candidates), 'status_counts': dict(sorted(counts.items())),
            'primary_rows': sum(primary_markets.values()), 'primary_rows_by_market': dict(sorted(primary_markets.items())),
            'consolidated_only_rows': sum(row.get('consolidated_without_primary', 0) for row in daily),
            'daily_source_observations': daily, 'point_in_time_cusip_proven': False,
            'annual_risk_evaluated': False, 'individual_order_outcomes': 0}, quotes


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--november-plan', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    report, quotes = audit(args.raw, args.november_plan)
    if not quotes:
        raise ValueError('Нет строк для сверки')
    table = StringIO(newline='')
    writer = csv.DictWriter(table, fieldnames=list(quotes[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(quotes)
    data = table.getvalue().encode()
    report['uncompressed_csv_sha256'] = sha256(data).hexdigest()
    files = {'cta_result.json': (json.dumps(report, indent=2) + '\n').encode(),
             'cta_marks.csv.gz': compress(data, compresslevel=6, mtime=0)}
    for name,value in files.items():
        path = args.out / name
        if args.check:
            if path.read_bytes() != value: raise ValueError(f'Отличается расчет {name}')
        else:
            path.write_bytes(value)
    print({k:report[k] for k in ('calendar_sessions','target_symbol_count','status_counts','primary_rows','consolidated_only_rows')})


if __name__ == '__main__':
    main()
