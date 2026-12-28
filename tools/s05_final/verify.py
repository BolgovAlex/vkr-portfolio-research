"""Independently verify the saved S05 forecasts, timestamps, and calculations."""

import argparse
from collections import Counter

import numpy as np
import pandas as pd
import scipy
from scipy.optimize import lsq_linear
from scipy.stats import rankdata

from tools.model_v1.common import ROOT, dump, key_hash, read, sha, utc_now


KEYS = ['security_id', 'source_symbol', 'signal_date']
FEATURE = 'operating_cashflow_total_to_assets_end'
MODELS = ['historical', 'level', 'fixed_blend', 'ml_reversal', 'ml_cfo', 'ml_joint', 'equal_ensemble']
CHECKS = Counter()


def expect(name, condition):
    if not condition:
        raise AssertionError(name)
    CHECKS[name] += 1


def equal(name, actual, expected, tolerance=1e-11):
    expect(name, np.allclose(actual, expected, rtol=0, atol=tolerance, equal_nan=True))


def reference_panel(cutoff):
    base = ROOT / 'data/release_v1'
    features = pd.read_parquet(base / 'integration/features.parquet', columns=KEYS + ['momentum_21', FEATURE],
                               filters=[('signal_date', '<=', cutoff)])
    labels = pd.read_parquet(base / 'integration/labels.parquet', columns=KEYS + ['label_end_date',
                             'label_observed', 'label_available_at_utc', 'next_month_return_adjusted'],
                             filters=[('signal_date', '<=', cutoff)])
    panel = features.merge(labels, on=KEYS, how='outer', validate='one_to_one', indicator=True)
    expect('source_keys_complete', panel['_merge'].eq('both').all())
    panel = panel.rename(columns={'next_month_return_adjusted': 'y'}).sort_values(['signal_date', *KEYS[:2]])
    calendar = pd.read_csv(base / 'market_inputs/monthly_signals.csv', index_col='session_date')
    panel['signal_at_utc'] = panel.signal_date.map(calendar.monthly_signal_at_utc)
    panel['close'] = pd.to_datetime(panel.label_end_date.map(calendar.close_at_utc), utc=True)
    panel['available'] = pd.to_datetime(panel.label_available_at_utc, utc=True)
    panel['signal'] = pd.to_datetime(panel.signal_at_utc, utc=True)
    observed = panel.loc[panel.label_observed]
    next_session = dict(zip(calendar.index[:-1], calendar.index[1:]))
    expect('next_exact_monthly_close', observed.label_end_date.eq(observed.signal_date.map(next_session)).all())
    expect('development_outcomes_only', observed.label_end_date.le(cutoff).all())
    expect('unknown_source_outcomes_preserved', panel.label_observed.eq(panel.y.notna()).all())
    expect('actual_and_conventional_times_ordered', (observed.signal.lt(observed.close)
           & observed.close.lt(observed.available)).all())

    provenance_path = base / 'fundamentals/issuer_layer_v5/security_monthly_values_and_reasons.parquet'
    provenance = pd.read_parquet(provenance_path, filters=[('feature', '==', FEATURE), ('signal_date', '<=', cutoff)],
                                 columns=KEYS + ['feature', 'value', 'version_id', 'source_filed', 'available_date'])
    matched = panel.loc[panel[FEATURE].notna(), KEYS + [FEATURE]].merge(provenance, on=KEYS, how='left',
                                                                    validate='one_to_one')
    equal('all_observed_cfo_equals_dated_issuer_layer', matched[FEATURE], matched.value, 0)
    expect('cfo_available_to_all_feature_signals', (matched.version_id.notna() & matched.available_date.le(matched.signal_date)
           & matched.source_filed.lt(matched.signal_date)).all())
    CHECKS['cfo_values_matched'] = len(matched)

    for column, source, direction in [('reversal', 'momentum_21', -1), ('cfo', FEATURE, 1)]:
        panel[column] = 0.
        for _, rows in panel.groupby('signal_date'):
            finite = rows[source].dropna()
            if len(finite):
                panel.loc[finite.index, column] = direction * ((rankdata(finite, method='average') - 0.5) / len(finite) - 0.5)
    panel['blend'] = panel.reversal + panel.cfo
    return panel


def refit(panel, predictions, attempts, schedule, cfg):
    upper = cfg['budget']['upper_slope']
    for year, stamp in schedule:
        info = [row for row in attempts if row['year'] == year]
        fit_at = pd.Timestamp(stamp)
        available = panel.loc[panel.label_observed & panel.signal.lt(fit_at)
                              & panel.close.lt(fit_at) & panel.available.lt(fit_at)]
        fit_months = sorted(available.signal_date.unique())[-cfg['calendar']['window_months']:]
        train = available.loc[available.signal_date.isin(fit_months)]
        current = panel.loc[panel.signal_date.str[:4].eq(str(year))].copy()
        saved = predictions.loc[predictions.signal_date.str[:4].eq(str(year))]
        expect('yearly_keys_exact', current[KEYS].reset_index(drop=True).equals(saved[KEYS].reset_index(drop=True)))
        expect('yearly_timing_fields_exact', saved.fit_at_utc.eq(stamp).all() and current.signal.gt(fit_at).all())
        expect('no_outcome_partition_overlap', not (set(fit_months) & set(current.signal_date)))
        expect('unknown_forecasts_retained', saved.label_observed.tolist() == current.label_observed.tolist())
        equal('actual_returns_exact', saved.y, current.y, 0)
        equal('ranks_on_entire_signal_panel', saved[['reversal', 'cfo']], current[['reversal', 'cfo']])
        level = float(np.mean([part.y.mean() for _, part in train.groupby('signal_date')]))
        historic = current.security_id.map(train.groupby('security_id').y.mean()).fillna(level)
        equal('level_recomputed', saved.level, level)
        equal('historical_control_recomputed', saved.historical, historic)
        for trial in info:
            expect('fit_input_keys_exact', trial['fit_keys_sha256'] == key_hash(train))
            expect('out_of_sample_key_hash_exact', trial['forecast_keys_sha256'] == key_hash(current))
            expect('training_boundary_exact', (len(train), train.close.max().isoformat(), train.available.max().isoformat()) == (
                trial['fit_rows'], trial['last_label_close_utc'], trial['last_label_available_utc']))
            expect('success_and_equal_month_support', trial['status'] == 'complete' and len(fit_months) == 60)
            model = trial['model']
            fields = {'fixed_blend': ['blend'], 'ml_reversal': ['reversal'], 'ml_cfo': ['cfo'],
                      'ml_joint': ['reversal', 'cfo']}[model]
            expect('specified_model_fields', trial['fields'] == fields)
            design, truth = [], []
            for _, part in train.groupby('signal_date'):
                x, y = part[fields].to_numpy(), part.y.to_numpy()
                count = len(fit_months) * len(y)
                design.append((x - x.mean(axis=0)) / np.sqrt(count))
                truth.append((y - y.mean()) / np.sqrt(count))
            penalty = cfg['budget']['ridge'] * (2 if model == 'fixed_blend' else 1)
            design.append(np.sqrt(penalty) * np.eye(len(fields)))
            truth.append(np.zeros(len(fields)))
            x, y = np.vstack(design), np.concatenate(truth)
            solved = lsq_linear(x, y, bounds=(0, upper), method='bvls', tol=1e-13)
            expect('independent_solver_converged', solved.success)
            beta = np.array([trial['coefficients'][field] for field in fields])
            equal('independent_coefficients', beta, solved.x)
            for date, group in current.groupby('signal_date'):
                features = group[fields].to_numpy()
                expected = level + (features - features.mean(axis=0)) @ solved.x
                equal('independent_model_forecast_by_month', saved.loc[saved.signal_date.eq(date), model], expected)
        equal('ensemble_parity', saved.equal_ensemble, (saved.ml_reversal + saved.ml_cfo) / 2)


def check_metrics(out, forecasts, cfg):
    monthly = pd.read_csv(out / 'monthly.csv')
    all_actual = forecasts.dropna(subset=['y'])
    for row in monthly.itertuples(index=False):
        support = all_actual.cfo_observed if row.support == 'observed_cfo' else all_actual.label_observed
        data = all_actual.loc[support & all_actual.signal_date.eq(row.date)]
        error = data[row.model].to_numpy() - data.y.to_numpy()
        actual_rank = rankdata(data.y)
        pred_rank = rankdata(data[row.model])
        corr = np.corrcoef(actual_rank, pred_rank)[0, 1] if np.ptp(pred_rank) and np.ptp(actual_rank) else np.nan
        expect('common_monthly_report_rows', len(error) == row.rows)
        equal('monthly_losses_and_rank_ic', (row.mse, row.mae, row.bias, row.relative_mse, row.level_squared_error, row.rank_ic),
              (np.mean(error ** 2), np.mean(np.abs(error)), np.mean(error), np.var(error), np.mean(error) ** 2, corr))

    controls = cfg['evaluation']['paired_controls']
    pivot = monthly.loc[monthly.support.eq('all')].pivot(index='date', columns='model', values='mse')
    differences = pivot[controls].to_numpy() - pivot[['ml_joint']].to_numpy()
    n = len(pivot)
    generator = np.random.default_rng(cfg['seed'])
    replicates = []
    for _ in range(5000):
        starts = generator.integers(n, size=(n + 5) // 6)
        indices = [(start + step) % n for start in starts for step in range(6)][:n]
        replicates.append(differences[indices].mean(axis=0))
    limits = np.quantile(replicates, [0.005, 0.995], axis=0)
    report = pd.read_csv(out / 'contrasts.csv').set_index('control').loc[controls]
    equal('paired_point_estimates', report.difference, differences.mean(axis=0))
    equal('paired_bootstrap_lower', report.lower, limits[0])
    equal('paired_bootstrap_upper', report.upper, limits[1])
    for first, last in cfg['calendar']['blocks']:
        year = pivot.index.str[:4].astype(int)
        equal('paired_time_blocks', report[f'{first}-{last}'], differences[(year >= first) & (year <= last)].mean(axis=0))
    columns = ['lower', *[f'{first}-{last}' for first, last in cfg['calendar']['blocks']]]
    expected_gate = (report.loc[cfg['evaluation']['primary_controls'], columns].to_numpy() > 0).all()
    decision = read(out / 'decision.json')
    expect('frozen_gate_exact', decision['main_gate_passed'] == expected_gate)
    nontrivial = (forecasts.ml_joint - forecasts.fixed_blend).abs().max() >= 1e-10
    expected = 'portfolio_comparison' if expected_gate else ('single_separate_s09_sensitivity' if nontrivial
                                                           else 'no_distinct_numeric_candidate')
    expect('frozen_decision_exact', decision['recommendation'] == expected)


def verify(run_id):
    out = ROOT / 'runs/s05_final' / run_id
    run = read(out / 'run.json')
    frozen = read(ROOT / 'research/stages/s05/final/prefit.json')
    config = read(ROOT / 'research/stages/s05/final/protocol.json')
    expect('completed_run', run['status'] == 'complete')
    expect('prefit_before_execution', frozen['fits_before_freeze'] == 0 and frozen['frozen_at_utc'] < run['started_at'])
    expect('protocol_hash', frozen['protocol_sha256'] == sha(ROOT / 'research/stages/s05/final/protocol.json'))
    for file, digest in {**frozen['input_hashes'], **frozen['code_hashes']}.items():
        expect('frozen_input_or_code_hash', sha(ROOT / file) == digest)
    for output in run['outputs']:
        expect('output_sha256', sha(out / output['path']) == output['sha256'])
    panel = reference_panel(config['calendar']['last_label_session'])
    attempts = read(out / 'attempts.json')
    expected_count = config['budget']['annual_ml_fits'] + config['budget']['annual_control_scale_fits']
    expect('frozen_fit_budget', len(attempts) == expected_count)
    forecasts = pd.read_parquet(out / 'predictions.parquet')
    expect('prediction_calendar_and_support', (len(forecasts), forecasts.signal_date.nunique(),
           int(forecasts.label_observed.sum())) == (38383, 96, 37919))
    refit(panel, forecasts, attempts, frozen['schedule'], config)
    check_metrics(out, forecasts, config)
    transfer = pd.read_parquet(out / 'transfer.parquet')
    expected_fields = KEYS + ['signal_at_utc', 'fit_at_utc', 'level', 'historical', 'fixed_blend',
                              'ml_joint', 'relative_fixed_blend', 'relative_ml_joint']
    expect('transfer_contains_only_forecast_time_fields', transfer.columns.tolist() == expected_fields)
    expect('transfer_keys_exact', transfer[KEYS].equals(forecasts[KEYS]))
    equal('relative_candidate_transfer_matches_forecast', transfer.relative_ml_joint, forecasts.ml_joint - forecasts.level)
    equal('relative_control_transfer_matches_forecast', transfer.relative_fixed_blend, forecasts.fixed_blend - forecasts.level)
    relative = ['relative_ml_joint', 'relative_fixed_blend']
    equal('relative_transfer_zero_by_signal', transfer.groupby('signal_date')[relative].mean(), 0)
    dump(out / 'verification.json', {'status': 'passed', 'verified_at_utc': utc_now(),
         'checks': dict(CHECKS), 'total_checks': sum(CHECKS.values()), 'scipy_version': scipy.__version__,
         'procedure': 'Reconstruct from release inputs, solve constrained systems using scipy BVLS, recompute monthly metrics and intervals independently.',
         'limits': ['No execution or causal first-vintage claim', 'No forecasts or returns after development cutoff']})
    print(f'{sum(CHECKS.values())} checks passed for {run_id}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id')
    verify(parser.parse_args().run_id)
