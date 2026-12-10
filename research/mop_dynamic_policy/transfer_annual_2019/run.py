"""Run the five common Kelly and control books on the 2019 development tape."""

import argparse
from datetime import date
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.mop_dynamic_policy.nominal_backtest import run as nominal
from research.mop_dynamic_policy.scenarios import build_scenarios
from research.mop_dynamic_policy.transfer_annual_2021.run import normalize, try_one
from research.mop_dynamic_policy.transfer_inputs_2021.run import LEDGER_RULE, MARK, RULE
from research.mop_dynamic_policy.transfer_inputs_2021.source import source_tape
from research.mop_dynamic_policy.transfer_replay_2021.run import POLICIES, certified_retry
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
RANKS = HERE.parent / 'transfer_ranks_2019/result.json'
FORECASTS = HERE / 'forecasts.json'
FIRST, LAST, PREFIX = date(2018, 12, 31), date(2019, 12, 31), date(2019, 2, 1)


def study():
    forecasts = load_json(FORECASTS)
    ranks = load_json(RANKS)['signals']
    if forecasts['inputs'][str(RANKS.relative_to(HERE.parent.parent))] != file_info(RANKS)['sha256']:
        raise ValueError('Ревизии совместных рангов и прогноза 2019 расходятся')
    output = {}
    for signal, data in forecasts['signals'].items():
        rank = ranks[signal]
        if (data['ids'] != rank['ids'] or rank['matched'] != 60 or data['last_train_exit'] >= signal
                or any(end >= signal for _, _, end in rank['complete_intervals'])):
            raise ValueError(f'Ранги и сроки не прошли проверку {signal}')
        points = np.array(rank['ranks'])
        output[date.fromisoformat(signal)] = (tuple(data['ids']), np.full(60, 1 / 60),
            {name: build_scenarios(points, distribution, left_scale=1) for name, distribution in data['forecasts'].items()})
    return output


def run():
    common = study()
    rule = load_json(RULE)
    options = {**load_json(LEDGER_RULE), 'first_session': str(FIRST)}
    inputs, _ = source_tape(FIRST, LAST, rule)
    tape, settings = nominal.gate.through(inputs, options, LAST)
    short_inputs, _ = source_tape(FIRST, PREFIX, rule)
    prefix, prefix_settings = nominal.gate.through(short_inputs, options, PREFIX)
    short_study = {day: common[day] for day in prefix[2]}
    if set(tape[2]) != set(common) or len(tape[3]) != 253:
        raise ValueError('Ожидались 253 оценки и 12 сигналов 2019')
    if len(prefix[3]) != 23 or len(short_study) != 2 or prefix[0].index.get_level_values('date').max().date() != PREFIX:
        raise ValueError('Короткая входная лента должна закончиться 01.02 после двух сигналов')
    books = {}
    with certified_retry() as retries:
        for name, spec in POLICIES.items():
            first_attempt = len(retries)
            book = normalize(try_one(name, spec, common, tape, settings))
            short = normalize(try_one(name, spec, short_study, prefix, prefix_settings))
            if (short['status'] != 'complete' or len(short['submitted']) != 2
                    or len(short['daily']) != 23 or short['daily'][-1]['date'] != str(PREFIX)):
                raise ValueError(f'Не завершилась короткая контрольная книга {name}')
            nominal.verify_prefix(book, short)
            books[name] = book
            for item in retries[first_attempt:]:
                item['book'] = name
        marks = prefix[0].copy()
        marks.loc[marks.index.get_level_values('date') == pd.Timestamp(PREFIX), MARK] *= 1.2
        history = normalize(try_one('historical_standard', 'historical_standard', short_study, prefix, prefix_settings))
        changed = normalize(try_one('historical_standard', 'historical_standard', short_study,
                                    (marks, *prefix[1:]), prefix_settings))
    if (history['signals'] != changed['signals'] or history['submitted'] != changed['submitted']
            or history['daily'][:-1] != changed['daily'][:-1] or changed['fills'] == history['fills']
            or not history['daily'] or history['daily'][-1]['date'] != str(PREFIX)
            or changed['daily'][-1]['date'] != str(PREFIX)):
        raise ValueError('Не прошла причинная проверка второй цены 2019')
    comparisons = {}
    for label, left, right in (
        ('forecast', 'boosted_standard', 'historical_standard'),
        ('orders', 'boosted_risk_10bp', 'boosted_standard'),
        ('allocation', 'historical_standard', 'markowitz_standard'),
    ):
        a, b = (books[key] for key in (left, right))
        if a['status'] == b['status'] == 'complete':
            comparisons[label] = {
                'nav_difference_usd': nominal.D(a['summary']['terminal_nav_usd']) - nominal.D(b['summary']['terminal_nav_usd']),
                'log_growth_difference': round(a['summary']['log_growth'] - b['summary']['log_growth'], 12),
            }
    return {
        'inputs': [file_info(path) for path in (RANKS, FORECASTS, LEDGER_RULE, RULE, HERE / 'PROTOCOL.md', Path(__file__))],
        'books': books, 'full_period_pairs': comparisons, 'solver_retries': retries,
        'prefix_check': {'last_close': str(PREFIX), 'daily_marks': 23, 'signals': 2, 'branches': list(books)},
        'future_price_mutation': {'day': str(PREFIX), 'price_factor': '1.20', 'past_unchanged': True,
                                  'first_fills': [row for row in history['fills'] if row[0] == str(PREFIX)],
                                  'mutated_fills': [row for row in changed['fills'] if row[0] == str(PREFIX)]},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(run(), ensure_ascii=False, indent=2, default=str) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Годовой счет 2019 разошелся с квитанцией\n')
    else:
        print('Годовой счет 2019 совпал')


if __name__ == '__main__':
    main()
