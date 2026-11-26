"""Рыночный фактор, датированные цены и совместное состояние исполнения."""

import csv
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd


HERE = Path(__file__).resolve().parent
PROTOCOL = HERE / 'price_protocol.json'
MARK = 'nominal_close_candidate_usd'
ACCESS = ('published', 'market_sensitive')


def load_plan():
    return json.loads(PROTOCOL.read_text())


def benchmark(plan):
    path = Path(plan['benchmark'])
    with path.open(newline='') as handle:
        rows = [(pd.Timestamp(row['date']), float(row['adjusted_close'])) for row in csv.DictReader(handle)
                if row['date'] <= max(plan['calendar_check'].values())]
    series = pd.Series(dict(rows), dtype=float)
    assert series.index.is_unique and series.index.is_monotonic_increasing and len(series) == len(rows)
    assert np.isfinite(series).all() and (series > 0).all()
    return series, sha256(path.read_bytes()).hexdigest()


def calibration(plan, prices, digest):
    fit = prices.loc[slice(*plan['market_fit'])]
    horizon = plan['horizon']
    candidates = []
    for start in range(0, len(fit) - horizon, horizon):
        tape = fit.iloc[start:start + horizon + 1]
        growth = tape / tape.iloc[0]
        candidates.append({
            'from': tape.index[0].date().isoformat(), 'through': tape.index[-1].date().isoformat(),
            'terminal_gross': float(growth.iloc[-1]), 'levels': growth.tolist(),
        })
    ranked = sorted(candidates, key=lambda row: (row['terminal_gross'], row['from']))
    assert sum(plan['market_buckets_by_terminal_rank']) == len(ranked)
    first = 0
    regimes = []
    for ordinal, size in enumerate(plan['market_buckets_by_terminal_rank']):
        cohort = ranked[first:first + size]
        representative = cohort[(size - 1) // 2]
        regimes.append({'id': ordinal, 'weight': str(Fraction(size, len(ranked))), **representative})
        first += size
    holding = plan['access_rolling_sessions']
    threshold = float(np.quantile(fit.pct_change(holding).dropna(), plan['access_threshold_empirical_quantile'],
                                 method='inverted_cdf'))
    assert threshold < 0
    return {
        'benchmark_sha256': digest, 'market_fit_observations': len(fit),
        'donor_terminal_returns': [{key: value for key, value in row.items() if key != 'levels'} for row in ranked],
        'regimes': regimes, 'access_return_threshold': threshold,
    }


def replace_market(tape, windows, dates, price_history, factor_year, retained_sessions, access_rule, threshold):
    marks, events, signals, clocks, releases, quotes, halts, trade_keys, universe, files = tape
    dates = pd.DatetimeIndex(dates)
    native = price_history.loc[dates]
    synthetic = pd.Series(factor_year['levels'], index=dates)
    scale = synthetic / (native / native.iloc[0])
    assert len(scale) == len(clocks) and scale.iloc[0] == 1 and np.isfinite(scale).all() and (scale > 0).all()
    nominal = marks.copy()
    factors = scale.reindex(marks.index.get_level_values('date'), fill_value=1).to_numpy()
    changed = factors != 1
    before = marks.loc[changed, MARK]
    after = (before * factors[changed]).round(2)
    assert before.isna().equals(after.isna()) and (after.dropna() > 0).all()
    nominal.loc[changed, MARK] = after

    modeled, references = {}, {}
    for day, (names, values) in windows.items():
        stamp = pd.Timestamp(day)
        lookback = price_history.loc[:stamp].tail(retained_sessions).index
        assert len(lookback) == len(values) and lookback[-1] == stamp
        row_factors = scale.reindex(lookback, fill_value=1).to_numpy()
        modeled[day] = names, values * row_factors[:, None]
        frame = signals[day]
        if scale.loc[stamp] == 1:
            references[day] = frame
        else:
            references[day] = frame.copy()
            old = frame['close_nominal_candidate_usd']
            new = (old * scale.loc[stamp]).round(2)
            assert old.isna().equals(new.isna()) and (new.dropna() > 0).all()
            references[day]['close_nominal_candidate_usd'] = new

    execution = pd.DatetimeIndex(pd.Timestamp(frame.next_scheduled_session.iloc[0]) for frame in signals.values())
    domain = synthetic.pct_change(access_rule).loc[execution]
    unavailable = {stamp.date() for stamp, value in domain.items() if value <= threshold}
    disrupted = {pair for pair in trade_keys if pair[0] not in unavailable}
    normal = (nominal, events, references, clocks, releases, quotes, halts, trade_keys, universe, files)
    limited = (*normal[:7], disrupted, *normal[8:])
    prices_receipt = {
        'native_terminal_gross': float(native.iloc[-1] / native.iloc[0]),
        'modeled_terminal_gross': float(synthetic.iloc[-1]),
        'scale_terminal': float(scale.iloc[-1]),
        'scale_range': [float(scale.min()), float(scale.max())],
        'removed_native_trade_keys': len(trade_keys - disrupted),
        'blocked_execution_dates': [day.isoformat() for day in sorted(unavailable)],
    }
    return dict(zip(ACCESS, (normal, limited), strict=True)), modeled, prices_receipt


def weights(plan, calibrated, calendars):
    probability = Fraction(plan['access_scenario_probability'])
    return {
        (origin, regime['id'], state):
        Fraction(regime['weight']) * (1 - probability if state == ACCESS[0] else probability) / len(calendars)
        for origin in calendars for regime in calibrated['regimes'] for state in ACCESS
    }
