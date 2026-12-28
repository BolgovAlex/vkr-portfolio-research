"""Проверить Nasdaq Historical как отдельный источник дневных баров S02."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date, datetime
from io import StringIO
import json
from pathlib import Path
from urllib.parse import quote

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from research.stages.s02.public_window_2026.november_observation.audit import SIGNAL, DAY, fixed_plan, verify_file
from research.stages.s02.public_window_2026.november_preflight.spinoff_probe import EVENTS
from tools.data_foundation.sources_cta_summary import parse_summary


HERE = Path(__file__).resolve().parent
REFERENCE = HERE.parent / 'november_observation/sources.json'
REFERENCE_ROWS = REFERENCE.with_name('by_issue.csv')
URL = 'https://api.nasdaq.com/api/quote/{ticker}/historical?assetclass=stocks&fromdate=2025-11-26&todate=2026-11-30&limit=260'
PRICE_FIELDS = ('open', 'high', 'low', 'close')
OHLCV_FIELDS = (*PRICE_FIELDS, 'volume')
ALIASES = {'084670702': 'BRK.B', '115637209': 'BF.B'}
ACTION_DATES = {symbol: ex_date for symbol, (_, ex_date, _) in EVENTS.items()} | {
    'CTVA': '2026-10-01', 'SKYD': '2026-10-14',
}
SKYD_CTA = 'CTA.Summary.EODSUM.20261013.csv'


def decode(path, receipt, days):
    verify_file(path, receipt)
    if datetime.fromisoformat(receipt['captured_at_utc']) <= SIGNAL:
        raise ValueError(f'Ответ относится к другой фазе расчета {path.name}')
    report = json.loads(path.read_bytes())
    if report['status']['rCode'] != 200:
        return 'source_reported_error', None
    data = report['data']
    if not data or not (data.get('tradesTable') or {}).get('rows'):
        return 'empty_history', None
    expected_symbol = receipt.get('provider_symbol', receipt['ticker'])
    if data['symbol'].replace('/', '.') != expected_symbol:
        return 'different_symbol', None
    candles = data['tradesTable']['rows']
    if data['totalRecords'] != len(candles):
        return 'incomplete_page', None
    frame = pd.DataFrame(candles)
    dates = pd.to_datetime(frame.date, format='%m/%d/%Y')
    if not dates.is_unique or not dates.is_monotonic_decreasing:
        return 'bad_date_order', None
    frame = frame.set_index(dates).sort_index()
    if len(frame) != len(days) or not (frame.index == days).all():
        return 'incomplete_calendar', None
    for field in OHLCV_FIELDS:
        frame[field] = pd.to_numeric(frame[field].str.replace(r'[$,]', '', regex=True), errors='coerce')
    values = frame[list(OHLCV_FIELDS)]
    if (not np.isfinite(values).all().all() or not values.gt(0).all().all()
            or not frame.low.le(frame[['open', 'close']].min(axis=1)).all()
            or not frame.high.ge(frame[['open', 'close']].max(axis=1)).all()):
        return 'invalid_candle', None
    return 'full_253', values


def compare(frame, prior):
    if len(prior) != len(frame) or not (prior.index == frame.index).all():
        raise ValueError('Календари сравниваемых источников различаются')
    close_diff = (frame.close - prior.close).abs()
    scale = close_diff / prior.close
    return {'closing_bars_within_cent': int(close_diff.le(0.01).sum()),
            'closing_bars_over_half_pct': int(scale.gt(0.005).sum()),
            'last_close_within_cent': bool(close_diff.iloc[-1] <= 0.01),
            'max_relative_close_difference': float(scale.max())}


def scale_case(frame, prior, ticker):
    day = pd.Timestamp(ACTION_DATES[ticker])
    ratio = frame.close / prior.close
    before = ratio.loc[ratio.index < day]
    after = ratio.loc[ratio.index >= day]
    previous = before.index[-1]
    return {'event_effective_date': str(day.date()), 'last_session_before_event': str(previous.date()),
            'nasdaq_close_before_event': float(frame.close.loc[previous]),
            'yahoo_close_before_event': float(prior.close.loc[previous]),
            'nasdaq_to_yahoo_ratio_before_range': [float(before.min()), float(before.max())],
            'nasdaq_to_yahoo_ratio_after_range': [float(after.min()), float(after.max())],
            'nasdaq_last_over_first_minus_one': float(frame.close.iloc[-1] / frame.close.iloc[0] - 1),
            'yahoo_last_over_first_minus_one': float(prior.close.iloc[-1] / prior.close.iloc[0] - 1)}


def skyd_primary_mark(raw, manifest):
    path = raw / SKYD_CTA
    verify_file(path, manifest['skyd_cta'])
    payload = path.read_bytes()
    header = payload.split(b'\n', 1)[0].decode('ascii').strip()
    if header != manifest['skyd_cta']['header']:
        raise ValueError('Изменился заголовок CTA за 13.10.2026')
    normalized = payload.replace(b'\nFractionalConsolidatedEODSummary,', b'\nConsolidatedEODSummary,')
    normalized = normalized.replace(b'\nFractionalParticipantEODSummary,', b'\nParticipantEODSummary,')
    rows, _, _, _ = parse_summary(normalized, {'SKYD'}, date(2026, 10, 13))
    mark, = rows
    if mark['cta_primary_listing_market'] != 'NYSE' or mark['cta_primary_close_usd'] is None:
        raise ValueError('Нет основной цены NYSE для SKYD')
    return {'close_usd': mark['cta_primary_close_usd'], 'source_line': mark['cta_primary_source_line']}


def audit(raw, reference):
    source_bytes = (HERE / 'sources.json').read_bytes()
    manifest = json.loads(source_bytes)
    verify_file(raw / 'receipts.jsonl', manifest['receipts'])
    verify_file(raw / 'capture.py', manifest['capture_code'])
    verify_file(raw / 'amd_early.json', manifest['amd_early'])
    early = json.loads((raw / 'amd_early.json').read_bytes())
    if early['status']['rCode'] != 200 or early['data']['totalRecords'] != 0:
        raise ValueError('Изменился ответ по раннему окну AMD')
    verify_file(REFERENCE_ROWS, manifest['official_reference_rows'])
    old = json.loads(REFERENCE.read_bytes())
    for name in ('plan.json', 'receipts.jsonl', 'prices.parquet'):
        verify_file(reference / name, old['raw_files'][name])
    plan, cfo, _ = fixed_plan(reference, old)
    receipts = [json.loads(line) for line in (raw / 'receipts.jsonl').read_text().splitlines()]
    ids = {row['cusip'] for row in receipts}
    if len(ids) != len(receipts) or len(ids) > len(plan):
        raise ValueError('Повторная или лишняя запись в журнале')
    source_copy = raw / 'source_receipts.json'
    if source_copy.exists() and source_copy.read_bytes() != source_bytes:
        raise ValueError('Квитанции из комплекта отличаются от зафиксированной версии')
    expected_names = {f"{r['cusip']}.json" for r in receipts if 'sha256' in r}
    if {p.name for p in raw.glob('*.json')} - {'amd_early.json', source_copy.name} != expected_names:
        raise ValueError('Физические ответы не совпадают с журналом')
    verify_file(raw / 'aliases/receipts.jsonl', manifest['alias_receipts'])
    aliases = [json.loads(line) for line in (raw / 'aliases/receipts.jsonl').read_text().splitlines()]
    if len(aliases) != len(ALIASES) or {r['cusip']: r['provider_symbol'] for r in aliases} != ALIASES:
        raise ValueError('Изменился список альтернативных обозначений')
    aliases = {r['cusip']: r for r in aliases}
    days = xcals.get_calendar('XNYS').sessions_in_range('2025-11-01', DAY)[-253:]
    prior = pd.read_parquet(reference / 'prices.parquet', columns=['date', 'ticker', 'close'],
                            filters=[('date', '>=', days[0]), ('date', '<=', days[-1]),
                                     ('ticker', 'in', sorted(plan.values()))])
    if prior.duplicated(['date', 'ticker']).any():
        raise ValueError('Дублирование цен прежнего источника')
    prior = {ticker: values.set_index('date').sort_index() for ticker, values in prior.groupby('ticker')}
    with REFERENCE_ROWS.open(newline='') as stream:
        primary = {row['cusip']: row for row in csv.DictReader(stream)}
    if {issue: row['ticker'] for issue, row in primary.items()} != plan:
        raise ValueError('Официальные закрытия относятся к другому составу')
    statuses, rows, capture_times, changes = Counter(), [], [], {}
    for row in receipts:
        issue, ticker = row['cusip'], row['ticker']
        if plan.get(issue) != ticker or row['url'] != URL.format(ticker=quote(ticker, safe='')):
            raise ValueError(f'Незакрепленный запрос {issue}')
        result = {'cusip': issue, 'ticker': ticker, 'cfo': issue in cfo, 'status': 'unavailable'}
        if 'sha256' in row:
            capture_times.append(row['captured_at_utc'])
            status, frame = decode(raw / f'{issue}.json', row, days)
            if issue in aliases:
                alias = aliases[issue]
                if (frame is not None or alias['ticker'] != ticker
                        or alias['url'] != URL.format(ticker=quote(alias['provider_symbol'], safe=''))):
                    raise ValueError(f'Некорректная дополнительная сверка тикера {issue}')
                result['initial_status'] = status
                capture_times.append(alias['captured_at_utc'])
                status, frame = decode(raw / f'aliases/{issue}.json', alias, days)
            result['status'] = status
            if frame is not None:
                result.update(compare(frame, prior[ticker]))
                if ticker in ACTION_DATES:
                    changes[ticker] = scale_case(frame, prior[ticker], ticker)
                close = primary[issue]['official_close_usd']
                if close:
                    result['last_official_source'] = primary[issue]['official_source']
                    result['last_official_close_within_cent'] = bool(abs(frame.close.iloc[-1] - float(close)) <= 0.01)
        statuses[result['status']] += 1
        rows.append(result)
    full = [row for row in rows if row['status'] == 'full_253']
    if set(changes) != {row['ticker'] for row in full if row['closing_bars_over_half_pct']}:
        raise ValueError('Изменился список выпусков с расхождением масштаба')
    output = {'fixed_issues': len(plan), 'responses_attempted': len(rows), 'status_counts': dict(sorted(statuses.items())),
              'alias_requests': len(aliases),
              'captured_first': min(capture_times, default=None), 'captured_last': max(capture_times, default=None),
              'complete_paths_with_cfo': sum(row['cfo'] for row in full),
              'compared_daily_closes': len(full) * len(days),
              'closing_bars_within_cent': sum(r['closing_bars_within_cent'] for r in full),
              'closing_bars_over_half_pct': sum(r['closing_bars_over_half_pct'] for r in full),
              'last_close_within_cent_paths': sum(r['last_close_within_cent'] for r in full),
              'last_official_comparisons': sum('last_official_source' in r for r in full),
              'last_official_close_within_cent': sum(r.get('last_official_close_within_cent', False) for r in full),
              'paths_with_any_close_over_half_pct': sum(r['closing_bars_over_half_pct'] > 0 for r in full),
              'scale_cases': changes, 'skyd_cta_before_warrant_ex_date': skyd_primary_mark(raw, manifest),
              'amd_1991_1992_daily_rows': early['data']['totalRecords'],
              'pre_signal_source_availability_proven': False, 'strict_admission_change': 0}
    return output, rows


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result, rows = audit(args.raw, args.reference)
    buffer = StringIO(newline='')
    fields = ('cusip', 'ticker', 'cfo', 'status', 'initial_status', 'closing_bars_within_cent', 'closing_bars_over_half_pct',
              'last_close_within_cent', 'max_relative_close_difference', 'last_official_source',
              'last_official_close_within_cent')
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    for name, value in {'result.json': json.dumps(result, indent=2, ensure_ascii=False) + '\n',
                        'by_issue.csv': buffer.getvalue()}.items():
        path = HERE / name
        if args.check:
            if path.read_bytes() != value.encode():
                raise ValueError(f'Изменился результат {name}')
        else:
            path.write_bytes(value.encode())
    print(json.dumps({key: value for key, value in result.items() if key != 'scale_cases'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
