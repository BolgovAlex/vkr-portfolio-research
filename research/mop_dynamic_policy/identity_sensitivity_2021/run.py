"""Measure Kelly target changes when historical identity support is required."""

import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np
from scipy.stats import rankdata

from research.mop_dynamic_policy.nominal_backtest import run as nominal
from research.mop_dynamic_policy.scenarios import build_scenarios
from research.mop_dynamic_policy.transfer_replay_2021.run import certified_retry
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
MOP = HERE.parent
BASE = MOP / 'transfer_ranks_2021/result.json'
ALTERNATIVE = MOP / 'transfer_rank_eligibility_2021/result.json'
IDENTITY = MOP / 'historical_identity_supplement_2021/result.json'
FORECASTS = MOP / 'transfer_annual_2021/forecasts.json'
MIN_ROWS = 8


def exact_rows(tape, original_exceptions, added):
    rows = tape['complete_intervals']
    result = []
    for index, (_, left, right) in enumerate(rows):
        valid = True
        for boundary in (left, right):
            for ticker, key in zip(tape['tickers'], tape['ids'], strict=True):
                exception = original_exceptions.get((boundary, ticker, key))
                if exception is None:
                    continue
                if (exception['status'] != 'ticker_missing'
                        or (exception['s02_signal_date'], ticker, key) not in added):
                    valid = False
        if valid:
            result.append(index)
    return result


def exceptions(record):
    rows = record['historical_identity']['exception_keys']
    return {(row['session'], row['ticker'], row['requested_id']): row for row in rows}


def fit(quantiles, ranks):
    returns = build_scenarios(ranks, quantiles, left_scale=1)
    weights = np.full(len(ranks), 1 / len(ranks))
    answer = nominal.solve_allocation('kelly', returns, weights, max_weight=0.1, max_risky_weight=0.8,
                                      fee_rate=0.0003)
    if not answer.success:
        raise ValueError(f'Оптимизация при проверке состава не прошла: {answer.status} {answer.message}')
    return {'weights': answer.weights, 'cash_weight': answer.cash_weight,
            'positive_stock_weights': int((answer.weights > 1e-8).sum()),
            'objective': answer.objective, 'optimality_gap': answer.optimality_gap}


def rerank(ranks):
    return (rankdata(ranks, axis=0, method='average') - 0.5) / len(ranks)


def calculate():
    first, alternate, identity = (load_json(path) for path in (BASE, ALTERNATIVE, IDENTITY))
    forecasts = load_json(FORECASTS)['signals']
    support = first['signals'] | alternate['signals']
    confirmed = {(row['report_date'], row['symbol'], f"CUSIP.{row['cusip']}")
                 for row in identity['supported_boundaries']}
    base_exceptions, new_exceptions = exceptions(first), exceptions(alternate)
    report = {}
    with certified_retry() as retries:
        for day, tape in support.items():
            if len(tape['complete_intervals']) != 60 or tape['ids'] != forecasts[day]['ids']:
                raise ValueError(f'Неверная входная матрица {day}')
            selected_exceptions = new_exceptions if day in alternate['signals'] else base_exceptions
            exact = exact_rows(tape, selected_exceptions, confirmed)
            before = exact_rows(tape, selected_exceptions, set())
            if day not in alternate['signals']:
                counts = identity['by_signal'][day]
                if (len(before), len(exact)) != (counts['identity_full_before'], counts['identity_full_after']):
                    raise ValueError(f'Диагностика идентичности расходится с квитанцией {day}')
            row = {'exact_intervals_before_supplement': len(before), 'exact_intervals': len(exact),
                   'matched': len(tape['ranks']), 'eligible_for_weight_sensitivity': len(exact) >= MIN_ROWS}
            report[day] = row
            if len(exact) < MIN_ROWS:
                continue
            ranks = np.array(tape['ranks'])
            recent = list(range(len(ranks) - len(exact), len(ranks)))
            row.update(exact_interval_ends=[tape['complete_intervals'][item][-1] for item in exact],
                       recent_interval_ends=[tape['complete_intervals'][item][-1] for item in recent])
            variants = {'full': ranks, 'exact': rerank(ranks[exact]), 'recent_matched_count': rerank(ranks[recent])}
            results = {}
            for method, quantiles in forecasts[day]['forecasts'].items():
                start = len(retries)
                options = {name: fit(quantiles, ranks_used) for name, ranks_used in variants.items()}
                for receipt in retries[start:]:
                    receipt.update(signal=day, forecast=method)
                weights = {name: answer['weights'] for name, answer in options.items()}
                delta = {
                    'exact_vs_full': float(np.abs(weights['exact'] - weights['full']).sum()),
                    'same_count_recent_vs_full': float(np.abs(weights['recent_matched_count'] - weights['full']).sum()),
                    'exact_vs_same_count_recent': float(np.abs(weights['exact'] - weights['recent_matched_count']).sum()),
                }
                for answer in options.values():
                    answer['weights'] = dict(zip(tape['ids'], answer['weights'].tolist(), strict=True))
                results[method] = {'allocations': options, 'stock_weight_l1': delta}
            row['methods'] = results
    counts = Counter(row['eligible_for_weight_sensitivity'] for row in report.values())
    return {
        'inputs': [file_info(path) for path in (BASE, ALTERNATIVE, IDENTITY, FORECASTS,
                                               HERE / 'PROTOCOL.md', Path(__file__))],
        'dates_with_sensitivity': counts[True], 'dates_without_enough_exact_rows': counts[False],
        'solver_retries': retries, 'signals': report,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), ensure_ascii=False, indent=2) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Проверка весов на точных ключах расходится с квитанцией\n')
    else:
        print('Проверка весов на точных исторических ключах совпала')


if __name__ == '__main__':
    main()
