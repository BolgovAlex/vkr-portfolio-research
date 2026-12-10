"""Find the smallest change in M04 scenario mass that changes a forecast contrast."""

import argparse
from fractions import Fraction
from itertools import combinations
from importlib.metadata import version
import json
from math import log
from pathlib import Path

import numpy as np
from scipy.optimize import linprog

from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
NORMAL = HERE.parent / 'reachable_guard_forecast_blend/result.json'
STRESS = HERE.parent / 'reachable_guard_blend_sell_failure/result.json'
PINS = {
    HERE / 'PROTOCOL.md': 'a016e83365b52f7afb0385f228867829520f6a91aca82c79a285d08fcc064548',
    NORMAL: '74152bd747b431823c04814a6f6a55ac68254bcf4d3d7d0a230143cce170a142',
    STRESS: 'b67cb5fafda86f7fd28eb06b431f36dee72341d168267f9b1029ec4e6c10550e',
}
ENDPOINTS = ('history', 'boosted_market')
MIDDLE = 'average_50_50'
POLICIES = (*ENDPOINTS, MIDDLE)
BOUNDARY_TOLERANCE = 2e-10
REGRET_MARGIN = 1e-12


def path_growth(arms, paths):
    net = {}
    for policy in POLICIES:
        books = [arms[policy]['market_paths'][path]['book'] for path in paths]
        if any(book['status'] != 'complete' or book['sessions'] != 253
               or Fraction(book['accounting']['maximum_nav_error_usd']) for book in books):
            raise ValueError(f'{policy}: нет полных сопоставимых книг М04')
        net[policy] = np.asarray([log(Fraction(book['summary']['terminal_nav_usd']) / 100_000) for book in books])
    return net


def competing_constraints(rows, bounds, initial, coefficients, rhs):
    # Unknowns are (weight_0, weight_1, mass moved), with weight_2 = 1 - weight_0 - weight_1.
    for w in range(3):
        coordinate = np.array((1, 0, 0) if w == 0 else (0, 1, 0) if w == 1 else (-1, -1, 0))
        constant = int(w == 2)
        rows.append(-coordinate)
        bounds.append(constant)
        rows.extend((coordinate - (0, 0, 1), -coordinate - (0, 0, 1)))
        bounds.extend((initial[w] - constant, constant - initial[w]))
    rows.extend(((0, 0, -1), (0, 0, 1)))
    bounds.extend((0, 1))
    for weights, threshold in zip(coefficients, rhs, strict=True):
        differences = weights[:2] - weights[2]
        scale = max(abs(differences).max(), abs(threshold - weights[2]), 1e-12)
        rows.append((*tuple(differences / scale), 0))
        bounds.append((threshold - weights[2]) / scale)


def closest(initial, coefficients, rhs):
    raw_rows, raw_bounds = [], []
    competing_constraints(raw_rows, raw_bounds, initial, coefficients, rhs)
    rows, bounds = np.asarray(raw_rows), np.asarray(raw_bounds)
    result = linprog([0, 0, 1], A_ub=rows, b_ub=bounds, bounds=[(None, None)] * 3,
                     method='highs', options={'primal_feasibility_tolerance': 1e-10,
                                              'dual_feasibility_tolerance': 1e-10})
    vertices = []
    for selected in combinations(range(len(bounds)), 3):
        basis = list(selected)
        matrix = rows[basis]
        if abs(np.linalg.det(matrix)) < 1e-13:
            continue
        point = np.linalg.solve(matrix, bounds[basis])
        if (rows @ point <= bounds + BOUNDARY_TOLERANCE).all():
            vertices.append(float(point[2]))
    if not result.success:
        if result.status != 2 or vertices:
            raise ValueError('Линейная задача и независимый перебор вершин расходятся')
        return None
    first, second, distance = result.x
    weights = np.array([first, second, 1 - first - second])
    if (not vertices or abs(distance - min(vertices)) > BOUNDARY_TOLERANCE
            or abs(distance - abs(weights - initial).sum() / 2) > BOUNDARY_TOLERANCE
            or any(np.dot(a, weights) > b + BOUNDARY_TOLERANCE for a, b in zip(coefficients, rhs, strict=True))):
        raise ValueError('Не подтверждена граница переноса массы')
    return {'mass_moved': max(0.0, float(distance)), 'alternative_weights': weights.tolist()}


def contrast(net, initial):
    rows = {}
    for endpoint in ENDPOINTS:
        delta = net[MIDDLE] - net[endpoint]
        accepted = float(delta @ initial)
        direction = 1 if accepted >= 0 else -1
        boundary = closest(initial, [direction * delta], [0])
        if boundary is not None:
            boundary['difference_at_boundary'] = float(delta @ boundary['alternative_weights'])
        rows[endpoint] = {'accepted_difference': accepted, 'per_path_differences': delta.tolist(),
                          'can_be_strictly_higher': bool(delta.max() > 0), 'can_be_strictly_lower': bool(delta.min() < 0),
                          'nearest_tie_or_reversal': boundary}
    return rows


def regret_terms(net, transfer, policy):
    flat = np.zeros(3)
    return [(flat, 0.0), *((net[peer] - net[policy], 0.0) for peer in ENDPOINTS),
            *((flat, transfer[peer] - transfer[policy]) for peer in ENDPOINTS)]


def regret(terms, w):
    return max(float(a @ w + b) for a, b in terms)


def compare_regret(net, transfer, initial):
    terms = {p: regret_terms(net, transfer, p) for p in POLICIES}
    nearest = {}
    for peer in ENDPOINTS:
        found = []
        for active, intercept in terms[MIDDLE]:
            constraints, bounds = zip(*[(other - active, intercept - level + REGRET_MARGIN)
                                        for other, level in terms[peer]], strict=True)
            candidate = closest(initial, constraints, bounds)
            if candidate is None:
                continue
            w = np.array(candidate['alternative_weights'])
            values = {policy: regret(terms[policy], w) for policy in POLICIES}
            if values[MIDDLE] + REGRET_MARGIN < values[peer] - 1e-13:
                raise ValueError('Граница не меняет заявленный критерий')
            found.append(candidate | {'regret_at_boundary': values})
        nearest[peer] = min(found, key=lambda row: row['mass_moved']) if found else None
    worst_upper = {policy: max(float(a.max() + b) for a, b in options) for policy, options in terms.items()}
    best_lower = {policy: max(float(a.min() + b) for a, b in options) for policy, options in terms.items()}
    return {'accepted': {p: regret(terms[p], initial) for p in POLICIES}, 'nearest_failure_by_endpoint': nearest,
            'all_mass_vectors_upper_bound_on_regret': worst_upper,
            'all_mass_vectors_lower_bound_on_regret': best_lower,
            'nearest_failure_mass': min((row['mass_moved'] for row in nearest.values() if row is not None), default=None)}


def calculate():
    pins = [file_info(path) for path in PINS]
    for record, digest in zip(pins, PINS.values(), strict=True):
        if record['sha256'] != digest:
            raise ValueError(f'Изменился принятый вход {record["path"]}')
    ordinary, stress = load_json(NORMAL), load_json(STRESS)
    environment = {name: version(name) for name in ('numpy', 'scipy')}
    if any(value != ordinary['setup']['runtime'][name] for name, value in environment.items()):
        raise ValueError('Изменилась версия численного решателя или матриц')
    weights = {key: Fraction(value) for key, value in ordinary['setup']['market_weights'].items()}
    if (len(weights) != 3 or sum(weights.values()) != 1 or ordinary['setup']['market_weights']
            != stress['setup']['market_weights'] or stress['criterion_evaluated']):
        raise ValueError('Изменились три веса или область применения стресса')
    mass = np.asarray([float(value) for value in weights.values()])
    normal_returns = path_growth(ordinary['forecasts'], weights)
    stress_returns = path_growth(stress['stress_M04_forecasts'], weights)
    scores = compare_regret(normal_returns, ordinary['groups_net_log_growth']['2021'], mass)
    for name in POLICIES:
        if any(abs(a - b) > 2e-12 for a, b in (
            (normal_returns[name] @ mass, ordinary['groups_net_log_growth']['M04'][name]),
            (stress_returns[name] @ mass, stress['M04_weighted_log_growth'][name]),
            (scores['accepted'][name], ordinary['worst_regret_log_units'][name]),
        )):
            raise ValueError(f'{name}: не совпали принятые средние или критерий')
    return {'inputs': pins + [file_info(Path(__file__))], 'base_weights': weights, 'environment': environment,
            'ordinary_growth': contrast(normal_returns, mass), 'sell_failure_growth': contrast(stress_returns, mass),
            'ordinary_worst_regret': scores}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    options = parser.parse_args()
    result = HERE / 'result.json'
    text = json.dumps(calculate(), ensure_ascii=False, sort_keys=True, indent=2, default=str) + '\n'
    if options.write:
        result.write_text(text, encoding='utf-8')
    elif result.read_text(encoding='utf-8') != text:
        parser.exit(1, 'Чувствительность по весам путей разошлась с квитанцией\n')
    print('Проверены принятые массы, границы переворота и все допустимые вершины')


if __name__ == '__main__':
    main()
