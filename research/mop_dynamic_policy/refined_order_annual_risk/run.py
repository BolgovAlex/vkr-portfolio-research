"""Compare the two order grids on the three locked annual M04 price paths."""

import argparse
from decimal import Context, Decimal, localcontext
from fractions import Fraction
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.annual_replay import run as annual
from research.mop_dynamic_policy.annual_replay.execution_stress.run import verify_baseline
from research.mop_dynamic_policy.order_policy import policy
from research.mop_dynamic_policy.refined_order_grid import run as refined_grid
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
BASELINE = annual.HERE / 'result.json'
VARIANT = annual.PRICE_VARIANT
MARKET_WEIGHTS = {'0': '1/9', '1': '4/9', '2': '4/9'}


def indicator_bounds(book, threshold):
    if book['status'] != 'complete':
        return 0, 1
    known = int(Fraction(book['terminal_loss_usd']) > threshold)
    return known, known


def paired_outcomes(coarse, refined, weights):
    by_path, support = {}, {'both_complete': Fraction(0), 'coarse_only': Fraction(0),
                            'refined_only': Fraction(0), 'neither_complete': Fraction(0)}
    for path, weight in weights.items():
        left, right = coarse[path][VARIANT], refined[path][VARIANT]
        eligible = left['status'] == 'complete', right['status'] == 'complete'
        support[{(True, True): 'both_complete', (True, False): 'coarse_only', (False, True): 'refined_only',
                 (False, False): 'neither_complete'}[eligible]] += weight
        first, second = left['terminal_loss_usd'], right['terminal_loss_usd']
        first_drawdown = left['accounting']['maximum_drawdown'] if eligible[0] else None
        second_drawdown = right['accounting']['maximum_drawdown'] if eligible[1] else None
        with localcontext(Context(prec=60)):
            drawdown_change = (str(Decimal(second_drawdown) - Decimal(first_drawdown))
                               if first_drawdown is not None and second_drawdown is not None else None)
            by_path[path] = {
                'weight': str(weight),
                'terminal_loss_usd': {'coarse': first, 'refined': second,
                                      'refined_minus_coarse': str(Fraction(second) - Fraction(first)) if all(eligible) else None},
                'annual_maximum_drawdown': {'coarse': first_drawdown, 'refined': second_drawdown,
                                            'refined_minus_coarse': drawdown_change},
                'status': {'coarse': left['status'], 'refined': right['status']},
            }
    bounds = {}
    for threshold in annual.THRESHOLDS:
        lower = upper = Fraction(0)
        for path, weight in weights.items():
            a, b = indicator_bounds(coarse[path][VARIANT], threshold)
            c, d = indicator_bounds(refined[path][VARIANT], threshold)
            lower += (c - b) * weight
            upper += (d - a) * weight
        bounds[str(threshold)] = {'lower': str(lower), 'upper': str(upper)}
    return {'by_path': by_path, 'support_mass': {key: str(value) for key, value in support.items()},
            'exceedance_probability_refined_minus_coarse': bounds}


def calculate():
    original = verify_baseline(BASELINE)
    runtime = {'python': python_version(), **{name: version(name) for name in original['runtime'] if name != 'python'}}
    if runtime != original['runtime']:
        raise ValueError('Среда отличается от зафиксированного годового повтора')
    plan = load_json(annual.m04.STUDY / 'protocol.json')
    calibration_path = annual.m04.locked(annual.m04.MARKET / 'calibration.json', plan['calibration_sha256'])
    calibration = load_json(calibration_path)
    weights = {str(row['id']): Fraction(row['weight']) for row in calibration['regimes']}
    weight_strings = {key: str(value) for key, value in weights.items()}
    if not weight_strings == original['market_weights'] == plan['market_weights'] == MARKET_WEIGHTS:
        raise ValueError('Изменились массы трех путей М04')
    _, _, settings, rule, _, _, tape, windows, rights, _, benchmark, _, dates, _ = annual.m04.load_study(plan)
    study = annual.nominal.study_scenarios()
    if (len(study) != 12 or list(study) != list(tape[2])
            or any(set(row[0]) - set(tape[2][day].security_id) for day, row in study.items())):
        raise ValueError('Изменились принятые сигналы или составы годового повтора')
    calendar = {'origin': str(dates[0]), 'terminal': str(dates[-1]), 'marks': len(dates), 'transitions': len(dates) - 1}
    if (calendar != original['calendar'] or len(dates) != 253 or dates[-1] != annual.END
            or any(len(row['levels']) != len(dates) for row in calibration['regimes'])):
        raise ValueError('Изменился горизонт годового повтора')
    args = study, tape, settings, windows, benchmark, rule, calibration, (VARIANT,)
    recorded = original['price_objective_10bp']
    with threadpool_limits(limits=1), rights.adapt(), annual.use_economic_units(rights.locked_ids):
        coarse, _, coarse_transforms = annual.conditional_books(*args)
        coarse_tails = annual.tails(coarse, weights)[VARIANT]
        if (annual.encoded(coarse) != annual.encoded(recorded['books'])
                or coarse_tails != recorded['tails'][VARIANT]
                or annual.encoded(coarse_transforms) != annual.encoded(original['market_transform'])):
            raise ValueError('Контрольная сетка расходится с полным сохраненным повтором 10 б.п.')
        with patch.object(policy, '_candidates', refined_grid.refined_candidates):
            refined, _, refined_transforms = annual.conditional_books(*args)
    if refined_transforms != coarse_transforms:
        raise ValueError('Сетки получили разные преобразования рыночных входов')
    refined_tails = annual.tails(refined, weights)[VARIANT]
    for arm in (coarse, refined):
        for row in arm.values():
            book = row[VARIANT]
            if (Fraction(book['accounting']['maximum_nav_error_usd'])
                    or (book['status'] == 'complete' and (book['sessions'], book['decisions']) != (253, 12))):
                raise ValueError('Расходится независимый учет или календарь завершенной книги')
    risk_difference = None
    if coarse_tails['var_es'] is not None and refined_tails['var_es'] is not None:
        risk_difference = {level: {name: str(Fraction(value) - Fraction(coarse_tails['var_es'][level][name]))
                                   for name, value in row.items()} for level, row in refined_tails['var_es'].items()}
    paired = paired_outcomes(coarse, refined, weights) | {'var_es_refined_minus_coarse_usd': risk_difference}
    external_dividends = [row for row in original['inputs'] if row['path'].startswith('data/release_v1/dividends/raw/')]
    if len(external_dividends) != 11:
        raise ValueError('Изменился состав внешних файлов дивидендов')
    paths = BASELINE, Path(__file__), HERE / 'PROTOCOL.md', Path(refined_grid.__file__), Path(policy.__file__)
    return {'coarse_matches_saved': True, 'calendar': calendar, 'market_weights': weight_strings,
            'market_transform': coarse_transforms, 'runtime': runtime,
            'inputs': [file_info(path) for path in paths], 'external_dividends': external_dividends,
            'coarse': {'books': coarse, 'tails': coarse_tails}, 'refined': {'books': refined, 'tails': refined_tails},
            'paired': paired}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Годовой риск двух сеток расходится с result.json\n')
        print('Сетки, причинные префиксы и годовой хвост М04 сошлись с квитанцией')
    else:
        args.output.write_text(content, encoding='utf-8')


if __name__ == '__main__':
    main()
