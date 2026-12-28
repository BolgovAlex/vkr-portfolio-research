"""Verify six 253-session candle histories against the frozen early S02 universe."""

from argparse import ArgumentParser
import json
from pathlib import Path

import exchange_calendars as xcals
import pandas as pd

from tools.repro.s02_finnhub_window_screen import (
    BAR, CLOSE_REL_TOL, ORIGINAL_PRICES_SHA, PINNED, REPLAY_SHA, ROOT, WINDOW,
    daily_matrices, read_compressed_csv, read_mapping,
)
from tools.repro.s02_yahoo_nominal_probe import checked, nominal_quote, read_cmu, ordered_bars


S02 = ROOT / 'research/stages/s02/extension_1990'
OUT = S02 / 'yahoo_1996_expansion'
SIGNALS = pd.DatetimeIndex(['1996-01-31', '1996-02-29'])
MIN_NAMES = 200


def original_admission(inputs, replay, links, days):
    signals = pd.DatetimeIndex(links.date.unique()).sort_values()
    labels = links.ticker.unique().tolist()
    prices = pd.read_parquet(checked(inputs / 'prices.parquet', ORIGINAL_PRICES_SHA),
                             columns=['date', 'ticker', *BAR],
                             filters=[('date', '>=', days[0]), ('date', '<=', days[-1]), ('ticker', 'in', labels)])
    _, bars = daily_matrices(prices, days, 'ticker')
    base = bars.reindex(columns=labels, fill_value=False).rolling(WINDOW).sum().eq(WINDOW)
    baseline = pd.read_csv(S02 / 'monthly_dated_candles.csv', parse_dates=['date']).set_index('date')
    assert len(baseline) == 120 and baseline.members.eq(500).all()
    active = {day: set(group.ticker) for day, group in links.groupby('date')}
    admitted = {day: set(base.loc[day].loc[lambda s: s].index) & active[day] for day in signals}
    for source, expected in REPLAY_SHA.items():
        path = checked(replay / f'{source}_monthly_pairs.parquet', expected)
        pairs = pd.read_parquet(path, filters=[('date', 'in', signals.tolist())])
        for day, group in pairs.loc[pairs.valid_253].groupby('date'):
            one_alias = group.groupby('ticker').size().eq(1)
            admitted[day].update(one_alias.loc[one_alias].index)
    for day, names in admitted.items():
        assert names <= active[day] and len(names) == baseline.at[day, 'union_253']
    return baseline, admitted


def check_candidate(ticker, spec, quote_dir, links, days, crsp, cmu):
    label, permno = spec['released_label'], spec['permno']
    original_label = spec['historical_symbol']
    quote = checked(quote_dir / f'{ticker}.json', spec['sha256'])
    _, prices, corrections = nominal_quote(quote, days)
    selected = links.loc[links.ticker.eq(label)]
    assert list(selected.date) == list(SIGNALS)
    assert selected.permno.eq(permno).all()
    assert selected.aliases.map(lambda choices: original_label in choices).all()
    assert not selected.wrds_ticker_conflict.any()
    assert original_label == ticker or spec['dated_identity_sources']
    prc = crsp.loc[crsp.PERMNO.eq(permno) & crsp.PRC.gt(0)].set_index('date').PRC.reindex(days)
    cmu_history = cmu.loc[cmu.symbol.eq(original_label)].set_index('date').reindex(days)
    detail = {}
    for signal in SIGNALS:
        window = days[days.get_loc(signal)-WINDOW+1:days.get_loc(signal)+1]
        candle = prices.loc[window, BAR]
        anchors = cmu_history.loc[window, BAR]
        assert len(window) == WINDOW
        good_bars = ordered_bars(candle)
        close_error = (candle.close - prc.loc[window]).abs() / prc.loc[window]
        same = good_bars & close_error.le(CLOSE_REL_TOL)
        overlap = ordered_bars(anchors)
        agreement = (candle - anchors).abs().div(anchors).le(CLOSE_REL_TOL)
        detail[signal.date().isoformat()] = {
            'first_session': str(window[0].date()),
            'valid_ohlcv': int(good_bars.sum()),
            'positive_crsp_close': int(prc.loc[window].notna().sum()),
            'bars_matching_positive_crsp_close': int(same.sum()),
            'max_crsp_close_relative_error': float(close_error.max()),
            'valid_cmu_anchors': int(overlap.sum()),
            'matching_cmu_close_anchors': int((overlap & agreement.close).sum()),
            'matching_cmu_all_ohlcv_anchors': int((overlap & agreement.all(axis=1)).sum()),
            'qualifies': bool(same.all()),
        }
    return {'released_label': label, 'historical_symbol': original_label, 'permno': permno,
            'mapping_by_signal': list(selected.route), 'provider_corrections': corrections, 'windows': detail}


def run(inputs, replay, quote_dir):
    spec = json.loads((OUT / 'sources.json').read_text())
    for name, expected in PINNED.items():
        checked(inputs / name, expected)
    cmu_path = checked(inputs / 'cmu_history.tar.gz', spec['cmu_archive_sha256'])
    market = xcals.get_calendar('XNYS', start='1994-01-01', end='1996-02-29')
    dates = market.sessions.tz_localize(None)
    days = dates[dates.get_loc(SIGNALS[0])-WINDOW+1:]
    assert days[-1] == SIGNALS[-1]
    links = read_mapping(inputs, pd.read_parquet(inputs / 'membership_intervals.parquet'), SIGNALS)
    assert links.groupby('date').size().eq(500).all()
    assert links.permno.notna().all() and not links.duplicated(['date', 'permno']).any()
    baseline, admitted = original_admission(inputs, replay, links, days)
    quotes = spec['quotes']
    crsp = read_compressed_csv(inputs / 'crsp-kaggle-meliodaz.zip', days, 'PERMNO',
                               {q['permno'] for q in quotes.values()}, ['date', 'PERMNO', 'PRC'])
    crsp = crsp.drop_duplicates(['date', 'PERMNO'], keep=False)
    cmu = read_cmu(cmu_path, days, {q['historical_symbol'] for q in quotes.values()})
    cmu = cmu.drop_duplicates(['date', 'symbol'], keep=False)
    evidence = {ticker: check_candidate(ticker, quote, quote_dir, links, days, crsp, cmu)
                for ticker, quote in quotes.items()}
    updated = baseline.union_253.copy()
    changes = {}
    for day in SIGNALS:
        key = day.date().isoformat()
        prior = admitted[day]
        candidates = {item['released_label'] for item in evidence.values() if item['windows'][key]['qualifies']}
        added = candidates - prior
        keys = links.loc[links.date.eq(day)].set_index('ticker').permno
        updated.loc[day] = len(prior | added)
        changes[key] = {'expected_constituents': len(keys), 'original_count': len(prior),
                        'added': {name: int(keys[name]) for name in sorted(added)},
                        'augmented_count': len(prior | added), 'admitted': bool(updated.loc[day] >= MIN_NAMES),
                        'count_without_new_linde_praxair': len(prior | (added - {'LIN'}))}
    return {'minimum_names': MIN_NAMES, 'close_relative_tolerance': CLOSE_REL_TOL,
            'months': len(baseline), 'admitted_months_original': int(baseline.union_253.ge(MIN_NAMES).sum()),
            'admitted_months_augmented': int(updated.ge(MIN_NAMES).sum()),
            'new_admissions': updated.index[updated.ge(MIN_NAMES) & baseline.union_253.lt(MIN_NAMES)].strftime('%Y-%m-%d').tolist(),
            'windows': changes, 'quotes': evidence}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ('inputs', 'audit-output', 'quotes'):
        parser.add_argument(f'--{name}', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(run(args.inputs, args.audit_output, args.quotes), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert (OUT / 'result.json').read_text() == payload
    else:
        print(payload, end='')


if __name__ == '__main__':
    main()
