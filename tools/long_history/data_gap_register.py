"""Audit the pinned stock archive against every constituent-session key."""

from argparse import ArgumentParser
import csv
import gzip
from io import TextIOWrapper
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


BASE = ROOT / '.research_work/long_history'
PRICES = BASE / 'prices/johnbrick_prices.parquet'
MEMBERS = BASE / 'universe/source/johnbrick_membership_intervals.parquet'
FLAGS = BASE / 'universe/source/johnbrick_no_trade_days.csv'
EXITS = BASE / 'universe/source/johnbrick_exit_gaps.csv'
OUT = ROOT / 'research/data_coverage_1990'
OHLC = ('open', 'high', 'low', 'close')
FIELDS = (*OHLC, 'volume')
STATUS = ('complete_bar', 'close_without_full_bar', 'non_trade_flag', 'missing_close')
START = pd.Timestamp('1990-01-01')
END = pd.Timestamp('2026-11-13')


def audit():
    calendar = xcals.get_calendar('XNYS', start='1989-01-01', end='2026-12-31')
    sessions = calendar.sessions_in_range(START, END).tz_localize(None)
    spans = pd.read_parquet(MEMBERS).sort_values(['ticker', 'start'])
    quotes = pd.read_parquet(PRICES, columns=['date', 'ticker', 'source', *FIELDS],
                             filters=[('date', '>=', START), ('date', '<=', END)])
    assert quotes.date.max() == END and not quotes.duplicated(['ticker', 'date']).any()
    flags = pd.read_csv(FLAGS, usecols=['ticker', 'date'], parse_dates=['date'])
    flag_days = {ticker: set(group.date) for ticker, group in flags.groupby('ticker')}
    exits = pd.read_csv(EXITS, parse_dates=['last_trade', 'last_member_day'])
    for exit_ in exits.itertuples():
        flag_days.setdefault(exit_.ticker, set()).update(sessions[(sessions > exit_.last_trade)
                                                                  & (sessions <= exit_.last_member_day)])
    active_counts = np.zeros((len(sessions), len(STATUS)), dtype=np.int32)
    quote_ranges = quotes.groupby('ticker', sort=False).indices
    gap_rows = []
    for ticker, members in spans.groupby('ticker', sort=True):
        active = np.zeros(len(sessions), dtype=bool)
        for member in members.itertuples():
            lower = sessions.searchsorted(member.start)
            upper = len(sessions) if pd.isna(member.end) else sessions.searchsorted(member.end)
            assert not active[lower:upper].any(), ticker
            active[lower:upper] = True
        if not active.any():
            continue
        bars = quotes.iloc[quote_ranges.get(ticker, [])].set_index('date').reindex(sessions)
        positive = np.isfinite(bars[list(FIELDS)]) & bars[list(FIELDS)].gt(0)
        valid_close = (positive['close'] & bars['source'].notna()).to_numpy()
        full = (positive.all(axis=1) & bars['high'].ge(bars[['open', 'close', 'low']].max(axis=1))
                & bars['low'].le(bars[['open', 'close', 'high']].min(axis=1))).to_numpy()
        flagged = sessions.isin(flag_days.get(ticker, ())) | bars['source'].eq('carried-patch').to_numpy()
        full &= valid_close
        mode = np.select([flagged, full, valid_close], [2, 0, 1], default=3)
        for code in range(len(STATUS)):
            active_counts[:, code] += active & (mode == code)
        # Consecutive gaps use the exchange calendar and stop when the security leaves the universe.
        gaps = np.where(active & (mode != 0), mode, 0)
        edges = np.flatnonzero(np.diff(np.r_[0, gaps, 0]))
        for lo, hi in zip(edges[:-1], edges[1:]):
            if gaps[lo]:
                gap_rows.append((ticker, str(sessions[lo].date()), str(sessions[hi - 1].date()),
                                 STATUS[gaps[lo]], int(hi - lo)))
    daily = pd.DataFrame(active_counts, columns=STATUS, index=sessions)
    assert daily.sum(axis=1).min() > 0 and len(daily) == len(sessions)
    for status in STATUS[1:]:
        assert sum(row[-1] for row in gap_rows if row[-2] == status) == daily[status].sum()
    return daily, gap_rows


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    daily, gaps = audit()
    OUT.mkdir(parents=True, exist_ok=True)
    path_monthly = OUT / 'monthly_source_coverage.csv'
    path_gaps = OUT / 'gap_intervals.csv.gz'
    path_manifest = OUT / 'manifest.json'
    daily['sessions'] = 1
    monthly = daily.groupby(daily.index.to_period('M')).sum()
    monthly.index.name = 'month'
    monthly.insert(0, 'as_of', daily.groupby(daily.index.to_period('M')).apply(lambda frame: str(frame.index[-1].date())))
    monthly.insert(1, 'expected_keys', monthly[list(STATUS)].sum(axis=1))
    assert len(monthly.loc[:'2025-12']) == 432 and len(monthly.loc['2026-01':]) == 11
    csv_body = monthly.to_csv(lineterminator='\n').encode()
    header = ('archive_ticker', 'first_session', 'last_session', 'status', 'sessions')
    if args.check:
        assert path_monthly.read_bytes() == csv_body
        with gzip.open(path_gaps, 'rt', encoding='utf-8', newline='') as stream:
            reader = csv.reader(stream)
            assert next(reader) == list(header)
            assert list(reader) == [list(map(str, row)) for row in gaps]
    else:
        path_monthly.write_bytes(csv_body)
        with path_gaps.open('wb') as raw, gzip.GzipFile(filename='', fileobj=raw, mode='wb', mtime=0) as compressed:
            with TextIOWrapper(compressed, encoding='utf-8', newline='') as stream:
                output = csv.writer(stream, lineterminator='\n')
                output.writerow(header)
                output.writerows(gaps)
    report = {'scope': 'archive coverage only; no feature, outcome or execution admission',
              'start': str(daily.index[0].date()), 'end': str(END.date()), 'sessions': len(daily),
              'gap_intervals': len(gaps), 'totals': {key: int(daily[key].sum()) for key in STATUS},
              'inputs': [file_info(path) for path in (PRICES, MEMBERS, FLAGS, EXITS, Path(__file__))],
              'outputs': [file_info(path) for path in (path_monthly, path_gaps)]}
    if args.check:
        assert report == load_json(path_manifest)
    else:
        save_json(path_manifest, report)
    print(report['sessions'], report['gap_intervals'], report['totals'], flush=True)


if __name__ == '__main__':
    main()
