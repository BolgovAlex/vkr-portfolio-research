"""Independent finite active-set check of the S01 Ridge fits and pair scores."""
from itertools import product
import json
from pathlib import Path

import numpy as np
import pandas as pd

from tools.s09 import m04_forecast_pair as features


P = Path(__file__).parent
ROOT = features.ROOT
LABELS = ROOT / 'research/s03_feature_release/development_labels.parquet'
HOLDERS = ROOT / 'research/data_foundation/s04/development_holder_labels.parquet'
CONTROL = ROOT / 'research/completion/m01_s01_control_bridge/forecast_coverage.csv'


def main():
    published = json.loads((P / 'summary.json').read_text())
    panel = pd.read_csv(P / 'scoring_panel.csv.gz', parse_dates=['signal_date'], float_precision='round_trip')
    monthly = pd.read_csv(P / 'monthly.csv', float_precision='round_trip').set_index('signal_date')
    control = pd.read_csv(CONTROL, parse_dates=['signal_date'], float_precision='round_trip')
    control = control.set_index(['signal_date', 'security_id']).forecast.dropna()
    pd.testing.assert_series_equal(panel.set_index(control.index.names).baseline, control, check_names=False)
    calendar = features.calendar_inputs()
    s04 = pd.read_parquet(HOLDERS)
    s03 = pd.read_parquet(LABELS)
    s03['available'] = pd.to_datetime(s03.available_at_utc, format="mixed", utc=True).astype("int64").replace(np.iinfo("int64").min, np.nan)
    prices = pd.read_parquet(features.FEATURES, columns=['signal_date', 'security_id', 'momentum_21'])
    funda = pd.read_parquet(features.FUNDAMENTALS, columns=['signal_date', 'security_id', features.EXACT])
    funda['signal_date'] = pd.to_datetime(funda.signal_date)
    raw = prices.merge(funda, on=['signal_date', 'security_id'], validate='one_to_one')
    archive_returns = s03.loc[s03.status.eq('observed_saved_snapshot_proxy')].pivot(
        index='signal_date', columns='security_id', values='provider_adjusted_return_proxy')
    archive_times = s03.pivot(index='signal_date', columns='security_id', values='available')
    training_first = min(row['first_training_cohort'] for row in published['fit_receipts'])
    sorted_month_ends = calendar.index[calendar.is_month_end]
    indices = {}
    for day, group in raw.groupby('signal_date'):
        if not pd.Timestamp(training_first) <= day <= panel.signal_date.max():
            continue
        decision = calendar.at[day, 'signal_at_utc']
        endpoints = sorted_month_ends[(sorted_month_ends <= day) &
                                       (calendar.daily_bar_available_at_utc.reindex(sorted_month_ends) < decision)]
        previous = sorted_month_ends.get_indexer(endpoints[-24:]) - 1
        dates = sorted_month_ends[previous]
        avail = archive_times.reindex(index=dates, columns=group.security_id).lt(decision.value)
        values = archive_returns.reindex(index=dates, columns=group.security_id).where(avail)
        group = group.set_index('security_id')
        mean = values.mean().where(values.count().eq(24)).dropna()
        if day in control.index.get_level_values(0):
            mean = mean.loc[control.loc[day].index]
        group = group.loc[mean.index].copy()
        group['baseline'] = 0.5 * (mean + mean.mean())
        for name, field, sign in [('reversal', 'momentum_21', -1), ('cfo', features.EXACT, 1)]:
            measured = group[field].dropna()
            mrank = measured.rank(method='average')
            group[name] = (sign * ((mrank - .5) / len(measured) - .5)).reindex(group.index, fill_value=0)
        indices[day] = group
    s04['known'] = s04.end.map(calendar.daily_bar_available_at_utc)
    target = s04.loc[s04.outcome_status.eq('complete_conditional_holder_path')].set_index(
        ['signal_date', 'security_id']).sort_index()
    errors = []
    score_errors = []
    for metadata in published['fit_receipts']:
        day = pd.Timestamp(metadata['signal'])
        cutoff = pd.Timestamp(metadata['decision'])
        dates = sorted_month_ends[sorted_month_ends.get_loc(pd.Timestamp(metadata['first_training_cohort'])):
                                 sorted_month_ends.get_loc(pd.Timestamp(metadata['last_training_cohort'])) + 1]
        assert len(dates) == 60
        gram = .01 * np.eye(2)
        cross = np.zeros(2)
        count = 0
        latest = cutoff - pd.Timedelta(days=9999)
        for earlier in dates:
            outcomes = target.loc[earlier]
            outcomes = outcomes.loc[outcomes.known.lt(cutoff)]
            covariates = indices[earlier].join(outcomes[['gross_holder_return_before_costs', 'known']], how='inner')
            inputs = covariates[['reversal', 'cfo']].to_numpy()
            inputs -= inputs.mean(axis=0)
            y = (covariates.gross_holder_return_before_costs - covariates.baseline).to_numpy()
            y -= y.mean()
            gram += (inputs.T @ inputs) / (60 * len(y))
            cross += (inputs.T @ y) / (60 * len(y))
            count += len(y)
            latest = max(latest, covariates.known.max())
        assert count == metadata['training_rows']
        assert latest == pd.Timestamp(metadata['maximum_training_label_available'])
        candidates = []
        for status in product((-1, 0, 1), repeat=2):
            fixed = np.array(status) != 0
            value = np.array(status, dtype=float) * .05
            if not fixed.all():
                matrix = gram[np.ix_(~fixed, ~fixed)]
                rhs = cross[~fixed] - gram[np.ix_(~fixed, fixed)] @ value[fixed]
                value[~fixed] = np.linalg.solve(matrix, rhs)
            if np.max(np.abs(value)) <= .05:
                candidates.append((value @ gram @ value - 2 * cross @ value, value))
        coeff = min(candidates, key=lambda row: row[0])[1]
        errors.append(np.absolute(coeff - [metadata['coefficients'][k] for k in ('reversal', 'cfo')]).max())
        signal_panel = panel.loc[panel.signal_date.eq(day)].set_index('security_id')
        raw_prediction = indices[day].loc[signal_panel.index, ['reversal', 'cfo']].to_numpy() @ coeff
        computed = control.loc[day].reindex(signal_panel.index) + raw_prediction - raw_prediction.mean()
        assert np.max(np.abs(computed - signal_panel.ridge)) < 1e-15
        if metadata['signal'] in monthly.index:
            observed = signal_panel.gross_holder_return_before_costs.dropna()
            for label, estimate in [('ridge', computed), ('baseline', control.loc[day])]:
                square_error = np.mean(np.square(estimate.loc[observed.index] - observed))
                score_errors.append(abs(monthly.at[metadata['signal'], label + '_mse'] - square_error))
    assert max(errors) < 1e-15 and max(score_errors) < 1e-15
    print(json.dumps({'independent_fits': len(errors), 'max_coefficient_error': max(errors),
                      'independent_mse_checks': len(score_errors), 'max_mse_error': max(score_errors)}))


if __name__ == '__main__':
    main()
