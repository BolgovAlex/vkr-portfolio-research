"""Compare the same five completed policies on three development groups."""

import argparse
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
from math import fsum
from pathlib import Path


HERE = Path(__file__).resolve().parent
INPUTS = {
    'reachable_guard_forecast_weight_interaction': '35dfa156893c11a1e02e62916102f5491238fd31df80baf306c7d39cf4a0b692',
    'reachable_guard_forecast_weight_interaction_2019': '913dcda6a743c00ea9c7996bccd42fc197a9a1ff260d68743776e44a33958531',
    'reachable_guard_forecast_2019': 'f764985c76957e0406b4a769da18130f728819cbfd507e72a09ca5dd80d2e7fc',
    'reachable_guard_forecast_blend': '74152bd747b431823c04814a6f6a55ac68254bcf4d3d7d0a230143cce170a142',
}
CELLS = ('boosted_kelly', 'boosted_equal', 'average_kelly', 'average_equal')
POLICIES = ('history_kelly', *CELLS)
RISKS = ('holding_limit_breach', 'selected_moment_breach', 'selected_monthly_probability_breach')
TOLERANCE = 1e-12
LONG_RISK_SETTINGS = ('moment_limit', 'moment_power', 'wealth_floor', 'wealth_floor_probability_bound')
SHORT_RISK_SETTINGS = ('g', 'power', 'floor', 'target')
MONTHLY_RISK_SETTINGS = ('monthly_loss_limit', 'monthly_probability_cap')


def read_receipts():
    for module, digest in INPUTS.items():
        raw = (HERE.parent / module / 'result.json').read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f'Не совпала ревизия {module}')
        yield json.loads(raw)


def worst_regrets(rows):
    maximum = {policy: max(row[policy] for row in rows) for policy in POLICIES}
    best = min(maximum.values())
    return {
        'worst_regret_bp': {name: amount * 10000 for name, amount in maximum.items()},
        'minimax_policies': [name for name, amount in maximum.items() if amount - best <= TOLERANCE],
    }


def verify_shared_setup(short_sources, long_sources):
    long = [source['setup'] for source in long_sources]
    common = tuple(long[0][key] for key in LONG_RISK_SETTINGS)
    if (any(tuple(source['setup'][key] for key in SHORT_RISK_SETTINGS) != common for source in short_sources)
            or tuple(long[1][key] for key in LONG_RISK_SETTINGS + MONTHLY_RISK_SETTINGS)
            != tuple(long[0][key] for key in LONG_RISK_SETTINGS + MONTHLY_RISK_SETTINGS)):
        raise ValueError('Различаются параметры риска')


def compare(factorial, year_2019, extended, base):
    if factorial['status'] != 'complete' or year_2019['state'] != 'complete':
        raise ValueError('Сравнение хотя бы одной группы не завершено')
    setup = extended['setup']
    weights = factorial['setup']['market_weights']
    caps = [factorial['limit'], year_2019['setup']['purchase_exposure_cap'], setup['purchase_exposure_cap'], base['cap']]
    if any(Fraction(cap) != Fraction('0.05') for cap in caps):
        raise ValueError('Для групп требуются одинаковые пределы покупки')
    if any(source['setup']['market_weights'] != weights for source in (year_2019, extended, base)):
        raise ValueError('Веса путей М04 отличаются')
    verify_shared_setup((factorial, base), (extended, year_2019))
    joint = extended['layers']['joint_2019']
    for cell, name in (('boosted_kelly', 'boosted_market'), ('average_kelly', 'average_50_50')):
        first = year_2019['accepted_cells'][cell]
        second = joint['books'][name]
        if (first['ledger_sha256'] != second['book']['ledger_sha256']
                or first['physical_prefix_sha256'] != second['causal_prefix']['trace']):
            raise ValueError(f'Не совпали журналы общей книги 2019 {cell}')
    endpoint_groups = joint['score']['groups_net_log_growth']
    paths = factorial['comparison']['paths']
    new_2019 = year_2019['comparison']
    values = {
        'M04': {cell: fsum(float(Fraction(weight)) * paths[path]['annual_net_log_growth'][cell]
                            for path, weight in weights.items()) for cell in CELLS},
        '2021': dict(paths['2021']['annual_net_log_growth']),
        '2019': dict(new_2019['annual_net_log_growth']),
    }
    for group, policies in values.items():
        if policies.keys() != set(CELLS):
            raise ValueError(f'Число или набор стратегий изменились {group}')
        endpoints = endpoint_groups[group]
        if (abs(policies['boosted_kelly'] - endpoints['boosted_market']) > TOLERANCE
                or abs(policies['average_kelly'] - endpoints['average_50_50']) > TOLERANCE
                or (group != '2019' and endpoints != base['groups_net_log_growth'][group])):
            raise ValueError(f'Не совпали общие книги {group}')
        policies['history_kelly'] = endpoints['history']

    factorial_risks = [row['risk'] for row in paths.values()] + [new_2019['risk']]
    history = base['forecasts']['history']
    history_risks = [book['counts'] for book in history['market_paths'].values()]
    history_risks.extend((history['calendar_2021']['counts'], joint['books']['history']['counts']))
    if (len(factorial_risks) != 5 or len(history_risks) != 5
            or any(group[risk]['counts'][cell] for group in factorial_risks for risk in RISKS for cell in CELLS)
            or any(book[risk] for book in history_risks for risk in RISKS)):
        raise ValueError('Есть нарушения или нет одной из книг для сравнения')

    losses = {group: {policy: max(policies.values()) - value for policy, value in policies.items()}
              for group, policies in values.items()}
    return {
        'inputs_sha256': INPUTS,
        'purchase_exposure_cap': caps[0],
        'm04_path_weights': weights,
        'model_books_checked_for_risk': 25,
        'groups_net_log_growth_bp': {group: {policy: value * 10000 for policy, value in policies.items()}
                                    for group, policies in values.items()},
        'group_regrets_bp': {group: {policy: value * 10000 for policy, value in policies.items()}
                             for group, policies in losses.items()},
        'all_groups': worst_regrets(list(losses.values())),
        'omit_one_group': {omitted: worst_regrets([loss for group, loss in losses.items() if group != omitted])
                           for omitted in losses},
    }


def verify_controls(receipts):
    cases = (
        (('setup', 'moment_limit'), '0', 'параметры риска'),
        (('accepted_cells', 'boosted_kelly', 'ledger_sha256', 'daily'), '0' * 64, 'журналы общей книги'),
        (('comparison', 'annual_net_log_growth', 'additional_control'), 1.0, 'набор стратегий'),
    )
    for keys, fault, reason in cases:
        trial = deepcopy(receipts[1])
        node = trial
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = fault
        try:
            compare(receipts[0], trial, *receipts[2:])
        except ValueError as exc:
            if reason not in str(exc):
                raise
        else:
            raise ValueError(f'Контроль должен остановиться на {reason}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    receipts = tuple(read_receipts())
    answer = json.dumps(compare(*receipts), ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    if args.check:
        if answer != (HERE / 'result.json').read_text(encoding='utf-8'):
            raise SystemExit('Сравнение пяти стратегий не совпало с квитанцией')
        verify_controls(receipts)
        print('Подтверждены пять стратегий, три группы и три исключения')
    else:
        print(answer, end='')


if __name__ == '__main__':
    main()
