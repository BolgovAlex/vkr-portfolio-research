"""Check nominal price recovery on two early S02 windows and one missing CMU bar."""

from argparse import ArgumentParser
from fractions import Fraction
import json
from pathlib import Path

import exchange_calendars as xcals
import pandas as pd
import pyarrow.parquet as pq

from tools.repro.s02_finnhub_window_screen import (
    BAR, CLOSE_REL_TOL, ORIGINAL_PRICES_SHA, PINNED, ROOT, WINDOW, read_compressed_csv, read_mapping, sha,
)
from audit_dated_candles import read_cmu
from audit_daily_prices import ordered_bars


QUOTES = {
    'DIS': (26403, 'c312ba994af3744f835a56f852e4752fdd5e1c729ea5805f6361f07791c8081d'),
    'GIS': (17144, '117bb7c3abd548a3c4b815f43025280e728420cac8432095982f502b63cb6349'),
    'JCI': (42534, '12efc61ed2f64aaa6927864a0081c9a7e0cd01401f4a4381afda9847256125ba'),
    'JPM': (48071, 'bbf4a6f20027dc2edbd40b8025927407e572e71b66103a66d220ac32c12b7705'),
    'WFC': (50024, '1f89aa3b04aa140df3f8e78709469b8d5894cbd8858c3595865581c9398da0fe'),
    'MAR': (79764, 'ecf1d31a676d6ec1223d1f8ebdc1ba352641ff462926688f57158ea947f8657f'),
}
RECENT_SHA = '841e56d682c18ab868f79a01c36bfd4499393ca17c6b7f5e6e0a7c8f4d10824b'
MINUTE_SHA = '3f0220d436701f7ab7d5519785ba4e69bf3d05f6784dfab5ab31bbe7af7a862d'
CMU_SHA = '0c57ced65ffc0b2f79e2d0962f09581377d3e442bbafd9fca60b6cd06cf01813'
SIGNALS = pd.DatetimeIndex(['1996-01-31', '1996-02-29'])
GAP = pd.Timestamp('1995-03-29')
PRICES = ['open', 'high', 'low', 'close']


def checked(path, expected):
    assert sha(path) == expected, path.name
    return path


def local_days(seconds):
    return pd.to_datetime(seconds, unit='s', utc=True).tz_convert('America/New_York').tz_localize(None).normalize()


def nominal_quote(path, dates):
    source = json.loads(path.read_bytes())['chart']['result'][0]
    original = pd.DataFrame(source['indicators']['quote'][0], index=local_days(source['timestamp']))
    assert original.index.is_unique and original.index.is_monotonic_increasing
    actions = source.get('events', {}).get('splits', {})
    ratios = {local_days([event['date']])[0]: Fraction(event['splitRatio'].replace(':', '/'))
              for event in actions.values()}
    assert len(ratios) == len(actions)
    factors = pd.Series(1., index=dates)
    for event, ratio in sorted(ratios.items()):
        factors.loc[dates < event] *= float(ratio)
    aligned = original.reindex(dates)
    fixed = aligned[PRICES].mul(factors, axis=0).assign(volume=aligned.volume / factors)
    return aligned, fixed, {d.date().isoformat(): str(r) for d, r in sorted(ratios.items())}


def vendor_comparison(vendor, references, session_days, links):
    dates = session_days[session_days.get_loc(SIGNALS[0]) - WINDOW + 1:session_days.get_loc(SIGNALS[-1]) + 1]
    windows = [dates[dates.get_loc(sign) - WINDOW + 1:dates.get_loc(sign) + 1] for sign in SIGNALS]
    crsp = read_compressed_csv(references / 'crsp-kaggle-meliodaz.zip', dates, 'PERMNO', {n for n, _ in QUOTES.values()},
                               ['date', 'PERMNO', 'PRC']).drop_duplicates(['date', 'PERMNO'], keep=False)
    archive = checked(references / 'cmu_history.tar.gz', CMU_SHA)
    cmu = read_cmu(archive, dates, {'DIS', 'GIS'}).drop_duplicates(['symbol', 'date'], keep=False)
    results = {}
    for ticker, (permno, expected) in QUOTES.items():
        pairs = links.loc[(links.permno == permno) & links.date.isin(SIGNALS)]
        assert len(pairs) == 2 and pairs.aliases.map(lambda aliases: ticker in aliases).all()
        path = checked(vendor / f'{ticker}.json', expected)
        original, nominal, ratios = nominal_quote(path, dates)
        ref = crsp.loc[(crsp.PERMNO == permno) & (crsp.PRC > 0)].set_index('date').PRC.reindex(dates)
        raw_error = (original.close - ref).abs() / ref
        close_error = (nominal.close - ref).abs() / ref
        valid = ordered_bars(nominal)
        anchors = cmu.loc[cmu.symbol == ticker].set_index('date').reindex(dates)
        anchor_price_error = (nominal[PRICES] - anchors[PRICES]).abs() / anchors[PRICES]
        anchor_volume_error = (nominal.volume - anchors.volume).abs() / anchors.volume
        row = {'permno': permno, 'release_labels': pairs.ticker.tolist(), 'quote_sha256': expected,
               'vendor_adjustment_events': ratios, 'windows': {}}
        for window in windows:
            hits = close_error.loc[window].le(CLOSE_REL_TOL) & valid.loc[window]
            observed = anchor_price_error.loc[window, 'close'].notna()
            row['windows'][window[-1].date().isoformat()] = {
                'sessions': len(window), 'positive_crsp': int(ref.loc[window].notna().sum()),
                'valid_vendor_bars': int(valid.loc[window].sum()),
                'raw_close_matches': int(raw_error.loc[window].le(CLOSE_REL_TOL).sum()),
                'restored_close_matches': int(hits.sum()),
                'max_restored_close_relative_error': (round(float(close_error.loc[window].max()), 10)
                                                       if close_error.loc[window].notna().any() else None),
                'first_close_mismatches_on_valid_bars': window[valid.loc[window] & ~hits][:5].strftime('%Y-%m-%d').tolist(),
                'cmu_days': int(observed.sum()),
                'cmu_all_prices_match': int(anchor_price_error.loc[window].le(CLOSE_REL_TOL).all(axis=1).sum()),
                'cmu_volume_matches': int(anchor_volume_error.loc[window].le(CLOSE_REL_TOL).sum()),
            }
        if ticker == 'GIS':
            assert pd.isna(anchors.at[GAP, 'close']) and ref[GAP] > 0
            row['gap'] = {'date': GAP.date().isoformat(), **nominal.loc[GAP, PRICES].round(6).to_dict(),
                          'volume_before_rounding': round(float(nominal.at[GAP, 'volume']), 6),
                          'crsp_close': float(ref[GAP])}
        results[ticker] = row
    return results


def minute_anchor(path, market):
    checked(path, MINUTE_SHA)
    rows = pq.read_table(path, filters=[('ticker', '==', 'GIS')]).to_pandas()
    rows = rows.loc[rows.timestamp.dt.tz_convert('America/New_York').dt.date.eq(GAP.date())].sort_values('timestamp')
    assert rows.timestamp.is_unique
    open_at, close_at = market.session_open(GAP), market.session_close(GAP)
    result = []
    for offset in (0, 1, 5, 15):
        accepted = rows.loc[(rows.timestamp >= open_at) & (rows.timestamp < close_at + pd.to_timedelta(offset, unit='m'))]
        result.append({'cutoff_minutes_after_close': offset, 'rows': len(accepted),
                       'first_timestamp': str(accepted.timestamp.iloc[0]), 'last_timestamp': str(accepted.timestamp.iloc[-1]),
                       'open': float(accepted.open.iloc[0]), 'high': float(accepted.high.max()),
                       'low': float(accepted.low.min()), 'close': float(accepted.close.iloc[-1]),
                       'volume': int(accepted.volume.sum())})
    return result


def run(vendor, references, recent, minutes):
    for name, expected in PINNED.items():
        checked(references / name, expected)
    market = xcals.get_calendar('XNYS', start='1991-12-01', end='1996-03-01')
    days = market.sessions_in_range('1992-01-01', '1996-02-29').tz_localize(None)
    signals = pd.read_csv(ROOT / 'research/stages/s02/extension_1990/diagnostic_253_monthly.csv', parse_dates=['date'])['date']
    signals = pd.DatetimeIndex(signals[signals.between(days[WINDOW - 1], days[-1])])
    links = read_mapping(references, pd.read_parquet(references / 'membership_intervals.parquet'), signals)
    labels = sorted(links.ticker.unique())
    old_path = checked(references / 'prices.parquet', ORIGINAL_PRICES_SHA)
    new_path = checked(recent, RECENT_SHA)
    old, new = (pd.read_parquet(path, columns=['date', 'ticker', *BAR], filters=[
        ('date', '>=', days[0]), ('date', '<=', days[-1]), ('ticker', 'in', labels),
    ]).sort_values(['date', 'ticker']).reset_index(drop=True) for path in (old_path, new_path))
    pd.testing.assert_frame_equal(old, new, check_exact=True)
    return {'new_johnbrick_asset_id': 803255999, 'new_johnbrick_sha256': RECENT_SHA,
            'unchanged_johnbrick_rows': len(old), 'compared_signals': len(signals),
            'yahoo': vendor_comparison(vendor, references, days, links),
            'gis_gap_minute_archive_sha256': MINUTE_SHA, 'gis_gap_minute_rows': minute_anchor(minutes, market)}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--vendor', type=Path, required=True)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--johnbrick-new', type=Path, required=True)
    parser.add_argument('--march-minutes', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.vendor, args.inputs, args.johnbrick_new, args.march_minutes), indent=2))
