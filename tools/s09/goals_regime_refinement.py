"""Refine the design grid below 25%, preserving the original VaR experiment."""

from argparse import ArgumentParser
from itertools import product
from pathlib import Path

import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import goals_execution_inputs, goals_regime_var as base
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = base.OUT / 'refinement'
PROTOCOL = OUT / 'protocol.json'


def write(name, value):
    path = OUT / f'{name}.csv'
    value.to_csv(path, index=False, float_format='%.12g', lineterminator='\n')
    return file_info(path)


def design(rule, config, context, targets, shy, execution, receipts):
    rows, digests = [], {}
    for law in rule['laws']:
        prices, digests[law] = base.model_paths(context, law, shy, rule['design'])
        print(f'refinement design {law}', flush=True)
        for fund, equity, mode in product(rule['treasury_weights'], rule['equity_multipliers'], base.MODES):
            weights = base.build_weights(targets['hybrid'], equity, fund, config)
            stats = base.run_case(prices, weights, 'adaptive', rule['design_profile'], config, rule, mode, execution)
            rows.append(dict(law=law, execution=mode, fund_weight=fund, equity_multiplier=equity, **stats))
    selected = base.choose_design(rows, rule)
    artifact = write('design_candidates', pd.DataFrame(rows))
    save_json(OUT / 'frozen_choice.json', {'inputs': receipts, 'design_seed': rule['design']['seed'],
                                          'sample_digests': digests, 'candidates': artifact,
                                          'selected': {str(fund): value for fund, value in selected.items()}})


def evaluate(rule, config, context, targets, shy, execution, receipts):
    choice_path = OUT / 'frozen_choice.json'
    frozen = load_json(choice_path)
    assert frozen['inputs'] == receipts and frozen['design_seed'] != rule['evaluation']['seed']
    candidates = pd.read_csv(OUT / 'design_candidates.csv')
    selected = base.choose_design(candidates, rule)
    assert frozen['selected'] == {str(fund): value for fund, value in selected.items()}
    rows, digests = [], {}
    for law in rule['laws']:
        prices, digests[law] = base.model_paths(context, law, shy, rule['evaluation'])
        assert digests[law] != frozen['sample_digests'][law]
        print(f'refinement evaluation {law}', flush=True)
        for mode, profile, (fund, equity) in product(base.MODES, rule['profiles'], selected.items()):
            weights = base.build_weights(targets['hybrid'], equity, fund, config)
            stats = base.run_case(prices, weights, 'adaptive', profile, config, rule, mode, execution)
            rows.append(dict(law=law, execution=mode, profile=profile, fund_weight=fund,
                             equity_multiplier=equity, equity_weight=weights[:-1].sum(), **stats))
    history, daily, checks = base.observed_run({**rule, 'profiles': config['profiles']},
                                               config, targets, selected, context['keys'],
                                               goals_execution_inputs)
    history = history.loc[history.profile.isin(rule['profiles']) & history.method.str.startswith('guard')]
    daily = daily.loc[daily.profile.isin(rule['profiles']) & daily.method.str.startswith('guard')]
    results = pd.DataFrame(rows)
    results['paired_risk_and_payout_limits'] = (
        results.var99_upper_usd.le(rule['maximum_var_usd'])
        & results.late_probability_upper.le(rule['maximum_late_probability']))
    outputs = [file_info(choice_path), frozen['candidates'], write('scenario_comparison', results),
               write('historical_summary', history), write('historical_daily', daily)]
    save_json(OUT / 'result.json', {'selection': frozen['selected'], 'inputs': receipts, 'outputs': outputs,
                                   'evaluation_draw_digests': digests, 'observed_verification': checks})


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('design', 'evaluate', 'check'))
    args = parser.parse_args()
    main_rule, config = base.configuration()
    rule = {**main_rule, **load_json(PROTOCOL)}
    if args.stage == 'check':
        result = load_json(OUT / 'result.json')
        for item in (*result['inputs'], *result['outputs']):
            assert file_info(ROOT / item['path']) == item, item['path']
        selected = base.choose_design(pd.read_csv(OUT / 'design_candidates.csv'), rule)
        assert {str(key): value for key, value in selected.items()} == result['selection']
        print('PASS refined design and artifacts')
        return
    with threadpool_limits(limits=1):
        context, targets, shy, execution, receipts, _ = base.setup(main_rule, config)
        receipts.extend([file_info(PROTOCOL), file_info(Path(__file__))])
        # The code and first design table are referenced as scope provenance, not as a model input.
        receipts.append(file_info(base.OUT / 'design_candidates.csv'))
        function = design if args.stage == 'design' else evaluate
        function(rule, config, context, targets, shy, execution, receipts)


if __name__ == '__main__':
    main()
