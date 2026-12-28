"""Measure conditional 253-session coverage of the early minute archive."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

import exchange_calendars as xcals
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from tools.repro.s02_finnhub_minute_probe import CONTROL_SHA, sha


ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / 'research/stages/s02/extension_1990'
sys.path.insert(0, str(AUDIT))
from audit_dated_candles import CLOSE_REL_TOL, daily_matrices, read_compressed_csv, read_mapping
from audit_daily_prices import BAR


OFFSETS = (0, 1, 5, 15, 30)
WINDOW = 253
CATALOG_SHA = '4366065df7b26ffff0ff02dedfa3746e96eccb29e1171d2ee02186011f70981a'
PINNED = {**{key: CONTROL_SHA[key] for key in ('crsp-kaggle-meliodaz.zip', 'community-pre1996-pit.csv')},
          'crsp_permnos.csv': 'e05aed933a8e671eff7d3c14b9a54e452e24d244c0164a80238fd01bd4ada220',
          'wrds_sp500_changes.csv': 'd92eebe8a68309fa3879e256eb3b07c4d18bb5bdec70b678246be1d31a489420',
          'members_19960102.csv': 'be49384b56f0ddf39ae7b2808321dfe2bec5113f5cc6e4b07dffae2eca804ceb',
          'membership_intervals.parquet': '1e22ffca5e15d52872912413c55e64ead85bbb835e2148f5bbaaf84f33ea7cd0'}
ORIGINAL_PRICES_SHA = '7b58eeafc855a502469fc5090eb703f76516172deebe13d51609fd6eb2c5f3f5'
REPLAY_SHA = {'wiki': '3512ff8e69562ce7898f8979d0b06cdb61d05fb3f0fad215a6c334c8c7a135b7',
              'cmu': 'fd545a9bb1c05515ad26869f9da062692d62b120cdec6954f6a4928bfa484883'}


def daily_hits(path, prices, aliases, index):
    rows = pq.read_table(path, filters=[('ticker', 'in', aliases.ticker.unique().tolist())]).to_pandas()
    assert str(rows.timestamp.dt.tz) == 'UTC'
    rows['date'] = rows.timestamp.dt.tz_convert('America/New_York').dt.tz_localize(None).dt.normalize()
    rows = rows.merge(index, on='date', validate='m:1')
    valid = rows.eval('0 < low <= open <= high & low <= close <= high & volume > 0')
    daily_keys = ['date', 'ticker']
    rows = rows.loc[valid & ~rows.duplicated(['ticker', 'timestamp'], keep=False)]
    rth = rows.loc[(rows.timestamp >= rows.open_at) & (rows.timestamp < rows.close_at), daily_keys]
    rows = rows.merge(rth.drop_duplicates(), on=daily_keys, validate='m:1', sort=False)
    rows = rows.merge(aliases, on='ticker').merge(prices, on=['date', 'permno'], validate='m:1').sort_values('timestamp')
    close_ok = ((rows.close - rows.PRC).abs() / rows.PRC <= CLOSE_REL_TOL)
    rows['close_ok'] = close_ok
    keys = ['date', 'pair']
    yield rows.loc[close_ok, keys].drop_duplicates()
    from_open = rows.timestamp >= rows.open_at
    for offset in OFFSETS:
        before_cutoff = rows.timestamp < rows[f'cutoff_{offset}']
        last = rows.loc[from_open & before_cutoff, [*keys, 'close_ok']].drop_duplicates(keys, keep='last')
        yield last.loc[last.close_ok, keys]


def original_admission(references, replay, dates, links):
    prices = references / 'prices.parquet'
    assert sha(prices) == ORIGINAL_PRICES_SHA
    published = pd.read_csv(AUDIT / 'monthly_dated_candles.csv', parse_dates=['date']).set_index('date')
    labels = sorted(links.ticker.unique())
    inputs = pd.read_parquet(prices, columns=['date', 'ticker', *BAR], filters=[
        ('date', '>=', dates[0]), ('date', '<=', dates[-1]), ('ticker', 'in', labels),
    ])
    _, bars = daily_matrices(inputs, dates, 'ticker')
    full = bars.reindex(columns=labels, fill_value=False).rolling(WINDOW).sum().eq(WINDOW)
    keys = links[['date', 'ticker', 'permno']].set_index(['date', 'ticker'])
    keys['baseline'] = full.to_numpy()[dates.get_indexer(links.date), full.columns.get_indexer(links.ticker)]
    for name, expected in REPLAY_SHA.items():
        path = replay / f'{name}_monthly_pairs.parquet'
        assert sha(path) == expected, path.name
        rows = pd.read_parquet(path, columns=['date', 'ticker', 'valid_253'])
        one_alias = rows.groupby(['date', 'ticker']).valid_253.sum().eq(1)
        keys[name] = one_alias.reindex(keys.index, fill_value=False)
    sources = ['baseline', *REPLAY_SHA]
    keys['union'] = keys[sources].any(axis=1)
    for source in [*sources, 'union']:
        count = keys[source].groupby('date').sum()
        assert count.eq(published[f'{source}_253'].reindex(count.index)).all(), source
    return {day: set(block.loc[block.union, 'permno'].dropna().astype(int)) for day, block in keys.groupby('date')}


def run(folder, references, replay=None):
    for name, expected in PINNED.items():
        assert sha(references / name) == expected, name
    calendar = xcals.get_calendar('XNYS', start='1991-12-01', end='1996-03-01')
    session_index = calendar.sessions_in_range('1992-01-01', '1996-02-29')
    dates = session_index.tz_localize(None)
    sessions = pd.DataFrame({'date': dates, 'open_at': list(map(calendar.session_open, session_index)),
                             'close_at': list(map(calendar.session_close, session_index))})
    for offset in OFFSETS:
        sessions[f'cutoff_{offset}'] = sessions.close_at + pd.to_timedelta(offset, unit='m')
    baseline = pd.read_csv(AUDIT / 'diagnostic_253_monthly.csv', parse_dates=['date']).set_index('date')
    baseline = baseline.loc[dates[WINDOW-1]:dates[-1]]
    assert len(baseline) == 39 and (baseline.shortfall_200 > 0).all()
    membership = pd.read_parquet(references / 'membership_intervals.parquet')
    links = read_mapping(references, membership, baseline.index)
    original = None if replay is None else original_admission(references, replay, dates, links)
    roster = links.dropna(subset='permno')[['date', 'permno', 'aliases']].explode('aliases')
    roster = roster.rename(columns={'aliases': 'ticker'})
    roster.permno = roster.permno.astype('int64')
    pairs = roster[['permno', 'ticker']].drop_duplicates().reset_index(drop=True).rename_axis('pair').reset_index()
    roster = roster.merge(pairs, on=['permno', 'ticker'], validate='m:1')
    crsp = read_compressed_csv(references / 'crsp-kaggle-meliodaz.zip', dates, 'PERMNO', set(pairs.permno),
                               ['date', 'PERMNO', 'PRC']).rename(columns={'PERMNO': 'permno'})
    crsp = crsp.loc[~crsp.duplicated(['date', 'permno'], keep=False) & (crsp.PRC > 0)]
    months = sorted(set(dates.strftime('%Y-%m')))
    prices_by_month = dict(tuple(crsp.groupby(crsp.date.dt.strftime('%Y-%m'))))
    assert len(months) == 50 and sorted(prices_by_month) == months
    catalog = folder / 'catalog.json'
    assert sha(catalog) == CATALOG_SHA
    manifest = {row['path']: row['lfs'] for row in json.loads(catalog.read_bytes()) if 'lfs' in row}
    cases = ('any_valid_minute_close', *(f'last_before_close_plus_{offset}m' for offset in OFFSETS))
    hits = np.zeros((len(cases), len(dates), len(pairs)), dtype=bool)
    minute_files = {}
    for month in months:
        path = folder / f'ohlcv_{month}.parquet'
        expected = manifest[f'data/{path.name}']
        digest = sha(path)
        assert digest == expected['oid'] and path.stat().st_size == expected['size'], path.name
        minute_files[month] = digest
        for case, keys in enumerate(daily_hits(path, prices_by_month[month], pairs, sessions)):
            hits[case, dates.get_indexer(keys.date), keys.pair] = True
        print(month, file=sys.stderr, flush=True)

    windows = []
    for signal, entrants in roster.groupby('date'):
        final = dates.get_loc(signal)
        coverage = hits[:, final - WINDOW + 1:final + 1, :].all(axis=1)
        record = {'signal': signal.date().isoformat(), 'existing_admitted': int(baseline.at[signal, 'admitted_union']),
                  'shortfall': int(baseline.at[signal, 'shortfall_200']), 'candidate_counts': {}}
        for label, mask in zip(cases, coverage):
            matches = entrants.loc[mask[entrants.pair]].groupby('permno').size()
            record['candidate_counts'][label] = {'with_any_matching_alias': len(matches),
                                                  'with_one_matching_alias': int((matches == 1).sum())}
            if original is not None:
                candidates = set(matches.index[matches.eq(1)])
                record['candidate_counts'][label]['existing_overlap'] = len(candidates & original[signal])
                record['candidate_counts'][label]['new_candidates'] = len(candidates - original[signal])
        if original is not None:
            any_cutoff = coverage[1:].any(axis=0)
            candidates = set(entrants.loc[any_cutoff[entrants.pair], 'permno'])
            record['individual_fixed_cutoffs_upper_bound'] = {
                'new_candidates': len(candidates - original[signal]),
                'conditional_total': record['existing_admitted'] + len(candidates - original[signal]),
            }
        windows.append(record)
    return {'source_revision': '776328445b7ac6e7815ef3a483e9c8ded1eb6d56', 'catalog_sha256': CATALOG_SHA,
            'source_sha256_by_month': minute_files,
            'window_sessions': WINDOW, 'close_relative_tolerance': CLOSE_REL_TOL, 'windows': windows}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--minutes', type=Path, required=True, help='Pinned Parquet files and matching catalog.json')
    parser.add_argument('--inputs', type=Path, required=True, help='Pinned S02 membership and CRSP inputs')
    parser.add_argument('--replay', type=Path, help='WIKI and CMU pair evidence from the pinned S02 replay')
    args = parser.parse_args()
    print(json.dumps(run(args.minutes, args.inputs, args.replay), indent=2))
