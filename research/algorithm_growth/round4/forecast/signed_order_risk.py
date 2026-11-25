"""Check joint variance forecasts against archived signed Markowitz proposals."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from collections import Counter
from decimal import Decimal
from hashlib import file_digest, sha256
import gzip
import json
from math import log
from pathlib import Path
from statistics import NormalDist, mean

import exchange_calendars as xcals
import numpy as np
import pandas as pd


HERE = Path(__file__).resolve().parent
NORMAL = NormalDist()
TAU = .95
Z = NORMAL.inv_cdf(TAU)
CANDIDATE = 'asymmetric'
PARENTS = ('ewma', 'uniform')
ARMS = (*PARENTS, 'half', CANDIDATE)


def checked_paths(root, files):
    paths = [root / name for name in files]
    for source, digest in zip(paths, files.values(), strict=True):
        with source.open('rb') as stream:
            assert file_digest(stream, 'sha256').hexdigest() == digest, source
    return paths


def conflict(known, ticker, identifier, lower, upper):
    dates, issue = known[ticker]
    left, right = bisect_left(dates, lower), bisect_right(dates, upper)
    return any(other != identifier for other in issue[left:right])


def window_inputs(prices, roster, windows):
    begin = pd.Timestamp(windows['query_start'])
    finish = pd.Timestamp(windows['last_available'])
    trade_calendar = xcals.get_calendar(windows['calendar'], start=begin, end=finish)
    calendar = trade_calendar.sessions.tz_localize(None)
    panel = pd.read_parquet(prices, columns=['date', 'ticker', 'adj_close'],
                           filters=[('date', '>=', begin), ('date', '<=', finish)])
    panel = panel.pivot(index='date', columns='ticker', values='adj_close').reindex(calendar)
    admissions = pd.read_parquet(roster, filters=[('signal_date', '>=', begin), ('signal_date', '<=', finish)])
    admissions = admissions.loc[admissions.membership_cohort.eq('SPY')]
    for col in ('membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc'):
        assert admissions[col].le(admissions.signal_at_utc).all()
    table = {day: group.set_index('security_id', verify_integrity=True)
             for day, group in admissions.groupby('signal_date', sort=True)}
    known = {ticker: (part.signal_date.tolist(), part.security_id.tolist())
             for ticker, part in admissions.sort_values('signal_date').groupby('provider_ticker')}
    return trade_calendar, calendar, panel, table, known


def score(loss, threshold, realized_square, variance, nav, gross, horizon):
    scale = gross * float(np.sqrt(horizon * variance))
    quantile = Z * scale
    probability = NORMAL.cdf(-threshold / scale)
    delta = loss - quantile
    pinball = max(TAU * delta, (TAU - 1) * delta)
    ratio = realized_square / variance
    return {'var95_usd': quantile, 'probability_over_budget': probability, 'var95_exception': int(loss > quantile),
            'pinball_usd': pinball, 'pinball_nav': pinball / nav,
            'budget_brier': (int(loss > threshold) - probability) ** 2, 'qlike': ratio - log(ratio) - 1}


def rows_for_book(book, case, window, cache):
    trade_calendar, calendar, panel, roster, known = cache
    lookback, horizon = window['lookback_sessions'], window['horizon_sessions']
    decays = .94 ** np.arange(lookback - 1, -1, -1)
    decays /= decays.sum()
    out = []
    for date, orders in case['orders_common']:
        signal = pd.Timestamp(date)
        row = {'book': book, 'date': date, 'orders': len(orders)}
        out.append(row)
        if not orders:
            row['status'] = 'no_orders'
            continue
        at = calendar.get_loc(signal)
        assert at >= lookback and at + horizon < len(calendar)
        origin, future_end = calendar[at - lookback], calendar[at + horizon]
        signal_nav = float(Decimal(case['decisions'][date]['signal_nav_usd']))
        assert signal_nav > 0
        current = pd.Series({key: float(Decimal(qty) * Decimal(limit)) for key, qty, limit in orders})
        gross = float(current.abs().sum())
        assert gross > 0 and len(current) == len(orders)
        day_roster = roster[signal]
        assert day_roster.signal_at_utc.min() >= trade_calendar.session_close(signal)
        logical = day_roster.loc[~day_roster.provider_ticker.duplicated(keep=False), 'provider_ticker']
        logical = logical.reindex(current.index).dropna()
        valid = [(ticker in panel.columns and not conflict(known, ticker, key, origin, signal))
                 for key, ticker in logical.items()]
        logical = logical.loc[valid]
        history = panel.iloc[at-lookback:at+1][logical.tolist()]
        assert len(history) == lookback + 1
        support = (np.isfinite(history).all() & history.gt(0).all()).to_numpy()
        logical = logical.loc[support]
        amounts = current.loc[logical.index].to_numpy()
        retained = float(np.abs(amounts).sum())
        row.update(original_gross_usd=gross, retained_gross_usd=retained, coverage=retained/gross,
                   signal_nav_usd=signal_nav, retained_orders=len(logical))
        if retained / gross < window['supported_gross_fraction']:
            row['status'] = 'insufficient_signal_support'
            continue
        h = history[logical.tolist()].to_numpy()
        direction = ((h[1:] / h[:-1] - 1) @ amounts) / retained
        squared = direction ** 2
        recent, flat = float(decays @ squared), float(np.mean(squared))
        assert recent > 0 and flat > 0
        half = (recent + flat) / 2
        direct = {'ewma': recent, 'uniform': flat, 'half': half, 'asymmetric': half if recent/flat < .8 else recent}
        row.update(forecasts=direct, recent_flat_ratio=recent/flat,
                   asymmetric_mixes=recent/flat < .8, mixed_sign=bool((amounts<0).any() and (amounts>0).any()))
        if any(conflict(known, ticker, key, signal, future_end) for key, ticker in logical.items()):
            row['status'] = 'outcome_identity_conflict'
            continue
        future = panel.iloc[at:at+horizon+1][logical.tolist()].to_numpy()
        if not np.isfinite(future).all() or (future <= 0).any():
            row['status'] = 'outcome_marks_incomplete'
            continue
        adj = (future[-1] / future[0] - 1)
        loss = -float(adj @ amounts)
        realized_daily = ((future[1:] / future[:-1] - 1) @ amounts) / retained
        realized_square = float(np.mean(realized_daily ** 2))
        threshold = .01 * signal_nav
        row.update(status='scored', terminal_date=str(future_end.date()), realized_dollar_loss=loss,
                   budget_usd=threshold, exceeds_budget=int(loss > threshold), realized_second_moment=realized_square,
                   scores={name: score(loss, threshold, realized_square, variance, signal_nav, retained, horizon)
                           for name, variance in direct.items()})
    return out


def summarize(rows):
    active = [x for x in rows if x['status'] == 'scored']
    if not active:
        return {'dates': 0}
    return {'dates': len(active), 'mixed_sign_dates': sum(x['mixed_sign'] for x in active),
            'events_above_budget': sum(x['exceeds_budget'] for x in active),
            'scores': {k: {m: mean(x['scores'][k][m] for x in active)
                           for m in ('pinball_usd', 'pinball_nav', 'qlike', 'budget_brier')}
                       for k in ARMS},
            'exceptions': {k: sum(x['scores'][k]['var95_exception'] for x in active) for k in ARMS}}


def paired_bootstrap(rows):
    rng = np.random.default_rng(4701)
    width, draws = 3, 4000
    samples = {k: [] for k in PARENTS}
    for book in dict.fromkeys(row['book'] for row in rows):
        cohort = [row for row in rows if row['book'] == book]
        first, last = cohort[0]['date'], cohort[-1]['date']
        months = pd.period_range(first, last, freq='M')
        active = [row for row in cohort if row['status'] == 'scored']
        positions = months.get_indexer([pd.Period(row['date'], freq='M') for row in active])
        assert (positions >= 0).all() and len(np.unique(positions)) == len(active)
        starts = rng.integers(0, len(months), (draws, (len(months) + width - 1)//width, 1))
        selected = ((starts + np.arange(width)) % len(months)).reshape(draws, -1)[:, :len(months)]
        for k in PARENTS:
            series = np.full(len(months), np.nan)
            series[positions] = [v['scores'][CANDIDATE]['pinball_nav']-v['scores'][k]['pinball_nav'] for v in active]
            samples[k].append(series[selected])
    return {p: np.quantile(np.nanmean(np.column_stack(s), axis=1), [.025,.975]).tolist()
            for p,s in samples.items()}


def run(root, protocol):
    older, wide, prices, roster = checked_paths(root, protocol['inputs'])
    with gzip.open(older) as file:
        old = json.load(file)['methods']['markowitz']
    with gzip.open(wide) as file:
        recent = json.load(file)['pvh_cases']['2020-03-19']['methods']['markowitz']
    windows = protocol['windows']
    data = window_inputs(prices, roster, windows)
    books = {'2017_2019': old, '2020': recent}
    rows = [row for label, case in books.items() for row in rows_for_book(label, case, windows, data)]
    active = [row for row in rows if row['status'] == 'scored']
    total = summarize(active)
    calendar = {label: summarize([row for row in rows if row['book'] == label]) for label in books}
    state = {label: summarize([row for row in active if row['asymmetric_mixes'] is mixes])
             for label, mixes in [('asymmetric_changes_ewma', True), ('unmodified_ewma', False)]}
    mixed_sign = summarize([row for row in active if row['mixed_sign']])
    primary = 'pinball_nav'
    improvement = {p: 1-total['scores'][CANDIDATE][primary]/total['scores'][p][primary] for p in PARENTS}
    passed = min(improvement.values()) >= .05 and all(
        b['dates'] >= 10 and b['scores'][CANDIDATE][primary] <= min(b['scores'][p][primary] for p in PARENTS)
        for b in calendar.values())
    return {'id': protocol['id'], 'script_sha256': sha256(Path(__file__).read_bytes()).hexdigest(),
            'protocol_sha256': sha256((HERE/'protocol.json').read_bytes()).hexdigest(),
            'statuses': dict(Counter(row['status'] for row in rows)), 'summary': total, 'by_book': calendar,
            'by_signal_state': state, 'mixed_sign_only': mixed_sign, 'relative_gain_asymmetric_primary': improvement,
            'paired_block_95pct_descriptive_asymmetric_minus_parents': paired_bootstrap(rows),
            'provisional_pass': passed, 'rows': rows}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run(args.root, json.loads((HERE/'protocol.json').read_text()))
    target = HERE/'result.json'
    if args.check:
        assert json.loads(target.read_text()) == result
    else:
        target.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(json.dumps({k:v for k,v in result.items() if k!='rows'}))


if __name__ == '__main__':
    main()
