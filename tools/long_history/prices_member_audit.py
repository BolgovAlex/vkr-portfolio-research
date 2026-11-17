"""Test exact Johnbrick membership-label/session price coverage without imputation."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq


ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / '.research_work/long_history/prices'
UNIVERSE = ROOT / '.research_work/long_history/universe/source'
OUT = ROOT / 'data/long_history/prices'
MARKET = ROOT / 'data/long_history/market/sessions.csv'
MONTHLY_MEMBERS = ROOT / 'data/long_history/universe/monthly_membership.csv.gz'
PRICES = RAW / 'johnbrick_prices.parquet'
MEMBERS = UNIVERSE / 'johnbrick_membership_intervals.parquet'
NO_TRADE = UNIVERSE / 'johnbrick_no_trade_days.csv'
EXIT_GAPS = UNIVERSE / 'johnbrick_exit_gaps.csv'
CASE_LABELS = ('ENRNQ-200411', 'LEHMQ-201203', 'WAMUQ-201203', 'WCOM', 'WCOEQ', 'WCOEQ-200404', 'UAWGQ-200303',
               'CPQ-200205', 'KM-200212', 'BSC-200805', 'MER-200812', 'ATVI', 'TWTR',
               'SIVB', 'SBNY', 'FRC', 'STI-201912', 'EHC')
FIRST, LAST = pd.Timestamp('2000-01-01'), pd.Timestamp('2025-12-31')
KEY = ['ticker', 'date']
METRICS = ('exact_price_row', 'carried_patch', 'listed_no_trade', 'provider_exit_gap', 'nontrade_union',
           'valid_close_row', 'valid_adj_close_row', 'valid_ohlc_row', 'valid_ohlcv_row',
           'crsp_family_row', 'zero_volume_with_valid_close')


def file_evidence(path):
    with path.open('rb') as handle:
        digest = hashlib.file_digest(handle, 'sha256').hexdigest()
    return {'path': path.relative_to(ROOT).as_posix(), 'sha256': digest, 'bytes': path.stat().st_size}


def price_flags(prices):
    ohlc = prices[['open', 'high', 'low', 'close']]
    prices['exact_price_row'] = prices.source.notna()
    prices['carried_patch'] = prices.source.eq('carried-patch')
    prices['listed_no_trade'] = prices.listed_no_trade.eq(True)
    prices['provider_exit_gap'] = prices.provider_exit_gap.eq(True)
    prices['nontrade_union'] = prices.carried_patch | prices.listed_no_trade | prices.provider_exit_gap
    traded_candidate = prices.exact_price_row & ~prices.nontrade_union
    prices['valid_close_row'] = traded_candidate & prices.close.gt(0) & np.isfinite(prices.close)
    prices['valid_adj_close_row'] = (prices.valid_close_row & prices.adj_close.gt(0)
                                     & np.isfinite(prices.adj_close))
    prices['valid_ohlc_row'] = (prices.valid_close_row & ohlc.gt(0).all(axis=1) & np.isfinite(ohlc).all(axis=1)
                               & prices.high.ge(ohlc[['open', 'close', 'low']].max(axis=1))
                               & prices.low.le(ohlc[['open', 'close', 'high']].min(axis=1)))
    prices['valid_ohlcv_row'] = prices.valid_ohlc_row & prices.volume.gt(0) & np.isfinite(prices.volume)
    prices['crsp_family_row'] = traded_candidate & prices.source.str.startswith('crsp', na=False)
    prices['zero_volume_with_valid_close'] = prices.valid_close_row & prices.volume.eq(0)
    return prices


def rollup(rows, key):
    counts = rows.groupby(key, sort=True).agg(expected_member_sessions=('ticker', 'size'),
                                            **{field: (field, 'sum') for field in METRICS})
    counts['missing_exact_price_row'] = counts.expected_member_sessions - counts.exact_price_row
    for field in ('exact_price_row', 'valid_close_row', 'valid_adj_close_row', 'valid_ohlcv_row'):
        counts[f'{field}_share'] = counts[field].div(counts.expected_member_sessions)
    return counts.reset_index()


def main():
    started = datetime.now(timezone.utc).isoformat()
    OUT.mkdir(parents=True, exist_ok=True)
    dates = pd.read_csv(MARKET, parse_dates=['date'])
    dates = dates.loc[dates.in_target_window, ['date', 'is_month_end']].reset_index(drop=True)
    assert dates.date.min() == pd.Timestamp('2000-01-03') and dates.date.max() == LAST
    assert dates.date.is_unique and dates.date.is_monotonic_increasing and dates.is_month_end.sum() == 312
    date_index = pd.DatetimeIndex(dates.date)
    members = pd.read_parquet(MEMBERS).sort_values(['ticker', 'start'])
    assert members[['ticker', 'start']].notna().all().all()
    assert (members.end.isna() | members.end.gt(members.start)).all()

    expected_parts = []
    exit_dates = []
    for interval in members.itertuples(index=False):
        begin = date_index.searchsorted(interval.start)
        end = len(date_index) if pd.isna(interval.end) else date_index.searchsorted(interval.end)
        if end > begin:
            expected_parts.append(pd.DataFrame({'ticker': interval.ticker, 'date': date_index[begin:end]}))
        if end > begin and pd.notna(interval.end) and FIRST <= interval.end <= LAST:
            exit_dates.append({'ticker': interval.ticker, 'last_member_day': date_index[end-1],
                               'membership_removed': interval.end})
    expected = pd.concat(expected_parts, ignore_index=True)
    assert not expected.duplicated(KEY).any(), 'Overlapping intervals for an exact membership label'

    columns = KEY + ['source', 'open', 'high', 'low', 'close', 'adj_close', 'volume']
    price = pd.read_parquet(PRICES, columns=columns, filters=[('date', '>=', FIRST), ('date', '<=', LAST)])
    assert price[KEY + ['source']].notna().all().all()
    assert not price.duplicated(KEY).any(), 'Duplicate price for an exact label and date'
    out_calendar = price.loc[~price.date.isin(date_index)].groupby('source').size().to_dict()
    day_flags = pd.read_csv(NO_TRADE, parse_dates=['date'])
    assert not day_flags.duplicated(KEY).any()
    day_flags['listed_no_trade'] = True
    declared_exits = pd.read_csv(EXIT_GAPS, parse_dates=['last_trade', 'last_member_day', 'next_trade'])
    declared_target = declared_exits.loc[declared_exits.last_member_day.between(FIRST, LAST)]
    exit_gap_days = pd.DataFrame([{'ticker': exit_.ticker, 'date': date, 'provider_exit_gap': True}
        for exit_ in declared_target.itertuples(index=False)
        for date in date_index[(date_index > exit_.last_trade) & (date_index <= exit_.last_member_day)]])
    assert not exit_gap_days.duplicated(KEY).any()
    rows = price_flags(expected.merge(price, on=KEY, how='left', validate='one_to_one')
                       .merge(day_flags, on=KEY, how='left', validate='one_to_one')
                       .merge(exit_gap_days, on=KEY, how='left', validate='one_to_one'))
    rows['year'] = rows.date.dt.year
    rows['month_end'] = rows.date.isin(dates.loc[dates.is_month_end, 'date'])
    no_trade_expected = rows.loc[rows.nontrade_union,
        KEY + ['source', 'carried_patch', 'listed_no_trade', 'provider_exit_gap', 'kind']]
    gaps = rows.loc[~rows.valid_close_row, KEY + ['source', 'exact_price_row', 'nontrade_union', 'kind']]
    by_date = rollup(rows, 'date').merge(dates, on='date', validate='one_to_one')
    by_date['year'] = by_date.date.dt.year
    by_year = rollup(rows, 'year')
    by_ticker = rollup(rows, 'ticker')
    month_ends = rows.loc[rows.month_end]
    declared_month_ends = pd.read_csv(MONTHLY_MEMBERS, usecols=KEY, parse_dates=['date'])
    assert len(declared_month_ends) == len(month_ends)
    assert len(month_ends[KEY].merge(declared_month_ends, on=KEY, validate='one_to_one')) == len(month_ends)
    by_year_end = rollup(month_ends, 'year')
    source_year = (rows.loc[rows.exact_price_row].groupby(['year', 'source']).agg(
        member_price_rows=('ticker', 'size'), valid_close_rows=('valid_close_row', 'sum'),
        valid_ohlcv_rows=('valid_ohlcv_row', 'sum')).reset_index())
    assert len(by_date) == len(dates) and by_date.expected_member_sessions.sum() == len(rows)
    assert by_year.expected_member_sessions.sum() == by_ticker.expected_member_sessions.sum() == len(rows)
    assert not (rows.nontrade_union & rows.valid_close_row).any()

    exits = pd.DataFrame(exit_dates).merge(
        rows[KEY + ['source', 'valid_close_row', 'valid_ohlcv_row', 'nontrade_union']].rename(
            columns={'date': 'last_member_day'}),
        on=['ticker', 'last_member_day'], how='left', validate='many_to_one')
    exits = exits.merge(declared_exits[['ticker', 'last_member_day', 'next_trade']], on=['ticker', 'last_member_day'],
                        how='left', validate='many_to_one')
    exits = exits.rename(columns={'next_trade': 'provider_reported_next_trade_unverified'})
    exits['terminal_outcome_status'] = np.where(exits.nontrade_union,
        'last_member_session_marked_nontrade', np.where(exits.valid_close_row,
        'close_observed_terminal_outcome_unverified', 'last_member_close_unavailable'))
    cases = by_ticker.set_index('ticker').reindex(CASE_LABELS).reset_index()
    case_history = price.loc[price.ticker.isin(CASE_LABELS)].groupby('ticker').agg(
        window_price_first=('date', 'min'), window_price_last=('date', 'max'),
        window_price_rows=('date', 'size'), sources=('source', lambda x: '|'.join(sorted(set(x)))))
    cases = cases.merge(case_history, on='ticker', how='left').merge(
        exits.loc[exits.ticker.isin(CASE_LABELS)].rename(columns={'source': 'last_member_day_source',
          'valid_close_row': 'last_member_day_valid_close', 'valid_ohlcv_row': 'last_member_day_valid_ohlcv',
          'nontrade_union': 'last_member_day_nontrade'}), on='ticker', how='left')
    cases['identity_status'] = 'external_label_not_independently_admitted'
    cases.loc[cases.ticker.eq('UAWGQ-200303'), 'identity_status'] = 'external_permanent_identifier_conflict_quarantine'

    outputs = {'member_price_by_date.csv': by_date, 'member_price_by_year.csv': by_year,
               'member_price_by_ticker.csv': by_ticker, 'member_price_month_ends_by_year.csv': by_year_end,
               'member_price_sources_by_year.csv': source_year, 'member_price_nontrade.csv': no_trade_expected,
               'member_price_missing_or_nontrade.csv': gaps, 'member_price_exits.csv': exits,
               'member_price_delisted_cases.csv': cases}
    for name, value in outputs.items():
        value.to_csv(OUT / name, index=False, date_format='%Y-%m-%d')
    local_output = RAW / 'member_daily.parquet'
    prices_for_local = rows.loc[:, KEY + ['source', 'open', 'high', 'low', 'close', 'adj_close', 'volume',
                                         'month_end', 'kind', *METRICS]].copy()
    prices_for_local.loc[~prices_for_local.valid_close_row, ['open', 'high', 'low', 'close', 'adj_close', 'volume']] = np.nan
    prices_for_local['identity_admitted'] = False
    prices_for_local['execution_admitted'] = False
    prices_for_local.to_parquet(local_output, index=False, compression='zstd')
    local_monthly = RAW / 'member_month_end.parquet'
    prices_for_local.loc[prices_for_local.month_end].to_parquet(local_monthly, index=False, compression='zstd')
    source_no_trade = price.loc[price.source.eq('carried-patch'), KEY]
    marked_calendar = day_flags.loc[day_flags.date.between(FIRST, LAST), KEY]
    comparison = source_no_trade.merge(marked_calendar, on=KEY, how='outer', indicator=True)
    manifest = {
        'run_id': 'member_prices_2000_2025_v1', 'status': 'completed_candidate_price_coverage_audit',
        'reason_for_run': 'Measure exact known-interval price coverage, distinguishing carried values and tradable evidence.',
        'started_at': started, 'ended_at': datetime.now(timezone.utc).isoformat(),
        'configuration': {'period': [str(FIRST.date()), str(LAST.date())], 'interval': '[start,end)',
            'calendar': 'Exact common XNYS regular sessions', 'seed': None, 'forward_fill': False,
            'archive_suffix_policy': 'Exact literal labels including -YYYYMM; no ticker cleaning, stitching or terminal payout creation.',
            'price_close_flag': 'Positive finite close, source present, and absent from all three explicit non-trade flags.',
            'volume_flag': 'Positive finite provider volume, using provider basis only.',
            'origin_policy': 'External collector has mixed upstream source bases and recorded splices; all values remain candidates.',
            'execution_and_identity_admitted': False, 'models_fitted': 0},
        'source_links': {'price_snapshot': 'https://github.com/Johnbrick123/sp500-data/releases/download/data/prices.parquet',
            'price_asset_id': 757722499, 'membership_asset_id': 757722523,
            'membership_snapshot': 'https://github.com/Johnbrick123/sp500-data/releases/download/data/membership_intervals.parquet',
            'method': 'https://github.com/Johnbrick123/sp500-data/blob/main/README.md',
            'no_trade': 'https://github.com/Johnbrick123/sp500-data/releases/download/data/no_trade_days.csv',
            'exit_gaps': 'https://github.com/Johnbrick123/sp500-data/releases/download/data/exit_gaps.csv'},
        'input_hashes': [file_evidence(p) for p in (PRICES, MEMBERS, NO_TRADE, EXIT_GAPS, MARKET, MONTHLY_MEMBERS, Path(__file__).resolve())],
        'outputs': [file_evidence(OUT / n) for n in outputs],
        'local_candidate_views': [file_evidence(p) for p in (local_output, local_monthly)],
        'metrics': {'full_parquet_rows': pq.ParquetFile(PRICES).metadata.num_rows,
            'window_price_rows_all_tickers_including_nonmembers': len(price),
            'window_price_rows_outside_xnys_by_source': out_calendar, 'exchange_sessions': len(dates),
            'month_ends': len(month_ends.date.unique()), 'member_labels': len(by_ticker),
            'membership_exits': len(exits), 'nontrade_source_vs_companion_in_target': comparison._merge.value_counts().to_dict(),
            'no_trade_union_exact_member_pairs': len(no_trade_expected),
            'member_pairs': len(rows), **{field: int(rows[field].sum()) for field in METRICS},
            'month_end_member_pairs': len(month_ends),
            'month_end_valid_closes': int(month_ends.valid_close_row.sum()),
            'month_end_valid_ohlcv': int(month_ends.valid_ohlcv_row.sum()),
            'member_nontrade_exits': int(exits.nontrade_union.sum()),
            'member_exits_missing_close_including_nontrade': int((~exits.valid_close_row).sum())},
        'review': {'checks': ['calendar bounds/unique/order/312 month ends', 'nonnegative membership intervals',
            'unique member-label/date and price-label/date keys', 'daily/yearly/ticker totals agree',
            'monthly keys equal separate universe output',
            'no carried, catalogued, or provider exit-gap row flagged as observed close']},
    }
    (OUT / 'member_price_manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps(manifest['metrics'], indent=2))


if __name__ == '__main__':
    main()
