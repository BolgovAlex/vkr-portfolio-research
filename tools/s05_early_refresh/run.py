"""Compare two frozen S03 feature vintages on the same early S02 forecasts."""

from argparse import ArgumentParser
import json
from pathlib import Path

import numpy as np
import pandas as pd

from tools.data_foundation.early_verified_market_features import DEST, OUT, compare_coverage
from tools.model_v1.common import ROOT, sha
from tools.model_v1.stacking import equal_date_weights
from tools.s05_final.run import paired_bootstrap, ranks
from tools.s05_early_refresh.inputs import build_panel


REPORT = ROOT / 'research/stages/s05/early_refresh'
PROTOCOL = REPORT / 'protocol.json'
PREFIT_COMMIT = 'fae388e0c99564fa989cf5dd1288e2a02df1c7c3'
KEY = ['signal_date', 'archive_ticker']
PRIOR = DEST / 'features.parquet'
ADDITION = OUT / 'yahoo_historical/features.parquet'


def feature_vintages(panel, fields, test):
    prior, _, _, _ = compare_coverage(pd.read_parquet(PRIOR))
    current, _, _, _ = compare_coverage(pd.read_parquet(ADDITION), [PRIOR])
    vintages = {}
    inputs = {}
    for name, features in [('prior', prior), ('expanded', current)]:
        selected = panel[KEY].merge(features[[*KEY, *fields]], on=KEY, validate='one_to_one')
        if not selected[KEY].equals(panel[KEY]):
            raise ValueError(f'Panel keys differ from feature vintage: {name}')
        inputs[name] = selected[fields]
        vintages[name] = pd.DataFrame({field: ranks(selected, field) for field in fields})
    prior_input, new_input = inputs['prior'], inputs['expanded']
    pd.testing.assert_frame_equal(prior_input.loc[test], new_input.loc[test], check_exact=True)
    pd.testing.assert_frame_equal(vintages['prior'].loc[test], vintages['expanded'].loc[test], check_exact=True)
    pd.testing.assert_frame_equal(new_input.where(prior_input.notna()), prior_input, check_exact=True)
    return vintages, {name: values.notna() for name, values in inputs.items()}


def mature_window(panel, boundary, number_of_months):
    boundary_date = boundary.tz_localize(None)
    known = (panel.signal_date.lt(boundary_date) & panel.label_end_date.lt(boundary_date)
             & panel.available_at_utc.lt(boundary) & panel.y.notna())
    dates = pd.DatetimeIndex(panel.loc[known, 'signal_date'].unique()).sort_values()[-number_of_months:]
    if len(dates) != number_of_months or not (np.diff(dates.to_period('M').asi8) == 1).all():
        raise ValueError(f'Incomplete mature history before {boundary}')
    return panel.loc[known & panel.signal_date.isin(dates)].copy()


def center(values, dates):
    return values - values.groupby(dates).transform('mean')


def training_target(training):
    return training.y - training.groupby('signal_date').y.transform('mean')


def fit_ranked_ridge(design, training, penalty):
    x = center(design.loc[training.index], training.signal_date).to_numpy()
    y = training_target(training).to_numpy()
    weight = equal_date_weights(training.signal_date)
    weighted_x = weight[:, None] * x
    gram = x.T @ weighted_x + penalty * weight.sum() * np.eye(x.shape[1])
    return np.linalg.solve(gram, weighted_x.T @ y)


def forecast_year(panel, vintages, available_features, year, cfg):
    window = cfg['evaluation']['months_per_training_window']
    penalty = cfg['fit']['ridge_alpha_mean_loss']
    boundary = pd.Timestamp(f'{year}-01-01T{cfg["evaluation"]["fit_time_utc"]}', tz='UTC')
    training = mature_window(panel, boundary, window)
    test = panel.loc[panel.signal_date.dt.year.eq(year)].copy()
    scores = test[[*KEY, 'permno', 's02_count', 'label_end_date', 'available_at_utc', 'y', 'outcome_status']].copy()
    scores['fit_at_utc'] = pd.Series(boundary, index=scores.index, dtype='datetime64[ns, UTC]')
    scores['historical'] = test.permno.map(training.assign(residual=training_target(training))
                                          .groupby('permno').residual.mean()).fillna(0.)
    scores['reversal'] = -vintages['prior'].loc[test.index, 'momentum_21']
    coverage = {name: values.loc[training.index] for name, values in available_features.items()}
    fit_summary = {
        'year': year,
        'fit_at_utc': boundary.isoformat(),
        'training_months': int(training.signal_date.nunique()),
        'training_rows': len(training),
        'earliest_signal': training.signal_date.min().date().isoformat(),
        'latest_signal': training.signal_date.max().date().isoformat(),
        'latest_label_end': training.label_end_date.max().date().isoformat(),
        'latest_assumed_label_availability': training.available_at_utc.max().isoformat(),
        'known_feature_cells': {name: values.sum().to_dict() for name, values in coverage.items()},
        'known_feature_shares': {name: values.mean().to_dict() for name, values in coverage.items()},
        'added_known_feature_cells': (coverage['expanded'] & ~coverage['prior']).sum().to_dict(),
        'coefficients': {},
    }
    # Flip outcomes whose assumed maturity is at or beyond the fit timestamp.
    future = panel.available_at_utc.ge(boundary)
    changed = panel.copy()
    changed.loc[future, 'y'] = 99.
    past_training = mature_window(changed, boundary, window)
    pd.testing.assert_frame_equal(past_training, training, check_exact=True)
    for name, design in vintages.items():
        beta = fit_ranked_ridge(design, training, penalty)
        altered_design = design.copy()
        altered_design.loc[panel.signal_date.ge(boundary.tz_localize(None))] = 99.
        pd.testing.assert_frame_equal(altered_design.loc[past_training.index], design.loc[training.index],
                                      check_exact=True)
        scores[name] = center(design.loc[test.index], test.signal_date).to_numpy() @ beta
        fit_summary['coefficients'][name] = dict(zip(design.columns, map(float, beta)))
    fit_summary['mutated_unavailable_label_rows'] = int(future.sum())
    return scores, fit_summary


def month_scores(scores):
    rows = []
    for day, group in scores.groupby('signal_date'):
        known = group.loc[group.y.notna()]
        residual = known.y - known.y.mean()
        observed_rank = known.y.rank()
        row = {'signal_date': day, 'forecasts': len(group), 'observed_labels': len(known)}
        for model in ('prior', 'expanded', 'historical', 'reversal'):
            row[f'rank_ic_{model}'] = known[model].rank().corr(observed_rank)
        for model in ('prior', 'expanded'):
            row[f'mse_residual_{model}'] = float((known[model] - residual).pow(2).mean())
        row['mse_residual_zero'] = float(residual.pow(2).mean())
        row['rank_ic_delta'] = row['rank_ic_expanded'] - row['rank_ic_prior']
        rows.append(row)
    result = pd.DataFrame(rows)
    if not np.isfinite(result.drop(columns='signal_date').to_numpy()).all():
        raise ValueError('Missing or undefined monthly metrics')
    return result


def performance(months, cfg):
    settings = cfg['outcomes']['bootstrap']
    delta = months.rank_ic_delta.to_numpy()
    samples = paired_bootstrap(delta, np.random.default_rng(settings['seed']),
                               blocks=settings['block_months'], replicates=settings['replicates'])
    bounds = np.quantile(samples, [settings['alpha'] / 2, 1 - settings['alpha'] / 2])
    metrics = months.filter(regex=r'^(rank_ic_|mse_residual_)')
    return {
        'date_level_means': metrics.mean().to_dict(),
        'yearly_means': {str(year): metrics.loc[group.index].mean().to_dict()
                         for year, group in months.groupby(months.signal_date.dt.year)},
        'paired_rank_ic_circular_block_ci': [float(bound) for bound in bounds],
        'positive_lower_bound': bool(bounds[0] > 0),
    }


def run(inputs, replay, output, check):
    cfg = json.loads(PROTOCOL.read_bytes())
    panel = build_panel(inputs, replay)
    calendar = cfg['evaluation']
    test = panel.signal_date.between(calendar['first_signal'], calendar['last_signal'])
    observed_dates = panel.loc[test, 'signal_date'].drop_duplicates()
    if (len(observed_dates) != calendar['months']
            or observed_dates.iloc[0].date().isoformat() != calendar['first_signal']
            or observed_dates.iloc[-1].date().isoformat() != calendar['last_signal']):
        raise ValueError('Evaluation dates differ from the frozen protocol')
    vintages, available_features = feature_vintages(panel, cfg['market_fields'], test)
    results = [forecast_year(panel, vintages, available_features, year, cfg) for year in calendar['fit_years']]
    forecasts = pd.concat([result[0] for result in results], ignore_index=True)
    if not forecasts[KEY].equals(panel.loc[test, KEY].reset_index(drop=True)):
        raise ValueError('Changed forecast support')
    months = month_scores(forecasts)
    source_files = [PRIOR, ADDITION, OUT / 'broad_development_features.parquet',
                    OUT / 'early_dated_candle_features.parquet']
    report = {
        'prefit_commit': PREFIT_COMMIT,
        'protocol_sha256': sha(PROTOCOL),
        'input_sha256': {**panel.attrs['input_sha256'],
                         **{path.relative_to(ROOT).as_posix(): sha(path) for path in source_files}},
        'panel_rows': len(panel),
        'panel_months': int(panel.signal_date.nunique()),
        'panel_observed_rows': int(panel.y.notna().sum()),
        'forecast_rows': len(forecasts),
        'forecast_months': len(months),
        'observed_evaluation_labels': int(forecasts.y.notna().sum()),
        'unknown_evaluation_outcomes': forecasts.loc[forecasts.y.isna(), 'outcome_status'].value_counts().to_dict(),
        'identical_test_feature_rows': len(forecasts),
        'fitted_specifications': len(vintages),
        'fit_count': len(vintages) * len(results),
        'fit_records': [result[1] for result in results],
        **performance(months, cfg),
    }
    payload = {
        'monthly_scores.csv': months.to_csv(index=False, date_format='%Y-%m-%d'),
        'result.json': json.dumps(report, indent=2, ensure_ascii=False) + '\n',
    }
    path = output / 'forecasts.parquet'
    if check:
        pd.testing.assert_frame_equal(pd.read_parquet(path), forecasts, check_exact=True)
        for name, content in payload.items():
            assert (output / name).read_text() == content, name
    else:
        output.mkdir(parents=True, exist_ok=True)
        forecasts.to_parquet(path, index=False)
        for name, content in payload.items():
            (output / name).write_text(content)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--audit-output', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=REPORT)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    run(args.inputs, args.audit_output, args.output, args.check)


if __name__ == '__main__':
    main()
