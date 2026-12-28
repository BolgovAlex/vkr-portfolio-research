"""Fixed-policy development diagnostic on joint historical returns."""

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import subprocess

import numpy as np
import pandas as pd
import pyarrow
import scipy
from scipy.stats import beta, binom

from tools.s08.risk import empirical_var, expected_shortfall


ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / 'research/studies/drawdown_control'
OUT = BASE / 'scenarios'
PROTOCOL = OUT / 'protocol.json'
SOURCE_TARGETS = ROOT / 'research/studies/partial_rebalance'
MARKET = ROOT / 'data/long_history/market/sessions.csv'
S02 = ROOT / 'research/data_foundation/s02_daily'
WINDOWS = S02 / 'development_signal_windows.parquet'
PRICES = S02 / 'development_warmup_closes.parquet'
FUNDS = BASE / 'inputs/defensive_funds.csv'
FUND_MANIFEST = BASE / 'inputs/defensive_funds_manifest.json'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def name(path):
    return path.relative_to(ROOT).as_posix()


def dated_rows(path, field, end, first=''):
    """Collect only dated rows in the requested prefix of a frozen, sorted CSV."""
    end = end.date().isoformat()
    with path.open(encoding='utf-8-sig', newline='') as source:
        previous = ''
        for row in csv.DictReader(source):
            date = row[field]
            if date > end:
                break
            require(date >= previous, f'Out-of-order dates in {name(path)}')
            if date >= first:
                yield row
            previous = date


def load_equity(config):
    signal = pd.Timestamp(config['signal_date'])
    require(signal <= pd.Timestamp('2020-12-31'), 'The final permitted anchor is 2020-12-31')
    prior_result = SOURCE_TARGETS / 'result.json'
    committed = subprocess.check_output(
        ['git', 'show', f"{config['target_commit']}:{name(prior_result)}"], cwd=ROOT,
    )
    require(committed == prior_result.read_bytes(), 'The S07 result differs from the pinned commit')
    prior = read_json(prior_result)
    targets_file = SOURCE_TARGETS / 'targets.csv'
    signals_file = SOURCE_TARGETS / 'signals.csv'
    for path in (targets_file, signals_file):
        require(sha(path) == prior['output_sha256'][path.name], f'Wrong S07 output hash: {name(path)}')
    anchor = config['signal_date']
    targets = pd.DataFrame(dated_rows(targets_file, 'signal', signal, first=anchor)).sort_values('security_id')
    chronology = list(dated_rows(signals_file, 'signal', signal, first=anchor))
    require(len(chronology) == 1, 'Expected one S07 signal row')
    evidence = chronology[0]
    oldest = pd.Timestamp(evidence['oldest_forecast_month_end'])
    latest = pd.Timestamp(evidence['latest_forecast_month_end'])
    require(oldest < latest < signal,
            'The equity forecast included an unfinished month')
    require(len(targets) == int(evidence['selected']) == 40, 'The pinned target must have 40 candidate issues')
    require(targets.security_id.is_unique and targets.provider_ticker.is_unique, 'Duplicate target issue or provider ticker')

    weights = targets[config['methods']].to_numpy(dtype=float).T
    require(np.isfinite(weights).all() and weights.min() >= -1e-12, 'Invalid frozen equity weights')
    weights = np.where(weights > 1e-12, weights, 0.0)
    risky = weights.sum(axis=1)
    require((risky > 0).all() and (risky <= 0.72 + 1e-8).all() and weights.max() <= 0.09 + 1e-8,
            'The frozen equity weights violate the original S07 target limits')

    manifest_file = S02 / 'manifest.json'
    published = {entry['path']: entry['sha256'] for entry in read_json(manifest_file)['outputs']}
    require(sha(MARKET) == prior['input_sha256'][name(MARKET)], 'Wrong French RF session file hash')
    for path in (PRICES, WINDOWS):
        require(sha(path) == published[name(path)], f'Wrong S02 output hash: {name(path)}')

    lookback = config['daily_lookback_returns']
    fields = ['date', 'rf_percent', 'rf_fraction', 'signal_at_utc']
    calendar = pd.DataFrame(dated_rows(MARKET, 'date', signal), columns=fields)
    calendar['date'] = pd.to_datetime(calendar.date)
    calendar = calendar.set_index('date')
    require(calendar.index.is_monotonic_increasing and calendar.index.is_unique and calendar.index[-1] == signal,
            'Invalid current session calendar')
    calendar = calendar.tail(lookback + 1).astype({'rf_percent': float, 'rf_fraction': float})
    dates = calendar.index
    require(len(dates) == lookback + 1, 'Missing completed sessions')
    require(calendar.rf_fraction.notna().all(), 'Missing French RF')
    np.testing.assert_allclose(calendar.rf_fraction, calendar.rf_percent / 100, atol=1e-12, rtol=0)

    target_keys = targets[['security_id', 'provider_ticker']]
    target_windows = target_keys.merge(pd.read_parquet(WINDOWS, filters=[('signal_date', '=', signal)]),
                                       on=['security_id', 'provider_ticker'], validate='one_to_one', how='left')
    require(target_windows.first_session.eq(dates[0]).all(), 'Frozen target outside the published exact S02 windows')
    tickers = targets.provider_ticker.tolist()
    prices = pd.read_parquet(PRICES, filters=[('session_date', '>=', dates[0]), ('session_date', '<=', signal),
                                              ('provider_ticker', 'in', tickers)])
    price_matrix = prices.pivot(index='session_date', columns='provider_ticker', values='adjusted_close_archive')
    price_matrix = price_matrix.loc[:, tickers]
    require(price_matrix.index.equals(dates) and np.isfinite(price_matrix).all().all() and price_matrix.gt(0).all().all(),
            'S02 adjusted prices have a gap, an extra date, or a nonpositive value')
    require(prices.source.notna().all() and prices.groupby('provider_ticker').source.nunique().eq(1).all(),
            'An equity archive source is missing or switched within its window')
    signal_clock = pd.Timestamp(calendar.signal_at_utc.iloc[-1])
    require(prices.assumed_available_at_utc.notna().all() and prices.assumed_available_at_utc.le(signal_clock).all(),
            'An equity close falls after the assumed signal timestamp')

    quotes = price_matrix.to_numpy()
    equity_returns = quotes[1:] / quotes[:-1] - 1
    metadata = {
        'market_dates': {'first_close': str(dates[0].date()), 'first_return': str(dates[1].date()),
                         'last_return': str(dates[-1].date()), 'joint_returns': lookback},
        'signal_at_utc': signal_clock.isoformat(),
        'last_forecast_month_end': str(latest.date()),
        'frozen_equity_candidate_count': len(tickers),
        'sleeves': {
            method: {'original_equity_weight_sum_after_zero_cleanup': float(total),
                     'relative_weights': [{**row, 'weight': float(weight)} for row, weight in
                                          zip(target_keys.to_dict('records'), sleeve / total) if weight > 0]}
            for method, sleeve, total in zip(config['methods'], weights, risky)
        },
    }
    inputs = (prior_result, targets_file, signals_file, MARKET, manifest_file, PRICES, WINDOWS)
    return equity_returns, weights / risky[:, None], calendar, metadata, inputs


def load_treasury(dates, funds):
    manifest = read_json(FUND_MANIFEST)
    require(sha(FUNDS) == manifest['output_sha256'] and set(funds) <= manifest['funds'].keys(),
            'Official fund file differs from its source manifest')
    fields = ['date', 'ticker', 'daily_total_return', 'nav_total_return_index']
    rows = pd.DataFrame(dated_rows(FUNDS, 'date', dates[-1], first=dates[0].date().isoformat()), columns=fields)
    rows = rows.loc[rows.ticker.isin(funds)].copy()
    rows['date'] = pd.to_datetime(rows.date)
    rows = rows.astype({'daily_total_return': float, 'nav_total_return_index': float})
    returns = rows.pivot(index='date', columns='ticker', values='daily_total_return').loc[:, funds]
    index = rows.pivot(index='date', columns='ticker', values='nav_total_return_index').loc[:, funds]
    require(returns.index.equals(dates), 'Official fund data do not match the joint session dates')
    require(np.isfinite(index).all().all() and index.gt(0).all().all(), 'Invalid fund NAV total-return index')
    changes = index.to_numpy()[1:] / index.to_numpy()[:-1] - 1
    daily = returns.to_numpy()[1:]
    np.testing.assert_allclose(changes, daily, atol=1e-10, rtol=1e-8)
    return daily


def build_weights(config, sleeves, funds):
    columns = sleeves.shape[1] + len(funds) + 1
    cash = np.zeros(columns)
    cash[-1] = 1.0
    arms = {'cash_only': cash}
    for method, sleeve in zip(config['methods'], sleeves):
        for share in config['equity_fractions']:
            for defense in config['defensive_arms']:
                weights = np.zeros(columns)
                weights[:len(sleeve)] = share * sleeve
                if defense in funds:
                    weights[len(sleeve) + funds.index(defense)] = config['treasury_fraction']
                weights[-1] = 1 - weights[:-1].sum()
                require(weights[-1] > 0, 'Missing cash budget')
                arms[f'{method}_{share:.0%}_{defense}'] = weights
    return arms


def block_relatives(daily_returns, days):
    require(np.isfinite(daily_returns).all() and (daily_returns > -1).all(), 'Invalid joint daily returns')
    rows = np.arange(len(daily_returns) - days + 1)[:, None] + np.arange(days)
    return np.cumprod(1 + daily_returns[rows], axis=1)


def draw_blocks(n_paths, n_blocks, n_starts, seed):
    rng = np.random.Generator(np.random.PCG64(seed))
    return rng.integers(n_starts, size=(n_paths, n_blocks), dtype=np.int32)


def restore_target(positions, weights, fee):
    before = positions.sum(axis=1)
    capital = before.copy()
    risky_positions, risky_weights = positions[:, :-1], weights[:-1]
    # The update is a contraction with factor bounded by fee times the noncash target share.
    for _ in range(6):
        traded = np.abs(capital[:, None] * risky_weights - risky_positions).sum(axis=1)
        capital = before - fee * traded
    traded = np.abs(capital[:, None] * risky_weights - risky_positions).sum(axis=1)
    commissions = fee * traded
    np.testing.assert_allclose(before - capital, commissions, atol=1e-12, rtol=1e-11)
    require((capital > 0).all(), 'Fees exhaust the simulated portfolio')
    return capital, traded, commissions


@dataclass(frozen=True)
class Outcome:
    maximum_drawdown: np.ndarray
    terminal_nav: np.ndarray
    turnover: np.ndarray
    commissions: np.ndarray


def simulate(relatives, draws, weights, fee):
    n_paths = len(draws)
    positions = np.zeros((n_paths, len(weights)))
    positions[:, -1] = 1.0
    peaks = np.ones(n_paths)
    mdd = np.zeros(n_paths)
    turnover = np.zeros(n_paths)
    fees = np.zeros(n_paths)
    portfolio_relatives = np.einsum('bsa,a->bs', relatives, weights)
    for block in draws.T:
        capital, traded, commissions = restore_target(positions, weights, fee)
        turnover += traded / positions.sum(axis=1)
        fees += commissions
        daily_nav = capital[:, None] * portfolio_relatives[block]
        marks = np.c_[peaks, capital, daily_nav]
        running_peaks = np.maximum.accumulate(marks, axis=1)
        peaks = running_peaks[:, -1]
        mdd = np.maximum(mdd, np.max(1 - marks / running_peaks, axis=1))
        positions = capital[:, None] * weights * relatives[block, -1]
        np.testing.assert_allclose(positions.sum(axis=1), daily_nav[:, -1], atol=1e-12, rtol=1e-11)
    return Outcome(mdd, daily_nav[:, -1], turnover, fees)


def exceedance_upper(count, n_paths, confidence):
    return 1.0 if count == n_paths else float(beta.ppf(confidence, count + 1, n_paths - count))


def summarize(outcome, config):
    mdd = outcome.maximum_drawdown
    exceedances = {}
    for limit in config['drawdown_limits']:
        count = int(np.count_nonzero(mdd > limit))
        exceedances[f'{limit:.0%}'] = {'count': count, 'p': count / len(mdd),
                                       'cp_upper_95': exceedance_upper(count, len(mdd), config['confidence'])}
    tail = config['tail_probability']
    return {'n_paths': len(mdd), 'mdd95': empirical_var(mdd, 1 - tail),
            'ced95': expected_shortfall(mdd, 1 - tail),
            'terminal_var95': 1 - empirical_var(outcome.terminal_nav, tail),
            'mean_log_growth': float(np.log(outcome.terminal_nav).mean()),
            'mean_annual_turnover': float(outcome.turnover.mean()),
            'mean_total_fees_per_initial_usd': float(outcome.commissions.mean()),
            'drawdown_exceedances': exceedances}


def choose(selection, limits, budget):
    choices = {}
    for limit in limits:
        label = f'{limit:.0%}'
        passed = [arm for arm, result in selection.items()
                  if result['drawdown_exceedances'][label]['cp_upper_95'] <= budget]
        choices[label] = min(passed, key=lambda arm: (-selection[arm]['mean_log_growth'], arm), default=None)
    return choices


def check_arithmetic():
    fee = .0003
    weights = np.array([.5, .5])
    cash = np.array([0.0, 1.0])
    invested = 1 / (1 + .5 * fee)
    draw = np.array([[0]])
    neutral = simulate(np.ones((1, 2, 2)), draw, weights, fee)
    np.testing.assert_allclose(neutral.terminal_nav, invested, atol=1e-13)
    np.testing.assert_allclose(neutral.maximum_drawdown, 1 - invested, atol=1e-13)
    np.testing.assert_allclose(neutral.commissions, .5 * invested * fee, atol=1e-13)
    np.testing.assert_allclose(neutral.turnover, .5 * invested, atol=1e-13)
    shock = np.array([[[1.2, 1.0], [.8, 1.0]]])
    falling = simulate(shock, draw, weights, fee)
    np.testing.assert_allclose(falling.maximum_drawdown, 1 - .9 / 1.1, atol=1e-13)
    np.testing.assert_allclose(falling.terminal_nav, .9 * invested, atol=1e-13)
    cash_result = simulate(shock, draw, cash, fee)
    np.testing.assert_array_equal(cash_result.terminal_nav, [1.0])
    np.testing.assert_array_equal(cash_result.commissions, [0.0])

    # A sell and a buy occur concurrently from the observed money values.
    capital, traded, commissions = restore_target(np.array([[.6, .1, .3]]), np.array([.3, .3, .4]), fee)
    np.testing.assert_allclose(traded, [.5], atol=1e-13)
    np.testing.assert_allclose(commissions, [.5 * fee], atol=1e-13)
    np.testing.assert_allclose(capital, [1 - .5 * fee], atol=1e-13)

    for count in (0, 15, 81, 100):
        upper = exceedance_upper(count, 100, .95)
        if count < 100:
            np.testing.assert_allclose(binom.cdf(count, 100, upper), .05, atol=1e-13)
        else:
            np.testing.assert_equal(upper, 1.0)
    np.testing.assert_allclose(expected_shortfall([.0, .1, .2, .3], .625), (.3 + .5 * .2) / 1.5)
    return ['initial buy and no terminal liquidation', 'drawdown from previous peak', 'cash without fees',
            'simultaneous sale and buy on drifted holdings', 'exact binomial upper limit including edge counts',
            'fractional boundary for empirical CED']


def paired_summary(outcomes):
    pairs = {}
    for key, sleeve in outcomes.items():
        base, defense = key.rsplit('_', 1)
        if defense not in ('SHY', 'IEF'):
            continue
        control = outcomes[f'{base}_cash']
        pairs[key] = {'control': f'{base}_cash',
                      'mean_paired_log_growth_difference': float(np.mean(np.log(sleeve.terminal_nav) -
                                                                        np.log(control.terminal_nav))),
                      'mean_paired_mdd_difference': float(np.mean(sleeve.maximum_drawdown - control.maximum_drawdown))}
    return pairs


def run(config):
    checks = check_arithmetic()
    equity, sleeves, calendar, metadata, inputs = load_equity(config)
    funds = tuple(arm for arm in config['defensive_arms'] if arm != 'cash')
    treasury = load_treasury(calendar.index, list(funds))
    joint = np.c_[equity, treasury, calendar.rf_fraction.iloc[1:].to_numpy()]
    paths = config['draws_per_sample']
    days = config['block_sessions']
    blocks, extra = divmod(config['path_sessions'], days)
    require(extra == 0 and paths >= 512, 'Invalid number of blocks or samples')
    require(config['selection_seed'] != config['validation_seed'], 'Selection and validation seeds must differ')
    relatives = block_relatives(joint, days)
    arms = build_weights(config, sleeves, funds)
    require(len(arms) == 19, 'Protocol requires 19 distinct arms')
    fee = config['fee_bps_per_side'] / 10000

    selectors = draw_blocks(paths, blocks, len(relatives), config['selection_seed'])
    selection = {arm: simulate(relatives, selectors, weights, fee) for arm, weights in arms.items()}
    selection_metrics = {arm: summarize(outcome, config) for arm, outcome in selection.items()}
    budget = config['max_exceedance_probability']
    preliminary = choose(selection_metrics, config['drawdown_limits'], budget)

    holdout = draw_blocks(paths, blocks, len(relatives), config['validation_seed'])
    chosen = sorted({arm for arm in preliminary.values() if arm is not None})
    validation_metrics = {arm: summarize(simulate(relatives, holdout, arms[arm], fee), config) for arm in chosen}
    decisions = {}
    for limit, arm in preliminary.items():
        upper = None if arm is None else validation_metrics[arm]['drawdown_exceedances'][limit]['cp_upper_95']
        status = 'no_selection' if arm is None else ('approved' if upper <= budget else 'validation_failed')
        decisions[limit] = {'preliminary_arm': arm, 'status': status, 'validation_cp_upper_95': upper}

    return {
        'source': metadata,
        'input_hashes': {name(path): sha(path) for path in (*inputs, FUNDS, FUND_MANIFEST, PROTOCOL)},
        'code_hashes': {name(path): sha(path) for path in (Path(__file__).resolve(), ROOT / 'tools/s08/risk.py')},
        'versions': {'python': platform.python_version(), 'numpy': np.__version__, 'pandas': pd.__version__,
                     'scipy': scipy.__version__, 'pyarrow': pyarrow.__version__},
        'randomization': {'possible_overlapping_block_starts': len(relatives), 'blocks_per_path': blocks,
                          'selection_int32_le_sha256': hashlib.sha256(selectors.astype('<i4').tobytes()).hexdigest(),
                          'validation_int32_le_sha256': hashlib.sha256(holdout.astype('<i4').tobytes()).hexdigest()},
        'metrics': {'selection': selection_metrics, 'selection_paired_treasury': paired_summary(selection),
                    'validation': validation_metrics, 'decisions': decisions},
        'checks': checks + ['verified S07 commit, target and signal receipts', 'strict forecast date chronology',
                            'no dated quantities parsed beyond the signal in equity targets, quotes, RF or funds',
                            'pinned S02 exact one-source windows', 'exact jointly aligned market dates',
                            'French RF units and ETF daily returns reconciled to index changes',
                            'self-financing and marked-to-market identities in every modeled batch',
                            'validation evaluated selected policies only'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--check', action='store_true', help='Recompute and match the saved result')
    modes.add_argument('--preflight', action='store_true', help='Check equity provenance and arithmetic before fund data')
    arguments = parser.parse_args()
    config = read_json(PROTOCOL)
    if arguments.preflight:
        equity, _, _, metadata, _ = load_equity(config)
        print(json.dumps({'source': metadata, 'equity_shape': equity.shape, 'checks': check_arithmetic()}, indent=2))
        return

    started = datetime.now(timezone.utc).isoformat()
    calculated = run(config)
    result_file = OUT / 'result.json'
    dated_record = {'started_at', 'ended_at'}
    report = {
        'run_id': config['id'], 'status': 'completed', 'question_id': 'S08',
        'reason_for_run': config['reason_for_run'], 'stage': 'development', 'protocol_id': config['id'],
        'data_period': calculated['source']['market_dates'], 'fit_label_cutoff': config['signal_date'],
        'configuration': config, 'seed': {'selection': config['selection_seed'], 'validation': config['validation_seed']},
        'started_at': started, 'ended_at': datetime.now(timezone.utc).isoformat(),
        'outputs': [name(result_file)], 'errors': [], 'reserved_outcomes_read': False, **calculated,
    }
    if arguments.check:
        previous = read_json(result_file)
        require({k: v for k, v in report.items() if k not in dated_record} ==
                {k: v for k, v in previous.items() if k not in dated_record}, 'Saved result differs from rerun')
        print('Reproduction matched saved result and all input/code hashes.')
    else:
        require(not result_file.exists(), 'Saved run already exists; reproduce it with --check')
        result_file.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps(report['metrics']['decisions'], indent=2))


if __name__ == '__main__':
    main()
