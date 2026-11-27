"""Сверка открытых котировок и исправлений CTA за первый контрольный месяц T+1."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date
from decimal import Decimal
from hashlib import file_digest, sha256
from io import StringIO
import json
from pathlib import Path

import pandas as pd

from research.completion.s01_oct23.prices_audit import archive_marks
from tools.data_foundation.m02_reserved_roster import archive_records
from tools.data_foundation.sources_cta_summary import parse_summary
from tools.stage_close.s03 import ROOT


HERE = Path(__file__).resolve().parent
PLAN = json.loads((HERE / 'protocol.json').read_text())
COMPLETION = ROOT / 'research/completion'


def dated_roster():
    signal = PLAN['opening_signal']
    fields = ['security_id', 'ticker', 'provider_ticker']
    roster = pd.read_parquet(ROOT / 'research/data_foundation/s02/admissions.parquet',
                             columns=[*fields, 'signal_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc'],
                             filters=[('signal_date', '==', pd.Timestamp(signal))]).set_index(fields, verify_integrity=True)
    assert roster.ticker_known_at_utc.le(roster.signal_at_utc).all()
    assert roster.cusip_known_at_utc.le(roster.signal_at_utc).all()
    later = pd.read_parquet(COMPLETION / 'm02_reserved_late_supplement/metadata_candidates.parquet',
                            columns=[*fields, 'joint_cfo_and_next_mark'],
                            filters=[('signal_date', '==', signal)]).set_index(fields, verify_integrity=True)
    assert set(later.index) == set(roster.index)
    joined = roster.join(later, validate='one_to_one').reset_index()
    assert joined.security_id.is_unique and joined.ticker.is_unique and joined.ticker.str.len().gt(0).all()
    records = archive_records()
    joined['archive_sha256'] = joined.ticker.map({symbol: row['sha256'] for symbol, row in records.items()})
    return joined


def read_input(raw, day, dataset):
    compact = day.replace('-', '')
    path = raw / f'CTA.Summary.{dataset}.{compact}.csv'
    data = path.read_bytes()
    details = {'file': path.name, 'bytes': len(data), 'sha256': sha256(data).hexdigest()}
    extension = '.cxe.json' if dataset == 'CXE' else '.json'
    receipt = raw / (day + extension)
    if receipt.is_file():
        assert json.loads(receipt.read_text()) == details, day
    return data, details


def corrections(data, symbols, day):
    lines = StringIO(data.decode('ascii'), newline='')
    banner = next(lines)
    expected = date.fromisoformat(day)
    assert f'{expected:%b} {expected.day} ' in ' '.join(banner.replace(' 0', ' ').split())
    assert str(expected.year) in banner
    *rows, trailer = csv.DictReader(lines)
    assert trailer['Msg Cat/Type'] == f'total {len(rows)}'
    counts = Counter()
    for row in rows:
        flag = (row['saleCondition'] or '') + (row['origSaleCondition'] or '')
        if any(value in flag for value in ('6', 'M', '9')):
            counts['closing_condition'] += 1
            if row['Symbol'].strip() in symbols:
                counts['closing_condition_s02'] += 1
        if row['Symbol'].strip() in symbols:
            counts['all_conditions_s02'] += 1
    return {'all_rows': len(rows), **{field: counts[field] for field in (
        'all_conditions_s02', 'closing_condition', 'closing_condition_s02')}}


def run(raw):
    for rel, expected in PLAN['pinned_inputs'].items():
        with (ROOT / rel).open('rb') as stream:
            assert file_digest(stream, 'sha256').hexdigest() == expected, rel
    register = pd.read_csv(COMPLETION / 'm06_reserved_release_review/by_month.csv', dtype={'signal_date': str}
                           ).set_index('signal_date', verify_integrity=True)
    entry = register.loc[PLAN['opening_signal']]
    exit_row = register.loc[PLAN['next_signal']]
    assert entry.scheduled_trade_date == PLAN['opening_close']
    assert exit_row.scheduled_trade_date == PLAN['ending_close']
    assert entry.standard_lag == exit_row.standard_lag == 1
    roster = dated_roster()
    symbols = set(roster.ticker)
    subset = set(roster.loc[roster.joint_cfo_and_next_mark, 'ticker'])
    assert len(symbols) == entry.dated_s02_issues and len(subset) == entry.conditional_cfo_and_next_mark
    with (ROOT / 'data/long_history/market/sessions.csv').open(newline='') as stream:
        sessions = [row['date'] for row in csv.DictReader(stream)
                    if PLAN['opening_close'] <= row['date'] <= PLAN['ending_close']]
    assert len(sessions) == PLAN['sessions'] and '2024-06-19' not in sessions
    assert sessions[-2] == PLAN['next_signal']

    daily, files, amended = {}, {}, {}
    for day in sessions:
        summary, prices = read_input(raw, day, 'EODSUM')
        changes, cxe = read_input(raw, day, 'CXE')
        rows, _, n, schema = parse_summary(summary, symbols, date.fromisoformat(day))
        assert len(rows) == len(symbols) and {row['source_symbol'] for row in rows} == symbols
        daily[day] = {row['source_symbol']: row for row in rows if row['cta_primary_close_usd'] is not None}
        files[day] = {'eodsum': prices | {'schema': schema, 'matched_messages': n}, 'cxe': cxe}
        amended[day] = corrections(changes, symbols, day)

    provider = archive_marks(sessions, roster)
    tolerance = Decimal(PLAN['nominal_venue_comparison_bps']) / 10000
    by_issue, groups = [], {}
    for row in roster.sort_values('security_id').itertuples(index=False):
        known = {day: daily[day][row.ticker] for day in sessions if row.ticker in daily[day]}
        archive = provider.get(row.ticker, {})
        venues = {mark['cta_primary_listing_market'] for mark in known.values()}
        comparable = known.keys() & archive.keys()
        within = sum(abs(archive[day][2] / Decimal(str(known[day]['cta_primary_close_usd'])) - 1) <= tolerance
                     for day in comparable)
        by_issue.append({'security_id': row.security_id, 'ticker': row.ticker,
                         'joint_candidate': bool(row.joint_cfo_and_next_mark),
                         'cta_primary_marks': len(known), 'cta_same_venue_full_path': len(known) == len(sessions) and len(venues) == 1,
                         'vendor_ohlcv_marks': len(archive), 'compared_marks': len(comparable), 'within_5_bps': within})
    for label, tickers in (('s02', symbols), ('conditional_m06', subset)):
        scope = [row for row in by_issue if row['ticker'] in tickers]
        groups[label] = {'issues': len(scope), 'daily_cta_marks': sum(row['cta_primary_marks'] for row in scope),
                         'complete_primary_cta_path': sum(row['cta_same_venue_full_path'] for row in scope),
                         'complete_vendor_ohlcv_path': sum(row['vendor_ohlcv_marks'] == len(sessions) for row in scope),
                         'comparable_cta_and_vendor_marks': sum(row['compared_marks'] for row in scope),
                         'compared_marks_within_5_bps': sum(row['within_5_bps'] for row in scope)}

    split = PLAN['split_witness']
    split_prices = {}
    for day in (split['last_pre_split'], split['first_post_split']):
        market = Decimal(str(daily[day][split['ticker']]['cta_primary_close_usd']))
        raw_close, ratio, corrected = provider[split['ticker']][day]
        assert abs(corrected / market - 1) <= tolerance
        split_prices[day] = {'cta_nominal_usd': str(market), 'vendor_raw_close_usd': str(raw_close),
                             'vendor_factor': str(ratio), 'vendor_nominal_usd': str(corrected)}
    old = split_prices[split['last_pre_split']]['vendor_factor']
    new = split_prices[split['first_post_split']]['vendor_factor']
    assert Decimal(old) / Decimal(new) == Decimal(split['shares_per_old_share'])

    freeze = json.loads((COMPLETION / 'm06_freeze/protocol.json').read_text())['reserved']
    summary = {'signal': PLAN['opening_signal'], 'sessions': sessions, 'coverage': groups,
               'settlement': [{'session': row.scheduled_trade_date, 'clearing': row.settlement_date,
                               'first_spendable_open': row.first_open_with_sale_proceeds} for row in (entry, exit_row)],
               'cta_cxe_daily_counts': amended, 'cta_cxe_totals': {key: sum(row[key] for row in amended.values())
                                                                   for key in next(iter(amended.values()))},
               'split_witness': split | {'observations': split_prices},
               'raw_receipts': files, 'strict_months_in_published_register': int(register.strict_execution_cash_paths.gt(0).sum()),
               'published_admission': freeze['admission'], 'hypothesis_status': freeze['hypothesis_status']}
    body = StringIO(newline='')
    writer = csv.DictWriter(body, by_issue[0], lineterminator='\n')
    writer.writeheader()
    writer.writerows(by_issue)
    return {'t1_evidence.json': json.dumps(summary, ensure_ascii=False, indent=2) + '\n',
            't1_issues.csv': body.getvalue()}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    for name, value in run(args.raw).items():
        path = HERE / name
        if args.check:
            assert path.read_text() == value, name
        else:
            path.write_text(value, encoding='utf-8')


if __name__ == '__main__':
    main()
