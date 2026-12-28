"""Frozen annual comparison of bounded forecasts on the retrospective v1 panel."""

import argparse
import platform
import traceback

import numpy as np
import pandas as pd
import pyarrow

from tools.model_v1.common import KEYS, ROOT, date_weights, dump, key_hash, load_context, read, sha, utc_now


REPORT = ROOT / 'research/stages/s05/final'
PROTOCOL = REPORT / 'protocol.json'
FREEZE = REPORT / 'prefit.json'
RUNS = ROOT / 'runs/s05_final'
CFO = 'operating_cashflow_total_to_assets_end'
CFO_PROVENANCE = 'data/release_v1/fundamentals/issuer_layer_v5/security_monthly_values_and_reasons.parquet'
DESIGN = {
    'fixed_blend': (['blend'], 2),
    'ml_reversal': (['reversal'], 1),
    'ml_cfo': (['cfo'], 1),
    'ml_joint': (['reversal', 'cfo'], 1),
}
MODELS = ['historical', 'level', *DESIGN, 'equal_ensemble']
CODE = ['tools/model_v1/common.py', 'research/studies/model_v1/protocol.json',
        'tools/s05_final/run.py', 'tools/s05_final/verify.py']


def load():
    config = read(PROTOCOL)
    context = load_context()
    release = read(ROOT / context.config['inputs'][0])
    expected = next(entry['sha256'] for entry in release['files'] if entry['path'] == CFO_PROVENANCE)
    if sha(ROOT / CFO_PROVENANCE) != expected:
        raise ValueError('Changed issuer_layer_v5 provenance')
    context.hashes[CFO_PROVENANCE] = expected
    calendar = pd.read_csv(ROOT / context.config['inputs'][4], dtype=str).set_index('session_date')
    first, last = config['calendar']['first_year'], config['calendar']['last_year']
    schedule = []
    for year in range(first, last + 1):
        date = calendar.index[calendar.month.eq(f'{year}-01')].item()
        schedule.append((year, f'{date}T{config["calendar"]["fit_time_utc"]}+00:00'))
    return config, context, calendar, schedule


def ranks(frame, field):
    by_date = frame.groupby('signal_date')[field]
    return ((by_date.rank(method='average') - 0.5) / by_date.transform('count') - 0.5).fillna(0)


def prepare(context, calendar, cutoff):
    columns = KEYS + ['signal_at_utc', 'label_end_date', 'label_available_at_utc',
                      'label_observed', 'y', 'momentum_21', CFO]
    panel = context.panel[columns].copy()
    known = panel.label_observed
    if not panel.signal_date.le(cutoff).all() or not panel.loc[known, 'label_end_date'].le(cutoff).all():
        raise ValueError('Panel extends beyond the development cutoff')
    if not np.isfinite(panel.momentum_21).all() or not np.isfinite(panel.loc[known, 'y']).all():
        raise ValueError('Nonfinite price feature or observed return')
    close = pd.to_datetime(panel.label_end_date.map(calendar.close_at_utc), utc=True)
    available = pd.to_datetime(panel.label_available_at_utc, utc=True)
    signal = pd.to_datetime(panel.signal_at_utc, utc=True)
    expected_available = pd.to_datetime(panel.label_end_date.map(calendar.daily_bar_available_at_utc), utc=True)
    if not (signal[known].lt(close[known]) & close[known].lt(available[known])
            & available[known].eq(expected_available[known])).all():
        raise ValueError('Unexpected v1 outcome availability')
    panel['close_at'] = close
    panel['available_at'] = available
    panel['signal_at'] = signal
    panel['reversal'] = -ranks(panel, 'momentum_21')
    panel['cfo'] = ranks(panel, CFO)
    panel['blend'] = panel.reversal + panel.cfo
    panel['cfo_observed'] = panel[CFO].notna()
    return panel


def prefix(panel, boundary, window):
    eligible = panel.loc[panel.label_observed & panel.signal_at.lt(boundary)
                         & panel.close_at.lt(boundary) & panel.available_at.lt(boundary)]
    dates = sorted(eligible.signal_date.unique())[-window:]
    if len(dates) != window:
        raise ValueError(f'{boundary}: fewer than {window} finished signal dates')
    return eligible.loc[eligible.signal_date.isin(dates)].copy()


def bounded_coefficients(gram, rhs, upper):
    """Solve strictly convex one- or two-dimensional box-constrained least squares."""
    if len(rhs) == 1:
        return np.clip(rhs / gram[0, 0], 0, upper)
    interior = np.linalg.solve(gram, rhs)
    if np.all((interior >= 0) & (interior <= upper)):
        return interior
    candidates = []
    for fixed in (0, 1):
        other = 1 - fixed
        for bound in (0, upper):
            pair = np.zeros(2)
            pair[fixed] = bound
            pair[other] = np.clip((rhs[other] - gram[other, fixed] * bound) / gram[other, other], 0, upper)
            candidates.append(pair)
    return min(candidates, key=lambda x: x @ gram @ x - 2 * x @ rhs)


def demean(frame, columns):
    return frame[columns] - frame.groupby('signal_date')[columns].transform('mean')


def predict_year(panel, year, fit_time, config, out, attempts):
    boundary = pd.Timestamp(fit_time)
    train = prefix(panel, boundary, config['calendar']['window_months'])
    predict = panel.loc[panel.signal_date.str.startswith(str(year))].copy()
    if set(train.signal_date) & set(predict.signal_date) or not predict.signal_at.gt(boundary).all():
        raise ValueError(f'{year}: forward fold overlap')
    audit = {
        'year': year, 'fit_at_utc': fit_time, 'fit_rows': len(train),
        'fit_months': train.signal_date.nunique(), 'fit_first_signal': train.signal_date.min(),
        'fit_last_signal': train.signal_date.max(), 'last_label_close_utc': train.close_at.max().isoformat(),
        'last_label_available_utc': train.available_at.max().isoformat(), 'fit_keys_sha256': key_hash(train),
        'forecast_keys_sha256': key_hash(predict), 'fit_cfo_rows': int(train.cfo_observed.sum()),
        'forecast_rows': len(predict), 'forecast_months': predict.signal_date.nunique(),
    }
    level = train.groupby('signal_date').y.mean().mean()
    predict['level'] = level
    predict['historical'] = predict.security_id.map(train.groupby('security_id').y.mean()).fillna(level)
    train_w = date_weights(train) / len(train)
    relative_y = demean(train, ['y']).y.to_numpy()
    for model, (fields, penalty_factor) in DESIGN.items():
        attempt = {**audit, 'model': model, 'fields': fields, 'status': 'started'}
        attempts.append(attempt)
        dump(out / 'attempts.json', attempts)
        design = demean(train, fields).to_numpy()
        penalty = penalty_factor * config['budget']['ridge']
        gram = design.T @ (train_w[:, None] * design) + penalty * np.eye(len(fields))
        rhs = design.T @ (train_w * relative_y)
        coefficients = bounded_coefficients(gram, rhs, config['budget']['upper_slope'])
        predict[model] = level + demean(predict, fields).to_numpy() @ coefficients
        attempt.update(status='complete', coefficients=dict(zip(fields, coefficients.tolist())),
                       regularization=penalty, fit_common_level=float(level))
        dump(out / 'attempts.json', attempts)
    predict['equal_ensemble'] = 0.5 * (predict.ml_reversal + predict.ml_cfo)
    predict['fit_at_utc'] = fit_time
    return predict[KEYS + ['signal_at_utc', 'fit_at_utc', 'cfo_observed', 'label_observed',
                          'label_end_date', 'label_available_at_utc', 'y', 'reversal', 'cfo', *MODELS]]


def paired_bootstrap(deltas, rng, blocks=6, replicates=5000):
    sample_size = len(deltas)
    starts = rng.integers(0, sample_size, size=(replicates, (sample_size + blocks - 1) // blocks))
    indices = (starts[:, :, None] + np.arange(blocks)) % sample_size
    sample = indices.reshape(replicates, -1)[:, :sample_size]
    return deltas[sample].mean(axis=1)


def evaluate(predictions, config, out):
    observed = predictions.loc[predictions.label_observed]
    summaries, metrics, calibration, slopes, contrasts = [], [], [], [], []
    for support, data in [('all', observed), ('observed_cfo', observed.loc[observed.cfo_observed])]:
        for model in MODELS:
            for date, group in data.groupby('signal_date'):
                pred, fact = group[model], group.y
                error = pred - fact
                fact_rank, pred_rank = fact.rank(), pred.rank()
                corr = pred_rank.corr(fact_rank) if pred.nunique() > 1 and fact.nunique() > 1 else None
                metrics.append({'support': support, 'model': model, 'date': date, 'rows': len(group),
                                'mse': (error ** 2).mean(), 'relative_mse': ((error - error.mean()) ** 2).mean(),
                                'level_squared_error': error.mean() ** 2, 'mae': error.abs().mean(),
                                'bias': error.mean(), 'rank_ic': corr})
        for model in MODELS:
            x, y = data[model].to_numpy(), data.y.to_numpy()
            weights = date_weights(data) / len(data)
            x_center = x - weights @ x
            y_center = y - weights @ y
            within = demean(data, [model, 'y'])
            xx, yy = within[model].to_numpy(), within.y.to_numpy()
            for kind, a, b in [('raw', x_center, y_center), ('relative', xx, yy)]:
                variance = weights @ (a ** 2)
                slope = (weights @ (a * b)) / variance if variance > 1e-20 else None
                intercept = (weights @ y - slope * (weights @ x)) if kind == 'raw' and slope is not None else None
                slopes.append({'support': support, 'model': model, 'kind': kind, 'slope': slope,
                               'intercept': intercept, 'forecast_variance': variance})
    for model in MODELS:
        groups = predictions.groupby('signal_date')[model]
        buckets = np.floor(5 * ((groups.rank(method='average') - 0.5) / groups.transform('size'))).astype(int) + 1
        groups = predictions.assign(bucket=buckets).groupby(['signal_date', 'bucket'])
        month_stats = groups.agg(eligible=('y', 'size'), observed=('y', 'count'))
        known = predictions.assign(bucket=buckets).loc[predictions.label_observed].copy()
        known['error'] = known[model] - known.y
        known_group = known.groupby(['signal_date', 'bucket'])
        month_stats = month_stats.join(known_group.agg(forecast=(model, 'mean'), actual=('y', 'mean'),
                                                       bias=('error', 'mean'))).reset_index()
        for bucket, group in month_stats.groupby('bucket'):
            calibration.append({'model': model, 'quintile': bucket, 'months': len(group),
                                'months_with_outcome': group.actual.count(), 'eligible_rows': group.eligible.sum(),
                                'observed_rows': group.observed.sum(), 'forecast': group.forecast.mean(),
                                'actual': group.actual.mean(), 'bias': group.bias.mean()})
    monthly = pd.DataFrame(metrics)
    overall = [('all_years', monthly)]
    for start, end in config['calendar']['blocks']:
        overall.append((f'{start}-{end}', monthly.loc[monthly.date.str[:4].between(str(start), str(end))]))
    for label, subsample in overall:
        for (support, model), group in subsample.groupby(['support', 'model']):
            values = group[['mse', 'relative_mse', 'level_squared_error', 'mae', 'bias', 'rank_ic']].mean()
            summaries.append({'period': label, 'support': support, 'model': model,
                              'months': len(group), 'rows': group.rows.sum(), **values.to_dict()})
    wide = monthly.loc[monthly.support.eq('all')].pivot(index='date', columns='model', values='mse')
    controls = config['evaluation']['paired_controls']
    differences = wide[controls].subtract(wide.ml_joint, axis=0)
    dates = pd.PeriodIndex(differences.index, freq='M')
    if len(dates) != len(pd.period_range(dates.min(), dates.max(), freq='M')):
        raise ValueError('Block bootstrap requires consecutive observed months')
    rng = np.random.default_rng(config['seed'])
    boot = paired_bootstrap(differences.to_numpy(), rng)
    tail = 0.05 / (2 * len(controls))
    for col, control in enumerate(controls):
        lower, upper = np.quantile(boot[:, col], [tail, 1 - tail])
        blocks = {f'{start}-{end}': differences.loc[(dates.year >= start) & (dates.year <= end), control].mean()
                  for start, end in config['calendar']['blocks']}
        contrasts.append({'candidate': 'ml_joint', 'control': control, 'difference': differences[control].mean(),
                          'lower': lower, 'upper': upper, **blocks})
    for name, rows in [('monthly', monthly), ('summary', summaries), ('quintile_calibration', calibration),
                       ('calibration_slopes', slopes), ('contrasts', contrasts)]:
        pd.DataFrame(rows).to_csv(out / f'{name}.csv', index=False)

    primary = [row for row in contrasts if row['control'] in config['evaluation']['primary_controls']]
    passed = all(row['lower'] > 0 and all(row[f'{start}-{end}'] > 0
                 for start, end in config['calendar']['blocks']) for row in primary)
    matched = monthly.loc[monthly.support.eq('observed_cfo')].pivot(index='date', columns='model', values='mse')
    cfo_difference = float((matched.ml_reversal - matched.ml_joint).mean())
    max_difference = float((predictions.ml_joint - predictions.fixed_blend).abs().max())
    decision = {
        'candidate': 'ml_joint',
        'recommendation': 'portfolio_comparison' if passed else (
            'single_separate_s09_sensitivity' if max_difference >= 1e-10 else 'no_distinct_numeric_candidate'),
        'main_gate_passed': passed, 'maximum_absolute_difference_from_fixed_blend': max_difference,
        'incremental_cfo_effect_confirmed': cfo_difference > 0 and next(
            row['lower'] for row in contrasts if row['control'] == 'ml_reversal') > 0,
        'cfo_common_support_mse_difference': cfo_difference,
    }
    dump(out / 'decision.json', decision)
    return decision


def freeze():
    if FREEZE.exists() or (RUNS.exists() and any(RUNS.iterdir())):
        raise FileExistsError('Freeze already recorded or run exists')
    config, context, _, schedule = load()
    dump(FREEZE, {'protocol_id': config['id'], 'frozen_at_utc': utc_now(), 'fits_before_freeze': 0,
                  'protocol_sha256': sha(PROTOCOL), 'input_hashes': context.hashes,
                  'code_hashes': {name: sha(ROOT / name) for name in CODE}, 'schedule': schedule})


def run():
    config, context, calendar, schedule = load()
    prefit = read(FREEZE)
    code = {name: sha(ROOT / name) for name in CODE}
    if (prefit['input_hashes'] != context.hashes or prefit['code_hashes'] != code
            or prefit['schedule'] != [list(row) for row in schedule] or prefit['protocol_sha256'] != sha(PROTOCOL)):
        raise ValueError('Frozen protocol, input, code or schedule changed')
    RUNS.mkdir(parents=True, exist_ok=True)
    out = RUNS / f'run{1 + len(tuple(RUNS.glob("run[0-9][0-9]"))):02d}'
    out.mkdir()
    record = read(ROOT / 'research/contracts/experiment_template.json')
    record.update(run_id=out.name, status='started', question_id='S05', reason_for_run=config['question'],
                  stage='development', protocol_id=config['id'], code_version_or_hash=code,
                  input_hashes=context.hashes, data_period=[config['calendar']['training_first'],
                  config['calendar']['last_label_session']], fit_label_cutoff=config['calendar']['timing'],
                  configuration=config, seed=config['seed'], started_at=utc_now(),
                  versions={'python': platform.python_version(), 'numpy': np.__version__,
                            'pandas': pd.__version__, 'pyarrow': pyarrow.__version__})
    dump(out / 'run.json', record)
    attempts = []
    try:
        panel = prepare(context, calendar, config['calendar']['last_label_session'])
        forecasts = [predict_year(panel, year, fit_time, config, out, attempts) for year, fit_time in schedule]
        predictions = pd.concat(forecasts, ignore_index=True)
        if predictions.duplicated(KEYS).any() or not np.isfinite(predictions[MODELS]).to_numpy().all():
            raise ValueError('Duplicate or nonfinite forecasts')
        budget = config['budget']
        if len(attempts) != budget['annual_ml_fits'] + budget['annual_control_scale_fits']:
            raise ValueError('Unexpected fit count')
        predictions.to_parquet(out / 'predictions.parquet', index=False)
        transfer = predictions[KEYS + ['signal_at_utc', 'fit_at_utc', 'level', 'historical', 'fixed_blend', 'ml_joint']].copy()
        transfer['relative_fixed_blend'] = transfer.fixed_blend - transfer.level
        transfer['relative_ml_joint'] = transfer.ml_joint - transfer.level
        transfer.to_parquet(out / 'transfer.parquet', index=False)
        decision = evaluate(predictions, config, out)
        record.update(status='complete', metrics={**decision, 'fit_attempts': len(attempts),
                      'forecast_rows': len(predictions), 'forecast_months': int(predictions.signal_date.nunique()),
                      'observed_rows': int(predictions.label_observed.sum()),
                      'observed_months': int(predictions.loc[predictions.label_observed, 'signal_date'].nunique()),
                      'unknown_outcomes': int((~predictions.label_observed).sum())})
    except Exception:
        error = traceback.format_exc()
        record.update(status='failed', errors=[error])
        if attempts and attempts[-1]['status'] == 'started':
            attempts[-1].update(status='failed', error=error)
            dump(out / 'attempts.json', attempts)
        raise
    finally:
        record.update(ended_at=utc_now(), outputs=[{'path': p.name, 'bytes': p.stat().st_size, 'sha256': sha(p)}
                      for p in sorted(out.iterdir()) if p.is_file() and p.name != 'run.json'])
        dump(out / 'run.json', record)
    print(out.relative_to(ROOT), record['metrics'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['freeze', 'run'])
    args = parser.parse_args()
    {'freeze': freeze, 'run': run}[args.action]()
