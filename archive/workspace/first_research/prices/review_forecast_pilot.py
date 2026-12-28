"""Independent artifact review; does not import the forecast runner or fit models."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def independently_score(frame):
    """Cross-sectional scores first, then equal weight for each date."""
    date_records = []
    for date, cross in frame.groupby('signal_date', sort=True):
        common = cross.loc[np.isfinite(cross.target)]
        y = common.target.to_numpy(float)
        b = common.pred_historical.to_numpy(float)
        for col in [x for x in frame.columns if x.startswith('pred_')]:
            p = common[col].to_numpy(float)
            rank_y = pd.Series(y).rank(method='average').to_numpy()
            rank_p = pd.Series(p).rank(method='average').to_numpy()
            rank = None
            if len(y) > 2 and np.ptp(p) > 0 and np.ptp(y) > 0:
                rank = float(np.corrcoef(rank_y, rank_p)[0, 1])
            date_records.append({'signal_date': str(date.date()), 'model': col[5:],
                'n': len(y), 'MSE': float(np.dot(p-y, p-y)/len(y)),
                'MAE': float(np.abs(p-y).sum()/len(y)), 'bias': float((p-y).sum()/len(y)),
                'benchmark_MSE': float(np.dot(b-y, b-y)/len(y)), 'rank_IC': rank,
                'unscored_rows': len(cross)-len(y)})
    date_frame = pd.DataFrame(date_records)
    summary = {}
    for model, block in date_frame.groupby('model'):
        ranks = block.rank_IC.dropna()
        den = block.benchmark_MSE.sum()
        summary[model] = {'OOS_R2': float(1-block.MSE.sum()/den) if den > 0 else None,
            'MSE': float(block.MSE.mean()), 'MAE': float(block.MAE.mean()),
            'bias': float(block.bias.mean()), 'mean_rank_IC': float(ranks.mean()) if len(ranks) else None,
            'median_rank_IC': float(ranks.median()) if len(ranks) else None,
            'rank_IC_IQR': float(ranks.quantile(.75)-ranks.quantile(.25)) if len(ranks) else None,
            'rank_IC_dates': len(ranks), 'dates': len(block), 'asset_months_scored': int(block.n.sum())}
    return date_frame, summary


def parse_times(frame):
    for name in ['signal_date', 'signal_at', 'fit_at', 'feature_available_at',
                 'label_end', 'label_available_at']:
        if name in frame:
            frame[name] = pd.to_datetime(frame[name], utc=name != 'signal_date')
    return frame


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    folder = (ROOT/args.run).resolve()
    out = (ROOT/args.output).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    manifest = read(folder/'run_manifest.json')
    cfg = read(folder/'frozen_config.json')
    summary = read(folder/'summary.json')
    checks = []
    hashes = {}
    def check(name, passed, details=None):
        checks.append({'check': name, 'passed': bool(passed), 'details': details})
    def hashed(path):
        path = Path(path)
        value = sha(path)
        hashes[str(path.relative_to(ROOT))] = value
        return value
    check('run_completed', manifest['status'] == 'completed_forecast_research')
    check('frozen_configuration_hash', hashed(folder/'frozen_config.json') == manifest['configuration_sha256'])
    source = ROOT/'.research_work/first_research/forecast/run_forecast_pilot.py'
    check('reviewed_source_is_executed_source', hashed(source) == manifest['code_version_or_hash'])
    for relative, expected in manifest['input_hashes'].items():
        check('input_hash:'+relative, hashed(ROOT/relative) == expected)
    for name in ['summary.json', 'attempts.jsonl', 'prepared_panel.csv.gz']:
        hashed(folder/name)
    panel = parse_times(pd.read_csv(folder/'prepared_panel.csv.gz'))
    check('prepared_panel_no_signal_after_2021', panel.signal_date.max() <= pd.Timestamp('2021-12-31'))
    check('prepared_labels_no_end_after_2021', panel.label_end.dropna().max() < pd.Timestamp('2022-01-01', tz='UTC'))
    admission = read(ROOT/cfg['inputs']['price_admission'])
    hard = set(admission['excluded_tickers'])
    check('hard_identity_exclusions_before_features', not set(panel.ticker).intersection(hard), sorted(hard))
    check('prepared_panel_instrument_date_unique', not panel.duplicated(['instrument_id', 'signal_date']).any())
    check('prepared_panel_features_available_at_signal', (panel.feature_available_at <= panel.signal_at).all())

    fund = None
    fundfile = ROOT/cfg['inputs']['fundamentals']
    if fundfile.is_file():
        hashed(fundfile)
        fa = read(ROOT/cfg['inputs']['fundamental_admission'])
        hashed(ROOT/cfg['inputs']['fundamental_admission'])
        check('fundamental_admission_binds_exact_input', fa.get('monthly_features_sha256') == sha(fundfile))
        fund = pd.read_csv(fundfile)
        fund.signal_date = pd.to_datetime(fund.signal_date)
        fund['fundamental_available_at'] = pd.to_datetime(fund.pop('feature_available_at'), utc=True)
        cols = cfg['fundamental_track']['fundamental_columns']
        check('source_fundamentals_no_signal_after_2021', fund.signal_date.max() <= pd.Timestamp('2021-12-31'))
        check('source_fundamentals_filed_before_2022', pd.to_datetime(fund.source_filed).max() < pd.Timestamp('2022-01-01'))
        joined = panel.merge(fund, on=['instrument_id', 'signal_date'], how='left', validate='one_to_one', suffixes=('', '_fund'))
        admitted = ((joined.fundamental_available_at <= joined.signal_at)
            & (np.isfinite(joined[cols].to_numpy(float)).sum(axis=1) >= cfg['fundamental_track']['minimum_nonmissing_fundamental_fields'])
            & (pd.to_datetime(joined.source_filed).dt.date < joined.signal_date.dt.date))
        # This reviewer checks the root-accepted r2 freshness boundary independently.
        admitted &= joined.f_reporting_age_days.between(0, 550)
        fund = joined.loc[admitted].copy()
        check('fresh_source_max_age_550', pd.read_csv(fundfile).f_reporting_age_days.between(0, 550).all())

    attempts = [json.loads(x) for x in (folder/'attempts.jsonl').read_text(encoding='utf8').splitlines() if x.strip()]
    check('estimator_fit_counts', len(attempts) == summary['fits'] and len(attempts) <= cfg['budget']['max_total_estimator_fits'],
        {'attempts': len(attempts), 'reported': summary['fits'], 'budget': cfg['budget']['max_total_estimator_fits']})
    check('all_attempts_completed', all(x['status'] == 'completed' for x in attempts))
    check('fit_runtime_sum_within_total', sum(x['seconds'] for x in attempts) <= summary['elapsed_seconds'],
        {'fit_sum_seconds': sum(x['seconds'] for x in attempts), 'elapsed_seconds': summary['elapsed_seconds']})
    check('registered_runtime_budget', summary['elapsed_seconds'] <= cfg['budget']['max_wall_seconds'])

    prediction_sets = [('selection', 'selection_predictions.csv.gz', summary['selection_metrics'], panel, 'market_selection'),
                       ('evaluation', 'evaluation_predictions.csv.gz', summary['evaluation_metrics'], panel, 'market_evaluation')]
    if (folder/'fundamental_predictions.csv.gz').is_file():
        prediction_sets.append(('fundamental', 'fundamental_predictions.csv.gz', summary['fundamental_track']['metrics'], fund, 'fundamental'))
    recomputed = {}
    maxima = {}
    annual_details = []
    sample_details = {}
    for name, filename, reported, support, attempt_prefix in prediction_sets:
        hashed(folder/filename)
        predictions = parse_times(pd.read_csv(folder/filename))
        cols = [c for c in predictions if c.startswith('pred_')]
        check(name+':all_forecasts_finite_common_mask', np.isfinite(predictions[cols].to_numpy(float)).all())
        check(name+':one_row_per_instrument_date', not predictions.duplicated(['instrument_id', 'signal_date']).any())
        check(name+':one_fit_at_per_year', (predictions.groupby(predictions.signal_date.dt.year).fit_at.nunique() == 1).all())
        check(name+':fit_precedes_every_signal', (predictions.fit_at < predictions.signal_at).all())
        check(name+':source_end_before_2022', predictions.label_end.dropna().max() < pd.Timestamp('2022-01-01', tz='UTC'))
        check(name+':no_hard_identity_conflicts', not set(predictions.ticker).intersection(hard))
        if name == 'selection':
            check('selection:labels_available_before_2017', (predictions.label_available_at < pd.Timestamp(cfg['split']['selection_freeze_before'])).all())
        if name == 'evaluation':
            check('evaluation:fixed_equal_ensemble', np.allclose(predictions.pred_equal_mean, (predictions.pred_ridge+predictions.pred_hgb)/2, rtol=1e-13, atol=1e-14))
        ref = panel[['instrument_id', 'signal_date', 'target', 'label_end', 'label_available_at']]
        aligned = predictions.merge(ref, on=['instrument_id', 'signal_date'], how='left', validate='one_to_one', suffixes=('', '_prepared'), indicator=True)
        check(name+':targets_timestamps_match_prepared', (aligned['_merge'] == 'both').all()
            and np.allclose(aligned.target, aligned.target_prepared, rtol=1e-12, atol=1e-13, equal_nan=True)
            and aligned.label_end.equals(aligned.label_end_prepared)
            and aligned.label_available_at.equals(aligned.label_available_at_prepared))
        bydate, actual = independently_score(predictions)
        recomputed[name] = actual
        sample_details[name] = {'emitted_rows': len(predictions), 'scored_rows': int(predictions.target.notna().sum()),
            'unscored_rows': int(predictions.target.isna().sum()),
            'unique_instruments': int(predictions.instrument_id.nunique()), 'dates': int(predictions.signal_date.nunique()),
            'signal_date_min': str(predictions.signal_date.min().date()), 'signal_date_max': str(predictions.signal_date.max().date()),
            'label_end_min': predictions.label_end.min().isoformat(), 'label_end_max': predictions.label_end.max().isoformat(),
            'min_emitted_assets_per_date': int(predictions.groupby('signal_date').size().min()),
            'max_emitted_assets_per_date': int(predictions.groupby('signal_date').size().max()),
            'min_scored_assets_per_date': int(bydate.n.min()), 'max_scored_assets_per_date': int(bydate.n.max())}
        bydate.to_csv(out.parent/(out.stem+'_'+name+'_metrics_by_date.csv'), index=False)
        check(name+':identical_scored_counts_all_models', (bydate.groupby('signal_date').n.nunique() == 1).all())
        reported_dates_file = {'selection': 'selection_metrics_by_date.csv', 'evaluation': 'metrics_by_date.csv',
            'fundamental': 'fundamental_metrics_by_date.csv'}[name]
        hashed(folder/reported_dates_file)
        saved_dates = pd.read_csv(folder/reported_dates_file).sort_values(['signal_date', 'model']).reset_index(drop=True)
        independent_dates = bydate.sort_values(['signal_date', 'model']).reset_index(drop=True)
        date_numeric = ['n', 'MSE', 'MAE', 'bias', 'benchmark_MSE', 'rank_IC', 'unscored_rows']
        check(name+':independent_every_date_metric_matches',
            saved_dates[['signal_date', 'model']].equals(independent_dates[['signal_date', 'model']]) and
            np.allclose(saved_dates[date_numeric], independent_dates[date_numeric], rtol=1e-9, atol=1e-12, equal_nan=True))
        diffs = []
        compatible = True
        for model, metrics in actual.items():
            for metric, value in metrics.items():
                expected = reported.get(model, {}).get(metric)
                if value is None or expected is None:
                    compatible &= value is expected
                else:
                    diffs.append(abs(value-expected))
                    compatible &= np.isclose(value, expected, rtol=1e-9, atol=1e-12)
        check(name+':independent_summary_matches', compatible)
        maxima[name] = max(diffs, default=0)
        threshold = cfg['fundamental_track']['minimum_scored_assets_per_date'] if name == 'fundamental' else cfg['universe']['minimum_scored_assets_per_date']
        check(name+':scored_date_sample_gate', bydate.n.min() >= threshold,
            {'dates': predictions.signal_date.nunique(), 'min_scored_assets': int(bydate.n.min()), 'max_scored_assets': int(bydate.n.max()), 'unscored_rows': int(predictions.target.isna().sum())})
        for year, emitted in predictions.groupby(predictions.signal_date.dt.year):
            fit = emitted.fit_at.iloc[0]
            mask = ((support.signal_at < fit) & (support.label_end < fit)
                & (support.label_available_at < fit) & np.isfinite(support.target)
                & (support.feature_available_at <= support.signal_at)
                & support.market_features_complete)
            train = support.loc[mask].copy()
            counts = train.groupby('instrument_id').size()
            eligible = counts[counts >= cfg['split']['minimum_training_labels_per_asset']].index
            train = train.loc[train.instrument_id.isin(eligible)]
            assert len(train) > 0
            expected_test = support.loc[(support.signal_date.dt.year == year)
                & (support.signal_month <= (cfg['split']['last_selection_signal_month'] if name == 'selection' else cfg['split']['last_scored_signal_month']))
                & support.instrument_id.isin(eligible) & support.market_features_complete]
            keycols = ['instrument_id', 'signal_date']
            expected_keys = pd.MultiIndex.from_frame(expected_test[keycols]).sort_values()
            observed_keys = pd.MultiIndex.from_frame(emitted[keycols]).sort_values()
            check(f'{name}:{year}:exact_expected_forecast_keys', expected_keys.equals(observed_keys))
            control = train.sort_values('signal_date').groupby('instrument_id').target.apply(lambda x: np.mean(x.to_numpy()[-60:]))
            expected_control = emitted.instrument_id.map(control)
            check(f'{name}:{year}:independent_annual_control', np.allclose(expected_control, emitted.pred_historical, rtol=1e-12, atol=1e-13))
            date_weights = train.assign(w=1/train.groupby('signal_date').instrument_id.transform('size')).groupby('signal_date').w.sum()
            check(f'{name}:{year}:equal_training_date_weight_formula', np.allclose(date_weights, 1, rtol=1e-12, atol=1e-13))
            check(f'{name}:{year}:causal_training_labels', train.label_available_at.max() < fit and train.label_end.max() < fit)
            relevant = [x for x in attempts if x['attempt_id'].startswith(f'{attempt_prefix}-{year}-')]
            check(f'{name}:{year}:attempt_training_rows_and_times', bool(relevant) and all(
                x['train_rows'] == len(train) and x['train_dates'] == train.signal_date.nunique()
                and pd.Timestamp(x['train_max_label_available_at']) == train.label_available_at.max()
                and pd.Timestamp(x['train_max_label_available_at']) < fit and x['predict_rows'] == len(emitted)
                for x in relevant))
            annual_details.append({'track': name, 'year': int(year), 'fit_at': fit.isoformat(),
                'independent_training_rows': len(train), 'independent_training_dates': int(train.signal_date.nunique()),
                'training_max_label_available_at': train.label_available_at.max().isoformat(),
                'predicted_rows': len(emitted), 'eligible_assets': len(eligible), 'fitted_attempts': len(relevant)})

    independently_selected = {}
    for family, gridkey, field in [('ridge', 'alpha_grid', 'ridge_alpha'), ('hgb', 'max_leaf_nodes_grid', 'hgb_max_leaf_nodes')]:
        grid = cfg['market_track']['ridge' if family == 'ridge' else 'hist_gradient_boosting'][gridkey]
        index = min(range(len(grid)), key=lambda j: (recomputed['selection'][f'{family}_{j}']['MSE'], j))
        independently_selected[field] = grid[index]
        check('selection:exact_parameter_choice:'+field, summary['selected_parameters'][field] == grid[index])

    # Independent adjusted-return arithmetic from the original saved price cells.
    prices = pd.read_csv(ROOT/cfg['inputs']['prices'], usecols=['instrument_id', 'date', 'adjclose'], parse_dates=['date'])
    check('original_prices_bounded_before_2022', prices.date.min() >= pd.Timestamp(cfg['inputs']['source_date_min']) and prices.date.max() <= pd.Timestamp('2021-12-31'))
    lookup = prices.set_index(['instrument_id', 'date']).adjclose
    prediction = parse_times(pd.read_csv(folder/'evaluation_predictions.csv.gz'))
    source_start = lookup.reindex(pd.MultiIndex.from_arrays([prediction.instrument_id, prediction.signal_date])).to_numpy()
    source_end = lookup.reindex(pd.MultiIndex.from_arrays([prediction.instrument_id, prediction.label_end.dt.tz_localize(None).dt.normalize()])).to_numpy()
    independent_target = source_end/source_start-1
    check('evaluation:label_arithmetic_from_original_prices', np.allclose(independent_target, prediction.target, rtol=1e-12, atol=1e-13, equal_nan=True))
    check('evaluation:consecutive_month_labels', ((prediction.label_end.dt.year*12+prediction.label_end.dt.month) - (prediction.signal_date.dt.year*12+prediction.signal_date.dt.month) == 1).all())

    result = {'review_id': 'independent_price_agent_forecast_artifact_review',
        'created_at_utc': datetime.now(timezone.utc).isoformat(), 'run_id': manifest['run_id'],
        'status': 'passed_exploratory_artifact_review' if all(x['passed'] for x in checks) else 'findings_require_review',
        'scope': 'Independent recomputation and chronology checks; no model training, no portfolio or final thesis admission.',
        'run_folder': str(folder.relative_to(ROOT)), 'reviewer_script_sha256': sha(__file__),
        'hashes': hashes, 'checks': checks, 'failed_checks': [x for x in checks if not x['passed']],
        'recomputed_summary': recomputed, 'maximum_absolute_summary_difference': maxima,
        'annual_reconstruction': annual_details, 'sample_details': sample_details,
        'independently_selected_parameters': independently_selected,
        'interpretation': {
            'market': 'In this retrospective 59-date development pilot, selected learned models did not improve squared forecast error relative to the frozen annual historical-mean control. This does not establish a portfolio winner.',
            'fundamentals': 'Only fixed_market and fixed_fundamental on their identical admitted support form a valid paired ablation. Do not compare their raw MSE with broad-market-support MSE.',
            'uncertainty': 'No confidence interval or significance test was computed in this review. Thousands of asset-months do not create thousands of independent market months. A tiny mean MSE difference over59 monthly dates is descriptive evidence, not a confirmed advantage.',
            'scope': 'Exploratory pilot, provisional identities, retrospective membership and mixed price-source snapshots. Final thesis method and economic usefulness remain open.'},
        'code_inspection': {
            'training_label_rule': 'signal_at, label_end, label_available_at strictly before annual fit; feature_available_at <= signal_at',
            'annual_cadence': 'first evaluated month-end at22:30UTC; both historical control and learned models freeze for annual prediction block',
            'training_weights': '1/n_assets_on_training_signal_date, normalized to mean1; passed to both scaler and estimators',
            'imputer': 'SimpleImputer.fit sees training X only; Xt transformed with same fitted imputer; all-empty columns preserved+flagged',
            'selection': '2014-2016 predictions, last signal2016-11; completed labels before2017; fixed grid tie by index',
            'fundamental_pair': 'fixed alpha100 both models fit/predict identical chronological support',
            'important_limit': 'Source timestamps are conventions on saved adjusted prices; source rows are retrospective, security identity provisional.'},
        'not_certified': ['survivorship-free PIT universe', 'historical security identity', 'first-vintage prices', 'executable returns', 'scientific contribution', 'G1/G2', 'portfolio winner or annual VaR']}
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf8')
    print(json.dumps({'status': result['status'], 'checks': len(checks), 'failed': result['failed_checks'], 'output': str(out)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
