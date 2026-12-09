"""Повтор протокола на синтетической книге с полным перебором исполнений."""

import json
from dataclasses import replace
from decimal import Decimal
from itertools import product
from math import fsum, isclose, log

from .policy import _choose, choose_order_package


D = Decimal
INPUT = {
    'names': ('A', 'B'),
    'scenario_returns': (
        (D('-0.15'), D('-0.20')),
        (D('-0.24'), D('-0.10')),
        (D('-0.25'), D('0.01')),
        (D('0.10'), D('0.25')),
    ),
    'probabilities': (D('0.10'), D('0.05'), D('0.05'), D('0.80')),
    'held': (D('4'), 0),
    'marks': (100, 100),
    'nav': 1000,
    'cash': 600,
    'fee': D('0.01'),
    'base_orders': (('A', -1, 100), ('B', D('3'), 100)),
}


def decision(**updates):
    return choose_order_package(**(INPUT | updates))


def settled_nav(orders, fills, returns):
    positions = dict(zip(INPUT['names'], INPUT['held'], strict=True))
    remaining_cash = D(INPUT['cash'])
    for (name, requested, limit), filled in zip(orders, fills, strict=True):
        signed = filled if requested > 0 else -filled
        positions[name] += signed
        remaining_cash -= signed * limit + filled * limit * INPUT['fee']
    assert remaining_cash >= 0
    assert all(quantity >= 0 for quantity in positions.values())
    return remaining_cash + sum(
        positions[name] * mark * (1 + value)
        for name, mark, value in zip(INPUT['names'], INPUT['marks'], returns, strict=True)
    )


def verify_fixture(result):
    evaluated_fills = 0
    evidence = {}
    expected_risk = {'base': D('0.15'), 'half_buys': D('0.05'), 'sales_only': D(0), 'hold': D(0)}
    assert not result.rejected
    assert {p.name for p in result.packages} == set(expected_risk)
    for package in result.packages:
        enumerated_min = []
        enumerated_full = []
        for returns in INPUT['scenario_returns']:
            fill_ranges = (range(abs(order.quantity) + 1) for order in package.orders)
            values = [settled_nav(package.orders, fills, returns) for fills in product(*fill_ranges)]
            evaluated_fills += len(values)
            enumerated_min.append(min(values))
            enumerated_full.append(values[-1])
        assert package.worst_terminal_nav == tuple(enumerated_min)
        assert package.full_fill_terminal_nav == tuple(enumerated_full)
        loss_mass = sum(
            probability for probability, value in zip(INPUT['probabilities'], enumerated_min, strict=True)
            if 1 - value / INPUT['nav'] > D('0.10')
        )
        assert package.upper_loss_probability == loss_mass == expected_risk[package.name]
        assert package.worst_terminal_nav[2] == 900
        expected_log = fsum(
            float(probability) * log(float(value / INPUT['nav']))
            for probability, value in zip(INPUT['probabilities'], enumerated_full, strict=True)
        )
        assert isclose(float(package.expected_log_gross), expected_log, rel_tol=0, abs_tol=1e-14)
        evidence[package.name] = {
            'orders': [[order.id, order.quantity, str(order.limit)] for order in package.orders],
            'submitted_notional': str(package.submitted_notional),
            'upper_loss_probability': format(package.upper_loss_probability, 'f'),
            'passes_risk_limit': package.passes_risk_limit,
            'expected_log_gross': str(package.expected_log_gross),
            'worst_terminal_nav': [str(value) for value in package.worst_terminal_nav],
            'full_fill_terminal_nav': [str(value) for value in package.full_fill_terminal_nav],
        }
    assert evaluated_fills == 60
    assert result.selected.name == 'half_buys' and not result.risk_breach
    assert all(
        other.expected_log_gross < result.selected.expected_log_gross
        for other in result.packages if other.passes_risk_limit and other != result.selected
    )
    return {'selected': result.selected.name, 'enumerated_fills': evaluated_fills, 'packages': evidence}


def verify_other_cases(result):
    fallback = decision(scenario_returns=((D('-0.26'), 0),), probabilities=(1,))
    assert fallback.risk_breach and fallback.selected.name == 'hold'
    assert all(p.upper_loss_probability == 1 for p in fallback.packages)
    assert fallback.packages[0].full_fill_terminal_nav[0] > fallback.selected.full_fill_terminal_nav[0]

    underfunded = decision(cash=302)
    assert underfunded.rejected == (('base', 'insufficient_cash'),)
    assert underfunded.selected.name == 'half_buys'
    assert not decision(cash=303).rejected

    oversold = decision(held=(1, 0), base_orders=(('A', -1, 100), ('A', -1, 99)))
    assert oversold.rejected == (('base', 'insufficient_holdings'),)
    assert [package.name for package in oversold.packages] == ['hold']

    flat = decision(scenario_returns=((0, 0),), probabilities=(1,), fee=0)
    assert all(p.expected_log_gross == 0 for p in flat.packages)
    assert flat.selected.name == 'hold'
    selected = result.selected
    same_score_and_notional = (replace(selected, name='z'), replace(selected, name='a'))
    assert _choose(same_score_and_notional, ()).selected.name == 'a'

    return {
        'fallback': {'selected': fallback.selected.name, 'risk_breach': fallback.risk_breach},
        'cash_rejection': dict(underfunded.rejected),
        'holdings_rejection': dict(oversold.rejected),
        'score_ties': {'smaller_notional': flat.selected.name, 'stable_name': 'a'},
    }


def main():
    result = decision()
    receipt = {'fixture': verify_fixture(result), 'other_cases': verify_other_cases(result)}
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
