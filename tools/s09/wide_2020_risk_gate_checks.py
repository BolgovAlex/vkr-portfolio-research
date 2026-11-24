"""Check projected execution risk and future-price isolation in the wide gate."""

from datetime import date
from decimal import localcontext
from functools import lru_cache

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, load_json


def rejected_sales_example():
    held = {f'old{i}': gate.D(100) for i in range(8)}
    prices = dict.fromkeys([*held, 'new0', 'new1'], gate.D(100))
    weights = {'old0': gate.D('.0999'), 'new0': gate.D('.095'), 'new1': gate.D('.095')}
    nav, cash, fee, band = map(gate.D, ('100000', '20000', '.0003', '.05'))
    orders = gate.replay.nominal_orders(weights, prices, held, nav, cash, fee, band)
    states = gate.projected(held, prices, nav, cash, orders, fee)
    assert sum(states['all_fills']['weights'].values()) < .31
    assert sum(states['no_sales']['weights'].values()) > .99
    assert states['no_sales']['settled_cash_after'] < gate.D(50)
    assert states['no_sales']['nav_after_marked_cost'] < nav
    assert states['no_fills']['settled_cash_after'] == cash
    print('PASS: rejected sales expose excess equity despite a low target', flush=True)


def future_price_check():
    protocol = load_json(gate.PROTOCOL)
    plan = load_json(gate.replay.PROTOCOL)
    settings = load_json(ROOT / plan['s04_protocol'])
    config = load_json(ROOT / plan['path_protocol'])
    rule = load_json(ROOT / plan['s06_protocol'])
    profile = config['profiles']['moderate']
    end = date(2020, 1, 2)
    raw, windows = gate.shared_inputs(settings, rule, end)
    inputs, settings = gate.through(raw, settings, end)

    @lru_cache(maxsize=1)
    def design_at(day):
        return gate.design_for(windows[day], rule, config, protocol['selection_seed'])

    def trial(market):
        return gate.ledger_case('equal', market, settings, design_at, lambda _: protocol['evaluation_seed'],
                                protocol['grid'], config, profile)

    with localcontext() as context, threadpool_limits(limits=1):
        context.prec = 40
        original = trial(inputs)
        first_fill = original[0][2][0]
        fill_day, key = first_fill[:2]
        changed = inputs[0].copy()
        changed.loc[(pd.Timestamp(fill_day), key), gate.replay.joint.MARK] *= 1.2
        altered = trial((changed, *inputs[1:]))

    assert original[0][1] == altered[0][1]
    assert original[0][3][0] == altered[0][3][0]
    assert original[3][gate.ORIGIN][0] == altered[3][gate.ORIGIN][0]
    left, right = [entry[3][gate.ORIGIN][1] for entry in (original, altered)]
    assert {k: v for k, v in left.items() if k != 'after_trade'} == {
        k: v for k, v in right.items() if k != 'after_trade'}
    assert not any(row[:2] == first_fill[:2] for row in altered[0][2])
    assert len(original[2]) == len(altered[2]) == 2
    assert np.isclose(float(original[1]['maximum_nav_error_usd']), 0.)
    assert np.isclose(float(altered[1]['maximum_nav_error_usd']), 0.)
    print('PASS: future execution quote changes fills, not the signal gate or submitted orders', flush=True)


if __name__ == '__main__':
    rejected_sales_example()
    future_price_check()
