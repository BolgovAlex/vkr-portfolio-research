"""Compare a drawdown-aware stock fraction with an independently tuned fixed fraction."""

from argparse import ArgumentParser
import json
from pathlib import Path

import numpy as np
from scipy.stats import beta
from threadpoolctl import threadpool_limits

from tools.s07.allocation import solve_allocation
from tools.s07.path_allocation import OUT
from tools.s08.risk import empirical_var, quantile_bounds
from tools.s08.simulation import make_factors, origin_inputs
from tools.stage_close.s03 import file_info


def guard_constants(history, law, basket, block, draw_limit):
    daily_logs = np.diff(np.log(history), axis=0)
    indices = np.arange(len(law))[:, None] + np.arange(block)
    raw = daily_logs[indices]
    shift = (np.log1p(law) - raw.sum(axis=1)) / block
    underlying = np.exp(np.cumsum(raw + shift[:, None, :], axis=1))
    np.testing.assert_allclose(underlying[:, -1], 1 + law, atol=1e-12, rtol=1e-12)
    change = np.column_stack([np.zeros(len(law)), underlying @ basket - 1])
    peak = np.maximum.accumulate(change, axis=1)
    return {'worst_decline_from_entry': float(-change.min()),
            'worst_fractional_peak_coefficient': float(((1 - draw_limit) * peak - change).max()),
            'highest_basket_multiplier': float(1 + change.max())}


def simulate(factors, basket, support, risk, base, *, fraction=None):
    count, horizon, names = factors.shape
    block = base['block_sessions']
    fee = base['fee_bps_per_trade_side'] / 10000
    draw_limit = risk['drawdown_limit']
    peak = np.ones(count)
    cash = np.ones(count)
    prices = np.ones(names)
    invested = np.zeros((count, names))
    max_drawdown = np.zeros(count)
    min_exposure = np.ones(count)
    sum_exposure = np.zeros(count)
    fee_total = np.zeros(count)
    breached_liquidation = 0
    max_required = 0.
    reserve_coefficient = fee * support['highest_basket_multiplier']
    for first in range(0, horizon, block):
        frozen = factors[:, first:first + block] / prices
        wealth = cash + invested.sum(axis=1)
        prior_equity = invested.sum(axis=1) / wealth
        if fraction is None:
            # Reserve the quoted cost of selling everything plus the fee to buy the new target.
            sale_reserve = fee * prior_equity
            floor = np.maximum((1 - draw_limit) * peak, 1 - risk['annual_loss_limit'])
            slack = 1 - floor / wealth - sale_reserve
            breached_liquidation += int(np.count_nonzero(slack < -1e-9))
            inherited = slack / (support['worst_decline_from_entry'] + fee + reserve_coefficient)
            new_peak = (draw_limit * (1 - sale_reserve) /
                        (support['worst_fractional_peak_coefficient'] + draw_limit * fee + reserve_coefficient))
            equity_cap = base['max_equity_fraction']
            name_cap = base['max_name_fraction']
            equity = equity_cap * (1 - sale_reserve) / (1 + equity_cap * fee)
            name = name_cap * (1 - sale_reserve) / (basket.max() + name_cap * fee)
            attainable = np.minimum(np.minimum(inherited, new_peak), np.minimum(equity, name))
            exposure = np.maximum(0, np.minimum(attainable, support['volatility_ceiling']))
        else:
            exposure = np.full(count, fraction)
        target = (wealth * exposure)[:, None] * basket
        costs = fee * np.abs(target - invested).sum(axis=1)
        cash = wealth - target.sum(axis=1) - costs
        assert cash.min() >= -1e-9
        post_trade = wealth - costs
        assert np.max(target.sum(axis=1) / post_trade) <= base['max_equity_fraction'] + 1e-9
        assert np.max(target.max(axis=1) / post_trade) <= base['max_name_fraction'] + 1e-9
        marked = (frozen @ target[:, :, None])[:, :, 0] + cash[:, None]
        nav = np.column_stack([peak, post_trade, marked])
        full_peak = np.maximum.accumulate(nav, axis=1)
        daily_draw = 1 - nav / full_peak
        max_drawdown = np.maximum(max_drawdown, daily_draw.max(axis=1))
        peak = full_peak[:, -1]
        invested = target * frozen[:, -1]
        if fraction is None:
            liquid = cash[:, None] + (marked - cash[:, None]) * (1 - fee)
            required = np.maximum(full_peak[:, 2:] * (1 - draw_limit), 1 - risk['annual_loss_limit'])
            max_required = max(max_required, float((required - liquid).max()))
        prices = factors[:, first + block - 1:first + block]
        invested = np.array(invested)
        sum_exposure += exposure
        min_exposure = np.minimum(min_exposure, exposure)
        fee_total += costs
    return {'terminal': cash + invested.sum(axis=1), 'drawdown': max_drawdown,
            'average_exposure': float(sum_exposure.mean() / (horizon // block)),
            'minimum_exposure': float(min_exposure.min()), 'mean_fees': float(fee_total.mean()),
            'liquidation_infeasible_decisions': breached_liquidation, 'largest_liquidation_floor_gap': max_required}


def stats(result, profile):
    terminal = result['terminal']
    drawdown = result['drawdown']
    losses = 1 - terminal
    confidence = profile['var_confidence']
    breaches = int((drawdown > profile['drawdown_limit'] + 1e-9).sum())
    rate_upper = beta.ppf(.95, breaches + 1, len(drawdown) - breaches) if breaches < len(drawdown) else 1.
    return {**{key: value for key, value in result.items() if key not in ('terminal', 'drawdown')},
            'geometric_growth': float(np.expm1(np.log(terminal).mean())),
            'var': empirical_var(losses, confidence),
            'var_upper95': quantile_bounds(losses, confidence, .95).upper_one_sided,
            'worst_terminal_loss': float(losses.max()), 'maximum_drawdown': float(drawdown.max()),
            'drawdown_breach_rate': breaches / len(drawdown), 'drawdown_rate_upper95': float(rate_upper)}


def run(base, profile):
    horizon, block = base['sessions_per_year'], base['block_sessions']
    fee = base['fee_bps_per_trade_side'] / 10000
    output = []
    for i, origin in enumerate(base['origins']):
        context, _ = origin_inputs(origin)
        law = context['realization_law']
        fitted = solve_allocation('kelly', law, np.full(len(law), 1 / len(law)), fee_rate=fee,
                                  max_weight=base['max_name_fraction'], max_risky_weight=base['max_equity_fraction'])
        assert fitted.success and fitted.weights.sum() > 0
        basket = fitted.weights / fitted.weights.sum()
        support = guard_constants(context['history'], law, basket, block, profile['drawdown_limit'])
        vol = np.std(law @ basket) * np.sqrt(12)
        support['volatility_ceiling'] = min(1., profile['annual_volatility_limit'] / vol) if vol else 1.
        fixed_max = min(support['volatility_ceiling'],
                        base['max_name_fraction'] * (1 - fee) / (basket.max() + base['max_name_fraction'] * fee),
                        base['max_equity_fraction'] * (1 - fee) / (1 + base['max_equity_fraction'] * fee))
        design, _ = make_factors(context, horizon, block, base['selection_paths'], base['selection_seed'] + i)
        candidates = []
        for weight in np.linspace(0, fixed_max, 17):
            outcome = stats(simulate(design, basket, support, profile, base, fraction=weight), profile)
            if (outcome['var'] <= profile['annual_loss_limit'] + 1e-9 and
                    outcome['drawdown_breach_rate'] <= profile['drawdown_breach_budget']):
                candidates.append((outcome['geometric_growth'], weight))
        selected = float(max(candidates)[1])
        del design
        validation, _ = make_factors(context, horizon, block, base['evaluation_paths'], base['evaluation_seed'] + i)
        feedback = simulate(validation, basket, support, profile, base)
        guidance = stats(feedback, profile)
        fixed = simulate(validation, basket, support, profile, base, fraction=selected)
        assert guidance['largest_liquidation_floor_gap'] <= 1e-9 and guidance['liquidation_infeasible_decisions'] == 0
        assert guidance['maximum_drawdown'] <= profile['drawdown_limit'] + 1e-9
        output.append({'origin': origin, 'guard_coefficients': support, 'fixed_fraction_selected': selected,
                       'fixed': stats(fixed, profile), 'feedback': guidance,
                       'relative_growth_difference': float(np.expm1(np.mean(
                           np.log(feedback['terminal']) - np.log(fixed['terminal']))))})
        print(origin, flush=True)
    return output


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    source = OUT / 'protocol.json'
    own = OUT / 'feedback_protocol.json'
    base = json.loads(source.read_text(encoding='utf8'))
    profile = base['profiles'][json.loads(own.read_text(encoding='utf8'))['profile']]
    with threadpool_limits(limits=1, user_api='blas'):
        result = run(base, profile)
    body = json.dumps({'inputs': [file_info(path) for path in (source, own, Path(__file__))],
                       'results': result}, indent=2) + '\n'
    dest = OUT / 'feedback_result.json'
    if args.check:
        assert dest.read_bytes() == body.encode()
    else:
        dest.write_bytes(body.encode())


if __name__ == '__main__':
    main()
