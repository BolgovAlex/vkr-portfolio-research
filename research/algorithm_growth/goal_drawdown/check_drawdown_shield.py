"""Точный контроль допуска заявки и траектории индекса на малых примерах."""

from fractions import Fraction as F
from itertools import product
import json
from math import floor
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np


HERE = Path(__file__).resolve().parent
for candidate in (HERE, HERE.parent, HERE.parent / 'drawdown'):
    if (candidate / 'drawdown_guard.py').is_file():
        sys.path.insert(0, str(candidate))
        break
else:
    raise RuntimeError('Рядом должен быть drawdown_guard.py')

from drawdown_guard import Guard, priority
from protected_monthly import guarded_orders, replay


def oracle(wealth, equity, relative_peak, refusals, preferred, held, setup):
    fee, cap = F(setup.fee), F(setup.cap)
    low, high = F(setup.low), F(setup.high)
    order_options = [(q, 0 if q == held else 10*q - equity)
                     for q in sorted(range(7), key=lambda q: (abs(q - preferred), q))]
    order_options.append((0, -equity))
    for chosen, requested in order_options:
        request = min(requested, (wealth - equity) / (1 + fee))
        branches = [(request, refusals)]
        if request and refusals:
            branches.append((F(0), refusals - 1))
        check = True
        for order, remaining in branches:
            for gross in (low, high):
                next_equity = (equity + order) * gross
                mark = wealth - abs(order) * fee + next_equity - equity - order
                distance = min(F(1), relative_peak * mark / wealth)
                reserve = (1 - (1 - fee) * low**remaining) * next_equity
                can_pay = mark - (1 - cap) * mark / distance
                check &= can_pay >= reserve
        if check:
            return request, chosen != preferred or (chosen == held == 0 and request < 0), False
    return -equity, True, True


def check_order_boundaries(setup):
    states = [
        (F(w), F(e), h, b, q, min(6, floor(F(e, 10) + F(1, 2)), w // 10))
        for w, e, h, b, q in product((100, 115), (0, 2, 6, 10, 30, 49, 75, 95),
                                    (F(1), F(9, 10), F(33, 40), F(4, 5), F(79, 100)), range(3), range(7))
    ]
    ranks = np.array([priority(7, q) for q in range(7)])
    wealth, equity, risk, budget, desired, current = zip(*states, strict=True)
    before = np.array(wealth, dtype=float)
    stock = np.array(equity, dtype=float)
    computed = guarded_orders(before, stock, before - stock, np.array(risk, dtype=float), np.array(budget),
                              np.array(desired), np.array(current), 10, ranks, setup)
    for i, state in enumerate(states):
        target, changed, impossible = oracle(*state, setup)
        assert abs(float(computed[0][i]) - float(target)) < 1e-9, state
        assert (bool(computed[1][i]), bool(computed[2][i])) == (changed, impossible), state
    assert oracle(F(100), F(0), F(1), 2, 6, 0, setup) == (50, True, False)
    assert oracle(F(100), F(4), F('0.801'), 0, 0, 0, setup) == (-4, True, False)
    assert oracle(F(100), F(10), F('0.8'), 1, 0, 1, setup) == (-10, True, True)
    return len(states)


def check_watermark_paths(setup):
    model = SimpleNamespace(collateral=10, quantum=1, levels=7)
    plan = {'initial_real_usd': 100, 'reference_monthly_deposit_usd': 0}

    def path(returns, denied, calendar, extra=0):
        one = [(np.array([0]), np.array([r]), np.array([b])) for r, b in zip(returns, denied, strict=True)]
        return replay(model, {**plan, 'reference_monthly_deposit_usd': extra}, one, setup,
                      calendar=calendar, block=True)

    # После первой покупки два отказа, затем явная продажа из состояния рядом с полом
    blocked = path((-.15, -.15, -.15, 0), (False, True, True, False), (6, 0, 0, 0))
    worst = 1 - F('80.62554375') / 100
    assert abs(blocked['drawdown'][0] - float(worst)) < 1e-12
    assert blocked['effective_refusals'] == 2 and blocked['signals_overridden'] == 1
    assert blocked['signals_with_no_admissible_action'] == blocked['monthly_paths_over_cap'] == 0
    for flow in (0, 100):
        same = path((-.15,), (False,), (6,), extra=flow)
        assert abs(same['drawdown'][0] - .0755) < 1e-12
    crash = path((-.6,), (False,), (6,))
    assert crash['returns_outside_support'] == crash['monthly_paths_over_cap'] == 1


if __name__ == '__main__':
    plan_file = Path(sys.path[0]) / 'protocol.json'
    config = Guard.from_plan(json.loads(plan_file.read_text()))
    print('Точных состояний заявки сверено', check_order_boundaries(config))
    check_watermark_paths(config)
    print('Два отказа, сохранение защиты после взноса и внешний шок проверены')
