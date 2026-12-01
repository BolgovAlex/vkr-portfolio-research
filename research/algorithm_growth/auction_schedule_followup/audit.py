"""Сверить новые ответы NYSE на плановых датах М05 после ограничения доступа."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import datetime
from decimal import Decimal
from io import StringIO
from itertools import zip_longest
import json
from pathlib import Path

from research.algorithm_growth.auction_schedule_evidence import audit as previous


HERE = Path(__file__).resolve().parent
BATCH = 'receipts.jsonl'
DAYS = ('2026-10-01', '2026-11-02')


def load_plan(manifest):
    frozen_rows = previous.HERE / 'by_issue.csv'
    previous.verify_file(frozen_rows, manifest['previous_by_issue'])
    with frozen_rows.open() as stream:
        rows = [row for row in csv.DictReader(stream) if row['day'] in DAYS and row['nyse_query_ticker']]
    found = {(row['day'], row['nyse_query_ticker'], row['cusip']): row for row in rows}
    groups = [sorted(key for key in found if key[0] == day) for day in DAYS]
    if list(map(len, groups)) != [289, 288] or len(rows) != len(found):
        raise ValueError('Изменились опубликованные составы дат исполнения')
    order = [key for group in zip_longest(*groups) for key in group if key is not None]
    return found, order


def audit(raw):
    manifest = json.loads((HERE / 'sources.json').read_bytes())
    previous.verify_file(raw / BATCH, manifest['capture_receipt'])
    found, order = load_plan(manifest)
    receipts = [json.loads(line) for line in (raw / BATCH).read_text().splitlines()]
    keys = [(row['day'], row['ticker'], row['cusip']) for row in receipts]
    if not keys or keys != order[:len(keys)]:
        raise ValueError('Изменились состав или порядок запросов NYSE')
    wait_end = datetime.fromisoformat(manifest['not_before_utc'])
    last = wait_end
    output = []
    statistics = {day: Counter({'planned': sum(key[0] == day for key in order)}) for day in DAYS}
    raw_files = {file.name for file in raw.glob('*.json')}
    for key, receipt in zip(keys, receipts, strict=True):
        day, ticker, issue = key
        attempt = datetime.fromisoformat(receipt['requested_at_utc'])
        if receipt['url'] != previous.nyse_url(ticker, day) or attempt < last:
            raise ValueError(f'Некорректная попытка запроса NYSE {day} {ticker}')
        last = attempt
        stats = statistics[day]
        stats['attempted'] += 1
        source = found[key]
        cta = Decimal(source['cta_primary_close_usd'])
        archived_ibm = source['nyse_source_scope'] == 'separate'
        chart = None
        if 'error' in receipt:
            if receipt is not receipts[-1] or 'filename' in receipt:
                raise ValueError('После ошибки серии NYSE зафиксирована новая попытка')
            status = f"http_{receipt['http_status']}" if 'http_status' in receipt else 'source_unavailable'
        else:
            name = f'{day}_{issue}.json'
            if receipt['http_status'] != 200 or receipt['filename'] != name:
                raise ValueError(f'Чужая квитанция NYSE {day} {ticker}')
            raw_files.remove(name)
            chart = previous.nyse_chart(raw / name, receipt, day)
            status = 'positive' if chart else 'empty'
        stats[status] += 1
        price = chart['price'] if chart else None
        volume = chart['quantity'] if chart else None
        match = price == cta if chart else None
        comparison = None
        if archived_ibm and chart:
            comparison = price == Decimal(source['nyse_auction_close_usd']) and volume == int(source['nyse_auction_shares'])
            stats['earlier_control_compared'] += 1
            stats['earlier_control_unchanged'] += comparison is True
        if chart:
            stats['nyse_price_equals_cta'] += match is True
            stats['nyse_price_differs_from_cta'] += match is False
            stats['both_venues_positive'] += int(source['nasdaq_closing_cross_shares'] or 0) > 0
        output.append({'day': day, 'ticker': ticker, 'cusip': issue, 'requested_at_utc': receipt['requested_at_utc'],
                       'nyse_status': status, 'nyse_auction_shares': volume, 'nyse_auction_close_usd': price,
                       'cta_primary_close_usd': str(cta), 'cta_primary_close_line': source['cta_primary_close_line'],
                       'nyse_price_equals_cta': match, 'matches_earlier_control': comparison,
                       'nasdaq_crossstats_shares': source['nasdaq_closing_cross_shares']})
    if raw_files:
        raise ValueError('Есть исходный ответ NYSE без проверенной квитанции')
    for stats in statistics.values():
        stats['unattempted'] = stats['planned'] - stats['attempted']
    last_receipt = receipts[-1]
    if len(receipts) == len(order) and 'error' not in last_receipt:
        capture_status = 'completed_plan'
    elif 'error' in last_receipt:
        capture_status = 'stopped_on_source_error'
    else:
        capture_status = 'incomplete_snapshot'
    return {'sessions': {day: dict(statistics[day]) for day in DAYS}, 'ordered_requests': len(output),
            'capture_status': capture_status,
            'last_request_status': output[-1]['nyse_status'], 'retry_after': last_receipt.get('retry_after'),
            'new_actual_order_outcomes': 0, 'annual_risk_evaluated': False}, output


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result, output = audit(args.raw)
    table = StringIO(newline='')
    writer = csv.DictWriter(table, fieldnames=list(output[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(output)
    files = {'result.json': json.dumps(result, indent=2, ensure_ascii=False) + '\n', 'by_issue.csv': table.getvalue()}
    for name, value in files.items():
        path = HERE / name
        data = value.encode()
        if args.check:
            if path.read_bytes() != data:
                raise ValueError(f'Изменился результат {name}')
        else:
            path.write_bytes(data)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
