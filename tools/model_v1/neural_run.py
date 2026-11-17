"""Execute the fixed S05 v1 MLP folds after the common prefit freeze."""
import argparse
from dataclasses import replace
import json
import traceback

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from common import (
    KEYS, date_weights, dump, finish_run, key_hash, load_context,
    make_fold, prep, start_run, training_prefix, utc_now,
)
from neural import NumpyMLP, fit_mlp, gradient_check


def inner_split(train, months, fit_time):
    dates = sorted(train.signal_date.unique())
    if len(dates) <= months:
        raise ValueError('Too few completed dates for the inner diagnostic')
    validation_dates = dates[-months:]
    validation = train.loc[train.signal_date.isin(validation_dates)].copy()
    boundary = f'{validation_dates[0]}T{fit_time}+00:00'
    inner_train = training_prefix(train, boundary)
    if inner_train.empty or set(inner_train.signal_date) & set(validation_dates):
        raise ValueError('Invalid chronological inner fold')
    return inner_train, validation, boundary


def log(path, record):
    with path.open('a', encoding='utf8') as handle:
        handle.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')


def run_fit(ctx, out, year, kind, train, fit_at, validation=None):
    stem = f'{year}_{kind}'
    seed = ctx.config['seed'] + year + (10000 if kind == 'inner' else 0)
    config = ctx.config['neural']
    attempt = {
        'year': year, 'kind': kind, 'seed': seed, 'fit_at_utc': fit_at,
        'train_rows': len(train), 'train_dates': int(train.signal_date.nunique()),
        'train_signal_first': str(train.signal_date.min()),
        'train_signal_last': str(train.signal_date.max()),
        'train_label_available_max_at_utc': pd.to_datetime(train.label_available_at_utc, utc=True).max().isoformat(),
        'train_label_end_max_date': str(train.label_end_date.max()),
        'training_key_sha256': key_hash(train), 'started_at': utc_now(),
    }
    if validation is not None:
        attempt.update(
            validation_rows=len(validation), validation_key_sha256=key_hash(validation),
            validation_dates=sorted(validation.signal_date.unique().tolist()),
        )
    attempts_file = out / 'fit_attempts.jsonl'
    log(attempts_file, {**attempt, 'status': 'started'})
    try:
        scaler = prep(train, ctx.predictors)
        dump(out / f'{stem}_preprocessor.json', scaler.state)
        monitoring = None
        if validation is not None:
            monitoring = (
                scaler.transform(validation), validation.y.to_numpy(float),
                date_weights(validation),
            )
        model, report, adam = fit_mlp(
            scaler.transform(train), train.y.to_numpy(float), seed,
            config=config, sample_weight=date_weights(train), validation=monitoring,
            progress=lambda row: log(out / f'{stem}_curve.jsonl', row),
        )
        report['stationary'] = report['gradient_inf'] <= config['certificate_gradient_inf']
        path = out / f'{stem}_checkpoint.npz'
        model.save(path, adam)
        restored = NumpyMLP.load(path)
        with np.load(path, allow_pickle=False) as archive:
            restored_adam = archive['adam_theta']
        if not np.array_equal(restored.theta, model.theta) or not np.array_equal(restored_adam, adam):
            raise ValueError('Saved MLP checkpoint differs from fitted parameters')
        dump(out / f'{stem}_optimizer.json', report)
        completed = {
            **attempt, 'status': 'completed', 'ended_at': utc_now(),
            'stationary': report['stationary'], 'optimizer_success': report['optimizer_success'],
            'gradient_inf': report['gradient_inf'], 'objective': report['objective'],
            'phases': report['phases'], 'checkpoint': path.name,
        }
        log(attempts_file, completed)
        print(json.dumps(completed), flush=True)
        return restored, replace(restored, theta=restored_adam), scaler, completed
    except BaseException as error:
        log(attempts_file, {
            **attempt, 'status': 'failed', 'ended_at': utc_now(),
            'error': repr(error), 'traceback': traceback.format_exc(),
        })
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.check:
        result = gradient_check()
        print(json.dumps(result))
        return int(result['status'] != 'PASS')

    ctx = load_context()
    out = start_run(ctx, 'neural')
    audits, parts = [], []
    try:
        with threadpool_limits(limits=1):
            for entry in ctx.schedule:
                year = entry['year']
                fold = make_fold(ctx, year)
                model, adam, scaler, audit = run_fit(
                    ctx, out, year, 'outer', fold.train, entry['fit_at'],
                )
                forecast = fold.predict[KEYS].copy()
                for field in ('base_fit_at_utc', 'train_label_available_max_at_utc', 'train_label_end_max_date'):
                    forecast[field] = fold.audit[field]
                predictors = scaler.transform(fold.predict)
                forecast['mlp_primary'] = model.predict(predictors)
                forecast['mlp_adam'] = adam.predict(predictors)
                parts.append(forecast)
                dump(out / f'{year}_fold_audit.json', fold.audit)
                audits.append(audit)
                if year >= ctx.config['calendar']['eval_start']:
                    train, validation, boundary = inner_split(
                        fold.train, ctx.config['neural_diagnostics']['validation_months'],
                        ctx.config['calendar']['fit_time_utc'],
                    )
                    _, _, _, audit = run_fit(ctx, out, year, 'inner', train, boundary, validation)
                    audits.append(audit)
        predictions = pd.concat(parts, ignore_index=True)
        if predictions.duplicated(KEYS).any() or not np.isfinite(predictions[['mlp_primary', 'mlp_adam']]).all().all():
            raise ValueError('Duplicate prediction keys or nonfinite MLP forecasts')
        if len(audits) != ctx.config['budget']['neural_objectives']:
            raise ValueError('Neural objective count differs from the frozen budget')
        predictions.to_parquet(out / 'predictions.parquet', index=False, compression='zstd')
        finish_run(out, ctx, {
            'status': 'completed', 'models_fitted': len(audits), 'fits': audits,
            'prediction_rows': len(predictions), 'prediction_key_sha256': key_hash(predictions),
            'blas_threads': 1,
        })
        print(json.dumps({'status': 'completed', 'out': str(out), 'fits': len(audits)}), flush=True)
    except BaseException as error:
        finish_run(out, ctx, {
            'status': 'failed', 'fits_completed': len(audits),
            'errors': [{'error': repr(error), 'traceback': traceback.format_exc()}],
        })
        raise
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
