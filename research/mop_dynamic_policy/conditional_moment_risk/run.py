"""Compute an exact toy certificate and first-signal risk diagnostics for three years."""

import argparse
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
import json
from pathlib import Path
from unittest.mock import patch

from research.mop_dynamic_policy.nominal_backtest import run as nominal
from research.mop_dynamic_policy.order_policy import policy
from research.mop_dynamic_policy.refined_order_grid.run import refined_candidates
from research.mop_dynamic_policy.transfer_annual_2019 import run as year_2019
from research.mop_dynamic_policy.transfer_annual_2021 import run as year_2021
from research.mop_dynamic_policy.transfer_inputs_2021.source import source_tape
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
MOP = HERE.parent
ORIGINAL_2020 = MOP / 'nominal_backtest/slippage_sensitivity/result.json'
ORIGINAL_2019 = MOP / 'transfer_annual_2019/result.json'
ORIGINAL_2021 = MOP / 'transfer_annual_2021/result.json'
LAMBDA = (14, 16, 20)
FLOOR = D('0.8')
TARGET = D('0.05')


def envelope_moment(worst_nav, nav, probabilities, power):
    mass = sum(probabilities)
    if (not nav > 0 or not mass > 0 or len(worst_nav) != len(probabilities)
            or any(weight < 0 for weight in probabilities)):
        raise ValueError('Нужны совпадающие строки весов и огибающей')
    positive = [(value, weight) for value, weight in zip(worst_nav, probabilities, strict=True) if weight > 0]
    if any(value <= 0 for value, _ in positive):
        return D('Infinity')
    return sum(weight * (value / nav) ** -power for value, weight in positive) / mass


def toy_tree():
    factor, floor = 4, F(4, 5)
    weights = (F(1, 5), F(4, 5))
    first_realized, first_lower = (F(3, 4), F(11, 10)), (F(3, 4), F(1))
    second = (
        ((F(1), F(6, 5), F(6, 5)),),
        ((F(1, 4), F(1), F(1)), (F(3, 4), F(6, 5), F(6, 5))),
    )
    g1 = sum(weight * lower ** -factor for weight, lower in zip(weights, first_lower, strict=True))
    g2 = max(sum(p * lower ** -factor for p, _, lower in branch) for branch in second)
    atoms = []
    for weight, first, options in zip(weights, first_realized, second, strict=True):
        for probability, realized, lower in options:
            if realized < lower:
                raise ValueError('Неправильная нижняя огибающая дерева')
            atoms.append((weight * probability, first, first * realized))
    exact_terminal = sum(p for p, _, last in atoms if last <= floor)
    exact_hit = sum(p for p, before, last in atoms if min(before, last) <= floor)
    terminal_bound = min(F(1), floor ** factor * g1 * g2)
    hit_bound = min(F(1), floor ** factor * max(F(1), g1, g1 * g2))
    realized_moment = sum(p * last ** -factor for p, _, last in atoms)
    if (sum(p for p, _, _ in atoms) != 1 or realized_moment > g1 * g2
            or not exact_terminal <= terminal_bound < hit_bound or not 0 < exact_hit <= hit_bound):
        raise ValueError('Точное перебирание дерева расходится с выведенной границей')
    return {
        'power': factor, 'floor': floor, 'budgets': [g1, g2], 'exact_terminal': exact_terminal,
        'exact_first_hit': exact_hit, 'terminal_bound': terminal_bound, 'first_hit_bound': hit_bound,
        'terminal_moment_observed': realized_moment, 'terminal_moment_bound': g1 * g2,
    }


def first_signal(receipt, scenarios, quote_frame, settings):
    stamp = min(receipt['signals'])
    view = receipt['signals'][stamp]
    if view['positions'] or D(view['nav_usd']) != D(100000) or D(view['settled_cash_usd']) != D(100000):
        raise ValueError('Ожидалось первое решение на общем счете в деньгах')
    names, probabilities, matrices = scenarios
    marks = quote_frame.set_index('security_id').close_nominal_candidate_usd
    deterministic = dict(objective_slippage_bps=10)
    orders = [tuple(row) for row in view['full_local_orders']]
    capital = D(view['nav_usd'])
    args = (names, matrices['boosted_market'], probabilities, [0] * len(names),
            [marks[name] for name in names], capital, D(view['settled_cash_usd']),
            D(settings['commission_bps_per_side']) / 10000, orders)
    coarse = policy.choose_order_package(*args, **deterministic)
    if coarse.selected.name != view['package_audit']['selected']:
        raise ValueError('Исходный пакет не совпал с сохраненной книгой')
    with patch.object(policy, '_candidates', refined_candidates):
        refined = policy.choose_order_package(*args, **deterministic)
    total = [D(str(value)) for value in probabilities]
    with localcontext() as precision:
        precision.prec = 50
        output = {}
        for power in LAMBDA:
            fixed_budget = (TARGET / FLOOR ** power) ** (D(1) / 12)
            scores = {}
            for candidate in refined.packages:
                value = envelope_moment(candidate.worst_terminal_nav, capital, total, power)
                scores[candidate.name] = {'moment': value, 'within_unit_budget': value <= 1,
                                          'within_equal_year_budget': value <= fixed_budget,
                                          'submits_orders': bool(candidate.orders),
                                          'old_monthly_loss_probability': candidate.upper_loss_probability}
            if scores['hold']['moment'] != 1 or fixed_budget < 1:
                raise ValueError('Нарушен контроль условной денежной книги')
            output[str(power)] = {'equal_step_budget': fixed_budget, 'candidates': scores}
    return {'signal': stamp, 'reference_package': coarse.selected.name, 'budgets': output}


def run():
    native, native_plan, *_ = nominal.common_inputs()
    limits = load_json(year_2019.LEDGER_RULE)
    early, _ = source_tape(year_2019.FIRST, year_2019.PREFIX, load_json(year_2019.RULE))
    late, _ = source_tape(year_2021.FIRST, year_2021.FIRST.replace(year=2021, month=2, day=1),
                          load_json(year_2021.RULE))
    sources = {
        '2019': (load_json(ORIGINAL_2019)['books']['boosted_risk_10bp'], year_2019.study(), early[2], limits),
        '2020': (load_json(ORIGINAL_2020)['branch'], nominal.study_scenarios(), native[2], native_plan),
        '2021': (load_json(ORIGINAL_2021)['books']['boosted_risk_10bp'], year_2021.scenario_inputs(), late[2], limits),
    }
    return {
        'inputs': [file_info(path) for path in (ORIGINAL_2019, ORIGINAL_2020, ORIGINAL_2021,
                                               HERE / 'PROTOCOL.md', HERE / 'METHOD.md', Path(__file__))],
        'toy_tree': toy_tree(),
        'development_first_signals': {year: first_signal(receipt, scenarios[min(scenarios)], frames[min(frames)], settings)
                                      for year, (receipt, scenarios, frames, settings) in sources.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(run(), ensure_ascii=False, indent=2, default=str) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Контроль условных отрицательных моментов разошелся с квитанцией\n')
    else:
        print('Проверка условных отрицательных моментов совпала')


if __name__ == '__main__':
    main()
