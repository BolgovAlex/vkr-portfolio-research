"""Transfer intact pre-2020 SPY annual paths to the fixed nominal 2020 basket."""

import csv
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from tools import s06_scenarios
from tools.stage_close.s03 import ROOT, file_info, load_json


ORIGIN = '2019-12-31'
FIRST_MARK = '1999-01-04'
HORIZON = 252
BLOCK = 21
CRISIS_DRAWDOWN = .20
MARKET = ROOT / 'data/long_history/market/sessions.csv'
MARKET_MANIFEST = MARKET.with_name('manifest.json')
BASKET_SOURCE = ROOT / 'research/goal_based_portfolio/experiment01/historical_inputs.json'


def read_market(path=MARKET):
    dates, levels = [], []
    with path.open(encoding='utf-8', newline='') as source:
        for row in csv.DictReader(source):
            day = row['date']
            if day > ORIGIN:
                break
            if day >= FIRST_MARK:
                dates.append(day)
                levels.append(float(row['adjusted_close']))
    levels = np.asarray(levels)
    if not (dates and dates[0] == FIRST_MARK and dates[-1] == ORIGIN
            and dates == sorted(set(dates)) and np.isfinite(levels).all() and (levels > 0).all()):
        raise ValueError('Expected positive, unique SPY marks from 1999-01-04 through 2019-12-31')
    return np.asarray(dates), levels


def equity_fit(history, spy):
    """OLS market slopes from the common past; omit one-year stock-specific drift."""
    spy_returns = np.diff(np.log(spy))
    stock_returns = np.diff(np.log(history), axis=0)
    centered = spy_returns - spy_returns.mean()
    denominator = centered @ centered
    if denominator <= 0:
        raise ValueError('The 252-session market fit has zero variance')
    beta = centered @ stock_returns / denominator
    residuals = stock_returns - spy_returns[:, None] * beta
    blocks = sliding_window_view(residuals, BLOCK, axis=0).transpose(0, 2, 1)
    center = blocks.mean(axis=(0, 1))
    blocks = np.ascontiguousarray(blocks - center)
    np.testing.assert_allclose(blocks.mean(axis=(0, 1)), 0., atol=1e-14, rtol=0.)
    np.testing.assert_allclose(centered @ residuals, 0., atol=1e-14, rtol=0.)
    return beta, blocks


def market_windows(levels):
    windows = sliding_window_view(levels, HORIZON + 1)
    drawdown = 1 - windows / np.maximum.accumulate(windows, axis=1)
    trough = drawdown.argmax(axis=1)
    starts = np.arange(len(windows))
    return drawdown[starts, trough], starts + trough


def load_regime_inputs():
    """Return the scenario context and source receipts without reading later prices."""
    market_receipt = file_info(MARKET)
    if market_receipt not in load_json(MARKET_MANIFEST)['outputs']:
        raise ValueError('SPY reference sessions differ from the frozen market manifest')
    dates, spy = read_market()
    basket = load_json(BASKET_SOURCE)['windows'][0]
    if basket['origin'] != ORIGIN or len(basket['basket']) != 16:
        raise ValueError('The preserved nominal basket does not match the intended signal')
    keys = tuple(item['security_id'] for item in basket['basket'])
    tickers = tuple(item['ticker'] for item in basket['basket'])
    rule = {
        **load_json(s06_scenarios.PROTOCOL),
        'price_archive_read_from': str(dates[-HORIZON - 1]),
        'signals_start': ORIGIN,
        'development_end': ORIGIN,
    }
    calendar, roster, adjusted, receipts = s06_scenarios.load_frozen_inputs(rule)
    admitted = roster.set_index('security_id').loc[list(keys), 'provider_ticker']
    if tuple(admitted) != tickers:
        raise ValueError('Analytical issue-to-provider mapping differs from the frozen nominal basket')
    fit_dates = pd.DatetimeIndex(dates[-HORIZON - 1:])
    origin_mark = pd.Timestamp(ORIGIN)
    assert adjusted.index.equals(fit_dates)
    assert calendar.daily_bar_available_at_utc.le(calendar.loc[origin_mark, 'signal_at_utc']).all()
    history = np.ascontiguousarray(adjusted.loc[fit_dates, list(tickers)].to_numpy(dtype=float))
    if not (history.shape == (HORIZON + 1, 16) and np.isfinite(history).all() and (history > 0).all()):
        raise ValueError('Incomplete, nonpositive or misaligned stock history at the frozen origin')
    beta, residual_blocks = equity_fit(history, spy[-HORIZON - 1:])
    max_drawdown, troughs = market_windows(spy)
    context = {
        'origin': ORIGIN,
        'keys': keys,
        'tickers': tickers,
        'history': history,
        'market_dates': dates,
        'market_levels': spy,
        'market_max_drawdown': max_drawdown,
        'market_troughs': troughs,
        'beta': beta,
        'residual_blocks': residual_blocks,
    }
    sources = {item['path']: item for item in (
        *receipts, market_receipt, file_info(MARKET_MANIFEST), file_info(BASKET_SOURCE),
        file_info(s06_scenarios.PROTOCOL), file_info(Path(__file__)),
    )}
    return context, list(sources.values())


def eligible_market_windows(context, regime, first_source_close=None):
    if regime not in ('all', 'crisis', 'calm'):
        raise ValueError(f'Unknown SPY annual path law: {regime}')
    drawdown = context['market_max_drawdown']
    dates = context['market_dates'][:len(drawdown)]
    eligible = np.ones(len(drawdown), dtype=bool) if first_source_close is None else dates >= first_source_close
    if regime == 'crisis':
        eligible &= drawdown >= CRISIS_DRAWDOWN
    elif regime == 'calm':
        eligible &= drawdown < CRISIS_DRAWDOWN
    return np.flatnonzero(eligible)


def source_summary(context, first_source_close=None):
    all_starts = eligible_market_windows(context, 'all', first_source_close)
    crisis_starts = eligible_market_windows(context, 'crisis', first_source_close)
    if not all_starts.size:
        raise ValueError('No full market years remain after the common source cutoff')
    dates = context['market_dates']
    extrema = context['market_max_drawdown'][all_starts]
    crisis_troughs = dates[context['market_troughs'][crisis_starts]]
    return {
        'first_source_close': str(dates[all_starts[0]]),
        'last_source_close': str(dates[all_starts[-1] + HORIZON]),
        'equity_fit_first_close': str(dates[-HORIZON - 1]),
        'equity_fit_last_close': str(dates[-1]),
        'overlapping_market_years': len(all_starts),
        'crisis_year_windows': len(crisis_starts),
        'crisis_threshold': CRISIS_DRAWDOWN,
        'historical_crisis_window_share': len(crisis_starts) / len(all_starts),
        'crisis_windows_by_trough_calendar_year': dict(sorted(Counter(day[:4] for day in crisis_troughs).items())),
        'worst_market_drawdown': float(extrema.max()),
        'available_joint_residual_blocks': len(context['residual_blocks']),
        'market_betas_by_ticker': dict(zip(context['tickers'], context['beta'].tolist(), strict=True)),
    }


def draw_regime_paths(context, regime, count, seed, *, first_source_close=None):
    """Draw whole market years and independent blocks of joint stock residuals."""
    eligible = eligible_market_windows(context, regime, first_source_close)
    if not eligible.size or count < 1:
        raise ValueError('A path sample requires positive count and eligible market years')
    market_seed, residual_seed = np.random.SeedSequence(seed).spawn(2)
    market_starts = np.random.default_rng(market_seed).choice(eligible, size=count, replace=True)
    residual_blocks = context['residual_blocks']
    residual_starts = np.random.default_rng(residual_seed).integers(
        len(residual_blocks), size=(count, HORIZON // BLOCK),
    )
    daily_index = market_starts[:, None] + np.arange(HORIZON + 1)
    market = context['market_levels'][daily_index]
    market_daily = np.diff(np.log(market), axis=1)
    log_changes = np.diff(np.log(context['market_levels']))
    reference = np.std(log_changes[-HORIZON:], ddof=1)
    assert reference > 0
    volatility = np.full(len(log_changes) + 1, reference)
    volatility[BLOCK:] = sliding_window_view(log_changes, BLOCK).std(axis=1, ddof=1)
    # Before a day's return, use the volatility observed through the prior close.
    scale = np.clip(volatility[daily_index[:, :-1]] / reference, .75, 2.)
    residual_daily = residual_blocks[residual_starts].reshape(count, HORIZON, len(context['keys']))
    residual_daily = residual_daily * scale[..., None]
    log_path = market_daily[:, :, None] * context['beta'] + residual_daily
    prices = np.ones((count, HORIZON + 1, len(context['keys'])))
    prices[:, 1:] = np.exp(np.cumsum(log_path, axis=1))
    np.testing.assert_allclose(prices[:, -1], (
        (market[:, -1, None] / market[:, :1]) ** context['beta'] * np.exp(residual_daily.sum(axis=1))
    ), rtol=1e-12, atol=1e-12)
    if not np.isfinite(prices).all() or np.any(prices <= 0):
        raise ValueError('Regime transfer produced an invalid synthetic price')
    return prices, {
        'market_starts': market_starts,
        'residual_starts': residual_starts,
        'residual_volatility_scale_range': (float(scale.min()), float(scale.max())),
        'market_max_drawdown': context['market_max_drawdown'][market_starts],
    }
