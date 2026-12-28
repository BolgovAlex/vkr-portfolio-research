"""Compare defensive sleeves while preserving the archived S07 accounting code."""

from collections import defaultdict
from csv import DictReader
from itertools import product
from pathlib import Path
import json
import platform

import numpy as np
import pandas as pd

from tools.s07 import partial_rebalance as core


ROOT = core.ROOT
OUT = ROOT / 'research/studies/drawdown_control'
RESULT = OUT / 'trial'
INPUT = OUT / 'inputs/defensive_funds.csv'


def read_targets(source, calendar, windows, cfg):
    baseline = core.s02.read_json(source.read(core.OUT / 'result.json'))
    file = source.read(core.OUT / 'targets.csv')
    assert core.s02.checksum(file) == baseline['output_sha256']['targets.csv']
    assert baseline['code_sha256'][Path(core.__file__).relative_to(ROOT).as_posix()] == core.s02.checksum(
        source.read(core.__file__))
    overlay = core.s02.read_json(source.read(core.OUT / 'terminal_status_protocol.json'))
    suspended_on = pd.Timestamp(overlay['signal'])
    suspended = overlay['security_id']
    assert pd.Timestamp(overlay['suspension_accepted_at_utc']) < calendar.at[suspended_on, 'signal_at_utc']
    assert calendar.index[calendar.index.get_loc(suspended_on) + 1] == pd.Timestamp(overlay['first_untradable_session'])
    saved = pd.read_csv(file, parse_dates=['signal'], float_precision='round_trip')
    dates = calendar.loc[cfg['first_signal']:cfg['last_signal']].query('is_month_end').index
    assert saved.signal.drop_duplicates().tolist() == dates.tolist()
    targets = {}
    for day, group in saved.groupby('signal'):
        pool = windows.loc[windows.signal_date.eq(day)]
        aliases = dict(zip(pool.security_id, pool.provider_ticker))
        if day == suspended_on:
            assert aliases[suspended] == overlay['provider_ticker']
        weights = {method: group.set_index('security_id')[method].clip(lower=0)
                   for method in cfg['methods']}
        targets[day] = (aliases, weights)
    return targets, suspended_on, suspended


def set_mix(raw, cfg, method, equity_share, fund, suspended_on, suspended):
    output = {}
    for day, (aliases, weights) in raw.items():
        target = {}
        if equity_share:
            total = weights[method].sum()
            assert total > core.EPS
            target = (weights[method] * (equity_share / total)).to_dict()
            assert max(target.values()) <= 0.1 + core.EPS
            if day == suspended_on:
                target.pop(suspended, None)
        if fund != 'RF':
            aliases = {**aliases, f'FUND.{fund}': fund}
            target[f'FUND.{fund}'] = cfg['fund_share']
        output[day] = (aliases, {method: target})
    return output


def attach_funds_and_rf(source, cfg, calendar, equity, price_source):
    first = pd.Timestamp(cfg['first_signal'])
    end = pd.Timestamp(cfg['last_session'])
    days = calendar.loc[first:end].index
    manifest = core.s02.read_json(source.read(OUT / 'inputs/defensive_funds_manifest.json'))
    file = source.read(INPUT)
    assert core.s02.checksum(file) == manifest['output_sha256']
    raw = pd.read_csv(file, parse_dates=['date'])
    assert raw.date.max() <= end
    assert set(raw.ticker) == set(cfg['defensive_funds'])
    funds = raw.pivot(index='date', columns='ticker', values='nav_total_return_index').reindex(days)
    assert funds.notna().all().all() and funds.gt(0).all().all()
    assert not set(funds) & set(equity)
    rates = {}
    with source.read(core.s02.SESSION_FILE).open(encoding='utf-8-sig', newline='') as stream:
        for row in DictReader(stream):
            if row['date'] > cfg['last_session']:
                break
            if row['date'] >= cfg['first_signal']:
                rates[pd.Timestamp(row['date'])] = float(row['rf_fraction'])
    rf = pd.Series(rates).reindex(days)
    assert rf.notna().all() and rf.gt(-1).all()
    cash_index = (1 + rf).cumprod()
    cash_index /= cash_index.iloc[0]
    prices = pd.concat([equity.loc[days], funds], axis=1)
    sources = price_source.loc[days].assign(**{fund: 'blackrock_nav_gross' for fund in funds})
    return prices.div(cash_index, axis=0), sources, cash_index


def summarize(metrics, ledger):
    nav = ledger.nav.to_numpy()
    drawdowns = 1 - nav / np.maximum.accumulate(nav)
    trough = int(drawdowns.argmax())
    peak = int(nav[:trough + 1].argmax())
    reopened = np.flatnonzero(nav[trough:] >= nav[peak])
    return {**metrics, 'peak': ledger.day.iloc[peak].date().isoformat(),
            'trough': ledger.day.iloc[trough].date().isoformat(),
            'recovery_sessions_from_peak': int(trough + reopened[0] - peak) if len(reopened) else None,
            'days_above_5pct': int((drawdowns > 0.05).sum()),
            'days_above_10pct': int((drawdowns > 0.10).sum())}


def check_usd_account(cfg, ledger, raw_prices, cash_index, trades, submitted):
    """Check the numeraire replay in direct USD using only executable-path exports."""
    by_day = defaultdict(list)
    frozen = {(row['signal_day'], row['security_id']): row['submitted_units'] for row in submitted}
    next_day = dict(zip(raw_prices.index[:-1], raw_prices.index[1:]))
    for row in trades:
        assert next_day[row['signal_day']] == row['day']
        assert row['submitted_units'] == frozen[row['signal_day'], row['security_id']]
        by_day[row['day']].append(row)
    positions = defaultdict(float)
    cash = cfg['starting_cash']
    previous_index = cash_index.loc[ledger.day.iloc[0]]
    maximum_error = 0.
    for row in ledger.itertuples(index=False):
        index = cash_index.loc[row.day]
        cash *= index / previous_index
        previous_index = index
        prices = raw_prices.loc[row.day]
        charges = 0.
        for trade in by_day[row.day]:
            ticker = trade['provider_ticker']
            notional = prices.at[ticker] * trade['executed_units']
            charge = abs(notional) * cfg['fee_bps_per_side'] / 10000
            assert np.isclose(trade['fee_usd'], charge, rtol=1e-12, atol=1e-12)
            charges += charge
            positions[ticker] += trade['executed_units']
            cash -= notional + charge
        held = {ticker: units for ticker, units in positions.items() if abs(units) > 1e-12}
        nav = cash + sum(units * prices.at[ticker] for ticker, units in held.items())
        error = max(abs(cash - row.cash), abs(nav - row.nav), abs(charges - row.fee))
        assert error < 1e-6
        maximum_error = max(maximum_error, error)
    return maximum_error


def main():
    source = core.s02.Inputs()
    cfg = core.s02.read_json(source.read(OUT / 'trial_protocol.json'))
    calendar, _, windows, raw_close, price_source = core.load_inputs(cfg, source)
    signal_targets, suspended_on, suspended = read_targets(source, calendar, windows, cfg)
    close, sources, cash_index = attach_funds_and_rf(source, cfg, calendar, raw_close, price_source)
    raw_prices = close.mul(cash_index, axis=0)
    events = core.unresolved_outcomes(source, cfg, calendar.index)
    start, end = close.index[[0, -1]]
    dates = calendar.loc[start:end].query('is_month_end').index
    periods = {'full': (start, end, pd.Timestamp(cfg['last_signal']))}
    for year in cfg['fixed_annual_windows']:
        group = dates[dates.year == year]
        periods[str(year)] = (dates[dates < group[0]][-1], group[-1], group[-2])
    arms = list(product(cfg['methods'], cfg['equity_shares'], ('RF', *cfg['defensive_funds'])))
    arms.append(('cash', 0., 'RF'))
    mixes = {arm: set_mix(signal_targets, cfg, *arm, suspended_on, suspended) for arm in arms}
    summaries, daily, orders, trades = {}, [], [], []
    maximum_error, marks_checked = 0., 0
    for label, (first, last, last_signal) in periods.items():
        results = {arm: core.replay(cfg, close, sources, mixes[arm], events, start=first, end=last,
                   last_signal=last_signal, method=arm[0], fraction=cfg['rebalance_fraction']) for arm in arms}
        common = min(result[0].day.iloc[-1] for result in results.values())
        rows = []
        for (method, equity, fund), result in results.items():
            ledger, decisions, stop, executed, submitted = result
            keys = {'period': label, 'method': method, 'equity_target': equity, 'defensive': fund}
            index = ledger.day.map(cash_index)
            for column in ('nav', 'prefill_nav', 'cash', 'fee'):
                ledger[column] *= index
            # All paths start from the same USD capital at each restart.
            cash_at_start = cash_index.loc[first]
            ledger[['nav', 'prefill_nav', 'cash', 'fee']] /= cash_at_start
            matched = ledger.loc[ledger.day.le(common)]
            matched_decisions = decisions.loc[decisions.day.lt(common)]
            stats = core.metrics(matched, matched_decisions)
            if stop is not None:
                stop = {**stop, 'units': stop['units'] / cash_at_start}
            rows.append({**keys, **summarize(stats, matched), 'stop': stop})
            daily.append(ledger.assign(**keys, common=ledger.day.le(common)))
            order_rows = [dict(row, **keys) for row in submitted]
            for row in order_rows:
                row['signal_proxy_usd'] = row.pop('signal_close') * cash_index.loc[row['signal_day']]
                row['submitted_units'] /= cash_at_start
            orders.extend(order_rows)
            trade_rows = [{**row, **keys, 'proxy_close': row['proxy_close'] * cash_index.loc[row['day']],
                               'submitted_units': row['submitted_units'] / cash_at_start,
                               'executed_units': row['executed_units'] / cash_at_start,
                               'fee_usd': row['fee_usd'] * cash_index.loc[row['day']] / cash_at_start}
                          for row in executed]
            trades.extend(trade_rows)
            error = check_usd_account(cfg, ledger, raw_prices, cash_index, trade_rows, order_rows)
            maximum_error = max(maximum_error, error)
            marks_checked += len(ledger)
        assert all(row['daily_marks'] == len(close.loc[first:common]) for row in rows)
        summaries[label] = {'start': first.date().isoformat(), 'end': last.date().isoformat(),
                            'common_end': common.date().isoformat(), 'complete': common == last, 'arms': rows}
        print(label, summaries[label]['common_end'], flush=True)

    RESULT.mkdir(parents=True, exist_ok=True)
    for filename, frame in (('daily.csv', pd.concat(daily, ignore_index=True)),
                            ('orders.csv', pd.DataFrame(orders)), ('trades.csv', pd.DataFrame(trades))):
        frame.to_csv(RESULT / filename, index=False, float_format='%.12g')
    payload = {'protocol': cfg['id'], 'periods': summaries, 'input_sha256': source.receipts,
               'code_sha256': {Path(f).relative_to(ROOT).as_posix(): core.s02.checksum(Path(f))
                               for f in (__file__, core.__file__, core.s02.__file__)},
               'output_sha256': {f: core.s02.checksum(RESULT / f) for f in ('daily.csv', 'orders.csv', 'trades.csv')},
               'usd_account_check': {'daily_marks': marks_checked, 'max_error_usd': maximum_error},
               'versions': {'python': platform.python_version(), 'numpy': np.__version__, 'pandas': pd.__version__},
               'reserved_outcomes_read': False}
    (RESULT / 'result.json').write_text(json.dumps(payload, indent=2, allow_nan=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
