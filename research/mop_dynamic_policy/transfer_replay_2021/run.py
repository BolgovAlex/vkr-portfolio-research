"""Replay the first two 2021 signals on one reviewed conditional accounting tape."""

import argparse
from contextlib import contextmanager
from datetime import date
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from research.mop_dynamic_policy.nominal_backtest import run as nominal
from research.mop_dynamic_policy.nominal_backtest.run import (
    BRANCHES, D, gate, run_branch, verify_prefix,
)
from research.mop_dynamic_policy.scenarios import build_scenarios
from research.mop_dynamic_policy.transfer_inputs_2021.run import (
    FIRST, LAST, LEDGER_RULE, MARK, RULE, load_json,
)
from research.mop_dynamic_policy.transfer_inputs_2021.source import source_rights, source_tape
from tools.s07 import allocation
from tools.stage_close.s03 import file_info


HERE = Path(__file__).resolve().parent
RANKS = HERE.parent / 'transfer_ranks_2021/result.json'
AUDIT = HERE.parent / 'transfer_inputs_2021/result.json'
FORECAST = HERE / 'forecasts.json'
PREFIX = date(2021, 1, 4)
END = date(2021, 2, 1)
POLICIES = {
    'historical_standard': 'historical_standard', 'boosted_standard': 'boosted_standard',
    'boosted_risk_10bp': 'boosted_risk', 'markowitz_standard': 'markowitz_standard', 'hold_cash': 'hold_cash',
}


def scenario_inputs():
    ranks = load_json(RANKS)['signals']
    forecast = load_json(FORECAST)
    if forecast['sha256'][AUDIT.name] != file_info(AUDIT)['sha256']:
        raise ValueError('Прогноз и данные 2021 расходятся по ревизии')
    study = {}
    for day, row in forecast['signals'].items():
        rank = ranks[day]
        if row['ids'] != rank['ids'] or row['last_train_exit'] >= day or rank['matched'] != 60:
            raise ValueError(f'Нарушено согласование прогнозов, меток и совместной матрицы {day}')
        if any(str(window[-1]) >= day for window in rank['complete_intervals']):
            raise ValueError(f'В матрице присутствуют будущие доходности к {day}')
        points = np.asarray(rank['ranks'])
        study[date.fromisoformat(day)] = (
            tuple(row['ids']), np.full(len(points), rank['probability_per_row']),
            {method: build_scenarios(points, values, left_scale=1)
             for method, values in row['forecasts'].items()},
        )
    return study


@contextmanager
def certified_retry():
    solve, minimize = allocation.solve_allocation, allocation.minimize
    retries = []

    def precise_minimize(*args, **kwargs):
        options = {**kwargs['options'], 'ftol': 1e-14, 'maxiter': 900}
        return minimize(*args, **{**kwargs, 'options': options})

    def solve_with_retry(*args, **kwargs):
        result = solve(*args, **kwargs)
        if (result.status != 'solver_failed' or result.optimality_gap is None
                or result.optimality_gap <= allocation.OPTIMALITY_TOLERANCE):
            return result
        with patch.object(allocation, 'minimize', precise_minimize):
            retried = solve(*args, **kwargs)
        retries.append({'method': args[0], 'initial_gap': result.optimality_gap,
                        'retry_gap': retried.optimality_gap, 'passed': retried.success})
        return retried

    with patch.object(nominal, 'solve_allocation', solve_with_retry):
        yield retries


def run():
    study = scenario_inputs()
    raw, _ = source_tape(FIRST, LAST, load_json(RULE))
    base, rights, _ = source_rights(raw)
    current, settings = gate.through(base, {**load_json(LEDGER_RULE), 'first_session': str(FIRST)}, END)
    prefix, prefix_settings = gate.through(base, settings, PREFIX)
    if set(current[2]) != set(study) or len(current[3]) != 21:
        raise ValueError('Ожидались два сигнала и 21 оценка')
    branches = {}
    with rights.adapt(), certified_retry() as solver_retries:
        for name, spec in POLICIES.items():
            options = {'objective_slippage_bps': 10} if spec == 'boosted_risk' else {}
            branch = run_branch(name, BRANCHES[spec], study, current, settings, **options)
            verify_prefix(branch, run_branch(name, BRANCHES[spec], study, prefix, prefix_settings, **options))
            branches[name] = branch

        # Apply a later valuation and execution mutation after both submission events.
        altered = current[0].copy()
        mask = altered.index.get_level_values('date') == pd.Timestamp(END)
        altered.loc[mask, MARK] *= 1.2
        changed = run_branch('historical_standard', BRANCHES['historical_standard'], study,
                             (altered, *current[1:]), settings)
    reference = branches['historical_standard']
    if (reference['signals'] != changed['signals'] or reference['submitted'] != changed['submitted']
            or reference['daily'][:-1] != changed['daily'][:-1]):
        raise ValueError('Подмена цен исполнения изменила прошлое')
    base_fills = [row for row in reference['fills'] if row[0] == END]
    changed_fills = [row for row in changed['fills'] if row[0] == END]
    if base_fills == changed_fills or D(changed['accounting']['maximum_nav_error_usd']) != 0:
        raise ValueError('Подмена не выявила проверяемой смены исполнения')

    pairs = {}
    for label, after, before in (
            ('forecast', 'boosted_standard', 'historical_standard'),
            ('orders', 'boosted_risk_10bp', 'boosted_standard')):
        left, right = branches[after]['summary'], branches[before]['summary']
        pairs[label] = {'nav_difference_usd': left['terminal_nav_usd'] - right['terminal_nav_usd'],
                        'log_growth_difference': round(left['log_growth'] - right['log_growth'], 12)}
    return {
        'inputs': [file_info(path) for path in (AUDIT, FORECAST, RANKS, RULE, LEDGER_RULE,
                                               HERE / 'PROTOCOL.md', Path(__file__))],
        'first_close': FIRST, 'last_close': END, 'prefix_checked_through': PREFIX,
        'pairs': pairs, 'branches': branches,
        'solver_retries': solver_retries,
        'future_mutation': {'date': END, 'multiplier': 1.2, 'control_fills': base_fills, 'changed_fills': changed_fills,
                            'signals_and_orders_unchanged': True, 'past_daily_nav_unchanged': True},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(run(), ensure_ascii=False, indent=2, default=str) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Перенос счета 2021 разошелся с квитанцией\n')
    else:
        print('Перенос счета 2021 совпал')


if __name__ == '__main__':
    main()
