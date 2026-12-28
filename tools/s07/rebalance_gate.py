"""Paired replay with a forecast-error margin on discretionary trades."""

from collections import defaultdict
from csv import DictReader
from pathlib import Path
import json
import platform

import numpy as np
import pandas as pd

from tools.s07 import kelly_uncertainty as prior
from tools.s07 import kelly_sial_sensitivity as sial


base, model = prior.base, prior.model
OUT = prior.ROOT / 'research/studies/rebalance_uncertainty'
FUND = ('FUND.IEF', 'IEF')
FEE = 'fee'
ERROR = 'fee_error'


def forecast_blocks(cfg, signal, end_months, prices, cash_index, candidates):
    n, m = cfg['monthly_return_blocks'], cfg['months_per_block']
    month_ends = end_months[end_months < signal][-(n * m + 1):]
    assert len(month_ends) == n * m + 1 and month_ends[-1] < signal
    sample = prices.reindex(month_ends)
    rf_gross = cash_index.reindex(month_ends).pct_change().iloc[1:] + 1
    excess = sample.div(sample.shift(1)).iloc[1:].sub(rf_gross, axis=0)
    valid = excess.columns[np.isfinite(excess).all()]
    assert set(candidates) | {FUND[1]} <= set(valid)
    raw = pd.DataFrame(excess[valid].to_numpy().reshape(n, m, -1).mean(axis=1), columns=valid)
    rate = cfg['mean_cross_section_shrink']
    block = ((1 - rate) * raw).add(rate * raw[candidates].mean(axis=1), axis=0)
    block[FUND[1]] = raw[FUND[1]]
    mean = block.mean()
    return mean, (block - mean) / np.sqrt(n * (n - 1)), month_ends[-1]


def prepare(source, cfg):
    calendar, _, windows, equity, origins = base.load_inputs(cfg, source)
    funded, origins, cash_index = model.attach_funds_and_rf(source, cfg, calendar, equity, origins)
    candidates_file = source.read(base.OUT / 'targets.csv')
    candidates_result = base.s02.read_json(source.read(base.OUT / 'result.json'))
    assert base.s02.checksum(candidates_file) == candidates_result['output_sha256']['targets.csv']
    weight_file = source.read(prior.OUT / 'weights.csv')
    weight_result = base.s02.read_json(source.read(prior.OUT / 'result.json'))
    assert base.s02.checksum(weight_file) == weight_result['output_sha256']['weights.csv']
    weight_table = pd.read_csv(weight_file, parse_dates=['signal'], float_precision='round_trip')
    weight_table = weight_table.loc[weight_table.method.eq('kelly')]
    candidates = pd.read_csv(candidates_file, parse_dates=['signal'])
    overlay = base.s02.read_json(source.read(prior.AON))
    aon = overlay['only_apply_to_exact_archive_alias']
    before = equity.index < pd.Timestamp(overlay['canceled_ex_date'])
    equity.loc[before, aon] *= overlay['before_ex_multiply_price_level_by']
    funded.loc[:, aon] = equity.loc[funded.index, aon] / cash_index

    events = base.unresolved_outcomes(source, cfg, calendar.index)
    fix = base.s02.read_json(source.read(prior.OUT / 'sial_protocol.json'))
    receipt = base.s02.read_json(source.read(prior.OUT / 'sial_sensitivity_result.json'))
    assert receipt['protocol'] == fix['id'] and not receipt['nominal_admitted']
    for path, digest in receipt['input_sha256'].items():
        assert base.s02.checksum(source.read(path)) == digest
    source.read(sial.NOTE)
    day, symbol = pd.Timestamp(fix['date']), fix['ticker']
    assert not np.isfinite(funded.at[day, symbol])
    funded.at[day, symbol] = receipt['mark'] / cash_index.at[day]
    lane = 'sial_close_scale_with_exact_reviewed_patch'
    origins.loc[origins[symbol].eq('tiingo'), symbol] = lane
    origins.at[day, symbol] = lane
    assert events[pd.Timestamp('2014-09-30')].pop((fix['security_id'], symbol)) == 'invalid_quote_or_source'

    # The forecast cash index includes the pre-decision warmup. Its scale cancels in returns.
    rf = {}
    with source.read(base.s02.SESSION_FILE).open(encoding='utf-8-sig', newline='') as stream:
        for row in DictReader(stream):
            if row['date'] > cfg['last_session']:
                break
            rf[pd.Timestamp(row['date'])] = float(row['rf_fraction'])
    rf = (1 + pd.Series(rf)).cumprod()
    raw_funds = pd.read_csv(source.read(model.INPUT), parse_dates=['date'])
    ief = raw_funds.loc[raw_funds.ticker.eq('IEF')].set_index('date').nav_total_return_index
    end_months = calendar.index[calendar.is_month_end]
    forecasts, targets = {}, {}
    forecast_prices = equity.assign(IEF=ief)
    rosters = {day: dict(zip(group.security_id, group.provider_ticker))
               for day, group in windows.groupby('signal_date')}
    for signal, group in candidates.groupby('signal'):
        roster = rosters[signal] | dict([FUND])
        assert len(group) == 40 and group.security_id.map(roster).tolist() == group.provider_ticker.tolist()
        fixed = weight_table.loc[weight_table.signal.eq(signal)]
        assert not fixed.security_id.duplicated().any() and fixed.security_id.isin(roster).all()
        target = {(row.security_id, roster[row.security_id]): row.weight for row in fixed.itertuples()}
        assert target[FUND] == 0.10 and max(target.values()) <= 0.10 and sum(target.values()) <= 0.80 + base.EPS
        prices = forecast_prices.loc[:, sorted(set(roster.values()))]
        cohort = group.provider_ticker.tolist()
        estimate = forecast_blocks(cfg, signal, end_months, prices, rf, cohort)
        if signal == pd.Timestamp('2020-02-28'):
            masked = forecast_blocks(cfg, signal, end_months[end_months < signal], prices.loc[:signal],
                                     rf.loc[:signal], cohort)
            pd.testing.assert_series_equal(estimate[0], masked[0])
            pd.testing.assert_frame_equal(estimate[1], masked[1])
            assert estimate[2] == masked[2]
        forecasts[signal] = estimate
        targets[signal] = (roster, target)
    assert list(targets) == end_months[end_months.to_series().between(cfg['first_signal'], cfg['last_signal'])].tolist()
    return funded, origins, cash_index, events, targets, forecasts, day


def decide(cfg, held, nav, bar, roster, target, forecast, *, entry, multiplier):
    prices = {key: bar.at[key[1]] for key in sorted(held.keys() | target.keys())}
    assert all(np.isfinite(price) and price > 0 for price in prices.values())
    exit_keys = {key for key in held if roster.get(key[0]) != key[1]}
    fee = cfg['fee_bps_per_side'] / 10000
    restore_nav = nav - fee * sum(held[key] * prices[key] for key in exit_keys)
    weights_after_exits = [qty * prices[key] / restore_nav for key, qty in held.items() if key not in exit_keys]
    restore = (max(weights_after_exits, default=0) > cfg['decision_issue_cap'] + base.EPS or
               sum(weights_after_exits) > cfg['decision_risky_cap'] + base.EPS)
    full, mandatory, optional = {}, {}, {}
    for key, price in prices.items():
        delta = target.get(key, 0.) * nav - held.get(key, 0.) * price
        if key in exit_keys:
            assert key not in target
            mandatory[key] = -held[key]
        if abs(delta) > 0.00001:
            full[key] = delta / price if key in target else -held[key]
            if key not in exit_keys:
                optional[key] = delta / nav

    benefit, uncertainty = None, None
    accepts_fee, accepts_error = False, False
    cost = fee * sum(map(abs, optional.values()))
    mean, blocks, last_month = forecast
    if entry or restore:
        orders, action = mandatory | full, 'initial' if entry else 'risk_restore'
    elif not optional:
        orders, action = mandatory, 'no_optional_orders'
    elif not all(key[1] in mean for key in optional):
        orders, action = mandatory, 'missing_forecast'
    else:
        delta = pd.Series({key[1]: value for key, value in optional.items()})
        assert len(delta) == len(optional)
        benefit = float(mean[delta.index].to_numpy() @ delta.to_numpy())
        uncertainty = float(np.linalg.norm(blocks[delta.index].to_numpy() @ delta.to_numpy()))
        accepts_fee, accepts_error = benefit > cost, benefit > cost + uncertainty
        assert not accepts_error or accepts_fee
        accepted = benefit > cost + multiplier * uncertainty
        orders, action = (mandatory | full, 'accept') if accepted else (mandatory, 'defer')
    record = {'action': action, 'mandatory_exit': bool(mandatory), 'risk_restore': restore,
              'optional_names': len(optional), 'order_count': len(orders), 'expected_gain': benefit,
              'estimated_fee': cost, 'forecast_error': uncertainty, 'last_forecast_month': last_month,
              'accepts_fee_only': accepts_fee, 'accepts_with_error': accepts_error}
    return orders, prices, record


def replay(cfg, funded, origins, rates, events, targets, forecasts, first, end, last_signal, multiplier, no_fill):
    cash, held, orders, lanes = float(cfg['starting_cash']), {}, {}, {}
    charge_rate = cfg['fee_bps_per_side'] / 10000
    daily, decisions, submitted, trades = [], [], [], []
    previous_rate = rates.at[first]
    stop, signal = None, None
    for day, marks in funded.loc[first:end].iterrows():
        rate = rates.at[day]
        prices = marks * rate
        cash *= rate / previous_rate
        previous_rate = rate
        for key in sorted(held.keys() | orders.keys()):
            reason = events.get(day, {}).get(key)
            if not np.isfinite(prices.at[key[1]]):
                reason = reason or 'missing_archive_close'
            elif origins.at[day, key[1]] != lanes[key]:
                reason = reason or 'different_archive_price_source'
            if reason:
                stop = {'day': day.date().isoformat(), 'security_id': key[0], 'ticker': key[1],
                        'reason': reason, 'held_units': held.get(key, 0.)}
                break
        if stop:
            break
        prefill = cash + sum(qty * prices.at[key[1]] for key, qty in held.items())
        fee, gross, scale, fills = 0., 0., 1., 0
        if orders:
            assert day != no_fill
            sales = -sum(qty * prices.at[key[1]] for key, qty in orders.items() if qty < 0)
            buys = sum(qty * prices.at[key[1]] for key, qty in orders.items() if qty > 0)
            if buys:
                scale = float(np.clip((cash + sales * (1 - charge_rate)) / (buys * (1 + charge_rate)), 0, 1))
            for key, proposed in sorted(orders.items(), key=lambda item: (item[1] > 0, item[0])):
                qty = proposed if proposed < 0 else proposed * scale
                amount = qty * prices.at[key[1]]
                charge = abs(amount) * charge_rate
                cash -= amount + charge
                held[key] = held.get(key, 0.) + qty
                if abs(held[key]) < 1e-12:
                    del held[key]
                fee, gross, fills = fee + charge, gross + abs(amount), fills + (qty != 0)
                trades.append(dict(day=day, signal_day=signal, security_id=key[0], provider_ticker=key[1],
                                   submitted_units=proposed, executed_units=qty, fee_usd=charge,
                                   proxy_close=prices.at[key[1]]))
            orders = {}
        values = {key: qty * prices.at[key[1]] for key, qty in held.items()}
        nav = cash + sum(values.values())
        risky, largest = sum(values.values()) / nav, max(values.values(), default=0.) / nav
        assert cash >= -1e-7 and min(held.values(), default=0.) >= -base.EPS and nav > 0
        np.testing.assert_allclose(nav, prefill - fee, rtol=1e-12, atol=1e-8)
        daily.append(dict(day=day, nav=nav, cash=cash, names=len(held), risky_weight=risky, max_weight=largest,
                          breach=largest > cfg['decision_issue_cap'] + base.EPS or
                          risky > cfg['decision_risky_cap'] + base.EPS, gross_turnover=gross / prefill,
                          fee=fee, fills=fills, buy_scale=scale, equity_weight=risky - values.get(FUND, 0.) / nav))
        if day in targets and day <= last_signal:
            signal = day
            roster, target = targets[day]
            orders, signal_prices, record = decide(cfg, held, nav, prices, roster, target, forecasts[day],
                                                   entry=not decisions, multiplier=multiplier)
            lanes = {key: origins.at[day, key[1]] for key in held.keys() | orders.keys()}
            decisions.append(dict(day=day, **record))
            submitted.extend(dict(signal_day=day, security_id=key[0], provider_ticker=key[1],
                                  signal_close=signal_prices[key], submitted_units=qty)
                             for key, qty in orders.items())
    decision_table = pd.DataFrame(decisions).astype({'expected_gain': 'Float64', 'forecast_error': 'Float64'})
    return pd.DataFrame(daily), decision_table, submitted, trades, stop


def verify_order_clock(cfg, funded, origins, rates, events, targets, forecasts, no_fill):
    start = pd.Timestamp('2019-12-31')
    signal = pd.Timestamp('2020-02-28')
    fill_day = funded.index[funded.index.get_loc(signal) + 1]
    changed = funded.loc[start:fill_day].copy()
    changed.loc[fill_day] *= 1.01
    for multiplier in cfg['methods'].values():
        def run(quotes):
            return replay(cfg, quotes, origins, rates, events, targets, forecasts, start, fill_day, signal,
                          multiplier, no_fill)

        reference, mutated = run(funded), run(changed)
        assert reference[4] is None and mutated[4] is None
        pd.testing.assert_frame_equal(reference[0].iloc[:-1], mutated[0].iloc[:-1])
        pd.testing.assert_frame_equal(reference[1], mutated[1])
        assert reference[2] == mutated[2] and reference[0].nav.iat[-1] != mutated[0].nav.iat[-1]
    return {'signal': str(signal.date()), 'fill_date': str(fill_day.date()),
            'same_forecast_with_later_rows_removed': True, 'same_frozen_orders_after_fill_price_mutation': True}


def main():
    source = base.s02.Inputs()
    cfg = base.s02.read_json(source.read(OUT / 'protocol.json'))
    funded, origins, rates, events, targets, forecasts, no_fill = prepare(source, cfg)
    clock_check = verify_order_clock(cfg, funded, origins, rates, events, targets, forecasts, no_fill)
    first, end = funded.index[[0, -1]]
    periods = {'full': (first, end, pd.Timestamp(cfg['last_signal']))}
    for year in cfg['fixed_annual_windows']:
        sessions = funded.index[funded.index.year == year]
        periods[str(year)] = (funded.index[funded.index < sessions[0]][-1], sessions[-1],
                              max(day for day in targets if day < sessions[-1]))
    rows, exports = {}, defaultdict(list)
    for period, (first, end, last_signal) in periods.items():
        results = {arm: replay(cfg, funded, origins, rates, events, targets, forecasts, first, end,
                               last_signal, val, no_fill) for arm, val in cfg['methods'].items()}
        common = min(result[0].day.iat[-1] for result in results.values())
        pd.testing.assert_frame_equal(results[FEE][0].iloc[:2], results[ERROR][0].iloc[:2])
        first_orders = [[row for row in result[2] if row['signal_day'] == first] for result in results.values()]
        assert first_orders[0] == first_orders[1] and first_orders[0]
        assert results[FEE][1].day.tolist()[:1] == [first] == results[ERROR][1].day.tolist()[:1]
        by_arm = {}
        for arm, (daily, decisions, submitted, trades, stop) in results.items():
            error = model.check_usd_account(cfg, daily, funded.mul(rates, axis=0), rates, trades, submitted)
            prefix = daily.loc[daily.day.le(common)]
            tested = decisions.loc[decisions.day.lt(common)]
            assert tested.day.tolist() == [day for day in targets if first <= day <= last_signal and day < common]
            by_arm[arm] = {**base.metrics(prefix, tested), 'mean_equity_weight': prefix.equity_weight.mean(),
                           'discretionary_accepts': int(tested.action.eq('accept').sum()),
                           'discretionary_deferrals': int(tested.action.eq('defer').sum()),
                           'missing_forecast_deferrals': int(tested.action.eq('missing_forecast').sum()),
                           'error_only_rejections_on_arm_proposals': int((tested.accepts_fee_only &
                                                                         ~tested.accepts_with_error).sum()),
                           'max_usd_account_residual': error, 'stop': stop}
            for name, frame in [('daily', daily.assign(common=daily.day.le(common))),
                                ('decisions', decisions.assign(common=decisions.day.lt(common))),
                                ('orders', pd.DataFrame(submitted)), ('trades', pd.DataFrame(trades))]:
                exports[name].append(frame.assign(period=period, arm=arm))
        rows[period] = dict(start=str(first.date()), planned_end=str(end.date()), common_end=str(common.date()),
                            complete=end == common, arms=by_arm)
        print(period, rows[period]['common_end'], flush=True)
    for name, frames in exports.items():
        pd.concat(frames, ignore_index=True).to_csv(OUT / f'{name}.csv', index=False, float_format='%.12g')
    payload = {'protocol': cfg['id'], 'common_targets': len(targets), 'periods': rows, 'clock_check': clock_check,
               'input_sha256': source.receipts,
               'output_sha256': {f'{name}.csv': base.s02.checksum(OUT / f'{name}.csv') for name in exports},
               'code_sha256': {Path(file).relative_to(prior.ROOT).as_posix(): base.s02.checksum(Path(file))
                               for file in (__file__, base.__file__, model.__file__, base.s02.__file__,
                                            prior.__file__, sial.__file__)},
               'versions': {'python': platform.python_version(), 'numpy': np.__version__, 'pandas': pd.__version__},
               'reserved_outcomes_read': False}
    (OUT / 'result.json').write_text(json.dumps(payload, indent=2, allow_nan=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
