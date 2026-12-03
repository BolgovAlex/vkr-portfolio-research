"""Повтор одного сигнала с поддержкой риска уже удерживаемой бумаги."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from research.algorithm_growth.conditional_execution.portfolio_policy_pilot import capture
from research.algorithm_growth.conditional_execution.valuation_only_signal.augment import augment
from research.algorithm_growth.conditional_execution.valuation_only_signal.series import held_series


HERE = Path(__file__).resolve().parent
PILOT = HERE.parent / 'portfolio_policy_pilot'
PROTOCOL_SHA256 = 'b90db1ff938d784d9948e52a08b391b9466f0be61a63c2aef66484ef2c038a7c'
replay = capture.replay


def decision(snapshot):
    weights, orders, audit = snapshot
    assert 'after_trade' not in audit
    return {
        'target': {key: value for key, value in weights.items() if value},
        'orders': orders,
        'buy_orders': sum(qty > 0 for _, qty, _ in orders),
        'buy_notional_at_limits_usd': sum((qty * limit for _, qty, limit in orders if qty > 0), 0),
        'audit': deepcopy(audit),
    }


def same_values(left, right):
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same_values(left[key], right[key]) for key in left)
    if isinstance(left, (tuple, list)):
        return len(left) == len(right) and all(same_values(a, b) for a, b in zip(left, right))
    if isinstance(left, float):
        return bool(np.isclose(left, right, rtol=0, atol=1e-12))
    return left == right


def run():
    protocol_bytes = (HERE / 'protocol.json').read_bytes()
    assert sha256(protocol_bytes).hexdigest() == PROTOCOL_SHA256
    protocol = json.loads(protocol_bytes)
    security = protocol['additional_history']['security_id']
    signal = protocol['signal']
    prior = json.loads((PILOT / 'bound_inputs.json').read_bytes())
    expected = {case['branch']: case for case in prior['cases']}
    replace_market = replay.price_model.replace_market
    native_hook = replay.bounded_orders
    _, _, rule, seeds = replay.STRESS.annual.execution_settings(replay.paired.load_json(replay.STRESS.PROTOCOL))
    result = {}
    source = None
    new_context = None
    placebo = False
    arms = iter(capture.BRANCHES)

    def market(tape, windows, dates, price_history, factors, retained, *args):
        nonlocal source
        source = held_series(replay, tape[2][capture.PRIMARY], dates, price_history, factors, retained)
        return replace_market(tape, windows, dates, price_history, factors, retained, *args)

    def both_hooks(profile, config, sessions, cap, grid):
        original = native_hook(profile, config, sessions, cap, grid)
        augmented = native_hook(profile, config, sessions, cap, grid)
        original_control = native_hook(profile, config, sessions, cap, grid)
        augmented_control = native_hook(profile, config, sessions, cap, grid)

        def observe(context, profile_arg, config_arg, method, held, prices, nav, cash, fee, band, grid, seed):
            nonlocal new_context, placebo
            args = (profile_arg, config_arg, method, held, prices, nav, cash, fee, band, grid, seed)
            if str(sessions[seed]) != signal:
                return original(context, *args)
            arm = next(arms)
            native_gate = original_control if arm == 'pair_13' else original
            treated_gate = augmented_control if arm == 'pair_13' else augmented
            native = native_gate(context, *args)
            previous = expected[arm]
            assert str(nav) == previous['nav'] and str(cash) == previous['settled_cash']
            assert {key: capture.whole_lots(qty) for key, qty in held.items()} == previous['holdings']
            assert {key: str(prices[key]) for key in previous['marks']} == previous['marks']
            assert [[key, capture.whole_lots(qty), str(limit)] for key, qty, limit in native[1]] == previous['orders']
            assert native[2]['status'] == previous['gate_status']
            assert capture.sha_array(context[4][method]) == previous['raw_allocation_sha256']
            assert context[-1] == previous['gate_selection_draws_sha256']
            assert str(prices[security]) == protocol['additional_history']['signal_valuation_mark_usd']
            if new_context is None:
                index = (seed - seeds['evaluation_seed']) // 100
                new_context = augment(context, source[0], config, rule, seeds['selection_seed'] + index)
                assert new_context[0][0][-1] == security
                contrast = {key: lots for key, lots in held.items() if key != security}
                contrast_nav = nav - held[security] * prices[security]
                old_control = original(context, profile_arg, config_arg, method, contrast, prices,
                                       contrast_nav, cash, fee, band, grid, seed)
                new_control = augmented(new_context[0], profile_arg, config_arg, method, contrast, prices,
                                        contrast_nav, cash, fee, band, grid, seed)
                placebo = same_values(decision(old_control), decision(new_control))
                assert placebo, 'Контроль при нулевой позиции NVDA не совпал'
            treated = treated_gate(new_context[0], *args)
            assert all(key != security or qty < 0 for key, qty, _ in treated[1])
            assert not treated[0].get(security, 0)
            independently_ordered = replay.GATE.replay.independent_orders(treated[0], prices, held,
                                                                          nav, cash, fee, band)
            assert tuple(treated[1]) == independently_ordered
            required_cash = sum((qty * limit * (1 + fee) for _, qty, limit in treated[1] if qty > 0), 0)
            assert required_cash <= cash
            result[arm] = {
                'native': decision(native),
                'valuation_only': decision(treated),
                'valuation_marks_usd': {key: prices[key] for key in sorted(held.keys() | treated[0].keys())},
                'fee_rate': fee,
                'limit_band': band,
                'required_purchase_cash_usd': required_cash,
                'orders_match_independent_calculation': True,
            }
            # Диагностические покупки не исполняются в исходной книге
            return native

        return observe

    with TemporaryDirectory() as output, patch.object(replay, 'bounded_orders', both_hooks), patch.object(
            replay.price_model, 'replace_market', market):
        capture.run(PILOT / 'protocol.json', Path(output))
        assert (Path(output) / 'bound_inputs.json').read_bytes() == (PILOT / 'bound_inputs.json').read_bytes()
    assert set(result) == set(capture.BRANCHES) and result['pair_12'] == result['pair_13']
    return {
        'protocol_sha256': PROTOCOL_SHA256,
        'pilot_inputs_sha256': capture.digest(PILOT / 'bound_inputs.json'),
        'source': source[1],
        'augmentation': new_context[1],
        'placebo_passed': placebo,
        'pair_12_pair_13_equal': True,
        'cases': result,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    body = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False, default=str) + '\n').encode()
    if args.check:
        assert args.output.read_bytes() == body
    else:
        args.output.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
