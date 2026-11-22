"""Causal joint SPY, SHY, IEF and cash scenarios for the VaR-cushion replay."""

import csv
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from tools.stage_close.s03 import ROOT, file_info, load_json


MARKET = ROOT / 'data/long_history/market/sessions.csv'
MARKET_MANIFEST = MARKET.with_name('manifest.json')
OUT = ROOT / 'research/goal_based_portfolio/dynamic_cushion'
SHY = OUT.parent / 'regime_var/shy_nav_pre2020.csv'
IEF = OUT / 'ief_nav.csv'
CASH = OUT / 'cash_rate.csv'
ASSET_RECEIPT = OUT / 'asset_receipt.json'
FIRST = '2002-07-22'
LAST = '2019-12-31'
ASSETS = ('SPY', 'SHY', 'IEF')
HORIZON = 252
BLOCK = 21
STRESS_DRAWDOWN = .10


def series_rows(path, fields, through):
    """Only convert the requested market fields through the inclusive cutoff."""
    seen = ''
    with path.open(encoding='utf-8', newline='') as source:
        for row in csv.DictReader(source):
            day = row['date']
            if day > through:
                break
            if day <= seen:
                raise ValueError(f'Nonincreasing or duplicated source dates in {path.name}')
            seen = day
            if day >= FIRST:
                yield day, tuple(float(row[field]) for field in fields)


def load_joint_inputs(through=LAST):
    """Return common closing levels, ending-date cash factors, and pinned inputs."""
    cutoff = str(pd.Timestamp(through).date())
    if not FIRST <= cutoff <= LAST:
        raise ValueError(f'Joint scenario cutoff must be within {FIRST} through {LAST}')
    market_receipt = file_info(MARKET)
    if market_receipt not in load_json(MARKET_MANIFEST)['outputs']:
        raise ValueError('SPY and cash sessions differ from the frozen market manifest')
    market = dict(series_rows(MARKET, ('adjusted_close',), cutoff))
    shy = dict(series_rows(SHY, ('nav_total_return_index',), cutoff))
    ief = dict(series_rows(IEF, ('nav_total_return_index',), cutoff))
    lagged_cash = dict(series_rows(CASH, ('cash_return',), cutoff))
    days = list(market)
    if not (days and days[0] == FIRST and market.keys() == shy.keys() == ief.keys() == lagged_cash.keys()):
        sources = (('SHY', shy), ('IEF', ief), ('cash', lagged_cash))
        missing = {name: sorted(market.keys() - rows.keys())[:5] for name, rows in sources}
        raise ValueError(f'Incomplete common market, NAV and cash dates: {missing}')
    prices = np.column_stack([[rows[day][0] for day in days] for rows in (market, shy, ief)])
    cash = 1 + np.asarray([lagged_cash[day][0] for day in days])
    if not all(np.isfinite(item).all() and (item > 0).all() for item in (prices, cash)):
        raise ValueError('Every closing level and cash gross factor must be finite and positive')
    shy_receipt = SHY.with_name('shy_nav_receipt.json')
    if load_json(shy_receipt)['output'] != file_info(SHY):
        raise ValueError('SHY normalized return file does not match its validation receipt')
    source_files = [file_info(path) for path in (IEF, CASH)]
    if load_json(ASSET_RECEIPT)['outputs'] != source_files:
        raise ValueError('IEF or lagged cash source does not match its validation receipt')
    receipts = [market_receipt, *source_files, *(file_info(path) for path in (
        MARKET_MANIFEST, SHY, shy_receipt, ASSET_RECEIPT, Path(__file__),
    ))]
    return {'dates': np.asarray(days), 'levels': prices, 'cash_gross': cash, 'assets': ASSETS}, receipts


def _eligible(data, as_of, regime, width):
    cutoff = str(pd.Timestamp(as_of).date())
    end = int(np.searchsorted(data['dates'], cutoff, side='right'))
    if end < width + 1:
        raise ValueError(f'Insufficient closes for {width} return sessions through {cutoff}')
    if cutoff > data['dates'][-1]:
        raise ValueError(f'Requested origin {cutoff} after the sourced market close {data["dates"][-1]}')
    market = sliding_window_view(data['levels'][:end, 0], width + 1)
    drawdowns = 1 - market / np.maximum.accumulate(market, axis=1)
    starts = np.arange(len(market))
    troughs = drawdowns.argmax(axis=1)
    maximum = drawdowns[starts, troughs]
    if regime == 'crisis':
        eligible = starts[maximum >= STRESS_DRAWDOWN]
    elif regime == 'calm':
        eligible = starts[maximum < STRESS_DRAWDOWN]
    elif regime == 'all':
        eligible = starts
    else:
        raise ValueError(f'Unknown source regime: {regime}')
    return eligible, maximum, starts + troughs


def source_coverage(data, as_of, width=HORIZON):
    all_starts, maximum, troughs = _eligible(data, as_of, 'all', width)
    crisis = maximum >= STRESS_DRAWDOWN
    dates = data['dates']
    trough_years = Counter(day[:4] for day in dates[troughs[crisis]])
    return {
        'first_close': str(dates[all_starts[0]]),
        'last_close': str(dates[all_starts[-1] + width]),
        'return_sessions_per_window': width,
        'overlapping_windows': len(all_starts),
        'crisis_windows': int(crisis.sum()),
        'crisis_threshold': STRESS_DRAWDOWN,
        'crisis_windows_by_trough_year': dict(sorted(trough_years.items())),
        'distinct_crisis_trough_dates': len(set(troughs[crisis])),
        'max_spy_drawdown': float(maximum.max()),
    }


def _draw(data, as_of, regime, count, seed, width):
    if count < 1 or HORIZON % width:
        raise ValueError('Require a positive path count and a block size dividing the annual horizon')
    eligible, maximum, _ = _eligible(data, as_of, regime, width)
    if not len(eligible):
        raise ValueError(f'No {regime} windows of {width} sessions available on {as_of}')
    starts = np.random.default_rng(seed).choice(eligible, size=(count, HORIZON // width), replace=True)
    ending_rows = starts[..., None] + np.arange(1, width + 1)
    closes = data['levels']
    asset_gross = closes[ending_rows] / closes[ending_rows - 1]
    asset_gross = asset_gross.reshape(count, HORIZON, len(data['assets']))
    prices = np.ones((count, HORIZON + 1, len(data['assets'])))
    prices[:, 1:] = np.cumprod(asset_gross, axis=1)
    cash_gross = data['cash_gross'][ending_rows].reshape(count, HORIZON)
    np.testing.assert_allclose(
        prices[:, width::width] / prices[:, :-1:width], closes[starts + width] / closes[starts],
        atol=2e-12, rtol=2e-12,
    )
    last_source = data['dates'][starts.max() + width]
    assert last_source <= str(pd.Timestamp(as_of).date())
    return prices, {
        'market_starts': starts,
        'cash_gross': cash_gross,
        'source_max_drawdowns': maximum[starts],
        'latest_sampled_close': str(last_source),
    }


def draw_paths(data, as_of, regime, count, seed):
    """Draw twelve synchronous 21-session blocks; a crisis label applies to every block."""
    return _draw(data, as_of, regime, count, seed, BLOCK)


def draw_annual_windows(data, as_of, regime, count, seed):
    """Draw one intact synchronous 252-session window per path."""
    return _draw(data, as_of, regime, count, seed, HORIZON)
