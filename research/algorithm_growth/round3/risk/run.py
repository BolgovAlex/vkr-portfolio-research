"""Evaluate a shared buy reservation on paired archived partial-fill scenarios."""

import argparse
from collections import defaultdict
from decimal import Decimal as D
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from itertools import product
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import linprog
from threadpoolctl import threadpool_limits


HERE = Path(__file__).resolve().parent
FEE = D('.0003')
CAPS = (D('.50'), D('.75'), D('1.00'))


def load_module(path):
    spec = spec_from_file_location('h32_reference', path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fill_knapsack(values, weights, cap):
    """Maximize each linear objective with unit box constraints and one positive buy budget."""
    choices = (values > 0).astype(float)
    buy = np.flatnonzero(weights > 0)
    if not len(buy):
        return choices

    buy_values = np.take(values, buy, axis=1)
    ordered = np.argsort(-buy_values / weights[buy], axis=1, kind='stable')
    gain = np.take_along_axis(buy_values, ordered, axis=1)
    weight = weights[buy][ordered]
    spend = np.where(gain > 0, weight, 0)
    room = cap - (np.cumsum(spend, axis=1) - spend)
    portion = np.clip(room / weight, 0, 1) * (gain > 0)
    np.put_along_axis(choices, buy[ordered], portion, axis=1)
    assert np.max(choices @ weights - cap) <= 2e-8
    return choices


def integer_witness(values, weights, capacity, shares, upper):
    """Round a feasible fractional choice down and use its remaining budget on whole shares."""
    filled = np.floor(upper * shares + 1e-12)
    buy = np.flatnonzero(weights > 0)
    if len(buy):
        per_lot = weights / shares
        order = buy[np.argsort(-values[:, buy] / weights[buy], axis=1, kind='stable')]
        remaining = capacity - filled @ per_lot
        path = np.arange(len(values))
        for i in range(len(buy)):
            col = order[:, i]
            extra = np.minimum(shares[col] - filled[path, col], np.floor(remaining / per_lot[col] + 1e-12))
            extra = np.where(values[path, col] > 0, np.maximum(extra, 0), 0)
            filled[path, col] += extra
            remaining -= extra * per_lot[col]
    fraction = filled / shares
    assert np.max(fraction @ weights - capacity) <= 2e-8
    assert 0 <= fraction.min() <= fraction.max() <= 1
    return fraction


def pre_post_envelope(base, marginal, transition, budget_weights, capacity, quantities):
    pre_marginal = marginal + transition
    chosen = fill_knapsack(pre_marginal, budget_weights, capacity)
    before = base + np.sum(pre_marginal * chosen, axis=1)
    witness = integer_witness(pre_marginal, budget_weights, capacity, quantities, chosen)
    integer_before = base + np.sum(pre_marginal * witness, axis=1)
    assert np.max(integer_before - before) <= 2e-12
    assert np.max(before) <= 1 + 2e-12

    bid = base.copy()
    for _ in range(60):
        strategy = fill_knapsack(marginal + bid[:, None] * transition, budget_weights, capacity)
        updated = (base + np.sum(strategy * marginal, axis=1)) / (1 - strategy @ transition)
        if np.max(np.abs(updated - bid)) <= 1e-13:
            assert np.max(updated - before) <= 2e-12
            return before, updated, integer_before
        bid = updated
    raise AssertionError('Budget-constrained ratio did not converge')


def wire_orders(book, signal, sorted_keys, signal_prices):
    decision = book['decisions'][signal]
    batch = dict(book['orders_common']).get(signal, [])
    held = decision['signal_positions']
    positions = np.array([float(held.get(k, 0)) for k in sorted_keys])
    if not batch:
        return None, 'empty'
    missing = sorted((set(held) | {row[0] for row in batch}) - signal_prices.keys())
    if missing:
        return None, 'unsupported'
    assert len({r[0] for r in batch}) == len(batch)

    nav = D(decision['signal_nav_usd'])
    cash = D(decision['settled_cash_on_signal_usd'])
    prices = [D(str(signal_prices[k])) for k, *_ in batch]
    signed = [D(q) for _, q, _ in batch]
    limits = [D(limit) for *_, limit in batch]
    assert all(q != 0 and q == q.to_integral_value() for q in signed)
    assert all(q >= 0 or -q <= D(held[k]) for (k, *_), q in zip(batch, signed, strict=True))
    fees = [abs(q) * p * FEE for q, p in zip(signed, limits, strict=True)]
    changes = [q * (limit - price) + fee for q, limit, price, fee in zip(signed, limits, prices, fees, strict=True)]
    assert min(changes) >= 0
    reservation = [max(q, D(0)) * limit * (1 + FEE) for q, limit in zip(signed, limits, strict=True)]
    assert sum(reservation) <= cash
    observed = {k: (D(q), D(p), D(fee)) for d, k, q, p, fee in book['fills_common']
                if d == decision['after_trade']['execution_session']}
    assert observed.keys() <= {row[0] for row in batch}
    observed_fraction = []
    actual_buys = []
    for (k, *_), qty, limit in zip(batch, signed, limits, strict=True):
        q, p, fee = observed.get(k, (D(0), D(0), D(0)))
        assert D(0) <= q / qty <= D(1)
        if q:
            assert ((q > 0 and p <= limit) or (q < 0 and p >= limit))
            assert abs(q) * p * FEE == fee
        observed_fraction.append(q / qty)
        actual_buys.append(q * p + fee if q > 0 else D(0))
    observed_reservation = sum(f * w for f, w in zip(observed_fraction, reservation, strict=True))
    assert sum(actual_buys) <= observed_reservation <= cash

    reference = np.array([float(D(str(q)) * D(str(signal_prices[k])) / nav)
                          if k in signal_prices else 0 for k, q in zip(sorted_keys, positions, strict=True)])
    lookup = {k: i for i, k in enumerate(sorted_keys)}
    return {
        'nav': nav, 'cash': cash, 'orders': [k for k, *_ in batch],
        'quantities': np.array([abs(float(q)) for q in signed]),
        'buy_reservations_decimal': reservation, 'observed_fraction': np.array(observed_fraction,dtype=float),
        'observed_reservation': observed_reservation, 'observed_cash_cost': sum(actual_buys),
        'base_weights': reference, 'ordered_columns': [lookup[k] for k, _, _ in batch],
        'payoff_weights': np.array([float(q * p / nav) for q, p in zip(signed, prices, strict=True)]),
        'transition_weights': np.array([float(move / nav) for move in changes]),
    }, 'scored'


def uniform_dispatch(packet, capacity, ratio):
    new = list(packet['quantities'])
    reserved = D(0)
    lex_order = []
    prices = packet['buy_reservations_decimal']
    for i, (quantity, reservation, key) in enumerate(zip(new, prices, packet['orders'], strict=True)):
        if not reservation:
            continue
        proposed = D(int(quantity)) * ratio
        rounded = int(proposed)
        new[i] = rounded
        unit = reservation / D(int(quantity))
        reserved += unit * rounded
        lex_order.append((-(proposed - rounded), key, i, unit, quantity))
    for _, _, i, unit, maximum in sorted(lex_order):
        if new[i] < maximum and reserved + unit <= capacity:
            new[i] += 1
            reserved += unit
    fraction = np.array(new) / packet['quantities']
    assert reserved <= capacity and (fraction >= 0).all() and (fraction <= 1).all()
    return fraction, reserved


def small_fixture_tests():
    rng = np.random.default_rng(2838)
    error = 0.0
    count = 0
    for n in range(1,8):
        base = rng.uniform(-.1,.1,size=8)
        marginal = rng.uniform(-.03,.03,size=(8,n))
        transition = rng.uniform(0,.03,size=n)
        shares = rng.integers(1,5,size=n)
        weight = rng.integers(1,4,size=n) * shares
        weight[:n//3] = 0
        for cap in (0, int(sum(weight) * .75), int(sum(weight))):
            corners = np.array(list(product((0.,1.),repeat=n)))
            vertices = [corners[corners @ weight <= cap]]
            for idx in np.flatnonzero(weight):
                with_partial = corners[corners[:,idx] == 0].copy()
                new_qty = (cap - with_partial @ weight) / weight[idx]
                valid = (new_qty > 0) & (new_qty < 1)
                with_partial[:,idx] = new_qty
                vertices.append(with_partial[valid])
            joint = np.concatenate(vertices)
            before, post, low = pre_post_envelope(base,marginal,transition,weight,cap,shares)
            reference_pre = (base[:,None] + (marginal + transition) @ joint.T).max(axis=1)
            for row, coefficients in enumerate(marginal + transition):
                lp = linprog(-coefficients, A_ub=weight[None,:], b_ub=[cap], bounds=[(0,1)] * n, method='highs')
                assert lp.success and abs((base[row] - lp.fun) - before[row]) < 2e-13
            reference_post = ((base[:,None] + marginal @ joint.T) / (1 - joint @ transition)).max(axis=1)
            np.testing.assert_allclose(before, reference_pre, rtol=0, atol=2e-13)
            np.testing.assert_allclose(post, reference_post, rtol=0, atol=2e-13)
            indiv = np.array(list(product(*(np.arange(q + 1)/q for q in shares))))
            exact = (base[:,None] + (marginal + transition) @ indiv[indiv @ weight <= cap + 1e-12].T).max(axis=1)
            assert np.max(low - exact) < 2e-13 and np.max(exact - before) < 2e-13
            error = max(error,float(np.max(abs(before-reference_pre))),float(np.max(abs(post-reference_post))))
            count += 8
    return {'paths_checked_against_linear_program_vertex_enumeration_and_full_integer_search': count, 'maximum_error': error}


def quote_profiles(before, after, lower, ref):
    return {f'{name}_{series}': ref.stats(value, alpha, limit) for name,(alpha,limit) in ref.PROFILES.items()
            for series,value in (('pre_envelope',before),('post_envelope',after),('pre_integer_lower_bound',lower))}


def simulate(packet, returns, ref):
    base = -returns @ packet['base_weights']
    marginal = -returns[:,packet['ordered_columns']] * packet['payoff_weights']
    transition = packet['transition_weights']
    reservation = np.array([float(x) for x in packet['buy_reservations_decimal']])
    shares = packet['quantities']
    full = sum(packet['buy_reservations_decimal'])
    observed_before = base + (marginal + transition) @ packet['observed_fraction']
    observed_after = (base + marginal @ packet['observed_fraction']) / (1 - transition @ packet['observed_fraction'])
    result = {'opening_settled_cash_usd': str(packet['cash']), 'full_buy_reservation_usd': str(full),
              'observed_buy_reservation_at_limits_usd': str(packet['observed_reservation']),
              'observed_buy_cash_outlay_usd': str(packet['observed_cash_cost']),
              'observed_fixed': {name:{'pre':ref.stats(observed_before,alpha,limit),'post':ref.stats(observed_after,alpha,limit)}
                                 for name,(alpha,limit) in ref.PROFILES.items()}, 'caps': {}}
    previous = None
    for ratio in CAPS:
        capacity = min(packet['cash'],ratio * full)
        cap_before, cap_after, cap_lower = pre_post_envelope(base,marginal,transition,reservation,float(capacity),shares)
        if previous is not None:
            assert np.min(cap_before - previous[0]) >= -2e-12 and np.min(cap_after - previous[1]) >= -2e-12
        previous = cap_before, cap_after
        frac, used = uniform_dispatch(packet,capacity,ratio)
        static_before, static_after = ref.envelope(base,marginal * frac,transition * frac)
        assert np.max(static_before - cap_before) <= 2e-12 and np.max(static_after - cap_after) <= 2e-12
        if ratio == 1:
            np.testing.assert_allclose(static_before,cap_before,rtol=0,atol=2e-13)
            np.testing.assert_allclose(static_after,cap_after,rtol=0,atol=2e-13)

        result['caps'][str(ratio)] = {'capacity_usd': str(capacity),
                                      'observed_fixed_subset_cash_feasible': packet['observed_reservation'] <= capacity,
                                      'simulation': quote_profiles(cap_before,cap_after,cap_lower,ref),
                                      'static_dispatch': {'spent_capacity_usd': str(used),
                                                          'omitted_buy_orders': int(np.sum((reservation > 0) & (frac == 0))),
                                                          'stats': {name:{'pre':ref.stats(static_before,alpha,limit),
                                                                         'post':ref.stats(static_after,alpha,limit)}
                                                                    for name,(alpha,limit) in ref.PROFILES.items()}},
                                      'max_relaxation_gap_to_integer_witness_pp': float(100 * np.max(cap_before-cap_lower))}
    observed_budget = float(packet['observed_reservation'])
    before, after, feasible_lower = pre_post_envelope(base,marginal,transition,reservation,observed_budget,shares)
    compatible = quote_profiles(before,after,feasible_lower,ref)
    diagnostic = {}
    for name in ref.PROFILES:
        if result['caps']['1.00']['simulation'][f'{name}_pre_envelope']['passes']:
            status = 'baseline_certifies'
        elif compatible[f'{name}_pre_envelope']['passes']:
            status = 'exists_certified_capacity'
        elif not result['observed_fixed'][name]['pre']['passes']:
            status = 'observed_fixed_pattern_fails'
        elif not compatible[f'{name}_pre_integer_lower_bound']['passes']:
            status = 'integer_lower_envelope_fails'
        else:
            status = 'unresolved_between_bounds'
        diagnostic[name] = status
    result['minimum_cap_for_archived_fixed_pattern'] = {'simulation': compatible, 'status': diagnostic}
    return result


def compare_baseline(result, previous, ref):
    exact = result['caps']['1.00']['simulation']
    for profile in ref.PROFILES:
        for denominator in ('pre','post'):
            now = exact[f'{profile}_{denominator}_envelope']
            old = previous['laws']['archive_law'][profile]['envelope'][denominator]
            for stat in ('var','es','upper_var_95'):
                assert abs(now[stat] - old[stat]) <= 1e-8


def summary(rows, ref):
    groups = defaultdict(dict)
    for ratio in map(str,CAPS):
        frame = [row for row in rows if row['status']=='scored']
        for profile in ref.PROFILES:
            before, after, static, certified, subset_fits, newly_and_feasible = [],[],[],[],[],[]
            for row in frame:
                cap = row['caps'][ratio]
                now = cap['simulation']
                old = row['caps']['1.00']['simulation']
                ident = {'signal':row['signal'],'method':row['method']}
                passes = now[f'{profile}_pre_envelope']['passes']
                fits = cap['observed_fixed_subset_cash_feasible']
                passed_old = old[f'{profile}_pre_envelope']['passes']
                if passes:
                    certified.append(ident)
                if fits:
                    subset_fits.append(ident)
                if passes and not passed_old:
                    before.append(ident)
                    if fits:
                        newly_and_feasible.append(ident)
                if now[f'{profile}_post_envelope']['passes'] and not old[f'{profile}_post_envelope']['passes']:
                    after.append(ident)
                if cap['static_dispatch']['stats'][profile]['pre']['passes'] and not passes:
                    static.append(ident)
            groups[ratio][profile] = {'pre_passes':len(certified),'pre_new_passes':before,'post_new_passes':after,
                                       'static_certified_when_flexible_pre_envelope_does_not_certify':static,
                                       'observed_subset_fits':len(subset_fits),
                                       'new_pre_pass_and_observed_pattern_feasible':newly_and_feasible}
    return groups


def run(root, reference_path, old_results_path, inputs):
    ref = load_module(reference_path)
    archive, methods, signals, eligible, calendar, raw = ref.read_data(root,inputs)
    observed_prior = json.loads(old_results_path.read_text())
    baseline = {(row['signal'],row['method']):row for row in observed_prior['batches']}
    wide = raw.pivot(index='date',columns='ticker',values='adj_close')
    vendors = raw.pivot(index='date',columns='ticker',values='source')
    rows = []
    for index, signal in enumerate(signals):
        stamp = pd.Timestamp(signal)
        dates = calendar[calendar <= stamp][-253:]
        selected = eligible[eligible.signal_date.eq(stamp) & eligible.first_session.le(dates[0])].sort_values('security_id')
        sample = wide.reindex(index=dates,columns=selected.provider_ticker)
        vendor = vendors.reindex(index=dates,columns=selected.provider_ticker).nunique()
        selected = selected.loc[selected.provider_ticker.isin(sample.columns[sample.notna().all() & vendor.eq(1)])]
        assert len(selected) == archive['roster_by_signal'][signal]
        returns = ref.terminal_law(sample[selected.provider_ticker].to_numpy(),index)
        quotes = dict(zip(selected.security_id,selected.close_nominal_candidate_usd,strict=True))
        for method in ref.METHODS:
            packet, status = wire_orders(methods[method],signal,list(selected.security_id),quotes)
            old = baseline[signal,method]
            assert old['status'] == status
            row = {'signal':signal,'method':method,'status':status}
            if packet is not None:
                row.update(simulate(packet,returns,ref))
                compare_baseline(row,old,ref)
            rows.append(row)
        print(signal,'scored',sum(row['status']=='scored' for row in rows),flush=True)

    by_minimum_cap = {}
    for profile in ref.PROFILES:
        categories = defaultdict(list)
        for row in rows:
            if row['status'] == 'scored':
                category = row['minimum_cap_for_archived_fixed_pattern']['status'][profile]
                categories[category].append({'signal':row['signal'],'method':row['method']})
        by_minimum_cap[profile] = dict(categories)

    return {'study':'H38','scored_packets':sum(row['status']=='scored' for row in rows),'all_packets':len(rows),
            'summary':summary(rows,ref), 'historical_subset_cap_compatibility':by_minimum_cap, 'verification':small_fixture_tests(), 'packets':rows,
            'provenance':{'h32_runner_sha256':sha256(reference_path.read_bytes()).hexdigest(),
                          'h32_result_sha256':sha256(old_results_path.read_bytes()).hexdigest(),
                          'protocol_sha256':sha256((HERE/'protocol.json').read_bytes()).hexdigest(),
                          'observed_budget_protocol_sha256':sha256((HERE/'observed_budget_protocol.json').read_bytes()).hexdigest(),
                          'previous_market_source_provenance':observed_prior['provenance']}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--reference',type=Path,required=True)
    parser.add_argument('--inputs',type=Path)
    parser.add_argument('--output',type=Path,default=HERE/'result.json')
    parser.add_argument('--check',action='store_true')
    args = parser.parse_args()
    reference = args.reference
    with threadpool_limits(limits=1):
        outcome = run(args.root,reference/'risk_h32.py',reference/'h32_result.json',args.inputs or reference/'inputs')
    data = json.dumps(outcome,indent=2)+'\n'
    if args.check:
        assert args.output.read_text() == data
    else:
        args.output.write_text(data)


if __name__=='__main__':
    main()
