"""Pair the S01 historical mean with one chronological Ridge correction."""

from argparse import ArgumentParser
from decimal import Decimal, localcontext
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
import gzip
import json

import numpy as np
import pandas as pd
from scipy.optimize import lsq_linear
from threadpoolctl import threadpool_limits

from tools.s09 import m01_s01_control_bridge as bridge
from tools.s09 import m03_s01_monthly_replay as base
from tools.s09 import m03_s01_monthly_replay_r2 as r2
from tools.s09 import m04_forecast_pair as fixed
from tools.s09 import m07_development as metrics
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/completion/m04_s01_ridge'
HOLDERS = ROOT / 'research/data_foundation/s04/development_holder_labels.parquet'
REPLAY = r2.OUT / 'gamma_3.json.gz'
KEY = ['signal_date', 'security_id']
FEATURES = ['reversal', 'cfo']


def load_inputs(protocol, calendar):
    start = pd.Timestamp(protocol['period']['first_signal'])
    last = pd.Timestamp(protocol['period']['last_signal'])
    end = pd.Timestamp(protocol['period']['last_scoring_close'])
    holder_fields = [*KEY, 'entry', 'end', 'outcome_status', 'gross_holder_return_before_costs']
    holders = pd.read_parquet(HOLDERS, columns=holder_fields, filters=[('signal_date', '<=', last)])
    assert not holders.duplicated(KEY).any()
    schedule = calendar.index.to_series().shift(-1)
    next_closes = schedule.loc[calendar.is_month_end]
    expected_end = next_closes.shift(-1)
    assert holders.entry.eq(holders.signal_date.map(schedule)).all()
    assert holders.end.eq(holders.signal_date.map(expected_end)).all()
    known = holders.outcome_status.eq('complete_conditional_holder_path')
    assert holders.gross_holder_return_before_costs.notna().eq(known).all()
    assert np.isfinite(holders.loc[known, 'gross_holder_return_before_costs']).all()
    cohort_end = holders.groupby('signal_date').end.first()
    cutoff = cohort_end.map(calendar.daily_bar_available_at_utc)
    assert cutoff.notna().all() and cutoff.is_monotonic_increasing
    training_authorized = holders.end.lt(start)
    data = fixed.roster(holders.signal_date.min(), last)
    data = fixed.feature_panel(data)
    labels = bridge.known_labels({'last_signal': str(last.date())}, calendar)
    dated = base.forecasts(load_json(base.PROTOCOL))
    assert pd.Timestamp(min(dated)) == start and pd.Timestamp(max(dated)) == last
    past = holders.loc[known & holders.end.le(end), [*KEY, 'entry', 'end', 'gross_holder_return_before_costs']].copy()
    past['holder_available_at_utc'] = past.end.map(calendar.daily_bar_available_at_utc)
    assert past.holder_available_at_utc.notna().all()
    assert int(training_authorized.sum()) > 0
    return dated, data, labels, past, cutoff


def historical_and_features(labels, data, calendar, day, expected=None):
    decision = calendar.at[day, 'signal_at_utc']
    assert data.signal_at_utc.eq(decision).all()
    source = data.set_index('security_id', verify_integrity=True)
    names = tuple(source.index if expected is None else expected.index)
    assert set(names).issubset(source.index)
    starts, ends = bridge.mature_months(calendar, day, decision, 24)
    matrix = bridge.historical_matrix(labels, starts, ends, names, decision)
    complete = matrix.notna().sum().eq(24)
    means = matrix.loc[:, complete].mean(axis=0)
    baseline = 0.5 * means + 0.5 * means.mean()
    if expected is not None:
        assert complete.eq(expected.notna()).all()
        np.testing.assert_allclose(baseline, expected.dropna(), rtol=0, atol=5e-17)
        baseline = expected.dropna()
    result = source.loc[baseline.index].reset_index()[[*KEY, 'signal_at_utc', 'momentum_21', fixed.EXACT]]
    result['reversal'] = -fixed.frozen.ranks(result, 'momentum_21')
    result['cfo'] = fixed.frozen.ranks(result, fixed.EXACT)
    result['baseline'] = result.security_id.map(baseline)
    assert result.baseline.notna().all()
    return result


def fit(training, cohorts, decision, settings):
    rows = training.loc[training.signal_date.isin(cohorts) &
                        training.holder_available_at_utc.lt(decision)].copy()
    assert rows.signal_date.nunique() == len(cohorts) == settings['cohorts']
    assert not rows.duplicated(KEY).any() and rows.signal_at_utc.lt(decision).all()
    assert rows.holder_available_at_utc.max() < decision
    rows['residual'] = rows.gross_holder_return_before_costs - rows.baseline
    columns = [*FEATURES, 'residual']
    centered = rows[columns] - rows.groupby('signal_date')[columns].transform('mean')
    weight = (rows.groupby('signal_date').security_id.transform('size') * len(cohorts)) ** -0.5
    matrix = np.vstack([centered[FEATURES].to_numpy() * weight.to_numpy()[:, None],
                        np.sqrt(settings['ridge']) * np.eye(len(FEATURES))])
    target = np.r_[centered.residual.to_numpy() * weight.to_numpy(), np.zeros(len(FEATURES))]
    bound = settings['maximum_absolute_coefficient']
    result = lsq_linear(matrix, target, bounds=(-bound, bound), tol=1e-13)
    assert result.success and np.isfinite(result.x).all()
    return result.x, rows


def score(group):
    retained = group.loc[group.gross_holder_return_before_costs.notna()]
    actual = retained.gross_holder_return_before_costs
    output = {'signal_date': str(group.signal_date.iat[0].date()), 'predictions': len(group),
              'scored': len(retained), 'entry': str(retained.entry.iat[0].date()),
              'exit': str(retained.end.iat[0].date())}
    for name in ('baseline', 'ridge'):
        values = retained[name]
        output[f'{name}_mse'] = float((values - actual).pow(2).mean())
        output[f'{name}_centered_mse'] = float(((values - values.mean()) - (actual - actual.mean())).pow(2).mean())
        output[f'{name}_rank_ic'] = float(values.rank().corr(actual.rank()))
    return output


def forecast(protocol):
    calendar = fixed.calendar_inputs()
    dated, source, labels, holder, cutoff = load_inputs(protocol, calendar)
    days = {day: rows for day, rows in source.groupby('signal_date', sort=True)}
    settings = protocol['training']
    oldest = cutoff.loc[cutoff.lt(calendar.at[pd.Timestamp(min(dated)), 'signal_at_utc'])].tail(settings['cohorts']).index.min()
    all_days = cutoff.loc[oldest:pd.Timestamp(max(dated))].index
    groups = []
    for day in all_days:
        groups.append(historical_and_features(labels, days[day], calendar, day,
                                                expected=dated.get(str(day.date()))))
    previous = pd.concat(groups, ignore_index=True)
    training = previous.merge(holder, on=KEY, validate='one_to_one')
    # Predict from the signal-side table; optional outcomes arrive after predictions.
    evaluations, fit_receipts, models = [], [], {}
    for signal, reference in dated.items():
        day = pd.Timestamp(signal)
        decision = calendar.at[day, 'signal_at_utc']
        cohorts = cutoff.loc[(cutoff.index < day) & cutoff.lt(decision)].tail(settings['cohorts']).index
        coefficient, used = fit(training, cohorts, decision, settings)
        future = training.loc[training.signal_date.isin(cohorts)].head(1).assign(
            holder_available_at_utc=decision, gross_holder_return_before_costs=999)
        repeated, keys = fit(pd.concat([training, future], ignore_index=True), cohorts, decision, settings)
        np.testing.assert_array_equal(coefficient, repeated)
        assert used[KEY].equals(keys[KEY])
        predicted = previous.loc[previous.signal_date.eq(day)].copy()
        assert tuple(predicted.security_id) == tuple(reference.dropna().index)
        adjustment = predicted[FEATURES].to_numpy() @ coefficient
        predicted['adjustment'] = adjustment - adjustment.mean()
        assert abs(predicted.adjustment.mean()) < 1e-15
        predicted['ridge'] = predicted.baseline + predicted.adjustment
        ridge = predicted.set_index('security_id').ridge.reindex(reference.index)
        assert ridge.notna().equals(reference.notna())
        models[signal] = ridge
        evaluations.append(predicted)
        fit_receipts.append({'signal': signal, 'decision': decision.isoformat(),
                             'first_training_cohort': str(cohorts[0].date()), 'last_training_cohort': str(cohorts[-1].date()),
                             'maximum_training_label_available': used.holder_available_at_utc.max().isoformat(),
                             'training_rows': len(used), 'eligible_names': len(predicted),
                             'maximum_absolute_correction': float(predicted.adjustment.abs().max()),
                             'coefficients': dict(zip(FEATURES, coefficient.tolist(), strict=True)),
                             'boundary_mutation_unchanged': True})
    panel = pd.concat(evaluations, ignore_index=True).merge(holder, how='left', on=KEY, validate='one_to_one')
    details = [score(group) for _, group in panel.groupby('signal_date', sort=True)
               if group.gross_holder_return_before_costs.notna().any()]
    assert len(details) == len(dated) - 1
    monthly = pd.DataFrame(details)
    result = {'fit_receipts': fit_receipts,
              'forecasts': len(panel),
              'scored': int(monthly.scored.sum()),
              'scored_months': len(monthly),
              'equal_month_metrics': {key: float(monthly[key].mean()) for key in monthly
                                      if key.endswith(('mse', 'rank_ic'))}}
    return models, result, panel, monthly


def replay(models):
    plan, inference = base.fee_case.require_protocol()
    reference = metrics.read_archive(REPLAY)
    starting_archive = metrics.read_archive(base.fee_case.HOLDING_ARCHIVE)
    original_target = base.target
    current = base.forecasts(load_json(base.PROTOCOL))
    signals = {day: model for day, model in models.items()}
    names_to_signal = {id(mean): day for day, mean in current.items()}
    verify_prefix = r2.verify_prefix

    def prefix_control(before, after):
        return verify_prefix({**before, 'methods': {'markowitz': before['methods']['markowitz']}}, after)

    def target(method, gamma, context, mean, config, held, prices, nav, fee):
        signal = names_to_signal[id(mean)]
        model = signals[signal] if method == 'kelly' else mean
        weights, audit = original_target(method, gamma, context, model, config, held, prices, nav, fee)
        # Markowitz retains all original fields for an exact whole-control replay check.
        if method == 'kelly':
            audit = {**audit, 'forecast_input': 'causal_ridge_residual',
                     'maximum_forecast_change': float((model - mean).abs().max())}
        return weights, audit

    with patch.object(base, 'forecasts', return_value=current), patch.object(base, 'target', target), \
            patch.object(r2, 'verify_prefix', prefix_control):
        changed = r2.run(3)

    old_cases = reference['rerun']['methods']
    changed_cases = changed['rerun']['methods']
    candidate = changed_cases['kelly']
    comparable_fields = ('decisions', 'daily_common', 'orders_common', 'fills_common')
    common_end = min(old_cases['markowitz']['last_mark'], changed['last_common_mark'])
    for key in comparable_fields:
        old = old_cases['markowitz'][key]
        new = changed_cases['markowitz'][key]
        if isinstance(old, dict):
            expected_prefix = {day: value for day, value in old.items() if day <= common_end}
        elif key == 'daily_common':
            expected_prefix = [row for row in old if row['date'] <= common_end]
        else:
            expected_prefix = [row for row in old if row[0] <= common_end]
        assert new == expected_prefix

    summary = {'status': 'incomplete_candidate_ledger', 'last_common_mark': changed['last_common_mark'],
               'common_closes': changed['common_marks'], 'same_markowitz_on_common_prefix': True,
               'first_blocking_record': candidate['stop'],
               'matched_historical_scenario_draws': changed['selection_draws_match_baseline'],
               'retained_isrg_evidence': changed['retained_isrg_evidence']}
    if candidate['stop'] is None and changed['last_common_mark'] == plan['last_execution']:
        assert changed['common_marks'] == plan['common_closes']
        assert changed['completed_common_months'] == plan['completed_intervals']
        assert old_cases['markowitz'] == changed_cases['markowitz']
        sessions, schedule = metrics.calendar_schedule(base.fee_case.CALENDAR, plan['last_execution'])
        arms = ('kelly_historical', 'kelly_ridge')
        with localcontext() as money, patch.object(metrics, 'FEE', Decimal('0.001')):
            money.prec = 60
            scored = metrics.compare(dict(zip(arms, (old_cases['kelly'], candidate), strict=True)),
                                     arms, sessions, schedule, plan['first_signal'],
                                     plan['last_execution'], Decimal(plan['starting_capital_usd']),
                                     expected_periods=plan['completed_intervals'],
                                     years=plan['completed_intervals'] // 12,
                                     recorded=starting_archive['completed_months_schedule'])
        scored['monthly_inference'] = metrics.interval_receipt(scored['complete_post_execution_periods'], inference)
        scored['s01_observed_guardrail_references'] = metrics.guardrail_receipt(scored, {
            'guardrail_differences_annual_turnover_pp': 25, 'guardrail_differences_drawdown_pp': 5,
        })
        summary.update(status='complete_conditional_development', performance=scored)
    return summary, candidate


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUT)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--forecast-only', action='store_true')
    args = parser.parse_args()
    protocol_file = args.output / 'protocol.json'
    protocol = load_json(protocol_file)
    with threadpool_limits(limits=1):
        models, result, panel, monthly = forecast(protocol)
        print(result['equal_month_metrics'], result['scored'], flush=True)
        if not args.forecast_only:
            result['execution'], candidate = replay(models)
            print(result['execution']['status'], result['execution']['last_common_mark'], flush=True)
    result.update(protocol=protocol['id'], final_candidate_selected=False, reserved_outcomes_read=False,
                  inputs=[file_info(path) for path in (bridge.LABELS, base.FORECASTS, base.FORECAST_REPORT,
                                                       fixed.ADMISSIONS, fixed.FEATURES, fixed.FUNDAMENTALS,
                                                       fixed.CALENDAR, HOLDERS, REPLAY, r2.EVIDENCE, r2.PROTOCOL,
                                                       base.fee_case.PROTOCOL, base.fee_case.HOLDING_ARCHIVE)],
                  code=[file_info(Path(item.__file__)) for item in (bridge, base, r2, fixed, metrics)])
    to_csv = lambda frame: frame.to_csv(index=False, lineterminator='\n', float_format='%.17g').encode()
    outputs = {'monthly.csv': to_csv(monthly), 'scoring_panel.csv.gz': gzip.compress(to_csv(panel), mtime=0)}
    if not args.forecast_only:
        payload = (json.dumps(candidate, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
        result['candidate_ledger_sha256_uncompressed'] = sha256(payload).hexdigest()
        outputs['kelly_ridge.json.gz'] = gzip.compress(payload, mtime=0)
    result['forecast_panel_sha256_uncompressed'] = sha256(to_csv(panel)).hexdigest()
    result['monthly_scores_sha256'] = sha256(outputs['monthly.csv']).hexdigest()
    outputs['summary.json'] = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    for name, payload in outputs.items():
        path = args.output / name
        if args.check:
            actual = path.read_bytes()
            if name.endswith('.gz'):
                assert gzip.decompress(actual) == gzip.decompress(payload), name
            else:
                assert actual == payload, name
        else:
            path.write_bytes(payload)


if __name__ == '__main__':
    main()
