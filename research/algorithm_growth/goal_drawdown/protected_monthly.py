"""Общий месячный счет для подбора календаря и проверки защитных ветвей."""

import numpy as np

from drawdown_guard import endpoint_margins, priority


def guarded_orders(wealth, stock, cash, watermark, budget, preferred, held, unit, rankings, setup):
    cap, low, high, fee = map(float, (setup.cap, setup.low, setup.high, setup.fee))
    reserve = 1. - (1. - fee) * low**np.arange(setup.budget + 1)
    after_refusal = np.minimum.reduce(endpoint_margins(
        wealth, stock, 0., watermark, reserve[np.maximum(0, budget - 1)], cap, low, high,
    )) >= -1.e-9
    todo = np.arange(len(wealth))
    orders = np.zeros(len(wealth))
    selected = np.full(len(wealth), -1)
    for rank in range(rankings.shape[-1] + 1):
        if not todo.size:
            break
        if rank < rankings.shape[-1]:
            candidate = rankings[preferred[todo], rank]
            order = np.where(candidate == held[todo], 0., unit * candidate - stock[todo])
        else:
            candidate = np.zeros(len(todo), dtype=int)
            order = -stock[todo]
        order = np.minimum(order, cash[todo] / (1. + fee))
        order = np.where(np.abs(order) > 1.e-8, order, 0.)
        good = np.minimum.reduce(endpoint_margins(
            wealth[todo], stock[todo] + order, fee * np.abs(order), watermark[todo],
            reserve[budget[todo]], cap, low, high,
        )) >= -1.e-9
        good &= (order == 0.) | (budget[todo] == 0) | after_refusal[todo]
        resolved = todo[good]
        orders[resolved] = order[good]
        selected[resolved] = candidate[good]
        todo = todo[~good]
    orders[todo] = -stock[todo]
    overrode = (selected != preferred) | ((selected == 0) & (held == 0) & (orders < 0.))
    return orders, overrode, selected < 0


def replay(game, plan, rows, setup, *, policy=None, calendar=None, block=False):
    assert (policy is None) != (calendar is None)
    if block:
        assert np.all(np.sum([blocked for _, _, blocked in rows], axis=0) <= setup.budget)
    n = len(rows[0][0])
    cash = np.full(n, plan['initial_real_usd'], dtype=float)
    stock, mdd = np.zeros(n), np.zeros(n)
    watermark = np.ones(n)
    budget = np.full(n, setup.budget)
    unit = game.collateral * game.quantum
    ranks = np.array([priority(game.levels, q) for q in range(game.levels)])
    exposure = []
    changed, rejected, out_of_support, state_clips = 0, 0, 0, 0
    for t, (regime, real_return, blocked) in enumerate(rows):
        wealth = cash + stock
        held = np.minimum(np.floor(stock / unit + .5), game.levels - 1).astype(int)
        held = np.minimum(held, np.floor(wealth / unit).astype(int))
        if policy is not None:
            point = np.floor(wealth / game.quantum).astype(int)
            state_clips += int(np.count_nonzero(point >= policy[t].shape[-1]))
            point = np.minimum(point, policy[t].shape[-1] - 1)
            preferred = policy[t][regime, budget, held, point]
        else:
            preferred = np.full(n, calendar[t])
        requested, overridden, infeasible = guarded_orders(
            wealth, stock, cash, watermark, budget, preferred, held, unit, ranks, setup)
        changed += int(np.count_nonzero(overridden))
        rejected += int(np.count_nonzero(infeasible))
        denied = (requested != 0.) & (budget > 0) & (blocked if block else False)
        budget -= denied
        filled = np.where(denied, 0., requested)
        cash -= filled + np.abs(filled) * float(setup.fee)
        stock += filled
        exposure.append(stock / (cash + stock))
        gross = 1. + real_return
        out_of_support += int(np.count_nonzero((gross < float(setup.low)) | (gross > float(setup.high))))
        stock *= gross
        watermark = np.minimum(1., watermark * ((stock + cash) / wealth))
        np.maximum(mdd, 1. - watermark, out=mdd)
        cash += plan['reference_monthly_deposit_usd']
    monthly = np.array(exposure)
    breaches = int(np.count_nonzero(mdd > float(setup.cap) + 1.e-10))
    if not out_of_support:
        assert (breaches, rejected) == (0, 0), (breaches, rejected)
    return {
        'exposure': monthly.mean(axis=0), 'drawdown': mdd, 'monthly_exposure': monthly.mean(axis=1),
        'signals_overridden': changed, 'signals_with_no_admissible_action': rejected,
        'monthly_paths_over_cap': breaches, 'returns_outside_support': out_of_support,
        'wealth_grid_clips': state_clips, 'effective_refusals': int(n * setup.budget - budget.sum()),
    }
