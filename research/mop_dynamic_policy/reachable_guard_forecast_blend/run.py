"""Replay equal-weight averaging of two return forecasts on common ranks."""

import argparse
from fractions import Fraction
from importlib.metadata import version
import json
from math import log
from pathlib import Path
from platform import python_version
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.reachable_guard_forecast_pair import run as previous
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
BASE = previous.guard.HERE / 'result.json'
PAIR = previous.HERE / 'result.json'
CAP_NAME = 'equity_5pct'
HISTORY, BOOSTED = previous.FORECASTS
BLEND = 'average_50_50'
POLICIES = (HISTORY, BOOSTED, BLEND)
RISK_FIELDS = ('holding_limit_breach', 'selected_moment_breach', 'selected_monthly_probability_breach')
PINNED = (
    (HERE / 'PROTOCOL.md', 'cde2e460f155c8a055623d9601ff5b6c8a69b25757328834724a4c020bad1636'),
    (PAIR, '6f7975f7aabcdd901bc7142e7e84c2912cf49a516beb5f1428b2721f16acc372'),
    (Path(previous.__file__), '92c53dac750310754022e2aede38b80cab2b082a75871c508beefff89e743614'),
    (BASE, 'b5c1fd4351080cd703c69f4b0507a881003734d57658a36c2397c0b395a230b8'),
    (previous.guard.year_2021.BASE_RANKS, '824dfa12e03a3e0dec20a364629233ccba6dd4c66fe57757ddb5cea5a250667e'),
    (previous.guard.year_2021.FULL_HISTORY, '7368635bee98c3b2bd30e7ba94e7e5854ce0da72dda2cdb0080e767816186fff'),
    (HERE.parent / 'scenarios.py', '93b2f5e67ce149022ec625de34aaa30ea72dc81fed6f976eba42db75bd49123b'),
    (Path(previous.previous.__file__), 'b27150b0f57971b96e35409cfb43f59d683d532e105d5ba6a6782fd59d2d45a0'),
)


def middle_study(study, rank_rows):
    previous.verify_laws(study)
    result, audit = {}, {}
    for day, (ids, probabilities, laws) in study.items():
        source = rank_rows[str(day)]
        ranks = np.asarray(source['ranks'])
        history, boosted = laws[HISTORY], laws[BOOSTED]
        if (tuple(source['ids']) != ids or source['matched'] != 60 or len(probabilities) != 60
                or not np.array_equal(probabilities, np.full(60, source['probability_per_row']))
                or not np.allclose(probabilities, 1 / 60, atol=1e-16, rtol=0)
                or ranks.shape != history.shape or not np.isfinite(ranks).all()
                or (ranks < 0).any() or (ranks > 1).any()
                or any(str(window[-1]) >= str(day) for window in source['complete_intervals'])):
            raise ValueError(f'{day}: изменились общие ранги, состав, зрелость или вероятности')
        if any(not np.isfinite(law).all() or (law < -1).any() for law in (history, boosted)):
            raise ValueError(f'{day}: недопустимые исходные сценарные доходности')
        average = (history + boosted) / 2
        if ((average < np.minimum(history, boosted)).any() or (average > np.maximum(history, boosted)).any()
                or not np.array_equal(average, history / 2 + boosted / 2)):
            raise ValueError(f'{day}: среднее не лежит между одноименными доходностями')
        sorted_rows = np.argsort(ranks, axis=0, kind='stable')
        if any((np.diff(np.take_along_axis(law, sorted_rows, axis=0), axis=0) < -1e-14).any()
               for law in (history, boosted, average)):
            raise ValueError(f'{day}: нарушен порядок доходностей на общем ранге')
        result[day] = ids, probabilities, {**laws, BLEND: average}
        audit[str(day)] = {
            'assets': len(ids),
            'scenarios': len(probabilities),
            'scenario_probability': float(probabilities[0]),
            'cells_checked': int(average.size),
            'cells_with_distinct_endpoints': int(np.count_nonzero(history != boosted)),
        }
    return result, audit


def paired_months(left, right, label):
    values = previous.pair_book(left, right)
    return {
        'months': [
            {'start': row['start'], 'end': row['end'],
             'average_50_50': row['boosted_market'], label: row['history'],
             'average_minus_endpoint': row['boosting_minus_history']}
            for row in values['months']
        ],
        'months_with_higher_average_growth': values['months_with_higher_boosting_growth'],
        'months_with_identical_growth': values['months_with_identical_growth'],
        'annual_log_growth_average_minus_endpoint': values['annual_log_growth_boosting_minus_history'],
        'terminal_nav_average_minus_endpoint_usd': values['terminal_nav_boosting_minus_history_usd'],
    }


def score(arms, traces, weights):
    groups = {'M04': {}, '2021': {}}
    comparisons = {}
    for policy in POLICIES:
        terminal_growth = {}
        for key, book in traces[policy].items():
            first, last = (Fraction(book['daily'][at]['nav_usd']) for at in (0, -1))
            terminal_growth[key] = log(last / first)
        groups['M04'][policy] = sum(float(weight) * terminal_growth[key] for key, weight in weights.items())
        groups['2021'][policy] = terminal_growth['2021']
    for endpoint in (HISTORY, BOOSTED):
        comparisons[endpoint] = {}
        for key, book in traces[BLEND].items():
            row = paired_months(book, traces[endpoint][key], endpoint)
            if len(row['months']) != 12:
                raise ValueError(f'{key}: ожидалось 12 парных месяцев')
            if abs(row['annual_log_growth_average_minus_endpoint']
                   - sum(item['average_minus_endpoint'] for item in row['months'])) > 1e-12:
                raise ValueError(f'{key}: не сходятся парные месячные и годовая разницы')
            comparisons[endpoint][key] = row
    best = {key: max(growth[name] for name in (HISTORY, BOOSTED)) for key, growth in groups.items()}
    regret = {name: max(max(0, best[key] - growth[name]) for key, growth in groups.items()) for name in POLICIES}
    blend_books = [*arms[BLEND]['market_paths'].values(), arms[BLEND]['calendar_2021']]
    risk_ok = all(row['counts'][field] == 0 for row in blend_books for field in RISK_FIELDS)
    criterion = risk_ok and all(regret[BLEND] + 1e-12 < regret[name] for name in (HISTORY, BOOSTED))
    return {
        'groups_net_log_growth': groups,
        'group_endpoint_benchmarks': best,
        'worst_regret_log_units': regret,
        'all_average_risk_checks_pass': risk_ok,
        'average_passes_frozen_criterion': criterion,
        'paired': comparisons,
    }


def calculate():
    annual = previous.guard.annual
    inputs = []
    for path, digest in PINNED:
        actual = file_info(path)
        if actual['sha256'] != digest:
            raise ValueError(f'Изменился замороженный вход {path}')
        inputs.append(actual)
    paired = load_json(PAIR)
    baseline = load_json(BASE)
    expected_runtime = paired['setup']['runtime']
    runtime = {'python': python_version(), **{name: version(name) for name in expected_runtime if name != 'python'}}
    if runtime != expected_runtime:
        raise ValueError('Изменилась среда парного годового опыта')
    prior = load_json(previous.REFERENCE)
    dividends = paired['external_dividends']
    if len(dividends) != 11 or dividends != baseline['external_dividends'] or dividends != prior['external_dividends']:
        raise ValueError('Изменились внешние дивиденды М04')
    for row in paired['inputs'] + baseline['inputs'] + prior['inputs'] + dividends:
        path = annual.ROOT / row['path']
        if file_info(path) != row:
            raise ValueError(f'Изменился вход прежнего счета {path}')
    args, rights, weights = previous.previous.initialize_market(baseline)
    cap = dict(previous.CAPS)[CAP_NAME]
    limit = previous.guard.equal_step_limit()
    if cap != Fraction(1, 20) or Fraction(limit) != Fraction(paired['setup']['g']):
        raise ValueError('Изменилась отсечка покупок или граница момента')
    if {key: str(value) for key, value in weights.items()} != paired['setup']['market_weights']:
        raise ValueError('Изменились веса путей М04')
    market, market_audit = middle_study(args[0], load_json(annual.nominal.RANKS)['signals'])
    year = previous.guard.year_2021
    transfer_ranks = load_json(year.BASE_RANKS)['signals'] | load_json(year.FULL_HISTORY)['signals']
    transfer, transfer_audit = middle_study(year.scenario_inputs(), transfer_ranks)
    historical = paired['experiments'][CAP_NAME]['forecasts']
    arms, traces = {}, {}
    with threadpool_limits(limits=1):
        for policy in (HISTORY, BOOSTED):
            arms[policy], traces[policy] = previous.execute_forecast(args, rights, weights, baseline, policy, cap, limit)
            if annual.encoded(arms[policy]) != annual.encoded(historical[policy]):
                raise ValueError(f'{policy}: повтор прежнего плеча разошелся')
        with patch.object(year, 'scenario_inputs', return_value=transfer):
            arms[BLEND], traces[BLEND] = previous.execute_forecast(
                (market, *args[1:]), rights, weights, baseline, BLEND, cap, limit)
    if any(arms[name]['physical_prefixes'] != arms[BLEND]['physical_prefixes'] for name in (HISTORY, BOOSTED)):
        raise ValueError('Изменился состав физических префиксов')
    return {
        'inputs': inputs + [file_info(Path(__file__))],
        'setup': paired['setup'],
        'cap': cap,
        'common_rank_audit': {'M04': market_audit, '2021': transfer_audit},
        'checks': {'endpoints_match_previous': True, 'physical_prefix_input_counts_match': True},
        'forecasts': arms,
        **score(arms, traces, weights),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    method = parser.add_mutually_exclusive_group(required=True)
    method.add_argument('--write', action='store_true')
    method.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n'
    target = HERE / 'result.json'
    if args.write:
        target.write_text(content, encoding='utf-8')
    elif target.read_text(encoding='utf-8') != content:
        parser.exit(1, 'Парный повтор среднего прогноза разошелся с квитанцией\n')
    print('Среднее прогнозов, два исходных плеча и причинные префиксы совпали')


if __name__ == '__main__':
    main()
