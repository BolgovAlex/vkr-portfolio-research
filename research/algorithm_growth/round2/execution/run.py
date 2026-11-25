"""Deeper reproducible structural screens for H25, H26 and H29."""
from __future__ import annotations

import argparse
import gzip
import hashlib
from itertools import combinations, product
import json
from pathlib import Path

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

HERE = Path(__file__).resolve().parent
ALPHA = .95
FEE = .0053


def filehash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tail(x, alpha=ALPHA, axis=0):
    k = x.shape[axis] * (1 - alpha)
    weights = np.clip(k - np.arange(x.shape[axis]), 0., 1.)
    ordered = np.flip(np.sort(x, axis=axis), axis=axis)
    return np.tensordot(weights / k, ordered, axes=(0, axis))


def evidence():
    source = HERE / 'inputs/h25.json'
    history = json.loads(source.read_text())['data']
    summary = {}
    for profile in ('moderate', 'conservative'):
        rows = []
        for row in history:
            if row['status'] != 'scored':
                continue
            data = row['sets'][profile]
            native = all(data['corners'][name]['terminal_pass']
                         for name in ('all_fills', 'no_buys', 'no_sales'))
            group, envelope, witness = (data[k]['terminal_pass']
                                        for k in ('group_max', 'envelope', 'fixed_subset'))
            assert not envelope or group
            assert not group or native
            rows.append({
                'date': row['day'], 'method': row['method'],
                'original_accepted': row['gate_status'] == 'passed_design_and_independent_checks',
                'native_terminal_only': native, 'four_state_max': group, 'any_fill': envelope,
                'fixed_witness': witness,
                'any_fill_minus_native_max_state_ES': data['envelope']['es'] - max(
                    data['corners'][k]['es'] for k in ('all_fills', 'no_buys', 'no_sales')),
            })
        summary[profile] = {
            'scored': len(rows), 'unsupported': len(history) - len(rows),
            'native_pass_any_fill_fail': sum(r['native_terminal_only'] and not r['any_fill'] for r in rows),
            'native_pass_fixed_witness_fail': sum(r['native_terminal_only'] and not r['fixed_witness'] for r in rows),
            'originally_accepted_native_pass_any_fill_fail': sum(
                r['original_accepted'] and r['native_terminal_only'] and not r['any_fill'] for r in rows),
            'median_envelope_minus_native_ES': float(np.median([r['any_fill_minus_native_max_state_ES'] for r in rows])),
            'rows': rows,
        }
    return {'input_sha256': filehash(source), 'summary': summary}


def lot_book():
    archive = HERE / 'inputs/year_end.json.gz'
    assert filehash(archive) == '4e41c3fcc844ca1ac9ac143b5e748c3896e66e0490ec59b0529dacf3ae2310ab'
    x = json.load(gzip.open(archive))
    date, initial = x['pvh_cases']['2020-03-19']['methods']['equal']['orders_common'][0]
    ids, maximum, limits = zip(*(initial[int((i + .5) * len(initial) / 24)] for i in range(24)))
    max_lot = np.asarray([int(x) for x in maximum])
    price = np.asarray(limits, dtype=float)
    uniform = np.floor(.75 * max_lot).astype(int)
    capital = uniform @ price / .35
    return date, ids, max_lot, price / capital, uniform, capital


def paths(seed, n, regime):
    rng = np.random.default_rng(seed)
    characteristics = np.random.default_rng(91612)
    beta = characteristics.uniform(.65, 1.35, 24)
    idio = characteristics.uniform(.75, 1.25, 24)
    groups = np.arange(24) % 4
    common = rng.normal(0, .022, (n, 8, 1))
    sector = rng.normal(0, .016, (n, 8, 4))
    residual = rng.normal(0, .035, (n, 8, 24))
    log = .009 + common * beta + sector[:, :, groups] + residual * idio
    if regime == 'market_crash':
        log[:, 2] -= .32 * beta
        log[:, 3] -= .08 * beta
    if regime == 'sector_crash':
        selected = rng.integers(0, 4, n)
        exposed = selected[:, None] == groups
        log[:, 3] -= .48 * exposed
        log[:, 4] -= .14 * exposed
    if regime == 'rebound':
        log[:, 1] -= .55 * beta
        log[:, 4] += .44 * beta
        log[:, 5] += .18 * beta
    return np.concatenate((np.ones((n, 1, 24)), np.exp(log.cumsum(axis=1))), axis=1)


def select(mode, design, price, uniform, max_lot):
    groups = np.arange(len(price)) % 4
    n = len(price)
    budget = float(uniform @ price)
    constraints = [(price, budget * .995, budget)]
    for group in range(4):
        p = price * (groups == group)
        allotted = float(uniform @ p)
        constraints.append((p, allotted - budget * .05, allotted + budget * .05))
    bound = np.minimum(max_lot, np.floor(budget * .08 / price))
    # The common uncertainty set does not permit a bigger marked purchase than
    # the uniform comparator, so the common proportional cost also caps cash.
    assert (uniform <= bound).all()
    gross_loss = []
    for dataset in design.values():
        ret = dataset[:, -1, :] - 1
        mean = (ret.mean(axis=0) - FEE) * price
        constraints.append((mean, float(uniform @ mean) - .0015, np.inf))
        gross_loss.append(np.maximum(0, FEE - ret) * price)

    if mode == 'standalone':
        objective = np.mean([tail(x) for x in gross_loss], axis=0)
        matrix, lower, upper = zip(*constraints, strict=True)
        model = milp(objective, integrality=np.ones(n), bounds=Bounds(0, bound),
                     constraints=LinearConstraint(matrix, lower, upper),
                     options={'time_limit': 10, 'mip_rel_gap': .005})
    else:
        counts = [len(x) for x in gross_loss]
        nreg = len(counts)
        off = n + 1 + nreg
        variables = off + sum(counts)
        matrix = lil_matrix((len(constraints) + nreg + sum(counts), variables))
        lo, hi = np.full(matrix.shape[0], -np.inf), np.full(matrix.shape[0], np.inf)
        for i, (row, lower, upper) in enumerate(constraints):
            matrix[i, :n] = row
            lo[i], hi[i] = lower, upper
        i = len(constraints)
        j = off
        for r, losses in enumerate(gross_loss):
            count = counts[r]
            eta = n + 1 + r
            matrix[i, n] = -1
            matrix[i, eta] = 1
            matrix[i, j:j+count] = 1 / ((1-ALPHA) * count)
            hi[i] = 0
            i += 1
            for k, loss in enumerate(losses):
                matrix[i, :n] = loss
                matrix[i, eta] = -1
                matrix[i, j+k] = -1
                hi[i] = 0
                i += 1
            j += count
        objective = np.zeros(variables)
        objective[n] = 1
        integrality = np.zeros(variables)
        integrality[:n] = 1
        variable_ub = np.r_[bound, np.full(variables-n, np.inf)]
        model = milp(objective, integrality=integrality, bounds=Bounds(0, variable_ub),
                     constraints=LinearConstraint(matrix.tocsc(), lo, hi),
                     options={'time_limit': 10, 'mip_rel_gap': .005})
    if model.x is None:
        return None, {'status': int(model.status), 'gap': None}
    assert np.abs(model.x[:n] - np.rint(model.x[:n])).max() < 1e-5
    chosen = np.rint(model.x[:n]).astype(int)
    assert np.all((0 <= chosen) & (chosen <= bound))
    assert all(a - 1e-8 <= chosen @ x <= b + 1e-8 for x, a, b in constraints)
    return chosen, {'status': int(model.status), 'gap': float(model.mip_gap)}


def risk_scores(data, weights):
    full = (FEE + 1 - data[:, -1, :]) * weights
    upper = np.maximum(full, 0).sum(axis=1)
    groups = np.maximum(full.sum(axis=1), 0)
    return upper, {'ES95': float(tail(upper)), 'full_fill_ES95': float(tail(full.sum(axis=1))),
                   'group_ES95': float(tail(groups)), 'full_fill_mean_return': float(-full.sum(axis=1).mean())}


def paired_interval(control, candidate, seed):
    rng = np.random.default_rng(seed)
    indexes = rng.integers(len(control), size=(600, len(control)))
    deltas = tail(control[indexes], axis=1) - tail(candidate[indexes], axis=1)
    return np.quantile(deltas, [.025, .975]).tolist()


def fixed_drawdown(values, mask):
    series = 1 + values @ mask
    assert np.min(series) > 0
    return np.max(1 - series / np.maximum.accumulate(series, axis=1), axis=1)


def drawdown_envelope(values):
    peak_trough = combinations(range(values.shape[1]), 2)
    best = np.zeros(len(values))
    best_mask = np.zeros((len(values), values.shape[2]), dtype=bool)
    for t, u in peak_trough:
        peak = values[:, t]
        delta = peak - values[:, u]
        min_nav = 1 + np.minimum(peak, 0).sum(axis=1)
        assert np.min(min_nav) > 0
        left = np.zeros(len(values))
        right = np.maximum(delta, 0).sum(axis=1) / min_nav
        for _ in range(40):
            z = (left + right) / 2
            residual = np.maximum(delta - z[:, None] * peak, 0).sum(axis=1) - z
            left = np.where(residual > 0, z, left)
            right = np.where(residual > 0, right, z)
        better = right > best
        best[better] = right[better]
        best_mask[better] = (delta - right[:, None] * peak > 0)[better]
    return best, best_mask


def drawdown_study(returns, design, sizes):
    result = {}
    for name in ('uniform', 'minimax'):
        if name not in sizes:
            continue
        weights = sizes[name]
        trial = (design['market_crash'] - 1 - FEE) * weights
        upper, witness = drawdown_envelope(trial)
        mask = witness[int(np.argmax(upper))]
        per_regime = {}
        for regime, data in returns.items():
            v = (data - 1 - FEE) * weights
            dd, _ = drawdown_envelope(v)
            all_dd = fixed_drawdown(v, np.ones(len(weights)))
            fixed_dd = fixed_drawdown(v, mask)
            assert (all_dd <= dd + 1e-10).all() and (fixed_dd <= dd + 1e-10).all()
            terminal = np.maximum(-v[:, -1], 0).sum(axis=1)
            witness_terminal = -v[:, -1] @ mask
            per_regime[regime] = {
                'count': len(v), 'group_drawdown_fail': int((all_dd > .15).sum()),
                'any_fill_drawdown_fail': int((dd > .15).sum()),
                'any_fill_terminal_pass_drawdown_fail': int(((terminal <= .10) & (dd > .15)).sum()),
                'fixed_design_subset_terminal_pass_drawdown_fail': int(((witness_terminal <= .10) & (fixed_dd > .15)).sum()),
                'mean_envelope_minus_group_drawdown': float((dd-all_dd).mean()),
                'ES95_envelope_drawdown': float(tail(dd)),
            }
        mini = (returns['rebound'][:64, :, :4] - 1 - FEE) * weights[:4]
        analytic, _ = drawdown_envelope(mini)
        exhaustive = np.max([fixed_drawdown(mini, np.array(x)) for x in product((0, 1), repeat=4)], axis=0)
        error = float(np.abs(analytic - exhaustive).max())
        assert error < 1e-10
        result[name] = {'regimes': per_regime, 'subset_size': int(mask.sum()),
                        'max_binary_vertex_error': error}
    return result


def run():
    date, ids, cap, price, uniform, capital = lot_book()
    known = ('calm', 'market_crash', 'sector_crash')
    design = {regime: paths(311 + i, 160, regime) for i, regime in enumerate(known)}
    eval_sets = {regime: paths(611 + i, 768, regime) for i, regime in enumerate((*known, 'rebound'))}
    sizes, solves = {'uniform': uniform}, {}
    for mode in ('standalone', 'minimax'):
        chosen, receipt = select(mode, design, price, uniform, cap)
        solves[mode] = receipt
        if chosen is not None:
            sizes[mode] = chosen
    summary = {}
    weight_vectors = {name: size * price for name, size in sizes.items()}
    candidate_rows = {}
    for name, size in sizes.items():
        w = weight_vectors[name]
        by_regime = {}
        for i, (regime, scenarios) in enumerate(eval_sets.items()):
            upper, metric = risk_scores(scenarios, w)
            benchmark, _ = risk_scores(scenarios, weight_vectors['uniform'])
            metric['ES95_improvement_vs_uniform_mc95'] = paired_interval(benchmark, upper, 271 + i)
            if 'standalone' in weight_vectors:
                standalone, _ = risk_scores(scenarios, weight_vectors['standalone'])
                metric['ES95_improvement_vs_standalone_mc95'] = paired_interval(standalone, upper, 271 + i)
            _, design_metric = risk_scores(design.get(regime, design['market_crash']), w)
            metric['full_fill_design_mean_return'] = design_metric['full_fill_mean_return'] if regime in design else None
            by_regime[regime] = metric
        groups = np.arange(len(w)) % 4
        summary[name] = {
            'marked_NAV_fraction': float(w.sum()), 'cash_max_NAV_fraction': float(w.sum() * (1 + FEE)),
            'concentration_HHI': float(((w / w.sum()) ** 2).sum()), 'max_name_fraction_of_invested': float(w.max() / w.sum()),
            'group_NAV_fractions': [float(w[groups == i].sum()) for i in range(4)],
            'orders': int((size > 0).sum()), 'whole_lot_allocation': dict(zip(ids, size.tolist(), strict=True)),
            'regimes': by_regime, 'worst_known_ES95': max(by_regime[k]['ES95'] for k in known),
        }
        candidate_rows[name] = {k: by_regime[k]['full_fill_mean_return']
                                - risk_scores(eval_sets[k], weight_vectors['uniform'])[1]['full_fill_mean_return']
                                for k in eval_sets}
    return {'protocol_sha256': filehash(HERE / 'protocol.json'), 'code_sha256': filehash(Path(__file__)),
            'H25': evidence(),
            'H26': {'sizing_archived_date': date, 'synthetic_capital': capital, 'solver': solves,
                    'results': summary, 'scenario_mean_delta_vs_uniform': candidate_rows},
            'H29': drawdown_study(eval_sets, design, weight_vectors)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    options = parser.parse_args()
    outcome = run()
    destination = HERE / 'result.json'
    if options.check:
        assert json.loads(destination.read_text()) == outcome
    else:
        destination.write_text(json.dumps(outcome, indent=2) + '\n')
    print(json.dumps({k: (v['solver'] if k == 'H26' else 'complete') for k, v in outcome.items() if k.startswith('H')}))


if __name__ == '__main__':
    main()
