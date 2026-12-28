"""Allocate once under annual chance surrogates and daily path constraints."""

from argparse import ArgumentParser
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import linprog, minimize
from scipy.stats import beta
from threadpoolctl import threadpool_limits

from tools.s07.allocation import solve_allocation
from tools.s08.risk import empirical_var, expected_shortfall, quantile_bounds
from tools.s08.simulation import make_factors, origin_inputs
from tools.stage_close.s03 import ROOT, file_info


OUT = ROOT / 'research/studies/path_allocation'
EPS = 1e-8


def gradients(price_factors, fee):
    """Affine NAV coefficients, including the opening fee as its own mark."""
    result = np.empty((len(price_factors), price_factors.shape[1] + 2, price_factors.shape[2]))
    result[:, 0] = 0
    result[:, 1] = -fee
    result[:, 2:] = price_factors - (1 + fee)
    return result


def tail_weights(values, confidence):
    mass = len(values) * (1 - confidence)
    order = np.argsort(-values, kind='stable')[:int(np.ceil(mass))]
    weights = np.minimum(1, mass - np.arange(len(order))) / mass
    return order, weights


def tail_average(values, confidence):
    order, weights = tail_weights(values, confidence)
    return float(weights @ values[order])


def risk_rows(coefficients, profile, annual, covariance, weights, *, cuts):
    """Risk values and supporting halfspaces at a portfolio."""
    change = coefficients @ weights
    annual_coefficients = (1 - profile['annual_loss_limit']) * coefficients[:, annual[:-1]] - coefficients[:, annual[1:]]
    annual_gaps = (1 - profile['annual_loss_limit']) * change[:, annual[:-1]] - change[:, annual[1:]]
    levels = [tail_average(column, profile['var_confidence']) - profile['annual_loss_limit']
              for column in annual_gaps.T]
    peaks = np.maximum.accumulate(change, axis=1)
    draw_gaps = (1 - profile['drawdown_limit']) * peaks - change
    troughs = np.argmax(draw_gaps, axis=1)
    samples = np.arange(len(change))
    draw_confidence = 1 - profile['drawdown_breach_budget']
    levels.append(tail_average(draw_gaps[samples, troughs], draw_confidence) - profile['drawdown_limit'])
    vol = float(np.sqrt(max(0, weights @ covariance @ weights)))
    levels.append(vol - profile['annual_volatility_limit'])
    if not cuts:
        return np.array(levels)

    rows, bounds = [], []
    for i, value in enumerate(levels[:-2]):
        if value > EPS:
            indices, mass = tail_weights(annual_gaps[:, i], profile['var_confidence'])
            rows.append(mass @ annual_coefficients[indices, i])
            bounds.append(profile['annual_loss_limit'])
    if levels[-2] > EPS:
        indices, mass = tail_weights(draw_gaps[samples, troughs], draw_confidence)
        target = troughs[indices]
        peak = np.argmax(np.where(np.arange(change.shape[1])[None, :] <= target[:, None],
                                  change[indices], -np.inf), axis=1)
        rows.append(mass @ ((1 - profile['drawdown_limit']) * coefficients[indices, peak]
                            - coefficients[indices, target]))
        bounds.append(profile['drawdown_limit'])
    if levels[-1] > EPS:
        rows.append(covariance @ weights / vol)
        bounds.append(profile['annual_volatility_limit'])
    return np.array(levels), rows, bounds


def solve_path(coefficients, profile, annual, covariance, *, fee, name_limit, equity_limit, objective):
    n = coefficients.shape[-1]
    ones = np.ones(n)
    rows = np.vstack((np.eye(n) + name_limit * fee, (1 + equity_limit * fee) * ones))
    bounds = np.r_[np.full(n, name_limit), equity_limit]
    terminal = coefficients[:, -1]
    mean = terminal.mean(axis=0)

    def loss(w):
        gross = 1 + terminal @ w
        floor = np.maximum(gross, 1e-9)
        continuation = np.log(floor) + (gross - floor) / floor
        return -continuation.mean(), -((1 / floor) @ terminal) / len(gross)

    w = np.zeros(n)
    for iteration in range(1, 101):
        if objective == 'mean':
            fit = linprog(-mean, A_ub=rows, b_ub=bounds, bounds=(0, None), method='highs')
        else:
            fit = minimize(loss, w, jac=True, bounds=[(0, name_limit)] * n, method='SLSQP',
                           constraints={'type': 'ineq', 'fun': lambda x: bounds - rows @ x, 'jac': lambda _: -rows},
                           options={'maxiter': 250, 'ftol': 1e-13})
        if not fit.success:
            raise RuntimeError(f'{objective}: {fit.message}')
        w = np.maximum(fit.x, 0)
        risk, extra, limits = risk_rows(coefficients, profile, annual, covariance, w, cuts=True)
        if not extra:
            assert (1 + terminal @ w > 0).all()
            gradient = mean if objective == 'mean' else -loss(w)[1]
            certificate = linprog(-gradient, A_ub=rows, b_ub=bounds, bounds=(0, None), method='highs')
            assert certificate.success
            gap = max(0., float(gradient @ (certificate.x - w)))
            assert gap <= 1e-6 and np.max(rows @ w - bounds) <= 1e-7
            return w, {'cut_rounds': iteration, 'cuts': len(rows) - n - 1, 'objective_gap': gap,
                       'max_design_risk_residual': float(risk.max())}
        rows = np.vstack([rows, *extra])
        bounds = np.r_[bounds, limits]
    raise RuntimeError('Path risk cutting planes did not converge in 100 rounds')


def scale_to_limits(direction, coefficients, profile, annual, covariance):
    """Largest feasible point on the precomputed Kelly/Markowitz ray."""
    change = coefficients @ direction
    annual_change = (1 - profile['annual_loss_limit']) * change[:, annual[:-1]] - change[:, annual[1:]]
    draw_change = ((1 - profile['drawdown_limit']) * np.maximum.accumulate(change, axis=1) - change).max(axis=1)
    annual_tail = max(tail_average(column, profile['var_confidence']) for column in annual_change.T)
    draw_tail = tail_average(draw_change, 1 - profile['drawdown_breach_budget'])
    vol = float(np.sqrt(max(0, direction @ covariance @ direction)))
    ratios = [1.]
    for coefficient, bound in ((annual_tail, profile['annual_loss_limit']), (draw_tail, profile['drawdown_limit']),
                               (vol, profile['annual_volatility_limit'])):
        if coefficient > 0:
            ratios.append(bound / coefficient)
    return float(min(ratios)) * direction


def verify_identities():
    from fractions import Fraction
    price = np.array([[[1.5, 1.1]], [[.8, .98]]])
    coefficients = gradients(price, 0)
    profile = dict(var_confidence=.99, annual_loss_limit=.10, drawdown_limit=.10,
                   drawdown_breach_budget=.05, annual_volatility_limit=1.)
    covariance = np.zeros((2, 2))
    annual = [0, 2]
    ray = scale_to_limits(np.array([1., 0.]), coefficients, profile, annual, covariance)
    joint, diagnostics = solve_path(coefficients, profile, annual, covariance, fee=0, name_limit=1,
                                    equity_limit=1, objective='log')
    np.testing.assert_allclose(ray, [.5, 0], atol=1e-8)
    np.testing.assert_allclose(joint, [4 / 9, 5 / 9], atol=1e-7)
    log_ray = np.log(1 + coefficients[:, -1] @ ray).mean()
    log_joint = np.log(1 + coefficients[:, -1] @ joint).mean()
    assert log_joint > log_ray

    x = (1 - np.sqrt(.9)) / .1
    first_market_returns = np.array([.3, -.1])
    second = np.array([.3, -.1, .3, -.1])
    first = np.repeat(1 + x * first_market_returns, 2)
    fixed = first * (1 + x * second)
    adaptive = first * (1 + np.repeat([1., x], 2) * second)
    for end in (fixed, adaptive):
        paths = np.column_stack([np.ones(4), first, end])
        draw = (1 - paths / np.maximum.accumulate(paths, axis=1)).max()
        np.testing.assert_allclose([draw, empirical_var(1 - end, .99)], [.1, .1], atol=1e-12)
    assert np.log(adaptive).mean() > np.log(fixed).mean()
    nonconvex_var = [float(empirical_var(np.repeat([-.05, .3, 0], [984, 8, 8]), .99)),
                     float(empirical_var(np.repeat([-.05, .15], [984, 16]), .99))]
    assert nonconvex_var[0] <= 0 < nonconvex_var[1]
    return {'same_limits_log_ray': float(log_ray), 'same_limits_log_joint': float(log_joint),
            'same_limits_joint_weight_exact': [str(Fraction(4, 9)), str(Fraction(5, 9))],
            'two_step_fixed_ce_return': float(np.exp(np.log(fixed).mean()) - 1),
            'two_step_adaptive_ce_return': float(np.exp(np.log(adaptive).mean()) - 1),
            'nonconvex_var_asset_and_mixture': nonconvex_var, 'numerical_certificate': diagnostics}


def fit_weights(coef, covariance, annual, protocol):
    fee = protocol['fee_bps_per_trade_side'] / 10000
    n = coef.shape[-1]
    equity_limit, name_limit = protocol['max_equity_fraction'], protocol['max_name_fraction']
    baseline = {}
    probabilities = np.full(len(coef), 1 / len(coef))
    for method in ('kelly', 'markowitz', 'equal', 'cash'):
        fit = solve_allocation(method, coef[:, -1] + fee, probabilities, fee_rate=fee,
                               max_weight=name_limit, max_risky_weight=equity_limit,
                               gamma=protocol['markowitz_gamma'])
        if not fit.success:
            raise RuntimeError(f'{method}: {fit.message}')
        baseline[method] = fit.weights
    models = {}
    for profile_name, profile in protocol['profiles'].items():
        weights = dict(baseline)
        for base in ('kelly', 'markowitz'):
            weights['scaled_' + base] = scale_to_limits(baseline[base], coef, profile, annual, covariance)
        diagnostics = {}
        for objective in ('log', 'mean'):
            method = 'path_' + objective
            weights[method], diagnostics[method] = solve_path(coef, profile, annual, covariance, fee=fee,
                                                              name_limit=name_limit, equity_limit=equity_limit,
                                                              objective=objective)
        for name in ('scaled_kelly', 'scaled_markowitz', 'path_log', 'path_mean'):
            assert risk_rows(coef, profile, annual, covariance, weights[name], cuts=False).max() <= EPS
        path_log = np.log(1 + coef[:, -1] @ weights['path_log']).mean()
        ray_log = np.log(1 + coef[:, -1] @ weights['scaled_kelly']).mean()
        assert path_log >= ray_log - 1e-7
        models[profile_name] = (weights, diagnostics, float(path_log - ray_log))
    return models


def evaluate_draws(context, protocol, fitted, horizon, selection_seed, evaluation_seed):
    block = protocol['block_sessions']
    fee = protocol['fee_bps_per_trade_side'] / 10000
    size = protocol['evaluation_paths']
    annual = np.r_[0, np.arange(1, horizon // protocol['sessions_per_year'] + 1) * protocol['sessions_per_year'] + 1]
    factors, ids = make_factors(context, horizon, block, size, evaluation_seed)
    outputs = {}
    for (years, profile, method), weights in fitted.items():
        last = years * protocol['sessions_per_year'] + 2
        nav = np.empty((size, last))
        nav[:, 0] = 1.
        nav[:, 1] = 1 - fee * weights.sum()
        nav[:, 2:] = factors[:, :last - 2] @ weights + (1 - (1 + fee) * weights.sum())
        assert nav.min() > 0
        terminal = nav[:, -1]
        drawdown = (1 - nav / np.maximum.accumulate(nav, axis=1)).max(axis=1)
        yearly_loss = 1 - nav[:, annual[1:years + 1]] / nav[:, annual[:years]]
        outputs[years, profile, method] = (terminal, drawdown, yearly_loss)
    return outputs, {'selection_seed': selection_seed, 'evaluation_seed': evaluation_seed,
                     'evaluation_draws_sha256': hashlib.sha256(ids.tobytes()).hexdigest()}


def report_case(outputs, models, covariance, protocol, origin, years, profile_name):
    rules = protocol['profiles'][profile_name]
    weights, certificates, improvement = models
    alpha, loss_limit = rules['var_confidence'], rules['annual_loss_limit']
    draw_limit, draw_budget = rules['drawdown_limit'], rules['drawdown_breach_budget']
    baseline = np.log(outputs[years, profile_name, 'scaled_kelly'][0]) / years
    rng = np.random.default_rng(protocol['paired_bootstrap_seed'])
    bootstrap = rng.integers(0, len(baseline), size=(protocol['paired_bootstrap_repeats'], len(baseline)))
    rows = []
    for name in protocol['methods']:
        terminal, drawdown, annual_loss = outputs[years, profile_name, name]
        log_annual = np.log(terminal) / years
        risk = [empirical_var(loss, alpha) for loss in annual_loss.T]
        upper = [quantile_bounds(loss, alpha, .95).upper_one_sided for loss in annual_loss.T]
        draw_breaches = int(np.count_nonzero(drawdown > draw_limit + EPS))
        n = len(drawdown)
        draw_upper = float(beta.ppf(.95, draw_breaches + 1, n - draw_breaches)) if draw_breaches < n else 1.
        volatility = float(np.sqrt(weights[name] @ covariance @ weights[name]))
        paired = log_annual - baseline
        interval = np.expm1(np.quantile(paired[bootstrap].mean(axis=1), [.025, .975]))
        rows.append({
            'origin': origin, 'years': years, 'profile': profile_name, 'method': name,
            'geometric_annual_growth': float(np.expm1(log_annual.mean())),
            'mean_terminal_return': float(terminal.mean() - 1),
            'max_annual_var': max(risk), 'max_annual_var_upper95': max(upper),
            'max_annual_es': max(expected_shortfall(loss, alpha) for loss in annual_loss.T),
            'drawdown_q95': empirical_var(drawdown, .95), 'drawdown_breach_rate': draw_breaches / n,
            'drawdown_breach_upper95': draw_upper, 'annualized_volatility': volatility,
            'passes_profile': bool(max(upper) <= loss_limit + EPS and draw_upper <= draw_budget
                                   and volatility <= rules['annual_volatility_limit'] + EPS),
            'relative_growth_vs_scaled_kelly': float(np.expm1(paired.mean())),
            'paired_interval_low': float(interval[0]), 'paired_interval_high': float(interval[1]),
            'equity_fraction_pre_fee': float(weights[name].sum()),
            'optimization_loss_gap': certificates.get(name, {}).get('objective_gap'),
            'design_log_gain_joint_over_ray': improvement if name == 'path_log' else None,
        })
    return rows


def run(protocol):
    dataset = []
    briefs, weights_out, receipts = [], [], []
    session_count = protocol['sessions_per_year']
    max_horizon = max(protocol['horizons_years']) * session_count
    fee = protocol['fee_bps_per_trade_side'] / 10000
    for origin_index, origin in enumerate(protocol['origins']):
        context, inputs = origin_inputs(origin)
        selection_seed = protocol['selection_seed'] + origin_index
        eval_seed = protocol['evaluation_seed'] + origin_index
        covariance = 12 * np.cov(context['realization_law'], rowvar=False, ddof=0)
        paths, selection = make_factors(context, max_horizon, protocol['block_sessions'],
                                        protocol['selection_paths'], selection_seed)
        design = gradients(paths, fee)
        del paths
        fits, evaluation_weights = {}, {}
        for years in protocol['horizons_years']:
            annual = np.r_[0, np.arange(1, years + 1) * session_count + 1]
            fit = fit_weights(design[:, :annual[-1] + 1], covariance, annual, protocol)
            fits[years] = fit
            for profile, (weights, certificates, improvement) in fit.items():
                briefs.append({'origin': origin, 'years': years, 'profile': profile, 'optimization': certificates,
                               'log_gain_over_scaled_kelly_on_design': improvement})
                for method, vector in weights.items():
                    evaluation_weights[years, profile, method] = vector
                    weights_out.extend((origin, years, profile, method, key, value)
                                       for key, value in zip(context['keys'], vector))
        del design
        evaluation, seeds = evaluate_draws(context, protocol, evaluation_weights, max_horizon, selection_seed, eval_seed)
        receipts.append({'origin': origin, 'inputs': inputs, **seeds,
                         'selection_draws_sha256': hashlib.sha256(selection.tobytes()).hexdigest()})
        for years, profiles in fits.items():
            for profile, methods in profiles.items():
                dataset.extend(report_case(evaluation, methods, covariance, protocol, origin, years, profile))
        print(origin, len(dataset), flush=True)
    return pd.DataFrame(dataset), pd.DataFrame(weights_out, columns=['origin', 'years', 'profile', 'method',
                                                                     'security_id', 'weight']), briefs, receipts


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--analytic-only', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    protocol_path = OUT / 'protocol.json'
    protocol = json.loads(protocol_path.read_text(encoding='utf8'))
    with threadpool_limits(limits=1, user_api='blas'):
        analytic = verify_identities()
        if args.analytic_only:
            print(analytic)
            return
        metrics, weights, diagnostics, receipts = run(protocol)

    artifacts = {'summary.csv': metrics.to_csv(index=False, lineterminator='\n', float_format='%.12g'),
                 'weights.csv': weights.to_csv(index=False, lineterminator='\n', float_format='%.12g'),
                 'result.json': json.dumps({'protocol': file_info(protocol_path), 'code': file_info(Path(__file__)),
                                            'analytical_tests': analytic, 'solutions': diagnostics,
                                            'origins': receipts}, ensure_ascii=False, indent=2) + '\n'}
    for name, text in artifacts.items():
        path = OUT / name
        if args.check:
            assert path.read_bytes() == text.encode(), name
        else:
            path.write_bytes(text.encode())


if __name__ == '__main__':
    main()
