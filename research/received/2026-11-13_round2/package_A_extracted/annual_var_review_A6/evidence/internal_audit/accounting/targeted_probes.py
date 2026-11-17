"""Small INTERNAL A6 accounting probes against the untouched A5 sources.

This is a diagnostic script, not an external audit or a market-data test.
Run with Python -B to avoid writing bytecode in the frozen source directory.
"""

from decimal import Decimal, getcontext
from itertools import product
import json
from pathlib import Path
import sys

import numpy as np

SOURCE = Path('/workspace/scratch/187c6f5dfcf2/annual_var_prototype')
sys.path.insert(0, str(SOURCE))

from annual_risk.contracts import TargetWeights
from annual_risk.engine import SimulationConfig, simulate_path
from annual_risk.ledger import PortfolioState, execute_target, liquidate
from annual_risk.policies import BuyAndHold, CashOnly
from annual_risk.risk import summarize_risk

getcontext().prec = 50
D = Decimal


def caught(call):
    try:
        value = call()
        return {'status': 'returned', 'terminal_wealth': value.terminal_wealth}
    except Exception as exc:
        return {'status': 'raised', 'type': type(exc).__name__, 'message': str(exc)}


def equal_weights_probe():
    weights = (0.05,) * 20
    observed = caught(lambda: simulate_path(
        np.ones((1, 20)), config=SimulationConfig(1000., 1., .002),
        strategy_factory=lambda: BuyAndHold(weights),
    ))
    assert observed['status'] == 'raised' and observed['type'] == 'ValueError'
    return {
        'input': {'capital': 1000, 'fraction': 1, 'fee': .002,
                  'path_shape': [1, 20], 'all_gross': 1, 'weights': list(weights)},
        'python_sum': sum(weights), 'numpy_sum': float(np.sum(weights)),
        'observed': observed,
        'expected_terminal_wealth': str(D(1000) * D('.998') / D('1.002')),
        'scope': 'Valid diversified target; not triggered by two-asset frozen demo',
    }


def scale_probe():
    c, f, k = 1000000123.45, 1e-7, .002
    observed = caught(lambda: simulate_path(
        np.ones((1, 1)), config=SimulationConfig(c, f, k),
        strategy_factory=lambda: BuyAndHold((1.,)),
    ))
    state = PortfolioState(c * f, (1 - f) * c, np.zeros(1))
    prices, fees = np.array([100.]), np.array([k])
    active_before, before = state.active_wealth(prices), state.wealth(prices)
    try:
        execute_target(state, prices, TargetWeights((1.,)), fees, 0)
        raise AssertionError('Expected the existing A5 false balance rejection')
    except ArithmeticError:
        cost = float(fees @ (state.units * prices))
    capital, fraction, fee = D(str(c)), D(str(f)), D(str(k))
    return {
        'input': {'capital': c, 'fraction': f, 'fee': k, 'gross': [[1.]]},
        'observed': observed,
        'active_before': active_before, 'reserve': state.reserve,
        'before_wealth': before, 'after_wealth': state.wealth(prices),
        'trade_fee': cost,
        'total_balance_residual': before - cost - state.wealth(prices),
        'active_balance_residual': active_before - cost - state.active_wealth(prices),
        'applied_tolerance': 1e-10 * max(1., active_before),
        'total_wealth_ulp': float(np.spacing(before)),
        'expected_terminal_wealth': str(capital * (1 - fraction)
            + capital * fraction * (1 - fee) / (1 + fee)),
        'expected_total_fees': str(2 * capital * fraction * fee / (1 + fee)),
        'scope': 'Valid small active fraction; frozen grid .25 increments unaffected',
    }


def cash_split_probe():
    observations = []
    for capital, fraction in [(1000., .07), (1000., .33), (1e6, .07)]:
        result = simulate_path(np.array([[.7, 1.3], [1.2, .5]]),
            config=SimulationConfig(capital, fraction, .002, 1),
            strategy_factory=CashOnly)
        risk = summarize_risk([result.loss] * 100, .9, 0., .95)
        assert result.loss > 0 and risk.exceedances == 100
        observations.append({
            'capital': capital, 'fraction': fraction,
            'first_wealth': result.snapshots[0].wealth,
            'terminal_wealth': result.terminal_wealth,
            'loss': result.loss, 'total_fees': result.total_fees,
            'strict_zero_limit_exceedances_out_of_100': risk.exceedances,
            'expected_loss': 0, 'expected_exceedances_out_of_100': 0,
        })
    return observations


def decimal_reference(path, targets, fee_rates):
    """Closed-form piecewise linear trades, independently from the Brent code."""
    cash, reserve = D('650'), D('350')
    units, prices = [D(0), D(0)], [D(100), D(100)]
    fees = list(map(lambda v: D(str(v)), fee_rates))
    records = []
    for gross, target in zip(path, targets):
        weights = list(map(lambda v: D(str(v)), target))
        positions = [q * p for q, p in zip(units, prices)]
        active = cash + sum(positions)
        found = None
        for signs in product((-1, 1), repeat=2):
            post = (active + sum(k * s * h for k, s, h in zip(fees, signs, positions))) / (
                1 + sum(k * s * w for k, s, w in zip(fees, signs, weights)))
            deltas = [w * post - h for w, h in zip(weights, positions)]
            if all(D(s) * delta >= 0 for s, delta in zip(signs, deltas)):
                found = (post, deltas)
                break
        assert found is not None
        post, deltas = found
        cost = sum(k * abs(delta) for k, delta in zip(fees, deltas))
        cash = post * (1 - sum(weights))
        units = [w * post / p for w, p in zip(weights, prices)]
        records.append((active + reserve, post + reserve, cost, cash))
        prices = [p * D(str(g)) for p, g in zip(prices, gross)]
    positions = [q * p for q, p in zip(units, prices)]
    cost = sum(k * h for k, h in zip(fees, positions))
    before = reserve + cash + sum(positions)
    cash += sum(positions) - cost
    records.append((before, reserve + cash, cost, cash))
    return records


def valid_accounting_controls():
    path = [[1.1, .9], [.95, 1.2], [1.02, .97]]
    targets = [(.3, .4), (.6, .1), (0., .8)]
    checks = []
    class Targets:
        def decide(self, observation):
            return TargetWeights(targets[observation.step])
    for fees in [(.007, .013), (.4, .6)]:
        result = simulate_path(np.array(path),
            config=SimulationConfig(1000., .65, fees, 1), strategy_factory=Targets)
        expected = decimal_reference(path, targets, fees)
        errors = []
        for actual, reference in zip(result.trades, expected):
            values = (actual.before_wealth, actual.after_wealth, actual.fee,
                      actual.active_cash_after)
            differences = [abs(v - float(r)) for v, r in zip(values, reference)]
            assert max(differences) < 1e-9
            errors.extend(differences)
        assert all(s.reserve == 350 for s in result.snapshots)
        assert result.loss == 1000 - result.terminal_wealth
        assert result.trades[-1].step == len(path)
        checks.append({'fees': fees, 'terminal_wealth': result.terminal_wealth,
            'decimal_reference': str(expected[-1][1]), 'max_money_error': max(errors),
            'total_fees': result.total_fees, 'status': 'pass'})
    for fee in [0., .002, .25, .99]:
        result = simulate_path(np.ones((2, 2)),
            config=SimulationConfig(1000., .6, fee, 1),
            strategy_factory=lambda: BuyAndHold((.3, .5)))
        expected = 400 + 600 * (1 - .8 * fee) / (1 + .8 * fee)
        assert abs(result.terminal_wealth - expected) < 1e-9
        checks.append({'flat_path_fee': fee, 'terminal_wealth': result.terminal_wealth,
                       'expected_terminal_wealth': expected, 'status': 'pass'})
    return checks


def direct_fee_boundary_probe():
    state = PortfolioState(0., 0., np.array([10.]))
    trade = liquidate(state, np.array([10.]), np.array([-.1]), 1)
    return {
        'observed_fee': trade.fee, 'before_wealth': trade.before_wealth,
        'after_wealth': trade.after_wealth,
        'scope': 'Direct low-level ledger call only. simulate_path validates fees first.',
        'recommended_boundary': 'Validate fees in public ledger calls or mark/document them as prevalidated internals.',
    }


def manual_event_controls():
    class Split:
        def apply_boundary(self, *, step, state, previous_prices, next_prices):
            if step == 1:
                state.units *= 2
    class Dividend:
        def apply_boundary(self, *, step, state, previous_prices, next_prices):
            if step == 1:
                state.active_cash += float(state.units[0]) * 10
    controls = []
    for gross, event in [(.5, Split()), (.9, Dividend())]:
        result = simulate_path(np.array([[gross]]),
            config=SimulationConfig(1000, .8, 0, 1),
            strategy_factory=lambda: BuyAndHold((1.,)), corporate_actions=event)
        assert result.terminal_wealth == 1000 and result.loss == 0
        controls.append({'manual_event': type(event).__name__, 'terminal_wealth': 1000,
                         'status': 'pass', 'scope': 'Hook-order control only, not real-event validation'})
    return controls


report = {
    'kind': 'internal targeted accounting audit', 'python': sys.version,
    'equal_weights_rejection': equal_weights_probe(),
    'scale_false_rejection': scale_probe(),
    'cash_split_false_loss': cash_split_probe(),
    'valid_accounting_controls': valid_accounting_controls(),
    'direct_fee_boundary': direct_fee_boundary_probe(),
    'manual_event_controls': manual_event_controls(),
}
output = Path(__file__).with_name('targeted_probe_results.json')
output.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + '\n')
print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
