"""Run the frozen chronological forecast ensembles on release v1."""
import argparse
import json
from pathlib import Path
import traceback

import numpy as np
import pandas as pd

from common import KEYS, dump, finish_run, key_hash, load_context, make_fold, sha, start_run, utc_now
from stacking import fit_ridge_stack, predict_ridge_stack, temporal_meta_training

BASE = ['historical', 'momentum', 'ridge_raw', 'hgb_raw', 'ridge_market']
NEURAL = ['mlp_primary', 'mlp_adam']
PROVENANCE = ['base_fit_at_utc', 'train_label_available_max_at_utc', 'train_label_end_max_date']
LABELS = ['y', 'label_end_date', 'label_available_at_utc']


def join_exact(left, right, source):
    result = left.merge(right, on=KEYS, how='outer', validate='one_to_one', indicator=True)
    counts = result['_merge'].value_counts().to_dict()
    if not result['_merge'].eq('both').all():
        raise ValueError(f'{source} key mismatch: {counts}')
    return result.drop(columns='_merge')


def forecast_input(path, expected, predictions, signal_timestamp=False):
    columns = KEYS + PROVENANCE + predictions
    if signal_timestamp:
        columns += ['signal_at_utc']
    incoming = pd.read_parquet(path, columns=columns)
    rename = {name: name + '_supplied' for name in PROVENANCE}
    if signal_timestamp:
        rename['signal_at_utc'] = 'signal_at_utc_supplied'
    joined = join_exact(expected, incoming.rename(columns=rename), path)
    for name, supplied in rename.items():
        if not pd.to_datetime(joined[name], utc=True).eq(pd.to_datetime(joined[supplied], utc=True)).all():
            raise ValueError(f'{path} {name} differs from the release fold')
    # Momentum is only an ordering comparator and does not enter either ensemble.
    finite_columns = [name for name in predictions if name != 'momentum']
    if not np.isfinite(joined[finite_columns].to_numpy(float)).all():
        raise ValueError(f'{path} contains non-finite forecasts')
    return joined[KEYS + predictions]


def assemble(ctx, base_path, neural_path):
    expected = []
    for entry in ctx.schedule:
        fold = make_fold(ctx, entry['year'])
        keys = fold.predict[KEYS + ['signal_at_utc']].copy()
        for name in PROVENANCE:
            keys[name] = fold.audit[name]
        expected.append(keys)
    expected = pd.concat(expected, ignore_index=True)
    fit_at = pd.to_datetime(expected.base_fit_at_utc, utc=True)
    signals = pd.to_datetime(expected.signal_at_utc, utc=True)
    for name in PROVENANCE[1:]:
        train_max = pd.to_datetime(expected[name], utc=True)
        if not ((train_max < fit_at) & (fit_at < signals)).all():
            raise ValueError(f'Invalid base chronology for {name}')
    base = forecast_input(base_path, expected, BASE, signal_timestamp=True)
    neural = forecast_input(neural_path, expected, NEURAL)
    inputs = join_exact(join_exact(expected, base, 'base'), neural, 'neural')
    panel = ctx.panel.loc[ctx.panel.signal_date.str[:4].astype(int).ge(ctx.config['calendar']['oof_start'])]
    return join_exact(inputs, panel[KEYS + LABELS], 'release labels').sort_values(
        ['signal_date', 'security_id', 'source_symbol']
    ).reset_index(drop=True)


def run(ctx, out, base_path, neural_path):
    fit_log = out / 'fit_attempts.jsonl'

    def log(record):
        with fit_log.open('a', encoding='utf8') as stream:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False, default=str) + '\n')

    inputs = {name: {'path': str(path.resolve()), 'sha256': sha(path)}
              for name, path in [('base', base_path), ('neural', neural_path)]}
    dump(out / 'forecast_inputs.json', inputs)
    forecasts = assemble(ctx, base_path, neural_path)
    for source in inputs.values():
        if sha(Path(source['path'])) != source['sha256']:
            raise ValueError(f"Forecast file changed while reading: {source['path']}")
    spec = ctx.config['stacking']
    calendar = ctx.config['calendar']
    eval_years = set(range(calendar['eval_start'], calendar['end'] + 1))
    years = forecasts.signal_date.str[:4].astype(int)
    audits = []
    predictions = []
    for entry in ctx.schedule:
        year = entry['year']
        if year not in eval_years:
            continue
        fit_at = entry['fit_at']
        history = forecasts.loc[years.lt(year)]
        current = forecasts.loc[years.eq(year)].drop(columns=LABELS)
        if current.empty or not pd.to_datetime(current.signal_at_utc, utc=True).gt(pd.Timestamp(fit_at)).all():
            raise ValueError(f'Invalid target forecast window for {year}')
        output = current[KEYS + ['signal_at_utc']].copy()
        output['meta_fit_at_utc'] = fit_at
        for library, columns in spec['libraries'].items():
            training, audit = temporal_meta_training(
                history, fit_at, 'y', columns, spec['min_dates'],
                base_train_available_max_column='train_label_available_max_at_utc'
            )
            audit.update(year=year, library=library, prediction_rows=len(current),
                         prediction_dates=int(current.signal_date.nunique()), prediction_key_sha256=key_hash(current))
            attempt = {**audit, 'alpha': spec['alpha'], 'columns': columns, 'started_at': utc_now()}
            log({**attempt, 'status': 'started'})
            try:
                fitted = fit_ridge_stack(training, columns, 'y', spec['alpha'])
                if fitted['training_key_sha256'] != audit['training_key_sha256']:
                    raise ValueError('Meta training digest mismatch')
                output[f'mean{library}'] = current[columns].mean(axis=1, skipna=False)
                output[f'stack{library}'] = predict_ridge_stack(fitted, current)
                weight_path = out / f'{year}_stack{library}_weights.json'
                dump(weight_path, fitted)
                audit['weights_file'] = weight_path.name
                audit['weights_sha256'] = sha(weight_path)
                dump(out / f'{year}_stack{library}_audit.json', audit)
                audits.append(audit)
                log({**attempt, 'status': 'completed', 'ended_at': utc_now()})
            except BaseException as error:
                log({**attempt, 'status': 'failed', 'ended_at': utc_now(), 'error': repr(error)})
                raise
        predictions.append(output)
    all_predictions = pd.concat(predictions, ignore_index=True)
    join_exact(forecasts.loc[years.isin(eval_years), KEYS], all_predictions[KEYS], 'ensemble output')
    methods = [f'{method}{size}' for size in spec['libraries'] for method in ('mean', 'stack')]
    if not np.isfinite(all_predictions[methods].to_numpy(float)).all():
        raise ValueError('Non-finite ensemble forecasts')
    if len(audits) != ctx.config['budget']['meta_fits']:
        raise ValueError('Unexpected completed meta-fit count')
    all_predictions.to_parquet(out / 'predictions.parquet', index=False, compression='zstd')
    dump(out / 'audits.json', audits)
    return {'status': 'completed', 'forecast_inputs': inputs, 'models_fitted': len(audits),
            'prediction_rows': len(all_predictions), 'prediction_key_sha256': key_hash(all_predictions),
            'prediction_dates': int(all_predictions.signal_date.nunique()),
            'methods': methods, 'oof_rows': len(forecasts), 'oof_key_sha256': key_hash(forecasts)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True, type=Path)
    parser.add_argument('--neural', required=True, type=Path)
    args = parser.parse_args()
    ctx = load_context()
    out = start_run(ctx, 'stacking')
    try:
        details = run(ctx, out, args.base, args.neural)
    except BaseException as error:
        failure = {'status': 'failed', 'error': repr(error), 'traceback': traceback.format_exc()}
        dump(out / 'failure.json', failure)
        finish_run(out, ctx, failure)
        raise
    finish_run(out, ctx, details)
    print(json.dumps({'out': str(out), **details}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
