"""Matched six-arm historical replay on total-return proxies, through 2021."""

from collections import defaultdict
from pathlib import Path
import hashlib
import json
import platform

import numpy as np
import pandas as pd
import scipy

from tools.data_foundation import s02_panel as s02
from tools.s07.allocation import solve_allocation


ROOT = s02.ROOT
OUT = ROOT / 'research/studies/partial_rebalance'
S02 = 'research/data_foundation/s02'
WINDOWS = 'research/data_foundation/s02_daily/development_signal_windows.parquet'
METHODS = ('kelly', 'markowitz')
EPS = 1e-9


def load_inputs(cfg, source):
    cutoff = pd.Timestamp(cfg['last_session'])
    assert cutoff <= pd.Timestamp('2021-12-31')
    calendar, _ = s02.read_calendar(source, s02.read_json(source.read(f'{S02}/protocol.json')))
    calendar = calendar.loc[:cutoff]
    admissions = pd.read_parquet(source.read(f'{S02}/admissions.parquet'),
        columns=['signal_date', 'security_id', 'provider_ticker', 'oldest_anchor'],
        filters=[('signal_date', '<=', cutoff)])
    windows = pd.read_parquet(source.read(WINDOWS), filters=[('signal_date', '<=', cutoff)])
    current = windows.merge(admissions, on=['signal_date', 'security_id', 'provider_ticker'],
                            validate='one_to_one')
    assert len(current) == len(windows)
    source_matrices, prices = s02.read_price_matrices(source, admissions, calendar, cutoff)
    ambiguous = admissions.loc[admissions.duplicated(['signal_date', 'provider_ticker'], keep=False)]
    assert ambiguous.empty
    return calendar, admissions, current, prices, source_matrices


def build_targets(cfg, calendar, admissions, windows, prices, price_source, origins):
    month_ends = calendar.index[calendar.is_month_end]
    prior_anchors = defaultdict(dict)
    history = admissions.sort_values('signal_date').itertuples(index=False)
    next_past = next(history, None)
    end_by_day = calendar.index.get_indexer(origins)
    targets, audit, detail = {}, [], []
    for day, index in zip(origins, end_by_day):
        while next_past is not None and next_past.signal_date < day:
            key = next_past.security_id, next_past.provider_ticker
            value = next_past.oldest_anchor
            if pd.notna(value):
                prior = prior_anchors[key[0]].get(key[1], value)
                prior_anchors[key[0]][key[1]] = min(prior, value)
            next_past = next(history, None)
        monthly_days = month_ends[month_ends < day][-(cfg['monthly_lookback_returns'] + 1):]
        assert len(monthly_days) == cfg['monthly_lookback_returns'] + 1
        daily_days = calendar.index[index + 1 - cfg['daily_lookback']:index + 1]
        pool = windows.loc[windows.signal_date.eq(day)].copy()
        assert pool.first_session.eq(daily_days[0]).all()
        pool['long_anchor'] = pd.to_datetime([prior_anchors[k].get(t)
                                             for k, t in zip(pool.security_id, pool.provider_ticker)])
        available = pool.loc[pool.long_anchor.le(monthly_days[0])].copy()
        raw = prices.loc[monthly_days, available.provider_ticker].to_numpy()
        sources = price_source.loc[monthly_days, available.provider_ticker].to_numpy()
        last_source = price_source.loc[day, available.provider_ticker].to_numpy()
        valid = np.isfinite(raw).all(axis=0) & (sources == last_source).all(axis=0)
        daily_source = price_source.loc[daily_days, available.provider_ticker].to_numpy()
        valid &= (daily_source == last_source).all(axis=0)
        available = available.loc[valid].copy()
        quotes = prices.loc[daily_days, available.provider_ticker].to_numpy()
        assert np.isfinite(quotes).all()
        available['vol'] = np.std(quotes[-63:] / quotes[-64:-1] - 1, axis=0)
        chosen = available.sort_values(['vol', 'security_id']).head(cfg['portfolio_candidates'])
        assert len(chosen) == cfg['portfolio_candidates']
        hist = prices.loc[daily_days, chosen.provider_ticker].to_numpy()
        monthly = prices.loc[monthly_days, chosen.provider_ticker].to_numpy()
        forecast = (monthly[1:] / monthly[:-1] - 1).mean(axis=0)
        rate = cfg['mean_shrinkage']
        forecast = (1 - rate) * forecast + rate * forecast.mean()
        step = cfg['scenario_sessions']
        gross = hist[step:] / hist[:-step]
        scenarios = gross * ((1 + forecast) / gross.mean(axis=0)) - 1
        prob = np.full(len(scenarios), 1 / len(scenarios))
        allocations = {}
        for method in METHODS:
            result = solve_allocation(method, scenarios, prob, gamma=cfg['markowitz_gamma'],
                max_weight=cfg['target_issue_cap'], max_risky_weight=cfg['target_risky_cap'])
            if not result.success:
                raise ValueError(f'{day} {method}: {result.message}')
            allocations[method] = dict(zip(chosen.security_id, result.weights))
        targets[day] = (dict(zip(pool.security_id, pool.provider_ticker)), allocations)
        audit.append({'signal': day, 'window_admitted': len(pool), 'eligible': len(available),
                      'selected': len(chosen), 'scenarios': len(scenarios),
                      'oldest_forecast_month_end': monthly_days[0],
                      'latest_forecast_month_end': monthly_days[-1]})
        detail.extend({'signal': day, 'security_id': key, 'provider_ticker': ticker,
                       'forecast_21s': mean, **{m: allocations[m][key] for m in METHODS}}
                      for key, ticker, mean in zip(chosen.security_id, chosen.provider_ticker, forecast))
    return targets, audit, detail


def unresolved_outcomes(source, cfg, sessions):
    cutoff = pd.Timestamp(cfg['last_session'])
    outcomes = pd.read_parquet(source.read(f'{S02}/development_outcomes.parquet'),
        columns=['signal_date', 'security_id', 'provider_ticker', 'label_end_date', 'status',
                 'outcome_category', 'retro_audit_disputed'],
        filters=[('signal_date', '>=', pd.Timestamp(cfg['first_signal'])), ('label_end_date', '<=', cutoff)])
    unobserved = outcomes.outcome_category.eq('unknown') | outcomes.retro_audit_disputed.eq(True)
    events = defaultdict(dict)
    for item in outcomes.loc[unobserved].itertuples(index=False):
        reason = 'retrospective_disagreement' if item.retro_audit_disputed else item.status
        events[item.label_end_date][item.security_id, item.provider_ticker] = reason
    terminal = pd.read_csv(source.read('research/stages/s02/final/terminal_screen.csv'), parse_dates=['effective_date'])
    distribution = pd.read_csv(source.read('research/stages/s02/final/corporate_action_adjudications.csv'),
                               parse_dates=['effective_date'])
    for item in terminal.loc[terminal.effective_date.le(cutoff)].itertuples():
        day = sessions[sessions.searchsorted(item.effective_date)]
        events[day][item.security_id, item.provider_ticker] = item.snapshot_status
    for item in distribution.loc[distribution.effective_date.le(cutoff)].itertuples():
        day = sessions[sessions.searchsorted(item.effective_date)]
        events[day][item.security_id, item.ticker] = 'unreconciled_stock_distribution'
    return events


def submit(cfg, held, before, target, aliases, marks, fraction, first):
    """Determine and freeze trade quantities at the signal close."""
    fee = cfg['fee_bps_per_side'] / 10000
    current = {key: units * marks[key] / before for key, units in held.items()}
    mandatory = {key for key in held if aliases.get(key[0]) != key[1]}
    all_keys = held.keys() | target.keys()
    beta = 1 if first else fraction
    proposed = {key: 0 if key in mandatory else
                (1 - beta) * current.get(key, 0) + beta * target.get(key, 0)
                for key in all_keys}
    postfee_equity = 1 - fee * sum(abs(proposed[key] - current.get(key, 0)) for key in all_keys)
    restore = (max(proposed.values(), default=0) > cfg['decision_issue_cap'] * postfee_equity + EPS or
               sum(proposed.values()) > cfg['decision_risky_cap'] * postfee_equity + EPS)
    if restore:
        proposed = {key: target.get(key, 0) for key in all_keys}
    # Sell at most held units and avoid sub-cent numerical solver residues.
    diffs = {key: before * w - before * current.get(key, 0) for key, w in proposed.items()}
    orders = {key: (-held[key] if proposed[key] == 0 else delta / marks[key])
              for key, delta in sorted(diffs.items()) if abs(delta) > 0.00001}
    return orders, bool(mandatory), restore


def replay(cfg, close, price_source, targets, events, *, start, end, last_signal, method, fraction):
    cash = float(cfg['starting_cash'])
    fee = cfg['fee_bps_per_side'] / 10000
    held, origins, orders, submitted, ledger, trades, frozen_orders = {}, {}, {}, [], [], [], []
    stop = None
    signal_day = None
    for day, bar in close.loc[start:end].iterrows():
        boundary = events.get(day, {})
        for key in sorted(held.keys() | orders.keys()):
            value = bar.at[key[1]]
            reason = boundary.get(key)
            if not np.isfinite(value):
                reason = reason or 'missing_archive_close'
            elif price_source.at[day, key[1]] != origins[key]:
                reason = reason or 'different_archive_price_source'
            if reason:
                stop = {'day': day.date().isoformat(), 'security_id': key[0],
                        'provider_ticker': key[1], 'reason': reason, 'units': held.get(key, 0)}
                break
        if stop:
            break
        prefill = cash + sum(q * bar.at[ticker] for (_, ticker), q in held.items())
        fee_day, gross_day, fills, scale = 0.0, 0.0, 0, 1.0
        if orders:
            sold = -sum(q * bar.at[key[1]] for key, q in orders.items() if q < 0)
            buys = sum(q * bar.at[key[1]] for key, q in orders.items() if q > 0)
            if buys:
                scale = min(1, (cash + sold * (1 - fee)) / (buys * (1 + fee)))
            for key, frozen in sorted(orders.items(), key=lambda item: item[1] > 0):
                qty = frozen if frozen < 0 else frozen * scale
                amount = qty * bar.at[key[1]]
                charge = abs(amount) * fee
                cash -= amount + charge
                held[key] = held.get(key, 0) + qty
                if abs(held[key]) <= 1e-12:
                    del held[key]
                fee_day += charge
                gross_day += abs(amount)
                fills += qty != 0
                trades.append({'day': day, 'signal_day': signal_day, 'security_id': key[0], 'provider_ticker': key[1],
                               'submitted_units': frozen, 'executed_units': qty,
                               'proxy_close': bar.at[key[1]], 'fee_usd': charge})
            orders = {}
        values = {key: units * bar.at[key[1]] for key, units in held.items()}
        nav = cash + sum(values.values())
        assert cash >= -1e-7 and min(held.values(), default=0) >= -EPS and nav > 0
        np.testing.assert_allclose(nav, prefill - fee_day, atol=1e-8, rtol=1e-12)
        risky = sum(values.values()) / nav
        largest = max(values.values(), default=0) / nav
        breach = largest > cfg['decision_issue_cap'] + EPS or risky > cfg['decision_risky_cap'] + EPS
        ledger.append({'day': day, 'nav': nav, 'prefill_nav': prefill, 'cash': cash, 'names': len(held), 'risky_weight': risky,
                       'max_weight': largest, 'breach': breach, 'gross_turnover': gross_day / prefill,
                       'fee': fee_day, 'fills': fills, 'buy_scale': scale})
        if day <= last_signal and day in targets:
            signal_day = day
            aliases, allocation = targets[day]
            target = {(k, aliases[k]): w for k, w in allocation[method].items() if w > EPS}
            marks = {key: bar.at[key[1]] for key in held.keys() | target.keys()}
            orders, mandatory, restore = submit(cfg, held, nav, target, aliases, marks,
                                                fraction, first=not submitted)
            origins = {key: price_source.at[day, key[1]] for key in held.keys() | orders.keys()}
            submitted.append({'day': day, 'mandatory_exit': mandatory, 'risk_restore': restore,
                              'order_count': len(orders)})
            frozen_orders.extend({'signal_day': day, 'security_id': key[0], 'provider_ticker': key[1],
                                  'signal_close': marks[key], 'submitted_units': qty}
                                 for key, qty in orders.items())
    return pd.DataFrame(ledger), pd.DataFrame(submitted), stop, trades, frozen_orders


def metrics(ledger, submitted):
    steps = len(ledger) - 1
    ratio = ledger.nav.iat[-1] / ledger.nav.iat[0]
    annual_log_return = np.log(ratio) * 252 / steps if steps > 0 else None
    daily = ledger.nav.pct_change().dropna()
    return {'daily_marks': len(ledger), 'total_return': ratio - 1, 'log_growth_annual': annual_log_return,
            'cagr': np.expm1(annual_log_return) if steps else None,
            'annual_volatility': daily.std() * np.sqrt(252) if len(daily) > 1 else None,
            'max_drawdown': (ledger.nav / ledger.nav.cummax() - 1).min(),
            'terminal_nav': ledger.nav.iat[-1], 'fees_usd': ledger.fee.sum(),
            'gross_turnover_sum': ledger.gross_turnover.sum(), 'fills': int(ledger.fills.sum()),
            'breach_dates': int(ledger.breach.sum()),
            'scaled_buy_batches': int(ledger.buy_scale.lt(1 - EPS).sum()),
            'mandatory_exit_batches': int(submitted.mandatory_exit.sum()),
            'risk_restore_batches': int(submitted.risk_restore.sum()),
            'max_positions': int(ledger.names.max()), 'mean_risky_weight': ledger.risky_weight.mean()}


def monthly_differentials(nav, settings):
    monthly = nav.resample('ME').last()
    logs = np.log(monthly).diff().iloc[1:]
    count = len(logs)
    if count < settings['minimum_months']:
        return []
    rng = np.random.default_rng(settings['seed'])
    block = settings['block_months']
    starts = rng.integers(count, size=(settings['draws'], int(np.ceil(count / block))))
    sample = ((starts[:, :, None] + np.arange(block)) % count).reshape(len(starts), -1)[:, :count]
    rows = []
    for method in METHODS:
        for fraction in (0.25, 0.5):
            values = (logs[method, fraction] - logs[method, 1.0]).to_numpy()
            rows.append({'method': method, 'fraction': fraction, 'months': count,
                         'annual_log_difference_vs_full': values.mean() * 12,
                         'ci95': np.quantile(values[sample].mean(axis=1) * 12, [0.025, 0.975]).tolist()})
    return rows


def main():
    source = s02.Inputs()
    cfg = s02.read_json(source.read(OUT / 'protocol.json'))
    calendar, admissions, windows, close, price_source = load_inputs(cfg, source)
    start, last_signal, end = map(pd.Timestamp, (cfg['first_signal'], cfg['last_signal'], cfg['last_session']))
    origins = calendar.loc[start:last_signal].query('is_month_end').index
    targets, audit, detail = build_targets(cfg, calendar, admissions, windows, close, price_source, origins)
    events = unresolved_outcomes(source, cfg, calendar.index)
    dates = calendar.loc[start:end].query('is_month_end').index
    periods = {'full': (start, end, last_signal)}
    for year in cfg['fixed_annual_windows']:
        group = dates[dates.year == year]
        periods[str(year)] = (dates[dates < group[0]][-1], group[-1], group[-2])
    summaries, daily, trade_rows, order_rows, decision_rows = {}, [], [], [], []
    for label, (first, last, last_decision) in periods.items():
        results = {(method, fraction): replay(cfg, close, price_source, targets, events,
                   start=first, end=last, last_signal=last_decision, method=method, fraction=fraction)
                   for method in METHODS for fraction in cfg['fractions']}
        common_end = min(item[0].day.iat[-1] for item in results.values())
        matched, nav = [], {}
        for (method, fraction), (marks, decisions, stop, trades, orders) in results.items():
            prefix = marks.loc[marks.day.le(common_end)]
            submitted = decisions.loc[decisions.day.lt(common_end)]
            nav[method, fraction] = prefix.set_index('day').nav
            matched.append({'method': method, 'fraction': fraction, 'stop': stop,
                            **metrics(prefix, submitted)})
            daily.append(marks.assign(period=label, method=method, fraction=fraction,
                                      in_common_prefix=marks.day.le(common_end)))
            decision_rows.append(decisions.assign(period=label, method=method, fraction=fraction,
                                 in_common_prefix=decisions.day.lt(common_end)))
            trade_rows.extend(dict(row, period=label, method=method, fraction=fraction) for row in trades)
            order_rows.extend(dict(row, period=label, method=method, fraction=fraction) for row in orders)
        table = pd.DataFrame(nav)
        assert not table.isna().any().any()
        for method in METHODS:
            first_nav = table.loc[:first].loc[:, method]
            assert first_nav.nunique(axis=1).eq(1).all()
            initial_fills = [results[method, f][0] for f in cfg['fractions']]
            for first_buy in initial_fills[1:]:
                pd.testing.assert_series_equal(initial_fills[0].nav.iloc[:2], first_buy.nav.iloc[:2])
        summaries[label] = {'start': first.date().isoformat(), 'planned_end': last.date().isoformat(),
                            'common_end': common_end.date().isoformat(), 'complete': common_end == last,
                            'arms': matched, 'paired_intervals': monthly_differentials(table, cfg['bootstrap'])
                            if label == 'full' and common_end == last else []}
        print(label, summaries[label]['common_end'], flush=True)
    pd.DataFrame(audit).to_csv(OUT / 'signals.csv', index=False)
    pd.DataFrame(detail).to_csv(OUT / 'targets.csv', index=False)
    pd.concat(daily, ignore_index=True).to_csv(OUT / 'daily.csv', index=False, float_format='%.12g')
    pd.DataFrame(trade_rows).to_csv(OUT / 'trades.csv', index=False, float_format='%.12g')
    pd.DataFrame(order_rows).to_csv(OUT / 'orders.csv', index=False, float_format='%.12g')
    pd.concat(decision_rows, ignore_index=True).to_csv(OUT / 'decisions.csv', index=False)
    paths = ['daily.csv', 'signals.csv', 'targets.csv', 'trades.csv', 'orders.csv', 'decisions.csv']
    output = {'protocol': cfg['id'], 'periods': summaries, 'input_sha256': source.receipts,
              'output_sha256': {name: s02.checksum(OUT / name) for name in paths},
              'code_sha256': {Path(file).relative_to(ROOT).as_posix(): hashlib.sha256(Path(file).read_bytes()).hexdigest()
                              for file in (__file__, s02.__file__, solve_allocation.__code__.co_filename)},
              'versions': {'python': platform.python_version(), 'numpy': np.__version__,
                           'pandas': pd.__version__, 'scipy': scipy.__version__},
              'reserved_outcomes_read': False}
    (OUT / 'result.json').write_text(json.dumps(output, indent=2, allow_nan=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
