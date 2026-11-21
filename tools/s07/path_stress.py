"""Expose frozen allocations and feedback to an unmodeled common equity gap."""

from argparse import ArgumentParser
import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s07.allocation import solve_allocation
from tools.s07.path_allocation import OUT
from tools.s07.path_feedback import guard_constants, simulate, stats
from tools.s08.simulation import make_factors, origin_inputs
from tools.stage_close.s03 import file_info


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    paths = [OUT / name for name in ('protocol.json', 'stress_protocol.json', 'weights.csv', 'feedback_result.json')]
    base, spec = [json.loads(path.read_text(encoding='utf8')) for path in paths[:2]]
    frozen = pd.read_csv(paths[2])
    feedback = json.loads(paths[3].read_text(encoding='utf8'))['results']
    profile = base['profiles'][spec['profile']]
    fee = base['fee_bps_per_trade_side'] / 10000
    results = []
    origins = []
    with threadpool_limits(limits=1, user_api='blas'):
        for index, origin in enumerate(base['origins']):
            context, receipts = origin_inputs(origin)
            origins.append({'origin': origin, 'inputs': receipts})
            factors, _ = make_factors(context, base['sessions_per_year'], base['block_sessions'],
                                      spec['paths'], spec['evaluation_seed'] + index)
            selected = np.random.default_rng(spec['shock_seed'] + index).choice(
                len(factors), round(len(factors) * spec['shock_fraction_of_paths']), replace=False)
            weights = frozen[(frozen.origin.eq(origin)) & (frozen.years.eq(1)) & frozen.profile.eq(spec['profile'])]
            law = context['realization_law']
            allocation = solve_allocation('kelly', law, np.full(len(law), 1 / len(law)), fee_rate=fee,
                                          max_weight=base['max_name_fraction'], max_risky_weight=base['max_equity_fraction'])
            assert allocation.success and allocation.weights.sum() > 0
            basket = allocation.weights / allocation.weights.sum()
            support = guard_constants(context['history'], law, basket, base['block_sessions'], profile['drawdown_limit'])
            vol = np.std(law @ basket) * np.sqrt(12)
            support['volatility_ceiling'] = min(1., profile['annual_volatility_limit'] / vol)
            chosen = next(row for row in feedback if row['origin'] == origin)['fixed_fraction_selected']
            for label in ('same_law', 'common_gap'):
                if label == 'common_gap':
                    factors[selected, spec['shock_session'] - 1:] *= 1 + spec['common_equity_price_shock']
                outcomes = {}
                for method in ('scaled_kelly', 'path_log', 'path_mean'):
                    weight = weights.loc[weights.method.eq(method)].set_index('security_id').loc[list(context['keys']), 'weight'].to_numpy()
                    nav = np.column_stack([np.ones(len(factors)), np.full(len(factors), 1 - fee * weight.sum()),
                                           factors @ weight + (1 - (1 + fee) * weight.sum())])
                    outcomes[method] = {'terminal': nav[:, -1],
                                        'drawdown': (1 - nav / np.maximum.accumulate(nav, axis=1)).max(axis=1)}
                outcomes['constant_monthly'] = simulate(factors, basket, support, profile, base, fraction=chosen)
                outcomes['feedback'] = simulate(factors, basket, support, profile, base)
                results.extend({'origin': origin, 'market_case': label, 'method': method, **stats(result, profile)}
                               for method, result in outcomes.items())
            print(origin, flush=True)
    body = json.dumps({'files': [file_info(path) for path in (*paths, Path(__file__))],
                       'origins': origins, 'results': results}, indent=2) + '\n'
    output = OUT / 'stress_result.json'
    if args.check:
        assert output.read_bytes() == body.encode()
    else:
        output.write_bytes(body.encode())


if __name__ == '__main__':
    main()
