"""Compare fixed and rolling mixtures on the published S04 holder target."""

import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import combinations
import json
from math import ceil, isclose, isfinite
from pathlib import Path
from platform import python_version

import duckdb
import numpy as np
from scipy import __version__ as scipy_version
from sklearn import __version__ as sklearn_version
from threadpoolctl import __version__ as threadpoolctl_version

from research.mop_dynamic_policy.forecast_benchmark import verify as benchmark
from research.mop_dynamic_policy.holder_bridge import verify as bridge
from research.mop_dynamic_policy.joint_rank_pilot import verify as pilot
from research.mop_dynamic_policy.quantile_ml import verify as quantile_ml


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA = '8e0fc067de60a38ee51ee78853f7997df732cc0b5fd935b241eb17dfa51b28ec'
WEIGHTS = (0, .25, .5, .75, 1)
METHODS = ('history', 'boosted_market', 'fixed_half', 'adaptive')
CALIBRATION_DATES = 12
BLOCK = 6
RESAMPLES = 10_000
SEED = 20211231


def digest(value):
    encoded = json.dumps(value, separators=(',', ':'), default=str, allow_nan=False).encode()
    return sha256(encoded).hexdigest()


def file_info(path):
    return {'path': path.resolve().relative_to(HERE.parents[2]).as_posix(),
            'sha256': sha256(path.read_bytes()).hexdigest()}


def require_unique(connection, table):
    rows, keys = connection.execute(f'''
        SELECT count(*), count(DISTINCT (CAST(signal_date AS DATE), security_id)) FROM {table}
    ''').fetchone()
    if rows != keys:
        raise ValueError(f'Повтор ключа в {table}')


def predict():
    with duckdb.connect() as connection:
        connection.read_parquet(str(bridge.FEATURES)).create_view('features')
        require_unique(connection, 'features')
        signals = [day for day, in connection.execute('''
            SELECT DISTINCT CAST(signal_date AS DATE) FROM features
            WHERE year(signal_date) BETWEEN 2018 AND 2021 ORDER BY 1
        ''').fetchall()]
        keys = defaultdict(list)
        for signal, key in connection.execute('''
            SELECT CAST(signal_date AS DATE), security_id FROM features
            WHERE year(signal_date) BETWEEN 2018 AND 2021
              AND isfinite(momentum_21) AND isfinite(volatility_21_annualized)
              AND volatility_21_annualized > 0 AND isfinite(relative_volume_20) AND isfinite(atr_14_pct)
            ORDER BY 1, 2
        ''').fetchall():
            keys[signal].append(key)
    if list(keys) != signals:
        raise ValueError('На одной из дат не найдено допустимых признаков')

    curves, receipts = {}, {}
    for signal, names in keys.items():
        fit = pilot.fit_holder(names, signal)
        training = fit['training_observations']
        if any(not prior < end < signal for prior, *_, end in training):
            raise ValueError(f'{signal}: в подгонке есть незрелая метка')
        forecasts = fit['forecast']
        for method in METHODS[:2]:
            values = forecasts[method]
            if (values.shape != (len(names), len(benchmark.PROBABILITIES)) or not np.isfinite(values).all()
                    or (np.diff(values, axis=1) < 0).any()):
                raise ValueError(f'{signal}/{method}: неполная или некорректная кривая')
        curves[signal] = forecasts
        receipts[signal] = {
            'prediction_rows': len(names), 'prediction_keys_sha256': digest(names),
            'curves_sha256': digest({method: values.tolist() for method, values in forecasts.items()}),
            'training_dates_first_last': fit['training_dates'], 'training_rows': fit['training_rows'],
            'last_training_end': fit['last_train_exit'],
        }
    return keys, curves, receipts


def read_realizations():
    with duckdb.connect() as connection:
        connection.read_parquet(str(bridge.HOLDERS)).create_view('holders')
        require_unique(connection, 'holders')
        rows = connection.execute('''
            SELECT CAST(signal_date AS DATE), security_id, CAST(next_scheduled_session AS DATE),
                   CAST(entry AS DATE), CAST("end" AS DATE), entry_close_usd, exit_close_usd,
                   cash_per_entry_unit, units_at_exit, gross_holder_return_before_costs
            FROM holders WHERE year(signal_date) BETWEEN 2018 AND 2021
              AND outcome_status = 'complete_conditional_holder_path'
              AND isfinite(gross_holder_return_before_costs) ORDER BY 1, 2
        ''').fetchall()
    return {(day, row[0]): row for day, *row in rows}


def common_realizations(day, names, realized):
    indexes, support = [], []
    for index, name in enumerate(names):
        row = realized.get((day, name))
        if row is None:
            continue
        _, scheduled, entry, end, opened, closed, cash, units, outcome = row
        if (not scheduled or entry != scheduled or end is None or not day < entry < end
                or not all(v is not None and isfinite(v) for v in (opened, closed, cash, units))
                or opened <= 0 or closed <= 0 or units <= 0
                or not isclose((closed * units + cash) / opened - 1, outcome, abs_tol=1e-12, rel_tol=1e-12)):
            raise ValueError(f'{day}/{name}: условия входа, цены или итог S04 расходятся')
        indexes.append(index)
        support.append(row)
    return indexes, support


def mix(history, boosted, weight):
    if weight == 0:
        return history
    if weight == 1:
        return boosted
    return history + weight * (boosted - history)


def pinball(residuals, probabilities):
    return np.maximum(probabilities * residuals, (probabilities - 1) * residuals)


def select_weight(past, day):
    mature = [row for row in past if row[1] and all(end < day for end in row[1])][-CALIBRATION_DATES:]
    if len(mature) < CALIBRATION_DATES:
        return None
    objectives = np.mean([row[2] for row in mature], axis=0).tolist()
    selected = min(range(len(WEIGHTS)), key=lambda i: (objectives[i], WEIGHTS[i]))
    return {
        'lambda': WEIGHTS[selected], 'calibration_signals': [row[0] for row in mature],
        'calibration_last_ends': [max(row[1]) for row in mature],
        'calibration_rows': [len(row[1]) for row in mature],
        'q05_pinball_by_lambda': dict(zip(map(str, WEIGHTS), objectives, strict=True)),
    }


def metrics(values, outcomes):
    error = outcomes[:, None] - values
    return {
        'pinball': dict(zip(benchmark.QUANTILES, pinball(error, benchmark.PROBABILITIES).mean(axis=0).tolist(),
                            strict=True)),
        'observed_at_or_below': dict(zip(benchmark.QUANTILES, (error <= 0).mean(axis=0).tolist(), strict=True)),
    }


def evaluate(keys, curves, receipts, realized):
    past, results = [], {}
    for day, names in keys.items():
        choice = select_weight(past, day)
        indexes, support = common_realizations(day, names, realized)
        row = receipts[day] | {'scored_rows': len(support), 'common_price_outcome_support_sha256': digest(support),
                               'adaptive_selection': choice, 'metrics': {}}
        results[day] = row
        if not support:
            continue
        outcomes = np.array([item[-1] for item in support])
        ends = [item[3] for item in support]
        row['last_scored_label_end'] = max(ends)
        history = curves[day]['history'][indexes]
        boosted = curves[day]['boosted_market'][indexes]
        row['metrics'] = {
            'history': metrics(history, outcomes), 'boosted_market': metrics(boosted, outcomes),
            'fixed_half': metrics(mix(history, boosted, .5), outcomes),
        }
        if choice is not None:
            row['metrics']['adaptive'] = metrics(mix(history, boosted, choice['lambda']), outcomes)
        q05 = benchmark.PROBABILITIES[0]
        losses = [pinball(outcomes - mix(history[:, 0], boosted[:, 0], weight), q05).mean()
                  for weight in WEIGHTS]
        row['realized_q05_pinball_by_lambda'] = dict(zip(map(str, WEIGHTS), map(float, losses), strict=True))
        past.append((day, ends, losses))
    return results


def aggregate(rows, methods):
    return {
        'first_signal': next(iter(rows)), 'last_signal': next(reversed(rows)), 'dates': len(rows),
        'scored_rows': sum(row['scored_rows'] for row in rows.values()),
        'metrics': {method: {
            statistic: {q: float(np.mean([row['metrics'][method][statistic][q] for row in rows.values()]))
                        for q in benchmark.QUANTILES}
            for statistic in ('pinball', 'observed_at_or_below')
        } for method in methods},
    }


def paired_intervals(rows):
    length = len(rows)
    rng = np.random.default_rng(SEED)
    starts = rng.integers(length, size=(RESAMPLES, ceil(length / BLOCK)))
    indexes = ((starts[:, :, None] + np.arange(BLOCK)) % length).reshape(RESAMPLES, -1)[:, :length]
    losses = {method: np.array([row['metrics'][method]['pinball']['q05'] for row in rows.values()])
              for method in METHODS}
    results = {}
    for reference, method in combinations(METHODS, 2):
        difference = losses[method] - losses[reference]
        results[f'{method}_minus_{reference}'] = {
            'mean': float(difference.mean()),
            'interval_95': np.quantile(difference[indexes].mean(axis=1), (.025, .975)).tolist(),
        }
    return {'block_dates': BLOCK, 'resamples': RESAMPLES, 'seed': SEED, 'paired_q05': results}


def run():
    protocol = file_info(HERE / 'PROTOCOL.md')
    if protocol['sha256'] != PROTOCOL_SHA:
        raise ValueError('Изменился протокол, зафиксированный до расчета')
    keys, curves, receipts = predict()
    results = evaluate(keys, curves, receipts, read_realizations())
    scored = {day: row for day, row in results.items() if row['scored_rows']}
    common = {day: row for day, row in scored.items() if 'adaptive' in row['metrics']}
    fixed_full = aggregate(scored, METHODS[:3])
    support_receipt = bridge.HERE / 'result.json'
    accepted = json.loads(support_receipt.read_text(encoding='utf-8'))['scored_support_2018_2021']
    if (fixed_full['scored_rows'], fixed_full['dates']) != (accepted['rows'], accepted['dates']):
        raise ValueError('Общая оценочная поддержка отличается от принятых входов S04')
    return {
        'inputs': [protocol, *map(file_info, (Path(__file__), bridge.FEATURES, bridge.HOLDERS, support_receipt,
                                             Path(pilot.__file__), Path(benchmark.__file__),
                                             Path(quantile_ml.__file__)))],
        'versions': {'python': python_version(), 'numpy': np.__version__, 'duckdb': duckdb.__version__,
                     'scikit_learn': sklearn_version, 'scipy': scipy_version, 'threadpoolctl': threadpoolctl_version},
        'prediction_signals': len(keys), 'prediction_rows': sum(map(len, keys.values())),
        'by_signal': {str(day): row for day, row in results.items()},
        'common_support': aggregate(common, METHODS), 'fixed_full_support': fixed_full,
        'common_support_uncertainty': paired_intervals(common),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    result = json.dumps(run(), ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n'
    if not check:
        print(result, end='')
    elif result != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Пересчет смеси прогнозов S04 разошелся с квитанцией\n')
    else:
        print('Пересчет смеси прогнозов S04 совпал')


if __name__ == '__main__':
    main()
