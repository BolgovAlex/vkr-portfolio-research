"""Independently check the saved S07 partial-rebalance experiment."""

from collections import defaultdict
from decimal import Decimal, getcontext
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[4]
OUT = ROOT / 'research/studies/partial_rebalance'
S02 = ROOT / 'research/data_foundation'
LABELS = ['period', 'method', 'fraction']
KEY = ['security_id', 'provider_ticker']
D = Decimal
getcontext().prec = 40


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def grouped(table, keys):
    return dict(iter(table.groupby(keys, sort=False)))


def verify_inputs(config):
    cutoff = pd.Timestamp(config['last_session'])
    assert cutoff <= pd.Timestamp('2021-12-31')
    sessions = pd.read_csv(ROOT / 'data/long_history/market/sessions.csv',
                           usecols=['date', 'is_month_end'], parse_dates=['date']).set_index('date').loc[:cutoff]
    admissions = pd.read_parquet(S02 / 's02/admissions.parquet',
        columns=['signal_date', *KEY, 'oldest_anchor'], filters=[('signal_date', '<=', cutoff)])
    windows = pd.read_parquet(S02 / 's02_daily/development_signal_windows.parquet',
        filters=[('signal_date', '<=', cutoff)])
    flags = pd.read_csv(ROOT / '.research_work/long_history/universe/source/johnbrick_no_trade_days.csv',
        usecols=['date', 'ticker'], parse_dates=['date']).drop_duplicates()
    flags = pd.MultiIndex.from_frame(flags.loc[flags.date.le(cutoff), ['date', 'ticker']])
    allow = read_json(ROOT / 'research/stage_close/s02/protocol.json')['candidate_price_sources']
    first_signal = pd.Timestamp(config['first_signal'])
    prior_month = sessions.index[sessions.is_month_end & sessions.index.to_series().lt(first_signal)]
    earliest = prior_month[-(config['monthly_lookback_returns'] + 1)]
    tickers = windows.loc[windows.signal_date.ge(first_signal), 'provider_ticker'].unique().tolist()
    raw = pd.read_parquet(ROOT / '.research_work/long_history/prices/johnbrick_prices.parquet',
        columns=['date', 'ticker', 'close', 'adj_close', 'source'],
        filters=[('date', '>=', earliest), ('date', '<=', cutoff), ('ticker', 'in', tickers)])
    raw = raw.set_index(['date', 'ticker'])
    assert raw.index.is_unique
    valid = (raw.source.isin(allow) & np.isfinite(raw.close) & raw.close.gt(0) &
             np.isfinite(raw.adj_close) & raw.adj_close.gt(0) & ~raw.index.isin(flags))
    raw = raw.loc[valid]
    return sessions, admissions, windows, raw


def verify_targets(config, sessions, admissions, windows, raw, targets, signals):
    days = sessions.index
    months = days[sessions.is_month_end]
    close = raw.adj_close.unstack().reindex(days)
    sources = raw.source.unstack().reindex(days)
    lookback = config['monthly_lookback_returns'] + 1
    cap = config['target_issue_cap']
    budget = config['target_risky_cap']
    maximum_gap = 0.0
    for date, scores in targets.groupby('signal', sort=True):
        past_months = months[months < date][-lookback:]
        count = config['daily_lookback']
        daily = days[days <= date][-count:]
        available = windows.loc[windows.signal_date.eq(date)]
        assert available.first_session.eq(daily[0]).all()
        prior = admissions.loc[admissions.signal_date.lt(date) & admissions.oldest_anchor.le(past_months[0])]
        anchored = available.merge(prior[KEY].drop_duplicates(), on=KEY)
        tickers = anchored.provider_ticker.tolist()
        historical_sources = sources.loc[past_months.union(daily), tickers]
        good = historical_sources.eq(sources.loc[date, tickers], axis='columns').all(axis=0)
        last = close.loc[daily[-64:], good.index[good]].to_numpy()
        standard_deviation = np.std(last[1:] / last[:-1] - 1, axis=0)
        eligible = anchored.loc[anchored.provider_ticker.isin(good.index[good])].copy()
        eligible['volatility'] = standard_deviation
        ranked = eligible.sort_values(['volatility', 'security_id']).head(config['portfolio_candidates'])
        assert ranked[KEY].to_records(index=False).tolist() == scores[KEY].to_records(index=False).tolist()
        row = signals.loc[date]
        assert row.eligible == len(eligible) and row.window_admitted == len(available) and row.selected == len(scores)
        assert row.oldest_forecast_month_end == past_months[0] and row.latest_forecast_month_end == past_months[-1]
        assert past_months[-1] < date
        columns = ranked.provider_ticker.tolist()
        monthly = close.loc[past_months, columns].to_numpy()
        estimates = (monthly[1:] / monthly[:-1] - 1).mean(axis=0)
        shrink = config['mean_shrinkage']
        means = (1 - shrink) * estimates + shrink * estimates.mean()
        np.testing.assert_allclose(means, scores.forecast_21s, atol=2e-14, rtol=1e-12)
        prices = close.loc[daily, columns].to_numpy()
        horizon = config['scenario_sessions']
        relative = prices[horizon:] / prices[:-horizon]
        scenarios = relative / relative.mean(axis=0) * (1 + means) - 1
        assert row.scenarios == len(scenarios)
        covariance = np.cov(scenarios, rowvar=False, ddof=0)
        for method in config['methods']:
            weights = scores[method].to_numpy()
            assert weights.min() >= -1e-10 and weights.max() <= cap + 1e-10 and weights.sum() <= budget + 1e-10
            gross = 1 + scenarios @ weights
            assert gross.min() > 0
            if method == 'kelly':
                slope = (scenarios / gross[:, None]).mean(axis=0)
            else:
                slope = means - config['markowitz_gamma'] * covariance @ weights
            ordered = np.maximum(np.sort(slope)[::-1], 0)
            unit_caps = np.clip(budget - cap * np.arange(len(weights)), 0, cap)
            gap = max(0, float(ordered @ unit_caps - slope @ weights))
            maximum_gap = max(maximum_gap, gap)
    assert maximum_gap < 1e-7
    return maximum_gap


def verify_orders(config, daily, universe, prices, inventory, targets, orders, decision, first):
    f = D(1) if first else D(str(daily.fraction))
    fee = D(str(config['fee_bps_per_side'])) / 10000
    nav = D(str(daily.nav))
    valid = dict(universe[KEY].itertuples(index=False, name=None))
    excluded = {key for key in inventory if valid.get(key[0]) != key[1]}
    weights = {key: weight for key, weight in targets if weight > D('1e-9')}
    submitted = dict(zip(zip(orders.security_id, orders.provider_ticker), orders.submitted_units))
    for row in orders.itertuples(index=False):
        assert abs(row.signal_close - float(prices[row.provider_ticker])) < 1e-7
    positions = {key: quantity * D(str(prices[key[1]])) / nav for key, quantity in inventory.items()}
    for key in weights:
        positions.setdefault(key, D(0))
    partial = {key: D(0) if key in excluded else old + f * (weights.get(key, D(0)) - old)
               for key, old in positions.items()}
    available = 1 - fee * sum(abs(partial[key] - old) for key, old in positions.items())
    restored = (max(partial.values(), default=D(0)) > D(str(config['decision_issue_cap'])) * available + D('1e-9') or
                sum(partial.values()) > D(str(config['decision_risky_cap'])) * available + D('1e-9'))
    assert decision.risk_restore == restored and decision.mandatory_exit == bool(excluded)
    assert decision.order_count == len(orders)
    desired = weights if restored else partial
    for key, old in positions.items():
        change = nav * (desired.get(key, D(0)) - old)
        expected_order = abs(change) > D('0.00001')
        assert (key in submitted) == expected_order
        if expected_order:
            stated_change = D(submitted[key]) * D(str(prices[key[1]]))
            assert abs(stated_change - change) < D('0.000002')


def audit():
    config, result = (read_json(OUT / filename) for filename in ('protocol.json', 'result.json'))
    for filename, expected in result['output_sha256'].items():
        assert digest(OUT / filename) == expected, filename
    for filename, expected in result['code_sha256'].items():
        assert digest(ROOT / filename) == expected, filename
    samples = {'period': str}
    ledger = pd.read_csv(OUT / 'daily.csv', dtype=samples, parse_dates=['day'])
    orders = pd.read_csv(OUT / 'orders.csv', dtype={**samples, 'submitted_units': str}, parse_dates=['signal_day'])
    fills = pd.read_csv(OUT / 'trades.csv', dtype={**samples, 'submitted_units': str, 'executed_units': str,
                        'fee_usd': str}, parse_dates=['day', 'signal_day'])
    decisions = pd.read_csv(OUT / 'decisions.csv', dtype=samples, parse_dates=['day'])
    targets = pd.read_csv(OUT / 'targets.csv', parse_dates=['signal'])
    signals = pd.read_csv(OUT / 'signals.csv', index_col='signal', parse_dates=['signal',
                         'oldest_forecast_month_end', 'latest_forecast_month_end'])
    sessions, admissions, windows, raw = verify_inputs(config)
    gap = verify_targets(config, sessions, admissions, windows, raw, targets, signals)
    aliases = {day: rows for day, rows in admissions.groupby('signal_date')}
    previous = dict(zip(sessions.index[1:], sessions.index[:-1]))
    planned = grouped(orders, [*LABELS, 'signal_day'])
    executed = grouped(fills, [*LABELS, 'day'])
    chosen_targets = {day: rows for day, rows in targets.groupby('signal')}
    submitted = {(*keys, row.day): row for keys, rows in decisions.groupby(LABELS)
                 for row in rows.itertuples(index=False)}
    output = {'marks': len(ledger), 'fills': len(fills), 'decisions': len(decisions), 'orders': len(orders),
              'signals': len(signals), 'max_target_objective_gap': gap, 'max_nav_error_usd': 0.0,
              'max_cash_error_usd': 0.0, 'max_fee_error_usd': 0.0, 'max_weight_error': 0.0}
    assert orders.merge(decisions, left_on=[*LABELS, 'signal_day'], right_on=[*LABELS, 'day'],
                        how='left', validate='many_to_one').day.notna().all()
    fee_rate = D(str(config['fee_bps_per_side'])) / 10000
    close = raw.adj_close
    for keys, rows in ledger.groupby(LABELS):
        cash = D(str(config['starting_cash']))
        holdings = defaultdict(D)
        first = True
        for mark in rows.itertuples(index=False):
            day = mark.day
            quote = lambda key: D(str(close.loc[day, key[1]]))
            prefill = cash + sum(qty * quote(key) for key, qty in holdings.items())
            assert abs(prefill - D(str(mark.prefill_nav))) < D('0.000002')
            trades = executed.get((*keys, day), fills.iloc[:0])
            day_fees, turnover, cumulative_signs = D(0), D(0), []
            if previous.get(day) is not None:
                expected = planned.get((*keys, previous[day]), orders.iloc[:0])
                assert expected[KEY + ['submitted_units']].to_records(index=False).tolist() == sorted(
                    trades[KEY + ['submitted_units']].to_records(index=False).tolist())
            notionals = [D(row.submitted_units) * quote((row.security_id, row.provider_ticker))
                         for row in trades.itertuples(index=False)]
            buy_cost = sum(amount for amount in notionals if amount > 0) * (1 + fee_rate)
            sell_proceeds = -sum(amount for amount in notionals if amount < 0) * (1 - fee_rate)
            scale = min(D(1), (cash + sell_proceeds) / buy_cost) if buy_cost else D(1)
            assert abs(scale - D(str(mark.buy_scale))) < D('1e-10')
            for fill in trades.itertuples(index=False):
                key = fill.security_id, fill.provider_ticker
                frozen, quantity = D(fill.submitted_units), D(fill.executed_units)
                assert fill.signal_day == previous[day]
                assert abs(D(str(fill.proxy_close)) - quote(key)) < D('0.0000001')
                if frozen < 0:
                    assert quantity == frozen
                else:
                    assert abs(quantity - frozen * scale) < max(D('1e-10'), abs(frozen) * D('1e-10'))
                cumulative_signs.append(quantity > 0)
                amount = quantity * quote(key)
                charge = abs(amount) * fee_rate
                day_fees += charge
                turnover += abs(amount)
                output['max_fee_error_usd'] = max(output['max_fee_error_usd'], float(abs(charge - D(fill.fee_usd))))
                cash -= amount + charge
                holdings[key] += quantity
                if quantity < 0 and abs(holdings[key]) <= max(D('1e-9'), abs(quantity) * D('1e-10')):
                    del holdings[key]
            assert cumulative_signs == sorted(cumulative_signs) and min(holdings.values(), default=D(0)) >= 0
            market_values = [qty * quote(key) for key, qty in holdings.items()]
            nav = cash + sum(market_values)
            output['max_nav_error_usd'] = max(output['max_nav_error_usd'], abs(float(nav) - mark.nav))
            output['max_cash_error_usd'] = max(output['max_cash_error_usd'], abs(float(cash) - mark.cash))
            output['max_weight_error'] = max(output['max_weight_error'], abs(float(sum(market_values) / nav) - mark.risky_weight),
                                             abs(float(max(market_values, default=0) / nav) - mark.max_weight))
            assert abs(float(turnover / prefill) - mark.gross_turnover) < 1e-8
            assert abs(float(day_fees) - mark.fee) < 1e-6 and mark.names == len(holdings)
            assert mark.fills == int(trades.executed_units.map(lambda x: D(x) != 0).sum())
            if (*keys, day) not in submitted:
                continue
            decision = submitted[(*keys, day)]
            order_set = planned.get((*keys, day), orders.iloc[:0])
            target = chosen_targets[day]
            weights = [(key, D(str(w))) for key, w in zip(zip(target.security_id, target.provider_ticker), target[keys[1]])]
            verify_orders(config, mark, aliases[day], close.loc[day], holdings, weights, order_set, decision, first)
            first = False
        metrics = next(arm for arm in result['periods'][keys[0]]['arms'] if (arm['method'], arm['fraction']) == keys[1:])
        common = rows.loc[rows.in_common_prefix]
        assert common.day.iat[-1].strftime('%Y-%m-%d') == result['periods'][keys[0]]['common_end']
        growth = common.nav.iat[-1] / common.nav.iat[0]
        drawdown = (common.nav / common.nav.cummax() - 1).min()
        annualized = np.expm1(np.log(growth) * 252 / (len(common) - 1))
        np.testing.assert_allclose([growth - 1, drawdown, annualized, common.fee.sum(), common.gross_turnover.sum()],
            [metrics['total_return'], metrics['max_drawdown'], metrics['cagr'], metrics['fees_usd'],
             metrics['gross_turnover_sum']], atol=1e-8, rtol=1e-8)
        assert len(common) == metrics['daily_marks'] and int(common.breach.sum()) == metrics['breach_dates']
        path_decisions = decisions.loc[decisions.period.eq(keys[0]) & decisions.method.eq(keys[1]) &
                                       decisions.fraction.eq(keys[2])]
        included = path_decisions.day.lt(common.day.iat[-1])
        assert included.equals(path_decisions.in_common_prefix)
        assert int(path_decisions.loc[included].mandatory_exit.sum()) == metrics['mandatory_exit_batches']
        assert int(path_decisions.loc[included].risk_restore.sum()) == metrics['risk_restore_batches']
    assert output['max_nav_error_usd'] < 1e-5 and output['max_cash_error_usd'] < 1e-5
    assert output['max_fee_error_usd'] < 1e-6 and output['max_weight_error'] < 1e-8
    output['results_sha256'] = digest(OUT / 'result.json')
    output['paths'] = ledger.groupby(LABELS).ngroups
    output['unfilled_orders'] = len(orders) - len(fills)
    output['last_price_date'] = str(raw.index.get_level_values('date').max().date())
    return output


if __name__ == '__main__':
    print(json.dumps(audit(), indent=2))
