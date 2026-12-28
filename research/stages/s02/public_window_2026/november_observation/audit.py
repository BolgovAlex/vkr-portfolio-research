"""Повторить позднюю сверку ноябрьского сигнала по сохраненным источникам."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from gzip import open as gzip_open
from hashlib import file_digest
from io import StringIO
import json
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from research.completion.s01_oct23_fund_prices.audit import fund_prices
from research.stages.s02.public_window_2026.november_preflight.price_probe import CTA_ALIASES
from tools.data_foundation.sources_cta_summary import parse_summary


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
SIGNAL = datetime.fromisoformat('2026-11-30T23:00:00+00:00')
DAY = SIGNAL.date()
LATE = '2026-12-01'
OHLCV = ['open', 'high', 'low', 'close', 'volume', 'adj_close']
CENT = Decimal('0.01')
HALF_CENT = Decimal('0.005')
CTA = 'CTA.Summary.EODSUM.20261130.csv'


def verify_file(path, receipt):
    with path.open('rb') as stream:
        digest = file_digest(stream, 'sha256').hexdigest()
    if (path.stat().st_size, digest) != (receipt['bytes'], receipt['sha256']):
        raise ValueError(f'Отличается исходный файл {path.name}')


def fixed_plan(raw, manifest):
    plan = json.loads((raw / 'plan.json').read_bytes())
    receipts = [json.loads(line) for line in (raw / 'receipts.jsonl').read_text().splitlines()]
    if (len(plan), len(set(plan.values()))) != (447, 447):
        raise ValueError('Изменился закрепленный состав')
    if [(row['cusip'], row['ticker']) for row in receipts] != sorted(plan.items())[:len(receipts)]:
        raise ValueError('Изменилась последовательность запросов до сигнала')
    if any(row['status'] != 'source_unavailable' or 'sha256' in row for row in receipts):
        raise ValueError('Другой результат сбора до сигнала')
    root = HERE.parent / 'november_preflight'
    with gzip_open(root / 'anchor_probe.json.gz', 'rt') as stream:
        anchors = json.load(stream)
    split = json.loads((root / 'spinoff_probe.json').read_bytes())
    fixed = {issue: row['ticker'] for issue, row in anchors['records'].items()
             if row['status'].startswith('nominal_anchor_agreement')}
    fixed.update({row['cusip']: ticker for ticker, row in split['issues'].items()
                  if row['max_absolute_relative_error'] <= split['stated_relative_tolerance']})
    if fixed != plan:
        raise ValueError('План отличается от состава, закрепленного до сигнала')
    fundamentals = ROOT / 'research/stages/s03/public_window_2026/fundamentals.json.gz'
    verify_file(fundamentals, manifest['fundamentals'])
    with gzip_open(fundamentals, 'rt') as stream:
        values = json.load(stream)['rows']
    return plan, {issue for issue, row in values.items() if row['nominal_cfo_assets'] is not None}, len(receipts)


def late_paths(path, plan):
    days = xcals.get_calendar('XNYS').sessions_in_range('2025-11-01', DAY)[-253:]
    quotes = pd.read_parquet(path, columns=['date', 'ticker', 'source', *OHLCV],
                             filters=[('date', '>=', days[0]), ('date', '<=', days[-1]),
                                      ('ticker', 'in', sorted(plan.values()))])
    if quotes.duplicated(['date', 'ticker']).any() or not quotes.source.eq('yahoo').all():
        raise ValueError('Изменились ключи или происхождение баров')
    full, closes = set(), {}
    for ticker, rows in quotes.sort_values('date').groupby('ticker'):
        if rows.date.iloc[-1] == days[-1] and np.isfinite(rows.close.iloc[-1]) and rows.close.iloc[-1] > 0:
            closes[ticker] = Decimal(str(rows.close.iloc[-1]))
        if len(rows) == len(days) and (rows.date.array == days).all():
            values = rows[OHLCV]
            if (np.isfinite(values).all().all() and values.gt(0).all().all()
                    and rows.low.le(rows[['open', 'close']].min(axis=1)).all()
                    and rows.high.ge(rows[['open', 'close']].max(axis=1)).all()):
                full.add(ticker)
    return full, closes, len(quotes)


def official_prices(raw, plan, manifest):
    report = (raw / CTA).read_bytes()
    header = report.split(b'\n', 1)[0].decode('ascii').strip()
    if header != manifest['raw_files'][CTA]['report_header']:
        raise ValueError('Изменился заголовок даты CTA')
    normalized = report.replace(b'\nFractionalConsolidatedEODSummary,', b'\nConsolidatedEODSummary,')
    normalized = normalized.replace(b'\nFractionalParticipantEODSummary,', b'\nParticipantEODSummary,')
    by_cta = {CTA_ALIASES.get(ticker, ticker): ticker for ticker in plan.values()}
    if len(by_cta) != len(plan):
        raise ValueError('Неоднозначный датированный тикер CTA')
    rows, _, _, schema = parse_summary(normalized, set(by_cta), DAY)
    prices = {by_cta[row['source_symbol']]: ('CTA', Decimal(str(row['cta_primary_close_usd'])))
              for row in rows if row['cta_primary_close_usd'] is not None
              and Decimal(row['cta_primary_volume']) > 0}
    for ticker in ('HLT', 'IBKR'):
        name = f'nasdaq_nocp_{ticker}.json'
        if manifest['raw_files'][name]['url'] != f'https://api.nasdaq.com/api/company/{ticker}/historical-nocp?timeframe=y1':
            raise ValueError(f'Не совпадает источник NOCP {ticker}')
        data = json.loads((raw / name).read_bytes())['data']
        marks = [row['price'] for row in data['nocp']['nocpTable'] if row['date'] == '11/30/2026']
        if len(marks) != 1 or ticker in prices or data['headers']['price'] != 'Nasdaq Closing Price':
            raise ValueError(f'Неоднозначный официальный источник {ticker}')
        prices[ticker] = ('Nasdaq NOCP', Decimal(marks[0].removeprefix('$').replace(',', '')))
    return prices, schema


def next_cash_terms(raw):
    with (HERE / 'dividend_terms.csv').open(newline='') as stream:
        records = list(csv.DictReader(stream))
    terms = {}
    for row in records:
        if (row['ticker'] in terms or row['date'] != LATE or row['date_kind'] not in {'record', 'ex', 'record_and_ex'} or
                not row['source'].startswith('https://')):
            raise ValueError('Неоднозначные условия выплат')
        terms[row['ticker']] = row
    venue = json.loads((raw / f'nasdaq_dividends_{LATE}.json').read_bytes(), parse_float=Decimal)
    for symbol in ('HLT', 'IBKR'):
        values = [row['dividend_Rate'] for row in venue['data']['calendar']['rows']
                  if row['symbol'] == symbol and row['dividend_Ex_Date'] == '12/01/2026']
        if values != [Decimal(terms[symbol]['amount_usd'])]:
            raise ValueError(f'Отличаются условия из календаря Nasdaq {symbol}')
    return terms


def audit(raw):
    manifest = json.loads((HERE / 'sources.json').read_bytes())
    for name, receipt in manifest['raw_files'].items():
        verify_file(raw / name, receipt)
        if receipt.get('captured_at_utc') and datetime.fromisoformat(receipt['captured_at_utc']) <= SIGNAL:
            raise ValueError(f'В позднем сравнении найдено другое время сбора {name}')
    cta_receipt = manifest['raw_files'][CTA]
    archive_receipt = manifest['raw_files']['prices.parquet']
    release = json.loads((raw / 'release.json').read_bytes())
    asset = [record for record in release['assets'] if record['id'] == archive_receipt['id']]
    if len(asset) != 1 or any(asset[0][field] != archive_receipt[field] for field in
                              ('name', 'size', 'digest', 'updated_at', 'browser_download_url')):
        raise ValueError('Файл поставщика не связан с сохраненной версией выпуска')
    if archive_receipt['digest'] != f"sha256:{archive_receipt['sha256']}":
        raise ValueError('Не совпал отпечаток актива выпуска')
    if (parsedate_to_datetime(cta_receipt['last_modified']) <= SIGNAL
            or datetime.fromisoformat(archive_receipt['updated_at']) <= SIGNAL):
        raise ValueError('Изменилась версия поздних источников')
    plan, cfo, attempts = fixed_plan(raw, manifest)
    full, vendor, bars = late_paths(raw / 'prices.parquet', plan)
    official, schema = official_prices(raw, plan, manifest)
    fund = {}
    for ticker in ('IVV', 'IWB'):
        name = f'{ticker}_{DAY}.json'
        fund[ticker] = fund_prices(raw / name, manifest['raw_files'][name],
                                   {f'CUSIP.{issue}': symbol for issue, symbol in plan.items()})

    terms, cases, rows = next_cash_terms(raw), [], []
    counters = Counter()
    for issue, ticker in sorted(plan.items()):
        ivv, iwb = (fund[symbol].get(f'CUSIP.{issue}') for symbol in ('IVV', 'IWB'))
        venue, close = official.get(ticker, ('', None))
        value = vendor.get(ticker)
        counters['official_close_with_cfo_and_full_vendor_path'] += issue in cfo and ticker in full and close is not None
        counters['official_matches_vendor_within_cent'] += close is not None and value is not None and abs(close - value) <= CENT
        counters['both_fund_marks_equal'] += ivv is not None and ivv == iwb
        counters['official_compared_with_any_fund'] += close is not None and (ivv is not None or iwb is not None)
        counters['official_compared_with_equal_fund_pair'] += close is not None and ivv is not None and ivv == iwb
        differences = {symbol: str(close - price) for symbol, price in (('IVV', ivv), ('IWB', iwb))
                       if close is not None and price is not None and abs(close - price) > CENT}
        if differences:
            counters['equal_fund_pair_differs_from_official'] += ivv is not None and ivv == iwb
            known = terms.get(ticker, {})
            cash = Decimal(known['amount_usd']) if known.get('amount_usd') else None
            errors = {abs(Decimal(difference) - cash) for difference in differences.values()} if cash else set()
            status = ('exact_amount' if errors == {Decimal(0)} else
                      'within_half_cent' if errors and max(errors) <= HALF_CENT else 'unresolved')
            cases.append({'cusip': issue, 'ticker': ticker, 'official_source': venue,
                          'official_close_usd': str(close), 'official_minus_fund_usd': differences,
                          'published_dividend_check': status, 'dividend_date_kind': known.get('date_kind'),
                          'published_dividend_usd': known.get('amount_usd') or None})
        rows.append({'cusip': issue, 'ticker': ticker, 'has_preflight_cfo': issue in cfo,
                     'late_vendor_253_bars': ticker in full, 'late_vendor_close_usd': value,
                     'official_source': venue, 'official_close_usd': close, 'ivv_price_usd': ivv, 'iwb_price_usd': iwb})
    if set(terms) != {case['ticker'] for case in cases}:
        raise ValueError('Список проверенных дивидендов отличается от списка расхождений')
    result = {'signal_utc': SIGNAL.isoformat(), 'planned_issues': len(plan), 'planned_with_cfo': len(plan.keys() & cfo),
              'pre_signal_attempts_without_quote': attempts, 'pre_signal_vendor_paths': 0,
              'late_vendor_bars': bars, 'late_vendor_full_paths': len(full),
              'late_vendor_full_paths_with_cfo': sum(issue in cfo and ticker in full for issue, ticker in plan.items()),
              'official_close_counts': dict(Counter(venue for venue, _ in official.values())), 'cta_schema': schema,
              'late_fund_marks': {ticker: len(values) for ticker, values in fund.items()}, **counters,
              'fund_difference_counts': dict(Counter(case['published_dividend_check'] for case in cases)),
              'fund_differences': cases, 'signal_evaluated': False, 'reserved_months_newly_admitted': 0}
    return result, rows


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--raw', type=Path, required=True)
    cli.add_argument('--check', action='store_true')
    args = cli.parse_args()
    result, rows = audit(args.raw)
    output = StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    files = {'result.json': json.dumps(result, indent=2, ensure_ascii=False) + '\n', 'by_issue.csv': output.getvalue()}
    for name, data in files.items():
        path = HERE / name
        if args.check:
            if path.read_bytes() != data.encode():
                raise ValueError(f'Изменился итог {name}')
        else:
            path.write_bytes(data.encode())
    print(json.dumps({key: value for key, value in result.items() if key != 'fund_differences'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
