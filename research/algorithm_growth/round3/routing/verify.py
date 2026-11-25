"""Verify the H43 selection and independent scenario receipts directly from orders."""

from argparse import ArgumentParser
from decimal import Decimal as D
from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import binom
from threadpoolctl import threadpool_limits

import run


def risks(values):
    ascending = np.sort(values)
    count = len(values)
    assert count == 2048
    alpha = .99
    start = math.ceil(alpha * count)
    probability = binom.cdf(np.arange(count), count, alpha)
    upper = ascending[np.flatnonzero(probability >= .95)[0]]
    full, fractional = 20, .48
    es = (ascending[-full:].sum() + fractional * ascending[-full - 1]) / (full + fractional)
    return {'var': ascending[start - 1], 'es': es, 'upper_var_95': upper,
            'passes': bool(es <= .10 and upper <= .10)}


def exact_stats(expected, actual):
    assert expected['passes'] == actual['passes']
    for name in ('var', 'es', 'upper_var_95'):
        assert abs(actual[name] - expected[name]) <= 4e-12, (name, actual, expected)


def draws(sample, seed, expected_hash):
    gross = sample.iloc[21:].to_numpy() / sample.iloc[:-21].to_numpy()
    central = gross.mean(axis=0)
    mean = (central + central.mean()) / 2
    gross *= mean / central
    indices = np.random.default_rng(seed).integers(len(gross), size=(2048, 12))
    assert sha256(indices.astype('<i8', copy=False).tobytes()).hexdigest() == expected_hash
    return np.vstack([np.prod(gross[part], axis=1) - 1 for part in np.array_split(indices, 16)])


def case(returns, book, signal, weights, market, dispatch):
    nav = D(book['decisions'][signal]['signal_nav_usd'])
    initial = sum(-returns[:, weights[key]] * float(D(quantity) * D(str(market[key])) / nav)
                  for key, quantity in book['decisions'][signal]['signal_positions'].items())
    initial = np.broadcast_to(np.asarray(initial, dtype=float), len(returns))
    if dispatch is None:
        return risks(initial)
    original = {key: (int(D(qty)), D(limit)) for key, qty, limit in dict(book['orders_common'])[signal]}
    assert dispatch['orders_whole_lots'].keys() <= original.keys()
    risk = initial.copy()
    reserved = D(0)
    for key, (old, limit) in original.items():
        count = dispatch['orders_whole_lots'].get(key, 0)
        current = D(str(market[key]))
        if old < 0:
            assert old == count
        else:
            assert 0 <= count <= old
            reserved += D(count) * limit * D('1.0003')
        transition = count * (limit - current) + abs(count) * limit * D('.0003')
        impact = -returns[:, weights[key]] * float(count * current / nav) + float(transition / nav)
        risk += impact.clip(min=0.)
    assert reserved == D(dispatch['buy_reservation_at_limits_usd'])
    return risks(risk)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=run.WORK / 'archive_root')
    parser.add_argument('--inputs', type=Path, default=run.WORK / 'hyp_risk/inputs')
    parser.add_argument('--h32', type=Path, default=run.WORK / 'round2/risk/risk_h32.py')
    args = parser.parse_args()
    result = json.loads((run.HERE / 'result.json').read_text())
    ref = run.load_module(args.h32, 'h43_verify_source')
    with threadpool_limits(limits=1):
        archive, books, signals, eligible, calendar, records = ref.read_data(args.root, args.inputs)
        bars = records.pivot(index='date', columns='ticker', values='adj_close')
        suppliers = records.pivot(index='date', columns='ticker', values='source')
        count = 0
        for seeds in result['seed_records']:
            signal = seeds['signal']
            day = pd.Timestamp(signal)
            times = calendar[calendar <= day][-253:]
            ranks = eligible.loc[(eligible.signal_date == day) & (eligible.first_session <= times[0])].sort_values('security_id')
            assets = [row for row in ranks.itertuples()
                      if bars[row.provider_ticker].reindex(times).notna().all()
                      and suppliers[row.provider_ticker].reindex(times).nunique() == 1]
            assert len(assets) == archive['roster_by_signal'][signal]
            weights = {asset.security_id: ix for ix, asset in enumerate(assets)}
            market = {asset.security_id: asset.close_nominal_candidate_usd for asset in assets}
            sample = bars.loc[times, [asset.provider_ticker for asset in assets]]
            design = draws(sample, seeds['design_seed'], seeds['design_indices_sha256'])
            check = draws(sample, seeds['validation_seed'], seeds['validation_indices_sha256'])
            for row in result['packets']:
                if row['signal'] != signal or row['status'] != 'scored':
                    continue
                book = books[row['method']]
                grid = row['design']['grid']
                accepted = []
                exact_stats(row['design']['held_only'], case(design, book, signal, weights, market, None))
                for ratio, dispatch in grid.items():
                    measured = case(design, book, signal, weights, market, dispatch)
                    exact_stats(dispatch['stats'], measured)
                    if measured['passes']:
                        accepted.append(D(ratio))
                selected = row['design']['selected_ratio']
                assert (max(accepted) if accepted else None) == (D(selected) if selected is not None else None)
                exact_stats(row['validation']['held_only'], case(check, book, signal, weights, market, None))
                comparisons = {'original': '1.00', 'cancel_buys_keep_sells': '0.00', 'static_75': '0.75'}
                if selected is not None:
                    comparisons['fixed_selected'] = selected
                for arm, ratio in comparisons.items():
                    exact_stats(row['validation'][arm], case(check, book, signal, weights, market, grid[ratio]))
                    count += 1
    assert count == 83
    print(f'H43 independent verification: 115 design choices and {count} validation arms')


if __name__ == '__main__':
    main()
