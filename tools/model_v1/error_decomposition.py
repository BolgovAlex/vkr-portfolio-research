"""Post-freeze descriptive decomposition of equal-month forecast MSE."""
from pathlib import Path

import numpy as np
import pandas as pd

from common import KEYS, ROOT, dump, load_context, make_fold, read, sha

RUNS = ROOT / 'runs/model_v1'
MODELS = {'base': ['historical', 'ridge_raw', 'ridge_market', 'hgb_raw'],
          'neural': ['mlp_primary', 'mlp_adam'],
          'stacking': ['mean3', 'stack3', 'mean4', 'stack4']}


def merge_forecasts(panel, path, models):
    scores = pd.read_parquet(path, columns=KEYS + models)
    scores = scores.loc[scores.signal_date.str[:4].between('2014', '2021')]
    frame = panel.merge(scores, on=KEYS, how='outer', validate='one_to_one', indicator=True)
    if not frame['_merge'].eq('both').all() or not np.isfinite(frame[models].to_numpy()).all():
        raise ValueError(f'Invalid forecast coverage or values: {path}')
    return frame.drop(columns='_merge')


def main():
    ctx = load_context()
    panel = ctx.panel.loc[ctx.panel.signal_date.str[:4].between('2014', '2021'),
                          KEYS + ['y', 'label_observed']].copy()
    inputs = []
    for lane, models in MODELS.items():
        path = RUNS / lane / 'run01/predictions.parquet'
        panel = merge_forecasts(panel, path, models)
        inputs.append(path)

    fallback = {}
    for year in range(2014, 2022):
        path = RUNS / 'base/run01' / f'fold_{year}.json'
        saved = read(path)
        fold = make_fold(ctx, year)
        if any(saved['timing'][key] != fold.audit[key] for key in fold.audit):
            raise ValueError('Pooled forecast lacks verified prior-label provenance')
        window = sorted(fold.train.signal_date.unique())[-60:]
        history = fold.train.loc[fold.train.signal_date.isin(window)]
        expected = history.groupby('signal_date').y.mean().mean()
        if not np.isclose(saved['historical_fallback'], expected, atol=1e-15, rtol=0):
            raise ValueError('Saved pooled forecast differs from past-only historical fallback')
        fallback[str(year)] = saved['historical_fallback']
        inputs.append(path)
    panel['pooled_level_only'] = panel.signal_date.str[:4].map(fallback)

    reference_path = RUNS / 'evaluation/run01/monthly.csv'
    reference = pd.read_csv(reference_path)
    inputs.append(reference_path)
    expected_months = reference.loc[(reference.model == 'historical') & reference.mse.notna()]
    observed = panel.loc[panel.label_observed]
    counts = observed.groupby('signal_date').size()
    if len(counts) != 95 or counts.to_dict() != expected_months.set_index('date').known_rows.to_dict():
        raise ValueError('Observed month or asset counts differ from original evaluation')

    rows = []
    models = sum(MODELS.values(), []) + ['pooled_level_only']
    for date, month in observed.groupby('signal_date', sort=True):
        for name in models:
            errors = month[name] - month.y
            error_mean = errors.mean()
            rows.append({'date': date, 'model': name, 'known_rows': len(month),
                         'mse': np.square(errors).mean(), 'level_mse': error_mean**2,
                         'centered_mse': np.square(errors - error_mean).mean()})
    monthly = pd.DataFrame(rows)
    identity_error = float((monthly.mse - monthly.level_mse - monthly.centered_mse).abs().max())
    comparison = reference.loc[reference.model.isin(models) & reference.mse.notna(), ['date', 'model', 'mse']]
    matched = comparison.merge(monthly, on=['date', 'model'], validate='one_to_one', suffixes=('_original', ''))
    if len(matched) != 95 * (len(models) - 1):
        raise ValueError('Original evaluation lacks expected model-months')
    original_error = float((matched.mse_original - matched.mse).abs().max())
    if max(identity_error, original_error) > 1e-14:
        raise ValueError('MSE identity or original-evaluation equality failed')

    summary = monthly.groupby('model')[['mse', 'level_mse', 'centered_mse']].mean()
    baseline = summary.loc['historical']
    summary[['gain_mse', 'gain_level_mse', 'gain_centered_mse']] = baseline - summary
    summary['r2_vs_historical'] = summary.gain_mse / baseline.mse
    summary['level_contribution_to_r2'] = summary.gain_level_mse / baseline.mse
    summary['centered_contribution_to_r2'] = summary.gain_centered_mse / baseline.mse
    out = RUNS / 'diagnostics/run01'
    out.mkdir(parents=True, exist_ok=False)
    monthly.to_csv(out / 'monthly.csv', index=False)
    summary.to_csv(out / 'summary.csv')
    dump(out / 'run.json', {
        'scope': 'Extra descriptive post-freeze exploration on the same evaluated outcomes. No tuning or fits.',
        'pooled_definition': 'One saved past-only historical_fallback per annual fold, constant across all assets.',
        'months': len(counts), 'observed_rows': len(observed),
        'identity_max_abs_error': identity_error, 'original_mse_max_abs_error': original_error,
        'pooled_fallback_by_year': fallback,
        'inputs': {path.relative_to(ROOT).as_posix(): sha(path) for path in inputs} | ctx.hashes,
        'code_sha256': sha(Path(__file__)),
        'outputs': {name: sha(out / name) for name in ('monthly.csv', 'summary.csv')},
    })
    print(summary.loc[['historical', 'stack3', 'stack4', 'pooled_level_only']].to_string())


if __name__ == '__main__':
    main()
