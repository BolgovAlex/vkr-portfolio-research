"""Независимый перебор исполнений на зафиксированных входах пилота 31.08.2021"""

import argparse
import hashlib
import itertools
import json
from decimal import Decimal as D
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits


SAMPLES = {'design': 768, 'evaluation': 4096}
MISSING = 'CUSIP.67066G104'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def shares(value):
    units = D(str(value))
    assert units == int(units)
    return int(units)


def enumerate_corners(case, terminal_per_share, orders):
    names = case['names']
    cash = case['settled_cash_plus_other_assets']
    nonstock = sum(D(cash[key]) for key in ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd'))
    held = np.array([shares(case['holdings'].get(k, 0)) for k in names])
    marks = [D(str(case['marks'][k])) for k in names]
    assert nonstock + sum(int(qty) * mark for qty, mark in zip(held, marks)) == D(case['nav'])
    assert D(case['settled_cash']) == D(cash['settled_cash_usd'])
    fee = D(str(case['fee_bps'])) / 10000
    mark_vector = np.array(marks, dtype=float)
    credits = []
    deltas = np.zeros((len(orders), len(names)), dtype=int)
    for i, (name, amount, limit) in enumerate(orders):
        quantity = shares(amount)
        assert quantity < 0
        deltas[i, names.index(name)] = quantity
        credits.append(float(-quantity * D(str(limit)) * (1 - fee)))

    maximum = np.full(len(terminal_per_share), -np.inf)
    min_post_nav = float('inf')
    corners = 0
    for batch in itertools.batched(itertools.product((0, 1), repeat=len(orders)), 128):
        fills = np.asarray(batch, dtype=int)
        after_cash = float(nonstock) + fills @ np.asarray(credits)
        after_shares = held + fills @ deltas
        assert np.all(after_shares >= 0)
        transition_nav = after_cash + after_shares @ mark_vector
        assert np.all(transition_nav > 0)
        # Для неотрицательного числа акций нулевая конечная выплата минимизирует капитал
        end_nav = after_cash + terminal_per_share @ after_shares.T
        maximum = np.maximum(maximum, np.max(1 - end_nav / transition_nav, axis=1))
        min_post_nav = min(min_post_nav, min(transition_nav))
        corners += len(fills)
    return {
        'path_count': len(maximum),
        'corners': corners,
        'max_loss_fraction': float(max(maximum)),
        'exceedance_paths': int((maximum > 0.1).sum()),
        'closest_distance_to_threshold': float(min(np.abs(maximum - 0.1))),
        'minimum_post_trade_nav_usd': float(min_post_nav),
    }


def compare(case, expected, sample, oracle):
    phase = expected['design']
    selected = phase['selected'] if sample == 'design' else expected['evaluation_of_fixed_action']
    assert selected is not None and selected['action'] == 'sell_only'
    expected_orders = [[k, shares(q), D(str(lim))] for k, q, lim in case['orders']]
    actual_orders = [[k, shares(q), D(str(lim))] for k, q, lim in selected['orders']]
    assert actual_orders == expected_orders
    candidates = phase['candidates'] if sample == 'design' else [selected]
    for row in candidates:
        direct = oracle[row['action']]
        risk = row['risk']
        assert risk['uncertain_paths'] == 0
        assert risk['exceedance_paths'] == direct['exceedance_paths']
        assert risk['passes'] == (direct['exceedance_paths'] <= direct['path_count'] // 100)
        assert abs(risk['max_loss_fraction'] - direct['max_loss_fraction']) < 1e-12
        assert row['robust_score'] == row['nominal_score'] == 0
        assert all(mask['expected_log_delta'] == 0 for mask in row['masks'].values())


def verify(inputs, paths, comparison):
    data = json.loads(inputs.read_bytes())
    assert digest(paths) == data['paths_sha256']
    expected = {c['id']: c for c in json.loads(comparison.read_bytes())['cases']} if comparison else {}
    result = {}
    with np.load(paths, allow_pickle=False) as archive, threadpool_limits(limits=1):
        for case in data['cases']:
            name = case['id']
            labels = case['names']
            assert case['signal'] == '2021-08-31'
            assert case['missing_return_support'] == [MISSING]
            assert len(set(labels)) == len(labels) and MISSING in labels
            assert all(key in labels for key in case['holdings'])
            assert all(key in labels and q < 0 for key, q, _ in case['orders'])
            assert case['buy_orders'] == 0
            result[name] = {}
            for sample, n_paths in SAMPLES.items():
                observed = archive[f'{name}_{sample}']
                assert observed.shape == (n_paths, len(labels) - 1)
                assert np.isfinite(observed).all() and (observed >= -1).all()
                # У неизвестного измерения цена в конце равна нулю для верхней оценки потери
                gross = np.insert(1 + observed, labels.index(MISSING), 0.0, axis=1)
                terminal = gross * np.array([float(case['marks'][k]) for k in labels])
                oracle = {action: enumerate_corners(case, terminal, orders)
                          for action, orders in [('hold', []), ('sell_only', case['orders'])]}
                result[name][sample] = oracle
                if comparison:
                    compare(case, expected[name], sample, oracle)
    assert set(result) == {'base', 'pair_12', 'pair_13'}
    assert result['pair_12'] == result['pair_13']
    assert not comparison or set(result) == set(expected)
    return {'inputs_sha256': digest(inputs), 'paths_sha256': digest(paths),
            'compared_result_sha256': digest(comparison) if comparison else None, 'cases': result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path)
    parser.add_argument('paths', type=Path)
    parser.add_argument('--compare', type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.inputs, args.paths, args.compare), ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
