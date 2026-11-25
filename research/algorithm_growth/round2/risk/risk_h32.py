"""Re-run matched capital-base sensitivity on the H25 development order packets."""

import argparse
from collections import Counter
from hashlib import sha256
import gzip
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import binom
from threadpoolctl import threadpool_limits


HERE = Path(__file__).resolve().parent
SRC = {
    'archive': '.research_work/long_history/prices/johnbrick_prices.parquet',
    'halts': '.research_work/long_history/universe/source/johnbrick_no_trade_days.csv',
    'sessions': 'data/release_v1/market_inputs/sessions.csv',
    'year_end': 'research/completion/m03_wide_development/year_end.json.gz',
    'marks': 'research/stage_close/s04_causal/nominal_signal_marks.parquet',
    'windows': 'research/data_foundation/s02_daily/development_signal_windows.parquet',
    'admissions': 'research/data_foundation/s02/admissions.parquet',
    'h25': 'research/algorithm_growth/preflight/policies/h25.json',
}
PROFILES = {'moderate': (.95, .25), 'conservative': (.99, .10)}
METHODS = ('kelly', 'markowitz')
SOURCES = {'yahoo', 'tiingo', 'crsp', 'kaggle', 'wiki'}
CHUNKS = 16
ADAPT = {'stress_eased': 0.8, 'archive_law': 1.0, 'stress_amplified': 1.2}


def resolve(root, local, name):
    exact = root / SRC[name]
    return exact if exact.is_file() else local / exact.name


def read_data(root, inputs):
    books = json.loads(gzip.decompress(resolve(root, inputs, 'year_end').read_bytes()))
    methods = books['pvh_cases']['2020-03-19']['methods']
    decisions = list(methods[METHODS[0]]['decisions'])
    limits = [pd.Timestamp(d) for d in (decisions[0], decisions[-1])]
    filters = [('signal_date', '>=', limits[0]), ('signal_date', '<=', limits[-1])]
    marks = pd.read_parquet(resolve(root, inputs, 'marks'), filters=filters)
    admissions = pd.read_parquet(resolve(root, inputs, 'admissions'), filters=filters)
    windows = pd.read_parquet(resolve(root, inputs, 'windows'), filters=filters)
    eligible = admissions.merge(windows, on=['signal_date', 'security_id', 'provider_ticker'], validate='1:1')
    eligible = eligible.merge(
        marks.loc[marks.nominal_mark_admitted, ['signal_date', 'security_id', 'close_nominal_candidate_usd']],
        on=['signal_date', 'security_id'], validate='1:1',
    )
    sessions = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(resolve(root, inputs, 'sessions')).session_date))
    first = sessions[sessions <= limits[0]][-253]
    prices = pd.read_parquet(resolve(root, inputs, 'archive'),
                             columns=['date', 'ticker', 'close', 'adj_close', 'source'],
                             filters=[('date', '>=', first), ('date', '<=', limits[1])])
    prices = prices.loc[prices.source.isin(SOURCES) & prices.date.isin(sessions) & prices.close.gt(0)
                        & prices.adj_close.gt(0) & prices.ticker.isin(eligible.provider_ticker)]
    halt = pd.read_csv(resolve(root, inputs, 'halts'), usecols=['date', 'ticker'], parse_dates=['date'])
    prices = prices.loc[~pd.MultiIndex.from_frame(prices[['date', 'ticker']]).isin(
        pd.MultiIndex.from_frame(halt[['date', 'ticker']]))]
    assert not prices.duplicated(['date', 'ticker']).any()
    return books, methods, decisions, eligible, sessions, prices


def terminal_law(history, index):
    block_gross = history[21:] / history[:-21]
    gross_mean = np.full(len(block_gross), 1 / len(block_gross)) @ block_gross
    gross_target = (gross_mean + gross_mean.mean()) / 2
    law = block_gross * (gross_target / gross_mean)
    loglaw = np.log(law)
    starts = [np.random.default_rng(21169 + 100 * index + chunk).integers(
        0, len(law), size=(256, 12)) for chunk in range(CHUNKS)]
    return np.concatenate([np.expm1(loglaw[sample].sum(axis=1)) for sample in starts])


def calculate(returns, initial, columns, order, transition):
    base = -returns @ initial
    marginal = -returns[:, columns] * order
    assert np.all(transition >= 0) and transition.sum() < 1
    outcomes = {}
    for name, pattern in {'all_fills': np.ones(len(order)), 'no_sales': order > 0,
                          'no_buys': order < 0, 'no_fills': np.zeros(len(order))}.items():
        cost = transition @ pattern
        future_loss = base + marginal @ pattern
        post = future_loss / (1 - cost)
        pre = future_loss + cost
        # With nonnegative ending value, the same transition cannot improve pre-trade normalized loss.
        assert np.max(post) <= 1 + 1e-13
        assert np.all(pre >= post - 1e-13)
        np.testing.assert_allclose(pre, cost + (1 - cost) * post, rtol=0, atol=1e-13)
        outcomes[name] = pre, post
    return base, marginal, outcomes


def envelope(base, marginal, transition):
    before = base + np.maximum(0, marginal + transition).sum(axis=1)
    assert np.max(before) <= 1 + 1e-13  # maximum pre-trade loss, so all ending NAVs remain nonnegative
    value = base.copy()
    for _ in range(60):
        choice = marginal + value[:, None] * transition > 0
        following = (base + np.sum(choice * marginal, axis=1)) / (1 - choice @ transition)
        if np.max(np.abs(following - value)) < 1e-13:
            assert np.all(before >= following - 1e-13)
            return before, following
        value = following
    raise AssertionError('piecewise-linear-fractional envelope failed to converge')


def stats(loss, alpha, budget):
    ordered = np.sort(loss)
    n = len(ordered)
    rank = math.ceil(n * alpha)
    upper_rank = int(binom.ppf(.95, n, alpha)) + 1
    expected_shortfall = ((rank - n * alpha) * ordered[rank - 1] + ordered[rank:].sum()) / (n * (1 - alpha))
    bound = float(ordered[upper_rank - 1])
    return {'var': float(ordered[rank - 1]), 'es': float(expected_shortfall), 'upper_var_95': bound,
            'passes': bool(expected_shortfall <= budget and bound <= budget)}


def reference_check(scored, reference):
    for profile, outcomes in scored.items():
        existing = reference['sets'][profile]
        for group in ('all_fills', 'no_sales', 'no_buys', 'no_fills', 'group_max', 'envelope'):
            control = existing['corners'][group] if group in existing['corners'] else existing[group]
            current = outcomes[group]['post']
            for field in ('var', 'es', 'upper_var_95'):
                assert abs(current[field] - control[field]) <= 1e-8, (
                    reference['day'], reference['method'], profile, group, field, current[field], control[field])


def vertex_test():
    rng = np.random.default_rng(683)
    maximum = 0
    for n in range(1, 9):
        a = rng.uniform(-.05, .05, size=(64, n))
        c = rng.uniform(0, .01, size=n)
        b = rng.uniform(-.2, .2, size=64)
        f = ((np.arange(2**n)[:, None] >> np.arange(n)) & 1).astype(float)
        pre, post = envelope(b, a, c)
        exact_pre = (b[:, None] + (a + c) @ f.T).max(axis=1)
        exact_post = ((b[:, None] + a @ f.T) / (1 - f @ c)).max(axis=1)
        maximum = max(maximum, np.max(abs(exact_pre - pre)), np.max(abs(exact_post - post)))
    assert maximum < 1e-13
    return {'order_counts': 8, 'scenario_batches': 512, 'maximum_error': float(maximum)}


def batches(root, inputs):
    archive, methods, decisions, eligible, calendar, prices = read_data(root, inputs)
    reference = json.loads(resolve(root, inputs, 'h25').read_text())
    ref = {(a['day'], a['method']): a for a in reference['data']}
    prices_wide = prices.pivot(index='date', columns='ticker', values='adj_close')
    source_wide = prices.pivot(index='date', columns='ticker', values='source')
    rows, by_tape = [], {}
    for index, signal in enumerate(decisions):
        day = pd.Timestamp(signal)
        dates = calendar[calendar <= day][-253:]
        selected = eligible[eligible.signal_date.eq(day) & eligible.first_session.le(dates[0])].sort_values('security_id')
        ticker_to_count = source_wide.reindex(index=dates, columns=selected.provider_ticker).nunique()
        sample = prices_wide.reindex(index=dates, columns=selected.provider_ticker)
        selected = selected.loc[selected.provider_ticker.isin(sample.columns[sample.notna().all() & ticker_to_count.eq(1)])]
        columns_by_key = dict(zip(selected.security_id, range(len(selected)), strict=True))
        by_tape[signal] = len(selected)
        assert len(selected) == archive['roster_by_signal'][signal], (signal, len(selected), archive['roster_by_signal'][signal])
        returns = terminal_law(sample[selected.provider_ticker].to_numpy(), index)
        prices_used = dict(zip(selected.security_id, selected.close_nominal_candidate_usd, strict=True))
        for method in METHODS:
            expected = ref[signal, method]
            trace = methods[method]
            decision = trace['decisions'][signal]
            batch = dict(trace['orders_common']).get(signal, [])
            held = decision['signal_positions']
            row = {'signal': signal, 'method': method, 'orders': len(batch)}
            missing = sorted((set(held) | {a[0] for a in batch}) - set(columns_by_key))
            if not batch or missing:
                kind = 'empty' if not batch else 'unsupported'
                assert expected['status'] == kind
                rows.append({**row, 'status': kind, 'unavailable_input': missing})
                continue
            assert expected['status'] == 'scored'
            nav = float(decision['signal_nav_usd'])
            initial = np.zeros(len(selected))
            for key, quantity in held.items():
                initial[columns_by_key[key]] = float(quantity) * prices_used[key] / nav
            cols = [columns_by_key[key] for key, _, _ in batch]
            signed = np.array([float(quantity) * prices_used[key] / nav for key, quantity, _ in batch])
            cost = np.array([(float(quantity) * (float(limit) - prices_used[key])
                              + abs(float(quantity)) * float(limit) * .0003) / nav
                             for key, quantity, limit in batch])
            row['transition_full_fill_fraction'] = float(cost.sum())
            laws = {}
            for law, factor in ADAPT.items():
                rx = np.maximum(-.95, np.where(returns < 0, factor * returns, returns)) if factor != 1 else returns
                base, marginal, outcomes = calculate(rx, initial, cols, signed, cost)
                outcomes['group_max'] = tuple(np.max([pair[i] for pair in outcomes.values()], axis=0) for i in range(2))
                outcomes['envelope'] = envelope(base, marginal, cost)
                profiles = {}
                for profile, (alpha, budget) in PROFILES.items():
                    # The exact original H25 fixed witnesses were selected on independent design draws.
                    subset = {tuple(item) for item in expected['sets'][profile]['fixed_subset_orders']}
                    pattern = np.array([tuple(item) in subset for item in batch])
                    fixed_cost = cost @ pattern
                    fixed_future = base + marginal @ pattern
                    group = dict(outcomes, fixed_subset=(fixed_future + fixed_cost, fixed_future / (1 - fixed_cost)))
                    scores = {name: {'pre': stats(pre, alpha, budget), 'post': stats(post, alpha, budget)}
                              for name, (pre, post) in group.items()}
                    for x in scores.values():
                        x['post_pass_pre_fail'] = x['post']['passes'] and not x['pre']['passes']
                        assert not x['pre']['passes'] or x['post']['passes']
                    profiles[profile] = scores
                if factor == 1:
                    reference_check(profiles, expected)
                laws[law] = profiles
            rows.append({**row, 'status': 'scored', 'laws': laws})
        print(signal, len(selected), [x['status'] for x in rows[-2:]], flush=True)
    counts = Counter()
    flips = []
    for row in rows:
        for law, profiles in row.get('laws', {}).items():
            for profile, scores in profiles.items():
                for group, result in scores.items():
                    counts[(law,profile,group)] += int(result['post_pass_pre_fail'])
                    if result['post_pass_pre_fail']:
                        flips.append({'law': law, 'profile': profile, 'group': group, 'signal': row['signal'],
                                      'method': row['method'], **result})
    return {'roster': by_tape, 'checks': vertex_test(),
            'scored_packets': sum(row['status'] == 'scored' for row in rows), 'all_packets': len(rows),
            'independent_paths_per_packet_law': CHUNKS * 256, 'provenance': {
                k: {'repo_path': SRC[k], 'sha256': sha256(resolve(root, inputs, k).read_bytes()).hexdigest()}
                for k in SRC},
            'counts': {':'.join(k): v for k, v in sorted(counts.items())}, 'crossings': flips, 'batches': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--inputs', type=Path, default=HERE / 'inputs')
    parser.add_argument('--output', type=Path, default=HERE / 'h32_result.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        result = batches(args.root, args.inputs)
    value = json.dumps(result, indent=2) + '\n'
    if args.check:
        assert args.output.read_text() == value
    else:
        args.output.write_text(value)
    print('scored', result['scored_packets'], 'crossings', len(result['crossings']))


if __name__ == '__main__':
    main()
