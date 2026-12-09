"""Transfer two aligned-holder forecasts to a common Kelly scenario matrix."""

import argparse
import csv
import hashlib
import json
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
from scipy.stats import rankdata
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.forecast_benchmark.verify import control_forecasts
from research.mop_dynamic_policy.holder_bridge.verify import FEATURES, HOLDERS
from research.mop_dynamic_policy.quantile_ml.verify import boosted_quantiles
from tools.s07.allocation import solve_allocation


HERE = Path(__file__).resolve().parent
WEIGHTS = HERE.parents[1] / 's09_conditional_path_2020/weights.csv'
SIGNAL = date(2020, 6, 30)
KNOTS = [0.0, 0.05, 0.5, 0.95, 1.0]


def basket():
    with WEIGHTS.open(encoding='utf-8', newline='') as stream:
        names = sorted(row['security_id'] for row in csv.DictReader(stream)
                       if row['case'] == 'cash' and row['signal_date'] == str(SIGNAL))
    if len(names) != 16 or len(set(names)) != len(names):
        raise ValueError('Ожидалось 16 уникальных выпусков S09 на сигнале')
    return names


def aligned_inputs(names):
    with duckdb.connect() as connection:
        connection.read_parquet(str(FEATURES)).create_view('features')
        connection.read_parquet(str(HOLDERS)).create_view('holders')
        connection.execute('''
            CREATE VIEW market AS
            SELECT CAST(signal_date AS DATE) AS signal, security_id,
                   momentum_21, volatility_21_annualized, relative_volume_20, atr_14_pct
            FROM features
            WHERE isfinite(momentum_21) AND isfinite(volatility_21_annualized)
              AND volatility_21_annualized > 0 AND isfinite(relative_volume_20) AND isfinite(atr_14_pct)
        ''')
        train = connection.execute('''
            WITH mature AS (
                SELECT m.*, h.gross_holder_return_before_costs AS outcome, CAST(h."end" AS DATE) AS exit
                FROM market AS m JOIN holders AS h
                  ON m.signal = CAST(h.signal_date AS DATE) AND m.security_id = h.security_id
                WHERE h.outcome_status = 'complete_conditional_holder_path'
                  AND isfinite(h.gross_holder_return_before_costs) AND CAST(h."end" AS DATE) < ?
            ), train_dates AS (
                SELECT DISTINCT signal FROM mature ORDER BY signal DESC LIMIT 60
            )
            SELECT * FROM mature JOIN train_dates USING (signal) ORDER BY signal, security_id
        ''', [SIGNAL]).fetchall()
        predict = connection.execute('''
            SELECT security_id, momentum_21, volatility_21_annualized, relative_volume_20, atr_14_pct
            FROM market WHERE signal = ? AND security_id IN (SELECT unnest(?::VARCHAR[]))
            ORDER BY security_id
        ''', [SIGNAL, names]).fetchall()
    if [row[0] for row in predict] != names:
        raise ValueError('Недостаточная поддержка признаков в фиксированной корзине')
    dates = np.array([row[0] for row in train], dtype='datetime64[D]')
    unique_dates, indexes, counts = np.unique(dates, return_inverse=True, return_counts=True)
    last_exit = max(row[-1] for row in train)
    if len(unique_dates) != 60 or last_exit >= SIGNAL:
        raise ValueError('Нарушена зрелость 60 дат подгонки')
    if len({(row[0], row[1]) for row in train}) != len(train):
        raise ValueError('Повтор ключа в обучающей панели')
    x = np.array([row[2:6] for row in train])
    outcomes = np.array([row[6] for row in train])
    current = np.array([row[1:] for row in predict])
    weights = len(dates) / (len(unique_dates) * counts[indexes])
    same_dates = {security_id: {} for security_id in names}
    for signal, security_id, *values in train:
        if security_id in same_dates:
            same_dates[security_id][signal] = values[-2]
    joint_dates = sorted(set.intersection(*(set(returns) for returns in same_dates.values())))
    if not joint_dates:
        raise ValueError('Нет общих месячных исходов на фиксированной корзине')
    realized = np.array([[same_dates[security_id][day] for security_id in names] for day in joint_dates])
    ranks = (rankdata(realized, axis=0, method='average') - 0.5) / len(realized)
    with threadpool_limits(limits=1):
        history = control_forecasts(dates, outcomes, x[:, 1], current[:, 1])['historical'][1]
        ml = boosted_quantiles(x, outcomes, current, weights)
    return {
        'forecast': {'history': history, 'boosted_market': np.clip(np.sort(ml, axis=1), a_min=-1, a_max=None)},
        'joint_dates': joint_dates,
        'last_train_exit': last_exit,
        'ranks': ranks,
        'realized': realized,
        'training_rows': len(dates),
        'training_dates': [str(unique_dates[0]), str(unique_dates[-1])],
    }


def replay_forecast(ranks, quantiles, probabilities, *, left_scale):
    scenario_columns = []
    for u, (lower, median, upper) in zip(ranks.T, quantiles, strict=True):
        values = [max(-1.0, lower - left_scale * (median - lower) / 6),
                  lower, median, upper, upper + (upper - median) / 6]
        scenario_columns.append(np.interp(u, KNOTS, values))
    scenarios = np.column_stack(scenario_columns)
    result = solve_allocation('kelly', scenarios, probabilities, max_weight=0.1, max_risky_weight=0.8,
                              fee_rate=0.0003)
    if not result.success:
        raise ValueError(f'Аллокация недопустима: {result.status}, {result.message}')
    return {
        'scenario_returns': scenarios.round(11).tolist(),
        'weights': result.weights.round(9).tolist(),
        'stock_fraction': round(float(result.weights.sum()), 9),
        'expected_log_gross': round(float(result.objective), 11),
        'minimum_gross': round(float(result.min_gross), 11),
        'optimality_gap': round(float(result.optimality_gap), 12) if result.optimality_gap is not None else None,
    }


def calculate():
    names = basket()
    inputs = aligned_inputs(names)
    ranks = inputs['ranks']
    probabilities = np.full(len(ranks), 1 / len(ranks))
    return {
        'input_sha256': {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                         for path in (FEATURES, HOLDERS, WEIGHTS, HERE / 'PROTOCOL.md')},
        'signal': SIGNAL,
        'security_ids': names,
        'training_rows': inputs['training_rows'],
        'training_dates': inputs['training_dates'],
        'last_train_exit': inputs['last_train_exit'],
        'joint_dates': inputs['joint_dates'],
        'joint_historical_returns': inputs['realized'].round(11).tolist(),
        'joint_probabilities': probabilities.tolist(),
        'ranks': ranks.tolist(),
        'forecasts': {name: quantiles.round(11).tolist() for name, quantiles in inputs['forecast'].items()},
        'allocations': {name: {tail: replay_forecast(ranks, quantiles, probabilities, left_scale=scale)
                               for tail, scale in (('base', 1), ('expanded_left_tail', 2))}
                        for name, quantiles in inputs['forecast'].items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Пересчет совместных сценариев и весов расходится с result.json\n')
        print('Совместные сценарии и веса Келли совпали')
    else:
        print(content, end='')


if __name__ == '__main__':
    main()
