"""Сверить опубликованные итоги аукционов в замороженном окне М05."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal
from email.utils import parsedate_to_datetime
from gzip import open as gzip_open
from io import StringIO
import json
from pathlib import Path
from urllib.parse import urlencode

from research.completion.s01_nasdaq_cross_volume.audit import reports_from_raw
from research.stages.s02.public_window_2026.november_observation.audit import verify_file
from research.stages.s02.public_window_2026.november_preflight.price_probe import CTA_ALIASES
from tools.data_foundation.sources_cta_summary import parse_summary


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SIGNALS = {'2026-10-01': '2026-09-30', '2026-11-02': '2026-10-30', '2026-11-30': '2026-11-30'}
PROTOCOL = 'frozen_protocol.json'
PLAN = 'november_plan.json'
AUCTION_URL = 'https://www.nyse.com/api/auction-charts?'
AS_OF_SESSION = '2026-11-30'
NASDAQ_SYMBOLS = {('084670702', 'BRK-B'): 'BRK.B', ('115637209', 'BF-B'): 'BF.B'}


def cohorts(raw, manifest):
    verify_file(raw / PROTOCOL, manifest['files'][PROTOCOL])
    verify_file(raw / PLAN, manifest['files'][PLAN])
    holdout = json.loads((raw / PROTOCOL).read_bytes())
    if (holdout['sessions'], holdout['terminal'], holdout['target_ceiling_percent']) != (252, '2027-01-04', 20):
        raise ValueError('Изменился исходный годовой протокол')
    schedule = [day for day in holdout['scheduled_exec'] if day <= AS_OF_SESSION]
    if len(schedule) != 11 or schedule != sorted(set(schedule)) or schedule[-2:] != ['2026-10-01', '2026-11-02']:
        raise ValueError('Изменились роли проверяемых сессий')
    snapshot = ROOT / 'research/stages/s02/public_window_2026/audit.json.gz'
    verify_file(snapshot, manifest['s02_october_release'])
    with gzip_open(snapshot, 'rt') as stream:
        signals = json.load(stream)['signals']
    plan = json.loads((raw / PLAN).read_bytes())
    if len(set(plan.values())) != len(plan):
        raise ValueError('Неоднозначный тикер ноябрьского состава')
    selected = {'2026-11-30': plan}
    by_schedule = {}
    for day, signal in zip(schedule[1:], signals, strict=True):
        signal_date = signal['signal_date']
        lag = date.fromisoformat(day) - date.fromisoformat(signal_date)
        if not timedelta(0) < lag <= timedelta(days=4) or signal_date[:7] == day[:7]:
            raise ValueError(f'Чужой сигнал для сессии {day}')
        cohort = {row['security_id'].removeprefix('CUSIP.'): row['ticker'] for row in signal['records']
                  if row['analytical_eligible'] and row['status'] == 'admitted_dated_disclosed_cohort'}
        if len(cohort) != signal['analytical_candidates'] or len(cohort) != len(set(cohort.values())):
            raise ValueError(f'Изменился состав сигнала {day}')
        by_schedule[day] = (signal_date, cohort)
        if day in SIGNALS:
            if signal_date != SIGNALS[day]:
                raise ValueError(f'Сместился сигнал {day}')
            selected[day] = cohort
    if [len(selected[day]) for day in sorted(selected)] != [414, 413, 447]:
        raise ValueError('Изменилась ширина исходных составов')
    return selected, holdout, schedule, by_schedule


def primary_rows(raw, manifest, day, cohort):
    day_id = day.replace('-', '')
    name = f'CTA.Summary.EODSUM.{day_id}.csv'
    verify_file(raw / name, manifest['files'][name])
    data = (raw / name).read_bytes()
    header = data.split(b'\n', 1)[0].decode('ascii').strip()
    if header != manifest['files'][name]['header']:
        raise ValueError(f'Изменилась сводка CTA {day}')
    data = data.replace(b'\nFractionalConsolidatedEODSummary,', b'\nConsolidatedEODSummary,')
    data = data.replace(b'\nFractionalParticipantEODSummary,', b'\nParticipantEODSummary,')
    linked = {CTA_ALIASES.get(ticker, ticker): issue for issue, ticker in cohort.items()}
    if len(linked) != len(cohort):
        raise ValueError(f'Неоднозначный символ CTA {day}')
    rows, _, _, _ = parse_summary(data, set(linked), date.fromisoformat(day))
    return {linked[row['source_symbol']]: row for row in rows}


def nyse_chart(path, entry, day):
    verify_file(path, entry)
    stamp = entry.get('captured_at_utc') or entry['local_saved_at_utc']
    if datetime.fromisoformat(stamp).date() <= date.fromisoformat(day):
        raise ValueError(f'Другая дата наблюдения NYSE {path.name}')
    rows = json.loads(path.read_bytes(), parse_float=Decimal)
    if rows == []:
        return None
    expected = [f'{day} 15:{minute}:00' for minute in range(55, 60)] + [f'{day} 16:00:00']
    if (not isinstance(rows, list) or [row['tradeDate'] for row in rows] != expected or
            any(row['symbol'] != entry['ticker'] or row['mic'] != 'XNYS' for row in rows)):
        raise ValueError(f'Не совпали сессия или площадка NYSE {path.name}')
    prices = {Decimal(row['price']) for row in rows}
    quantity = {row['quantity'] for row in rows}
    if (len(prices) != 1 or len(quantity) != 1 or next(iter(prices)) <= 0
            or type(next(iter(quantity))) is not int or next(iter(quantity)) <= 0):
        raise ValueError(f'Не совпали повторяемые итоги NYSE {path.name}')
    return {'price': next(iter(prices)), 'quantity': next(iter(quantity)),
            'first_minute': rows[0]['tradeDate'][11:16], 'rows': len(rows)}


def nyse_url(ticker, day):
    return AUCTION_URL + urlencode({'symbol': ticker, 'tradeDate': date.fromisoformat(day).strftime('%m-%d-%Y'),
                                    'auctionType': 'closing'})


def nyse_quotes(raw, manifest, day, primary):
    folder = raw / day
    verify_file(folder / 'receipts.jsonl', manifest['nyse_receipts'][day])
    plan = {issue: row['source_symbol'] for issue, row in primary.items()
            if row['cta_primary_listing_market'] == 'NYSE' and row['cta_primary_close_usd'] is not None}
    entries = [json.loads(line) for line in (folder / 'receipts.jsonl').read_text().splitlines()]
    ids = {row['cusip'] for row in entries}
    response_files = {f"{row['cusip']}.json" for row in entries if 'sha256' in row}
    if len(ids) != len(entries) or {p.name for p in folder.glob('*.json')} != response_files:
        raise ValueError(f'Неоднозначные квитанции NYSE {day}')
    if [(row['ticker'], row['cusip']) for row in entries] != sorted((ticker, issue) for issue, ticker in plan.items())[:len(entries)]:
        raise ValueError(f'Изменилась последовательность запросов NYSE {day}')
    data, statuses = {}, Counter()
    for row in entries:
        issue, ticker = row['cusip'], row['ticker']
        if plan.get(issue) != ticker or row['url'] != nyse_url(ticker, day):
            raise ValueError(f'Неузнаваемый ключ NYSE {day} {issue}')
        if 'sha256' not in row:
            statuses[f"http_{row.get('http_status', 'unavailable')}"] += 1
            continue
        if row.get('http_status') != 200:
            raise ValueError(f'Некорректный статус ответа NYSE {day} {issue}')
        outcome = nyse_chart(folder / f'{issue}.json', row, day)
        if outcome is None:
            statuses['empty'] += 1
        else:
            data[issue] = outcome
            statuses['positive'] += 1
    if any(entry.get('http_status') == 429 for entry in entries[:-1]):
        raise ValueError(f'Сбор продолжился после ограничения NYSE {day}')
    return plan, data, statuses, len(entries), entries[-1].get('retry_after') if entries else None


def observations(raw, manifest, day, cohort, cross_rows, holdout, signal_context):
    primary = primary_rows(raw, manifest, day, cohort)
    nyse_plan, nyse, access, attempted, retry_after = nyse_quotes(raw, manifest, day, primary)
    separate = nyse_controls(raw, manifest, day, nyse_plan, nyse)
    rows, counts, controls = [], Counter(), []
    for issue, ticker in sorted(cohort.items()):
        mark = primary[issue]
        close = mark['cta_primary_close_usd']
        official = Decimal(str(close)) if close is not None else None
        final = nyse.get(issue) or separate.get(issue)
        symbol = NASDAQ_SYMBOLS.get((issue, ticker), ticker)
        found = cross_rows.get(symbol)
        listing, nasdaq = (found[1], found[2]) if found else ('', None)
        numeric_close = final['price'] if final else None
        volume = final['quantity'] if final else None
        matches = numeric_close == official if final and official is not None else None
        counts['nasdaq_positive'] += nasdaq is not None and nasdaq > 0
        counts['nasdaq_positive_listing_q'] += nasdaq is not None and nasdaq > 0 and listing == 'Q'
        counts['nyse_price_equals_cta'] += matches is True
        counts['nyse_price_differs_from_cta'] += matches is False
        counts['both_venues_positive'] += final is not None and nasdaq is not None and nasdaq > 0
        counts['nyse_total_values_repeat_from_1555'] += final is not None and final['first_minute'] == '15:55'
        if issue in separate:
            controls.append({'day': day, 'cusip': issue, 'symbol': ticker, 'nyse_auction_close_usd': str(numeric_close),
                             'nyse_auction_shares': volume, 'cta_close_usd': str(official),
                             'nasdaq_crossstats_shares': nasdaq, 'nyse_price_equals_cta': matches})
        rows.append({'day': day, 'cusip': issue, 'ticker': ticker, 'cta_primary_market': mark['cta_primary_listing_market'],
                     'cta_primary_close_line': mark['cta_primary_source_line'],
                     'cta_primary_close_usd': official, 'nyse_query_ticker': nyse_plan.get(issue), 'nyse_auction_close_usd': numeric_close,
                     'nyse_auction_shares': volume, 'nyse_matches_cta': matches,
                     'nyse_source_scope': 'batch' if issue in nyse else ('separate' if final else None),
                     'nasdaq_crossstats_symbol': symbol if found else None, 'nasdaq_crossstats_line': found[0] if found else None,
                     'nasdaq_listing_market': listing, 'nasdaq_closing_cross_shares': nasdaq})
    return {'day': day, 'signal_context': signal_context, 'scheduled_execution': day in holdout['scheduled_exec'],
            'cohort_keys': len(cohort), 'cta_nyse_eligible': len(nyse_plan), 'nyse_requests': attempted,
            'nyse_unattempted': len(nyse_plan) - attempted, 'nyse_access': dict(sorted(access.items())),
            'nyse_separate_controls': len(separate),
            'retry_after_seconds': int(retry_after) if retry_after is not None else None, **counts}, rows, controls


def nasdaq_coverage(by_schedule, schedule, cross):
    coverage = []
    for day in schedule:
        if day not in by_schedule:
            coverage.append({'day': day, 'signal_context': None, 'cohort_keys': None})
            continue
        signal_date, cohort = by_schedule[day]
        counts = Counter()
        for issue, ticker in cohort.items():
            match = cross[day].get(NASDAQ_SYMBOLS.get((issue, ticker), ticker))
            if match is None:
                counts['ticker_not_in_archive'] += 1
            elif match[2] == 0:
                counts['ticker_row_with_zero_closing_shares'] += 1
            else:
                counts['ticker_positive'] += 1
                counts['positive_q_listing'] += match[1] == 'Q'
                counts['positive_blank_listing'] += match[1] == ''
        coverage.append({'day': day, 'signal_context': signal_date, 'cohort_keys': len(cohort), **counts})
    return coverage


def nyse_controls(raw, manifest, day, plan, batch):
    controls = {}
    for entry in manifest['nyse_controls']:
        if entry['date'] != day:
            continue
        issue, ticker = entry['cusip'], entry['ticker']
        if (plan.get(issue) != ticker or issue in batch or issue in controls
                or entry['url'] != nyse_url(ticker, day)):
            raise ValueError(f'Некорректная сверка NYSE {day} {issue}')
        chart = nyse_chart(raw / entry['file'], entry, day)
        if chart is None:
            raise ValueError(f'Нет положительного контроля NYSE {day} {issue}')
        controls[issue] = chart
    return controls


def audit(raw):
    manifest = json.loads((HERE / 'sources.json').read_bytes())
    selected, holdout, schedule, by_schedule = cohorts(raw, manifest)
    if [row['date'] for row in manifest['crossstats']] != [*schedule, AS_OF_SESSION]:
        raise ValueError('Изменились даты сводок Nasdaq')
    for entry in manifest['crossstats']:
        filename = f"CrossStats{entry['date'].replace('-', '')}.txt"
        if (entry['file'] != filename or entry['url'] != f'https://www.nasdaqtrader.com/files/crosses/{filename}'
                or entry['http'] != 200 or parsedate_to_datetime(entry['last_modified']).date().isoformat() < entry['date']
                or datetime.fromisoformat(entry['captured_at']).date().isoformat() <= entry['date']):
            raise ValueError(f'Некорректная квитанция Nasdaq {filename}')
    cross, totals = reports_from_raw(raw, manifest['crossstats'])
    evidence, rows, separate_controls = [], [], []
    for day in sorted(selected):
        result, table, controls = observations(raw, manifest, day, selected[day], cross[day], holdout, SIGNALS[day])
        evidence.append(result)
        rows.extend(table)
        separate_controls.extend(controls)
    return {'as_of_session': AS_OF_SESSION, 'annual_window_terminal': holdout['terminal'],
            'locked_ceiling_pct': holdout['target_ceiling_percent'], 'scheduled_sessions_with_nasdaq_reports': len(schedule),
            'nyse_market_receipts': evidence, 'nasdaq_source_totals': totals,
            'nasdaq_scheduled_cohorts': nasdaq_coverage(by_schedule, schedule, cross),
            'nyse_separate_controls': separate_controls,
            'new_actual_order_outcomes': 0, 'annual_risk_evaluated': False}, rows


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result, rows = audit(args.raw)
    table = StringIO(newline='')
    writer = csv.DictWriter(table, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    files = {'result.json': json.dumps(result, indent=2, ensure_ascii=False) + '\n', 'by_issue.csv': table.getvalue()}
    for name, value in files.items():
        path = HERE / name
        data = value.encode()
        if args.check:
            if path.read_bytes() != data:
                raise ValueError(f'Изменился результат {name}')
        else:
            path.write_bytes(data)
    print(json.dumps(result['nyse_market_receipts'], ensure_ascii=False))


if __name__ == '__main__':
    main()
