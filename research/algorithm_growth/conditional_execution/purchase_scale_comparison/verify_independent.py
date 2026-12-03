"""Независимый денежный расчет риска, роста и эквивалентности резервам"""

import argparse
import hashlib
import json
from fractions import Fraction as Q
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits


PROTOCOL_HASH = '919cbba1fd57dfa2484fc6695ef5feec2081be1400f806746e0548e31de514aa'
MODES = ('all_fills', 'no_sales', 'no_buys', 'no_fills')
GRID = (0, 25, 50, 75, 100)
TOL = 1e-12


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize(orders):
    parsed = [(key, Q(str(qty)), Q(str(price))) for key, qty, price in orders]
    assert all(qty.denominator == 1 for _, qty, _ in parsed)
    return [(key, int(qty), price) for key, qty, price in parsed]


def scale_orders(orders, fraction):
    selected = []
    for key, qty, price in orders:
        units = qty if qty < 0 else (qty * fraction).__floor__()
        if units:
            selected.append((key, units, price))
    return selected


def costs(orders, fee):
    return sum((q * p * (1 + fee) for _, q, p in orders if q > 0), Q(0))


def reserve_scale(case, reserve):
    full_cost = costs(normalize(case['orders']), Q(str(case['fee_bps'])) / 10000)
    if not full_cost:
        return Q(1)
    return min(Q(1), max(Q(0), (Q(case['settled_cash']) - reserve) / full_cost))


def intervals(states, by_reserve):
    # По обе стороны каждого изменения целого лота действие постоянно
    breaks = {Q(0), Q(1)}
    for case, _ in states:
        orders = normalize(case['orders'])
        full = costs(orders, Q(str(case['fee_bps'])) / 10000)
        for _, qty, _ in orders:
            for k in range(qty + 1):
                point = Q(k, qty)
                if by_reserve:
                    point = (Q(case['settled_cash']) - point * full) / Q(case['nav'])
                if 0 <= point <= 1:
                    breaks.add(point)
    points = sorted(breaks)

    def matches(value):
        for case, choice in states:
            fraction = reserve_scale(case, value * Q(case['nav'])) if by_reserve else value
            if choice != scale_orders(normalize(case['orders']), fraction):
                return False
        return True

    pieces = []
    for i, point in enumerate(points):
        if matches(point):
            pieces.append((point, point, True, True))
        if i + 1 < len(points) and matches((point + points[i + 1]) / 2):
            pieces.append((point, points[i + 1], False, False))
    if not pieces:
        return None
    for left, right in zip(pieces, pieces[1:]):
        assert left[1] == right[0] and (left[3] or right[2])
    first, last = pieces[0], pieces[-1]
    return {'lower': str(first[0]), 'upper': str(last[1]),
            'lower_inclusive': first[2], 'upper_inclusive': last[3]}


class CashBook:
    def __init__(self, case, returns):
        self.names = case['names']
        self.slot = {name: j for j, name in enumerate(self.names)}
        self.marks = {name: Q(str(case['marks'][name])) for name in self.names}
        self.held = {key: int(qty) for key, qty in case['holdings'].items()}
        self.nav = Q(case['nav'])
        self.cash = Q(case['settled_cash'])
        self.fee = Q(str(case['fee_bps'])) / 10000
        self.other = self.nav - sum((q * self.marks[key] for key, q in self.held.items()), Q(0))
        assert self.cash >= 0 and self.other >= self.cash
        assert np.isfinite(returns).all() and (returns >= -1).all()
        self.terminal = (1 + returns) * np.array([float(self.marks[k]) for k in self.names])
        self.n = len(returns)

    def end_nav(self, orders, mode):
        cash = self.other
        shares = self.held.copy()
        for key, qty, price in orders:
            if mode == 'no_fills' or mode == 'no_buys' and qty > 0 or mode == 'no_sales' and qty < 0:
                continue
            cash -= qty * price + abs(qty) * price * self.fee
            shares[key] = shares.get(key, 0) + qty
        assert min(shares.values(), default=0) >= 0
        return float(cash) + self.terminal @ np.array([shares.get(key, 0) for key in self.names])

    def package(self, orders):
        sales = [row for row in orders if row[1] < 0]
        baseline = self.end_nav([], 'no_fills')
        post_delta, end_delta = [], []
        for key, qty, price in orders:
            transfer = -qty * price - abs(qty) * price * self.fee
            post_delta.append(transfer + qty * self.marks[key])
            end_delta.append(float(transfer) + self.terminal[:, self.slot[key]] * qty)
        lowest_nav = self.nav + sum((min(d, 0) for d in post_delta), Q(0))
        assert lowest_nav > 0
        step = np.array(post_delta, dtype=float)
        change = np.stack(end_delta, axis=1) if end_delta else np.empty((self.n,0))
        # Вершина максимизирует (1-t) W_после - W_конечный отдельно на каждом пути
        residual = .9 * float(self.nav) - baseline + np.maximum(.9 * step - change, 0).sum(axis=1)
        gap = float(np.min(np.abs(residual)))
        # Если знак слишком близок к нулю, нужна отдельная проверка в точной арифметике
        assert gap > 1e-7
        breaches = int((residual > 0).sum())
        ratio = 1 - baseline / float(self.nav)
        for _ in range(len(orders) + 3):
            mask = (1 - ratio[:,None]) * step > change
            end = baseline + (change * mask).sum(axis=1)
            post = float(self.nav) + (step * mask).sum(axis=1)
            updated = 1 - end / post
            if np.max(np.abs(updated - ratio)) <= 1e-14:
                break
            ratio = updated
        else:
            raise AssertionError('Не сошелся независимый поиск максимальной потери')
        assert int((updated > .1).sum()) == breaches
        ends = {mode: self.end_nav(orders, mode) for mode in MODES}
        controls = {mode: self.end_nav(sales, mode) for mode in MODES}
        assert all((v > 0).all() for v in [*ends.values(), *controls.values()])
        growth = {mode: float(np.log(ends[mode] / controls[mode]).mean()) for mode in MODES}
        reserve = costs(orders, self.fee)
        buy = any(q > 0 for _,q,_ in orders)
        is_safe = breaches <= self.n // 100 and reserve <= self.cash
        growth_passes = min(growth.values()) >= 0 and growth['all_fills'] > 0 if buy else None
        return {
            'exceedance_paths': breaches, 'allowed_exceedance_paths': self.n // 100,
            'max_loss_fraction': float(updated.max()), 'minimum_transition_nav_usd': str(lowest_nav),
            'min_abs_threshold_residual_usd': gap, 'cash_required_usd': str(reserve),
            'growth_per_mask': growth, 'growth_passes': growth_passes,
            'admissible': is_safe and growth_passes is not False,
        }, ends


def check_report(row, actual, orders):
    assert normalize(row['orders']) == orders
    risk = row['risk']
    assert risk['uncertain_paths'] == 0 and risk['transition_nav_positive']
    assert risk['exceedance_paths'] == actual['exceedance_paths']
    assert risk['allowed_exceedance_paths'] == actual['allowed_exceedance_paths']
    assert risk['passes'] == (actual['exceedance_paths'] <= actual['allowed_exceedance_paths'])
    assert abs(risk['max_loss_fraction'] - actual['max_loss_fraction']) <= TOL
    assert Q(row['cash']['required_for_purchases']) == Q(actual['cash_required_usd'])
    assert actual['admissible'] == row['admissible'] and actual['growth_passes'] == row['growth_passes']
    for mode, value in actual['growth_per_mask'].items():
        assert abs(row['masks'][mode]['expected_log_delta'] - value) < TOL


def ranks(action):
    orders, evaluation = action
    return (min(evaluation['growth_per_mask'].values()), evaluation['growth_per_mask']['all_fills'],
            -sum(abs(qty) * price for _, qty, price in orders))


def verify_case(case, arrays, result):
    base = normalize(case['orders'])
    design, validation = [CashBook(case, arrays[phase]) for phase in ('design','evaluation')]
    actions = {f'buy_{pct}_pct': scale_orders(base, Q(pct,100)) for pct in GRID}
    actions['hold'] = []
    source_candidates = {c['label']: c for c in result['design']['candidates']}
    scored = {}
    for label, orders in actions.items():
        scored[label] = design.package(orders)[0]
        check_report(source_candidates[label], scored[label], orders)
    eligible = [(label, (orders, scored[label])) for label, orders in actions.items()
                if scored[label]['admissible'] and any(q > 0 for _,q,_ in orders)]
    if not case['known_unsold_excess']:
        choice = 'buy_100_pct'
    elif eligible:
        choice = max(eligible, key=lambda item: ranks(item[1]))[0]
    elif scored['buy_0_pct']['admissible'] and actions['buy_0_pct']:
        choice = 'buy_0_pct'
    else:
        choice = 'hold' if scored['hold']['admissible'] else None
    saved = result['design']['selected']
    assert choice == (None if saved is None else saved['label'])
    selected = actions[choice] if choice is not None else None
    on_validation = None
    if selected is not None:
        on_validation, selected_ends = validation.package(selected)
        check_report(result['evaluation_of_fixed_action'], on_validation, selected)
    else:
        assert result['evaluation_of_fixed_action'] is None
    controls = {key: actions[key] for key in actions if key != 'hold'}
    for label, reserve in [('fixed_20pct_nav', Q(case['nav'])/5),('observed_excess', Q(case['excess_value_usd']))]:
        fraction = reserve_scale(case, reserve)
        controls[label] = scale_orders(base, fraction)
        c = result['reserve_controls'][label]
        assert Q(c['reserve']) == reserve and Q(c['scale']) == fraction and normalize(c['orders']) == controls[label]
    assert controls.keys() == result['control_comparison'].keys()
    comparison = {}
    for label, orders in controls.items():
        actual, ends = validation.package(orders)
        reported = result['control_comparison'][label]
        check_report(reported['evaluation'], actual, orders)
        same = orders == selected
        assert same == reported['same_orders']
        delta = reported['selected_minus_control_by_mask']
        if selected is not None and [r for r in orders if r[1]<0] == [r for r in selected if r[1]<0]:
            direct_delta = {m: float(np.log(selected_ends[m]/ends[m]).mean()) for m in MODES}
            assert all(abs(delta[m] - direct_delta[m]) < TOL for m in MODES)
        else:
            direct_delta = None
            assert delta is None
        comparison[label] = {'same_orders': same, 'evaluation': actual, 'selected_minus_control': direct_delta}
    return {'selected': choice, 'design': scored, 'evaluation_of_choice': on_validation,
            'control_comparison': comparison}, selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path)
    args = parser.parse_args()
    root = args.stage
    protocol = json.loads((root/'protocol.json').read_bytes())
    inputs = json.loads((root/'inputs.json').read_bytes())
    result = json.loads((root/'result.json').read_bytes())
    assert digest(root/'protocol.json') == PROTOCOL_HASH == inputs['protocol_sha256'] == result['protocol_sha256']
    assert digest(root/'terminal_returns.npz') == inputs['paths_sha256'] == result['paths_sha256']
    assert digest(root/'inputs.json') == result['inputs_sha256']
    assert inputs['scenarios']['design_seed'] == 81181 and inputs['scenarios']['evaluation_seed'] == 1021969
    assert inputs['scenarios']['sample_counts'] == {'design':768,'evaluation':4096}
    predecessor = root.parent/'valuation_only_signal/result.json'
    prior = root.parent/'portfolio_policy_pilot/bound_inputs.json'
    assert digest(predecessor) == protocol['submitted_package_sha256'] == inputs['submitted_package_sha256']
    assert digest(prior) == inputs['pilot_inputs_sha256']
    native = json.loads(predecessor.read_bytes())['cases']
    books = {c['branch']: c for c in json.loads(prior.read_bytes())['cases']}
    cases = {c['id']: c for c in inputs['cases']}
    assert set(cases) == set(result['cases']) == {'base','pair_12','pair_13'}
    output, choices = {}, {}
    with np.load(root/'terminal_returns.npz',allow_pickle=False) as archive, threadpool_limits(limits=1):
        for name, case in cases.items():
            prev = native[name]['valuation_only']
            p0 = books[name]
            assert normalize(case['orders']) == normalize(prev['orders'])
            assert case['holdings'] == p0['holdings']
            surplus = {}
            for row in p0['known_refusals']:
                key = row['security_id']
                target = Q(case['nav']) * Q(str(prev['target'].get(key,0))) / Q(case['marks'][key])
                residual = min(row['retained_from_refused_sale'], max(0, case['holdings'].get(key,0) - target.__floor__()))
                if residual:
                    surplus[key] = residual
            assert surplus == case['known_refusal_excess_shares']
            assert sum(Q(case['marks'][k])*q for k,q in surplus.items()) == Q(case['excess_value_usd'])
            arrays = {p:archive[f'{name}_{p}'] for p in ('design','evaluation')}
            assert all(v.shape == (inputs['scenarios']['sample_counts'][p],len(case['names'])) for p,v in arrays.items())
            output[name], choices[name] = verify_case(case, arrays, result['cases'][name])
        for phase in ('design','evaluation'):
            assert np.array_equal(archive[f'pair_12_{phase}'], archive[f'pair_13_{phase}'])
    assert output['pair_12'] == output['pair_13']
    states = [(cases[k], choices[k]) for k in protocol['primary_cases']]
    matching = {'constant_scale': intervals(states,False), 'reserve_fraction_of_nav': intervals(states,True)}
    transition = result['transition']
    reported = transition['matching_continuous_intervals']
    assert all(v == reported[k] for k,v in matching.items())
    for state, reported_state in zip(states, reported['state_intervals'], strict=True):
        assert intervals([state],False) == reported_state['constant_scale']
        assert intervals([state],True) == reported_state['reserve_fraction_of_nav']
    keys = protocol['primary_cases']
    shared = [k for k in output[keys[0]]['control_comparison']
              if all(output[n]['control_comparison'][k]['same_orders'] for n in keys)]
    assert set(shared) == set(transition['matching_controls'])
    change = any(choices[name] != normalize(cases[name]['orders']) for name in keys)
    has_buys = any(any(q>0 for _,q,_ in choices[name]) for name in keys if choices[name] is not None)
    sales_ok = all(choices[name] is not None and output[name]['evaluation_of_choice']['admissible']
                   and [o for o in choices[name] if o[1]<0] == [o for o in normalize(cases[name]['orders']) if o[1]<0]
                   for name in keys)
    annual = change and has_buys and sales_ok and not shared and all(v is None for v in matching.values())
    assert transition['annual_comparison_admitted'] == annual
    summary = {'protocol_sha256':PROTOCOL_HASH,'inputs_sha256':digest(root/'inputs.json'),
               'paths_sha256':digest(root/'terminal_returns.npz'),'result_sha256':digest(root/'result.json'),
               'cases':output,'matching_controls':shared,'matching_continuous_intervals':matching,
               'verified_actions_with_sales':sales_ok,'changes_orders':change,'retains_purchases':has_buys,
               'annual_comparison_admitted':annual}
    print(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False))


if __name__ == '__main__':
    main()
