"""Replay the six goal policies and select two defensive allocations before 2020."""

from argparse import ArgumentParser
import hashlib
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import beta
from threadpoolctl import threadpool_limits

from tools.s08.risk import empirical_var, expected_shortfall, quantile_bounds
from tools.s09 import goal_history, goals_policy
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/goal_based_portfolio/regime_var'
PROTOCOL = OUT / 'protocol.json'
SHY = OUT / 'shy_nav_pre2020.csv'
MODES = ('archive_restricted', 'quote_only')


def risk_stats(outcome, rule):
    losses = outcome['wealth_loss']
    n = len(losses)
    late = int(np.count_nonzero(outcome['any_late']))
    return {
        'paths': n, 'var95_usd': empirical_var(losses, .95), 'var99_usd': empirical_var(losses, .99),
        'es99_usd': expected_shortfall(losses, .99),
        'var99_upper_usd': quantile_bounds(losses, rule['risk_level'], rule['confidence']).upper_one_sided,
        'late_probability': late / n,
        'late_probability_upper': float(beta.ppf(rule['confidence'], late + 1, n - late)) if late < n else 1.,
        'mean_paid_on_time_usd': outcome['paid_on_time'].mean(),
        'mean_shortfall_usd': outcome['shortfall'].mean(),
        'shortfall_probability': np.mean(outcome['shortfall'] > 1e-7),
        'mean_terminal_net_usd': outcome['terminal_net'].mean(),
        'mean_fees_usd': outcome['fees'].mean(),
        'mean_turnover_usd': outcome['turnover'].mean(),
        'mean_unit_drawdown': outcome['max_drawdown'].mean(),
    }


def run_case(prices, weights, reserve, profile, config, rule, mode, execution):
    payments = goals_policy.payment_schedule(profile, config)
    market = execution if mode == 'archive_restricted' else {'sale_pay_day': execution['sale_pay_day']}
    outcome = goals_policy.replay(prices, weights, reserve, payments, config, **market)
    np.testing.assert_allclose(outcome['paid'] + outcome['arrears'], payments.sum(), atol=1e-7, rtol=0)
    return risk_stats(outcome, rule)


def build_weights(direction, equity, fund, config):
    max_equity = max(0., config['max_risky_weight'] - fund)
    base = direction * equity
    if base.sum() > max_equity:
        base *= max_equity / base.sum()
    return np.r_[base, fund]


def with_shy(prices, metadata, context, shy):
    dates = pd.DatetimeIndex(context['market_dates'])
    starts = np.asarray(metadata['market_starts'], dtype=int)
    row_positions = starts[:, None] + np.arange(prices.shape[1])
    assert (row_positions < len(dates)).all()
    indexed = shy.reindex(dates).to_numpy()
    values = indexed[row_positions]
    assert np.isfinite(values).all() and (values > 0).all()
    levels = values / values[:, :1]
    return np.concatenate([prices, levels[:, :, None]], axis=2)


def choose_design(rows, rule):
    chosen = {}
    for fund, cases in pd.DataFrame(rows).groupby('fund_weight', sort=True):
        feasible = []
        for exposure, group in cases.groupby('equity_multiplier', sort=True):
            assert len(group) == len(rule['laws']) * len(MODES)
            if (group.var99_upper_usd.le(rule['maximum_var_usd']).all()
                    and group.late_probability_upper.le(rule['maximum_late_probability']).all()):
                long_loss = group.loc[group.law.eq('long'), 'mean_shortfall_usd'].max()
                feasible.append((float(long_loss), float(exposure)))
        if feasible:
            chosen[float(fund)] = min(feasible)[1]
    return chosen


def observed_run(rule, config, targets, selected, ids, execution_module):
    path, receipt = goal_history.load_history()
    assert tuple(ids) == path.names and str(path.dates[0].date()) == rule['origin']
    computed = goals_policy.allocate(path.origin_history, config)
    for name in targets:
        np.testing.assert_allclose(computed[name], targets[name], atol=1e-11, rtol=0)

    fund = execution_module.fund_history(path)
    assets = {key: np.column_stack([getattr(path, key), getattr(fund, key)]) for key in
              ('prices', 'tradable', 'splits', 'dividends', 'dividend_pay_day')}
    prices = assets.pop('prices')
    assets.update(sale_pay_day=path.sale_pay_day, trace=True)
    policies = [(method, reserve, np.r_[weights, 0.]) for method, weights in targets.items()
                for reserve in config['reserves']]
    policies += [(f'guard_shy_{fund_weight:.2f}', 'adaptive',
                  build_weights(targets['hybrid'], equity, fund_weight, config))
                 for fund_weight, equity in selected.items()]
    summary, daily = [], []
    for profile, (method, reserve, weights) in product(rule['profiles'], policies):
        payments = goals_policy.payment_schedule(profile, config)
        result = goals_policy.replay(prices, weights, reserve, payments, config, **assets)
        trace = result['trace']
        summary.append({'profile': profile, 'method': method, 'reserve': reserve,
                        'equity_weight': weights[:-1].sum(), 'shy_weight': weights[-1],
                        **{key: result[key].item() for key in (
                            'terminal_net', 'wealth_loss', 'shortfall', 'paid', 'paid_on_time', 'arrears',
                            'late_count', 'fees', 'turnover', 'max_drawdown')}})
        daily.append(pd.DataFrame({'profile': profile, 'method': method, 'reserve': reserve,
                                   'date': path.dates, **trace}))
        if profile == rule['design_profile'] and method.startswith('guard'):
            cut = 42
            altered = prices.copy()
            altered[cut:] *= 0.80
            changed_status = assets['tradable'].copy()
            changed_status[cut:] = False
            shifted = goals_policy.replay(altered, weights, reserve, payments, config,
                                          **{**assets, 'tradable': changed_status})['trace']
            for key, values in trace.items():
                np.testing.assert_array_equal(values[:cut], shifted[key][:cut])

    original = pd.read_csv(goal_history.OUT / 'historical_summary.csv')
    historical = pd.DataFrame(summary)
    check = original.merge(historical, on=['profile', 'method', 'reserve'])
    assert len(check) == 18
    for key in ('terminal_net', 'wealth_loss', 'shortfall', 'paid_on_time', 'fees'):
        np.testing.assert_allclose(check[key + '_x'], check[key + '_y'], atol=1e-6, rtol=0)
    return historical, pd.concat(daily), {'history_inputs': receipt['inputs'], 'fund': fund.receipt,
                                         'matched_original_rows': len(check), 'prefix_change_session': 42}


def array_digest(array):
    return hashlib.sha256(np.ascontiguousarray(array).tobytes()).hexdigest()


def configuration():
    rule = load_json(PROTOCOL)
    config = load_json((OUT / rule['base_policy']).resolve())
    return rule, config


def write_table(name, value):
    path = OUT / f'{name}.csv'
    value.to_csv(path, index=False, float_format='%.12g', lineterminator='\n')
    return file_info(path)


def setup(rule, config):
    from tools.s09 import goals_archive_execution, goals_execution_inputs, goals_regime_paths

    context, source_receipts = goals_regime_paths.load_regime_inputs()
    assert context['origin'] == rule['origin'] and max(context['market_dates']) == rule['origin']
    receipts = [*source_receipts, *(file_info(path) for path in (
        PROTOCOL, (OUT / rule['base_policy']).resolve(), SHY, OUT / 'shy_nav_receipt.json',
        Path(__file__), Path(goals_policy.__file__), Path(goals_execution_inputs.__file__)))]
    shy = pd.read_csv(SHY, parse_dates=['date']).set_index('date', verify_integrity=True).nav_total_return_index
    assert str(shy.index[-1].date()) == rule['origin']
    targets = goals_policy.allocate(context['history'], config)
    execution, calendar_receipt = goals_archive_execution.scenario_execution(context['keys'], config)
    receipts.extend(calendar_receipt['inputs'])
    return context, targets, shy, execution, receipts, calendar_receipt


def model_paths(context, law, shy, run):
    from tools.s09.goals_regime_paths import draw_regime_paths

    prices, meta = draw_regime_paths(context, 'all' if law == 'long' else law,
                                    run['paths'], run['seed'], first_source_close=str(shy.index[0].date()))
    fingerprint = {key: array_digest(meta[key]) for key in ('market_starts', 'residual_starts')}
    return with_shy(prices, meta, context, shy), fingerprint


def design(rule, config, context, targets, shy, execution, receipts):
    rows, samples = [], {}
    for law in rule['laws']:
        prices, samples[law] = model_paths(context, law, shy, rule['design'])
        print(f'design {law}', flush=True)
        for fund, equity, mode in product(rule['treasury_weights'], rule['equity_multipliers'], MODES):
            weights = build_weights(targets['hybrid'], equity, fund, config)
            stats = run_case(prices, weights, 'adaptive', rule['design_profile'], config, rule, mode, execution)
            rows.append(dict(law=law, execution=mode, fund_weight=fund, equity_multiplier=equity, **stats))
    candidates = write_table('design_candidates', pd.DataFrame(rows))
    selected = choose_design(rows, rule)
    save_json(OUT / 'frozen_choice.json', {
        'origin': rule['origin'], 'rule': file_info(PROTOCOL), 'inputs': receipts,
        'design_only': True, 'seed': rule['design']['seed'], 'sample_digests': samples,
        'selected': {str(fund): multiplier for fund, multiplier in selected.items()},
        'candidate_table': candidates, 'unavailable_fund_arms': sorted(set(rule['treasury_weights']) - set(selected)),
    })


def evaluate(rule, config, context, targets, shy, execution, receipts, calendar_receipt):
    from tools.s09 import goals_execution_inputs
    from tools.s09.goals_regime_paths import source_summary

    choice_path = OUT / 'frozen_choice.json'
    choice = load_json(choice_path)
    assert choice['inputs'] == receipts and choice['design_only'] and choice['seed'] != rule['evaluation']['seed']
    selected = {float(fund): float(exposure) for fund, exposure in choice['selected'].items()}
    saved = pd.read_csv(OUT / 'design_candidates.csv')
    assert choose_design(saved, rule) == selected
    policies = [(name, reserve, np.r_[weights, 0.], 1.) for name, weights in targets.items()
                for reserve in config['reserves']]
    policies.extend((f'guard_shy_{fund:.2f}', 'adaptive', build_weights(targets['hybrid'], equity, fund, config),
                     equity) for fund, equity in selected.items())
    rows, fingerprints = [], {}
    for law in rule['laws']:
        prices, fingerprints[law] = model_paths(context, law, shy, rule['evaluation'])
        assert fingerprints[law] != choice['sample_digests'][law]
        print(f'evaluation {law}', flush=True)
        for mode, profile, (method, reserve, weights, multiplier) in product(MODES, rule['profiles'], policies):
            if mode == 'quote_only' and profile != rule['design_profile']:
                continue
            stats = run_case(prices, weights, reserve, profile, config, rule, mode, execution)
            rows.append(dict(law=law, execution=mode, profile=profile, method=method, reserve=reserve,
                             equity_weight=weights[:-1].sum(), shy_weight=weights[-1],
                             equity_multiplier=multiplier, **stats))
    results = pd.DataFrame(rows)
    results['paired_risk_and_payout_limits'] = (
        results.var99_upper_usd.le(rule['maximum_var_usd'])
        & results.late_probability_upper.le(rule['maximum_late_probability']))
    none = results.loc[results.profile.eq('none') & ~results.method.str.startswith('guard')]
    fixed, adaptive = (none.loc[none.reserve.eq(reserve)].sort_values(['law', 'method'])
                       for reserve in config['reserves'])
    np.testing.assert_array_equal(fixed.var99_usd.to_numpy(), adaptive.var99_usd.to_numpy())
    # Realized 2020 inputs are first admitted here, after freezing the allocation and evaluation.
    historical, daily, verification = observed_run(rule, config, targets, selected,
                                                    context['keys'], goals_execution_inputs)
    matched = historical.merge(results, on=['profile', 'method', 'reserve'], validate='one_to_many')
    matched = matched.loc[matched.execution.eq('archive_restricted'),
                          ['profile', 'method', 'reserve', 'law', 'wealth_loss', 'var99_usd', 'var99_upper_usd']].copy()
    matched['exceeds_var99'] = matched.wealth_loss > matched.var99_usd
    outputs = [file_info(choice_path), choice['candidate_table'], write_table('scenario_comparison', results),
               write_table('historical_summary', historical), write_table('historical_daily', daily),
               write_table('historical_vs_var', matched)]
    save_json(OUT / 'result.json', {
        'protocol': rule['id'], 'selection': choice['selected'], 'knowledge_cutoff': rule['origin'],
        'evaluation_draw_digests': fingerprints, 'securities': list(context['keys']),
        'source_windows': source_summary(context, str(shy.index[0].date())),
        'execution_evidence': calendar_receipt, 'observed_verification': verification,
        'inputs': receipts, 'outputs': outputs, 'comparison_rows': len(results),
    })


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('design', 'evaluate', 'check'))
    args = parser.parse_args()
    rule, config = configuration()
    if args.stage == 'check':
        manifest = load_json(OUT / 'result.json')
        for item in (*manifest['inputs'], *manifest['outputs']):
            assert file_info(ROOT / item['path']) == item, item['path']
        rows = pd.read_csv(OUT / 'design_candidates.csv')
        assert {str(key): value for key, value in choose_design(rows, rule).items()} == manifest['selection']
        print('PASS: frozen risk rules, selection, data and outputs')
    else:
        with threadpool_limits(limits=1):
            context, targets, shy, execution, receipts, calendar_receipt = setup(rule, config)
            if args.stage == 'design':
                design(rule, config, context, targets, shy, execution, receipts)
            else:
                evaluate(rule, config, context, targets, shy, execution, receipts, calendar_receipt)


if __name__ == '__main__':
    main()
