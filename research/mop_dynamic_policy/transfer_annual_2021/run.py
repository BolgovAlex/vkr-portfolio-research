"""Compare frozen policies on the complete conditional 2021 calendar where possible."""

import argparse
from datetime import date
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

from research.mop_dynamic_policy.nominal_backtest import run as nominal
from research.mop_dynamic_policy.scenarios import build_scenarios
from research.mop_dynamic_policy.transfer_inputs_2021.gaps import restore
from research.mop_dynamic_policy.transfer_inputs_2021.run import FIRST, LAST, LEDGER_RULE, RULE, load_json
from research.mop_dynamic_policy.transfer_inputs_2021.source import source_rights, source_tape
from research.mop_dynamic_policy.transfer_replay_2021.run import POLICIES, certified_retry
from tools.stage_close.s03 import file_info


HERE = Path(__file__).resolve().parent
AUDIT = HERE.parent / 'transfer_inputs_2021/result.json'
BASE_RANKS = HERE.parent / 'transfer_ranks_2021/result.json'
FULL_HISTORY = HERE.parent / 'transfer_rank_eligibility_2021/result.json'
FORECAST = HERE / 'forecasts.json'
PREFIX = HERE.parent / 'transfer_replay_2021/result.json'
PAIRS = {
    'forecast': ('boosted_standard', 'historical_standard'),
    'orders': ('boosted_risk_10bp', 'boosted_standard'),
    'allocation': ('historical_standard', 'markowitz_standard'),
}


def scenario_inputs():
    base = load_json(BASE_RANKS)['signals']
    alternative = load_json(FULL_HISTORY)['signals']
    rank_tape = base | alternative
    forecast = load_json(FORECAST)
    for key in (AUDIT, BASE_RANKS, FULL_HISTORY):
        if forecast['inputs'][key.relative_to(HERE.parent.parent).as_posix()] != file_info(key)['sha256']:
            raise ValueError(f'Пересоберите прогноз для изменившегося входа {key.name}')
    result = {}
    if len(rank_tape) != 12 or set(rank_tape) != set(forecast['signals']):
        raise ValueError('Даты рангов и прогнозов расходятся')
    for signal, row in forecast['signals'].items():
        rank = rank_tape[signal]
        if (row['ids'] != rank['ids'] or row['last_train_exit'] >= signal or rank['matched'] != 60
                or any(end >= signal for _, _, end in rank['complete_intervals'])):
            raise ValueError(f'Нарушена полнота или зрелость входа {signal}')
        matrix = np.asarray(rank['ranks'])
        result[date.fromisoformat(signal)] = (
            tuple(rank['ids']), np.full(60, rank['probability_per_row']),
            {label: build_scenarios(matrix, values, left_scale=1)
             for label, values in row['forecasts'].items()},
        )
    return result


def try_one(name, spec, study, tape, settings):
    replay = nominal.replay_targets
    transcript = []

    def capture(*args, **kwargs):
        data = replay(*args, **kwargs)
        transcript.append(data)
        return data

    options = {'objective_slippage_bps': 10} if spec == 'boosted_risk' else {}
    with patch.object(nominal, 'replay_targets', capture):
        try:
            result = nominal.run_branch(name, nominal.BRANCHES[spec], study, tape, settings, **options)
        except RuntimeError:
            if len(transcript) != 1 or transcript[0][0][0]['unknown'] is None:
                raise
            (summary, batches, fills, _), accounting, daily, signals = transcript[0]
            return {
                'status': 'stopped_with_verified_prefix', 'stop': summary['unknown'],
                'last_close': daily[-1]['date'], 'accounting': accounting,
                'signals': {str(day): state for day, state in signals.items()},
                'daily': daily, 'submitted': batches, 'fills': fills,
            }
    return {'status': 'complete', **result}


def normalize(value):
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def run():
    study = scenario_inputs()
    raw, _ = source_tape(FIRST, LAST, load_json(RULE))
    earlier, base_rights, _ = source_rights(raw)
    prepared, rights, _ = restore(earlier, base_rights, end=LAST)
    options = {**load_json(LEDGER_RULE), 'first_session': str(FIRST)}
    tape, settings = nominal.gate.through(prepared, options, LAST)
    original, original_settings = nominal.gate.through(earlier, options, LAST)
    if len(tape[3]) != 253 or set(tape[2]) != set(study):
        raise ValueError('Ожидались 253 сессии и 12 сигналов')
    prefix = load_json(PREFIX)['branches']
    books = {}
    with rights.adapt(), certified_retry() as retries:
        for name, spec in POLICIES.items():
            before_retry = len(retries)
            book = normalize(try_one(name, spec, study, tape, settings))
            nominal.verify_prefix(book, prefix[name])
            books[name] = book
            for receipt in retries[before_retry:]:
                receipt.update(book=name, inputs='restored')

    before_restoration = {}
    with base_rights.adapt(), certified_retry() as original_retries:
        for name, spec in POLICIES.items():
            before_retry = len(original_retries)
            original_book = normalize(try_one(name, spec, study, original, original_settings))
            daily = original_book['daily']
            nominal.verify_prefix(books[name], original_book)
            before_restoration[name] = {
                'status': original_book['status'], 'stop': original_book.get('stop'),
                'last_close': daily[-1]['date'], 'evaluations': len(daily),
                'nav_on_last_close_usd': daily[-1]['nav_usd'],
                'prefix_matches_restored': True,
            }
            for receipt in original_retries[before_retry:]:
                receipt.update(book=name, inputs='original')
    pairs = {}
    for key, (after, before) in PAIRS.items():
        a, b = (books[name] for name in (after, before))
        if a['status'] != 'complete' or b['status'] != 'complete':
            continue
        left, right = a['summary'], b['summary']
        pairs[key] = {
            'nav_difference_usd': nominal.D(left['terminal_nav_usd']) - nominal.D(right['terminal_nav_usd']),
            'log_growth_difference': round(left['log_growth'] - right['log_growth'], 12),
        }
    return {
        'inputs': [file_info(path) for path in (AUDIT, BASE_RANKS, FULL_HISTORY, FORECAST, PREFIX,
                                               HERE / 'PROTOCOL.md', Path(__file__))],
        'first_close': FIRST, 'planned_last_close': LAST, 'matched_prefixed_branches': list(books),
        'books': books, 'full_period_pairs': pairs, 'solver_retries': retries,
        'before_restoration': before_restoration, 'original_solver_retries': original_retries,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(run(), ensure_ascii=False, indent=2, default=str) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Годовой счет 2021 разошелся с квитанцией\n')
    else:
        print('Годовой счет 2021 совпал')


if __name__ == '__main__':
    main()
