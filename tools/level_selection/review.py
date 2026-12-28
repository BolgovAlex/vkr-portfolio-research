"""Replay S05 artifacts from v1 inputs without importing or fitting models."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit
from scipy.stats import rankdata


ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data/release_v1'
RESEARCH = ROOT / 'research/studies/level_selection'
RUNS = ROOT / 'runs/level_selection'
KEYS = ['security_id', 'source_symbol', 'signal_date']
CFO = 'operating_cashflow_total_to_assets_end'
MARKET = {
    'market_mom21': 'momentum_21',
    'market_mom63': 'momentum_63',
    'market_vol63': 'volatility_63_annualized',
}
Y = 'next_month_return_adjusted'
ATOL = 1e-11


class Audit:
    def __init__(self):
        self.checks = Counter()
        self.failures = []
        self.errors = {}

    def check(self, name, condition, detail=None):
        self.checks[name] += 1
        if not condition:
            failure = {'check': name}
            if detail is not None:
                failure['detail'] = detail
            self.failures.append(failure)

    def close(self, name, expected, observed, atol=ATOL):
        a, b = np.asarray(expected, dtype=float), np.asarray(observed, dtype=float)
        if a.shape == b.shape:
            matched = np.allclose(a, b, atol=atol, rtol=0, equal_nan=True)
            finite = np.isfinite(a) & np.isfinite(b)
            error = float(np.abs(a[finite] - b[finite]).max(initial=0))
            self.errors[name] = max(self.errors.get(name, 0), error)
        else:
            matched = False
        self.check(name, matched)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def key_digest(frame):
    keys = sorted(frame[KEYS].itertuples(index=False, name=None))
    text = ','.join(KEYS) + '\n' + ''.join(','.join(row) + '\n' for row in keys)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def same_values(left, right):
    return np.array_equal(left.fillna('').to_numpy(), right.fillna('').to_numpy())


def close_timestamps(series):
    return pd.to_datetime(series, format='mixed', errors='raise', utc=True)


def recalculate_price_inputs(audit, panel, sessions):
    price = pd.read_parquet(DATA / 'prices/analytical_admitted_daily.parquet',
                            columns=['security_id', 'source_symbol', 'date', 'adjusted_close'])
    price = price.sort_values(['source_symbol', 'date'], ignore_index=True)
    positions = price.rename(columns={'date': 'signal_date'})[KEYS].copy()
    positions['price_position'] = positions.index
    origins = panel[KEYS].merge(positions, on=KEYS, how='left', validate='one_to_one')
    audit.check('price_origins_present', origins.price_position.notna().all())
    idx = origins.price_position.to_numpy(dtype=int)
    date_positions = pd.Series(range(len(sessions)), index=sessions.session_date)
    date_index = price.date.map(date_positions).to_numpy()
    ids = price.security_id.to_numpy()
    ticker = price.source_symbol.to_numpy()
    prices = price.adjusted_close.to_numpy()
    windows = idx[:, None] - np.arange(63, -1, -1)
    audit.check('past_price_window_within_series', (windows >= 0).all() and
                np.all(ticker[windows] == ticker[idx, None]) and np.all(ids[windows] == ids[idx, None]))
    audit.check('past_price_window_consecutive', np.all(np.diff(date_index[windows], axis=1) == 1))
    x = prices[windows]
    audit.check('past_price_window_positive_finite', np.isfinite(x).all() and (x > 0).all())
    for period in (21, 63):
        audit.close(f'momentum_{period}_from_daily', x[:, -1] / x[:, -1 - period] - 1,
                    panel[f'momentum_{period}'])
    vol = (x[:, 1:] / x[:, :-1] - 1).std(axis=1, ddof=1) * np.sqrt(252)
    audit.close('volatility_63_from_daily', vol, panel.volatility_63_annualized, atol=4e-11)
    known = panel.loc[panel.label_observed]
    ending = known[['security_id', 'source_symbol', 'label_end_date']].rename(
        columns={'label_end_date': 'signal_date'}).merge(positions, on=KEYS, how='left', validate='one_to_one')
    audit.check('price_destinations_present', ending.price_position.notna().all())
    end = ending.price_position.to_numpy(dtype=int)
    start = idx[panel.label_observed.to_numpy()]
    audit.check('observed_labels_no_missing_session', np.array_equal(end - start, date_index[end] - date_index[start]))
    audit.close('observed_label_from_daily', prices[end] / prices[start] - 1, known[Y])


def load_panel(audit, release_audit):
    integration = DATA / 'integration'
    features = pd.read_parquet(integration / 'features.parquet')
    labels = pd.read_parquet(integration / 'labels.parquet')
    eligible = pd.read_parquet(integration / 'eligibility_diagnostics.parquet')
    availability = eligible[['identity_eligible_asof', 'universe_candidate_asof',
                             'exact_admitted_price_asof', 'warmup_253_asof']].all(axis=1)
    audit.check('eligibility_is_asof_conjunction', eligible.eligible_asof.equals(availability))
    audit.check('feature_grid_is_eligibility_grid', key_digest(features) == key_digest(eligible.loc[availability]))
    audit.check('feature_and_label_grid_match', key_digest(features) == key_digest(labels))
    audit.check('unique_security_per_signal_date', not features.duplicated(['security_id', 'signal_date']).any())
    panel = features.merge(labels, on=KEYS, validate='one_to_one')
    panel = panel.sort_values(['signal_date', 'security_id', 'source_symbol'], ignore_index=True)
    audit.check('known_outcome_flag', np.array_equal(panel.label_observed, np.isfinite(panel[Y])))
    audit.check('unknown_outcomes_are_null', panel.loc[~panel.label_observed, Y].isna().all())

    sessions = pd.read_csv(DATA / 'market_inputs/sessions.csv', dtype=str).sort_values('session_date')
    calendar = pd.read_csv(DATA / 'market_inputs/monthly_signals.csv', dtype=str).sort_values('session_date')
    audit.check('unique_calendar_dates', sessions.session_date.is_unique and calendar.session_date.is_unique)
    last_dates = sessions.groupby(sessions.session_date.str[:7]).session_date.max()
    audit.check('month_end_from_sessions', last_dates.tolist() == calendar.session_date.tolist())
    audit.check('monthly_availability_from_sessions', same_values(calendar.daily_bar_available_at_utc,
                    calendar.session_date.map(sessions.set_index('session_date').daily_bar_available_at_utc)))

    calendar = calendar.set_index('session_date')
    next_session = pd.Series(calendar.index, index=calendar.index).shift(-1)
    audit.check('label_end_is_next_month_end', same_values(panel.label_end_date, panel.signal_date.map(next_session)))
    audit.check('label_availability_from_calendar', same_values(
        panel.label_available_at_utc, panel.label_end_date.map(calendar.daily_bar_available_at_utc)))
    panel['signal_at'] = close_timestamps(panel.signal_date.map(calendar.monthly_signal_at_utc))
    panel['signal_prices_available_at'] = close_timestamps(panel.signal_date.map(calendar.daily_bar_available_at_utc))
    panel['label_end_at'] = close_timestamps(panel.label_end_date.map(calendar.close_at_utc))
    panel['label_available_at'] = close_timestamps(panel.label_available_at_utc)
    audit.check('market_inputs_available_before_signal', panel.signal_prices_available_at.lt(panel.signal_at).all())
    known = panel.loc[panel.label_observed]
    audit.check('known_labels_after_signal', known.label_end_at.gt(known.signal_at).all())
    audit.check('known_labels_after_price_close', known.label_available_at.gt(known.label_end_at).all())

    fund_file = DATA / 'fundamentals/issuer_layer_v5/security_monthly_values_and_reasons.parquet'
    cfo = pd.read_parquet(fund_file, columns=KEYS + ['value', 'source_filed', 'available_date', 'status'],
                          filters=[('feature', '=', CFO)])
    cfo = panel[KEYS + [CFO]].merge(cfo, on=KEYS, how='left', validate='one_to_one')
    audit.check('cfo_diagnostics_cover_panel', cfo.status.notna().all())
    audit.close('cfo_from_fundamental_release', cfo.value, cfo[CFO])
    audit.check('cfo_observation_status', cfo.status.eq('observed_asof_in_saved_snapshot').equals(cfo[CFO].notna()))
    known_cfo = cfo.loc[cfo[CFO].notna()]
    audit.check('cfo_available_at_signal', known_cfo.available_date.le(known_cfo.signal_date).all() and
                known_cfo.source_filed.lt(known_cfo.signal_date).all())

    for relative in [
        'market_inputs/sessions.csv', 'prices/analytical_admitted_daily.parquet',
        'integration/eligibility_diagnostics.parquet', fund_file.relative_to(DATA).as_posix(),
    ]:
        key = (DATA / relative).relative_to(ROOT).as_posix()
        audit.check('ancillary_release_digest', digest(DATA / relative) == release_audit[key], key)
    recalculate_price_inputs(audit, panel, sessions)

    panel['rev'] = np.nan
    panel['cfo'] = 0.0
    for _, group in panel.groupby('signal_date'):
        n = len(group)
        panel.loc[group.index, 'rev'] = 0.5 - (rankdata(group.momentum_21) - .5) / n
        observed = group.loc[group[CFO].notna(), CFO]
        if len(observed):
            panel.loc[observed.index, 'cfo'] = (rankdata(observed) - .5) / len(observed) - .5
        for target, source in MARKET.items():
            panel.loc[group.index, target] = np.median(group[source])
    audit.check('unavailable_cfo_is_neutral', panel.loc[panel[CFO].isna(), 'cfo'].eq(0).all())
    return panel, calendar


def load_run(audit, folder, freeze, config, lane, count_key):
    manifest = read(folder / 'run.json')
    audit.check('run_status_and_id', manifest['status'] == 'complete' and manifest['id'] == config['id'] and
                manifest['lane'] == lane and manifest['stage'] == 'development', lane)
    audit.check('freeze_before_run', pd.Timestamp(freeze['frozen_at_utc']) < pd.Timestamp(manifest['started_at'])
                <= pd.Timestamp(manifest['ended_at']), lane)
    audit.check('run_seed_and_freeze', manifest['seed'] == config['seed'] and manifest['hashes'] == freeze, lane)
    for name, expected in freeze['code'].items():
        audit.check('run_code_digest', manifest['code'][Path(name).name] == expected, [lane, name])
    audit.check('run_output_inventory', {p.relative_to(folder).as_posix() for p in folder.rglob('*')
                if p.is_file() and p.name != 'run.json'} == {entry['file'] for entry in manifest['outputs']}, lane)
    for entry in manifest['outputs']:
        file = folder / entry['file']
        audit.check('run_output_digest_and_bytes', file.stat().st_size == entry['bytes'] and
                    digest(file) == entry['sha256'], [lane, entry['file']])
    output = pd.read_parquet(folder / 'predictions.parquet')
    audit.check('unique_forecast_keys', not output.duplicated(KEYS).any(), lane)
    audit.check('finite_forecasts', np.isfinite(output.drop(columns=KEYS).to_numpy()).all(), lane)
    audit.check('run_row_count', len(output) == manifest.get('prediction_rows', manifest.get('rows')), lane)
    return output, manifest[count_key]


def independent_fold(audit, panel, calendar, year, references):
    january = calendar.index[calendar.month.eq(f'{year}-01')].item()
    boundary = pd.Timestamp(january + 'T22:30:00+00:00')
    available = panel.label_available_at.lt(boundary)
    complete = panel.label_end_at.lt(boundary)
    previous = panel.signal_at.lt(boundary)
    train = panel.loc[panel.label_observed & available & complete & previous].copy()
    predict = panel.loc[panel.signal_date.str.startswith(str(year))].copy()
    audit.check('no_training_date_in_prediction', set(train.signal_date).isdisjoint(predict.signal_date), year)
    audit.check('prediction_after_fit_and_at_month_end', predict.signal_at.gt(boundary).all() and
                predict.signal_at.dt.strftime('%H:%M:%S').eq('23:00:00').all(), year)
    audit.check('training_cohorts_complete', train.groupby('signal_date').size().eq(
        panel.loc[panel.label_observed].groupby('signal_date').size().reindex(train.signal_date.unique())).all(), year)
    summary = {
        'year': year, 'fit_at': boundary.isoformat(), 'rows': len(train),
        'dates': train.signal_date.nunique(), 'last_train_signal': train.signal_date.max(),
        'last_label_end': train.label_end_date.max(),
        'last_label_available': train.label_available_at.max().isoformat(),
        'train_keys_sha256': key_digest(train), 'prediction_keys_sha256': key_digest(predict),
        'prediction_rows': len(predict),
    }
    for source, record in references.items():
        for field, value in summary.items():
            audit.check('frozen_or_logged_fold_matches_sources', record[field] == value, [year, source, field])
    monthly = train.groupby('signal_date')[Y].mean()
    train['d'] = train[Y] - train.signal_date.map(monthly)
    audit.close('target_residual_mean_by_cohort', train.groupby('signal_date').d.mean().to_numpy(), np.zeros(len(monthly)))
    weights = train.signal_date.map(len(train) / len(monthly) / train.signal_date.value_counts()).to_numpy()
    daily_weight = pd.Series(weights).groupby(train.signal_date.to_numpy()).sum()
    audit.close('identical_total_weight_per_training_cohort', np.repeat(len(train) / len(monthly), len(monthly)), daily_weight)
    return train, predict, monthly, weights


def select_by_keys(output, predict):
    return predict[KEYS].merge(output, on=KEYS, how='left', validate='one_to_one')


def centered(values, frame):
    groups = frame.signal_date.to_numpy()
    series = pd.Series(np.asarray(values))
    return (series - series.groupby(groups).transform('mean')).to_numpy()


def check_ridge_gradient(audit, name, x, y, weight, coefficients, intercept, alpha):
    errors = (x @ coefficients + intercept - y) * weight / np.sum(weight)
    audit.close(name + '_signed_objective_gradients', np.zeros(x.shape[1] + 1),
                np.r_[np.sum(errors), x.T @ errors + alpha * coefficients / np.sum(weight)])


def replay_level(audit, train, predict, monthly, record, output, config):
    recent = monthly.iloc[-config['level']['level_mean60']:]
    cols = list(MARKET)
    alpha = config['level']['level_ridge']['alpha']
    x_train = train.groupby('signal_date')[cols].first().reindex(monthly.index).to_numpy()
    mean, spread = x_train.mean(axis=0), x_train.std(axis=0)
    spread[spread == 0] = 1
    coefficients = np.array([record['ridge_coefficients'][name] for name in cols])
    intercept = record['ridge_intercept']
    audit.check('level_predictor_names_and_alpha', record['ridge_predictors'] == cols and record['ridge_alpha'] == alpha)
    audit.close('level_scaler_mean', mean, [record['ridge_center'][name] for name in cols])
    audit.close('level_scaler_scale', spread, [record['ridge_scale'][name] for name in cols])
    audit.check('level_observed_train_months', len(monthly) == record['months_for_level_ridge'] and
                not any(record['ridge_missing_training_months'].values()) and
                not any(record['ridge_missing_prediction_months'].values()))
    check_ridge_gradient(audit, 'level_ridge', (x_train - mean) / spread, monthly.to_numpy(),
                         np.ones(len(monthly)), coefficients, intercept, alpha)

    test = select_by_keys(output, predict)
    audit.close('level_zero', np.zeros(len(test)), test.level_zero)
    audit.close('level_ridge_prediction_replay', (predict[cols].to_numpy() - mean) / spread @ coefficients + intercept,
                test.level_ridge)
    audit.check('level_completed_dates', recent.index.tolist() == record['window_dates'])
    audit.close('level_completed_date_means', recent, record['window_mean_returns'])
    mean60 = recent.mean()
    decay = np.exp2(np.arange(1 - len(recent), 1) / config['level']['level_ewma12']['half_life'])
    ewma = recent.to_numpy() @ (decay / decay.sum())
    audit.close('level_mean60_log_and_predictions', np.full(len(test) + 1, mean60), np.r_[test.level_mean60, record['level_mean60']])
    audit.close('level_ewma_log_and_predictions', np.full(len(test) + 1, ewma), np.r_[test.level_ewma12, record['level_ewma12']])

    history = train[train.signal_date.isin(recent.index)].groupby('security_id')
    counts = history[Y].size()
    target_count = predict.security_id.map(counts).fillna(0).to_numpy()
    residual = predict.security_id.map(history.d.mean()).fillna(0).to_numpy()
    audit.check('no_history_logged', int((target_count == 0).sum()) == record['no_history_prediction_rows'])
    audit.check('history_count_distribution_logged', dict(record['history_security_counts']) ==
                {str(key): value for key, value in counts.value_counts().items()})
    shrink = config['shrinkage']
    audit.close('shrunk_full_prediction', centered(residual, predict), test.sh_full)
    audit.close('shrunk_half_prediction', centered(residual * shrink['constant_weight'], predict), test.sh_half)
    audit.close('shrunk_n24_prediction', centered(residual / (1 + shrink['count_prior'] / np.maximum(target_count, 1)), predict),
                test.sh_n24)
    audit.close('raw_historical_prediction', predict.security_id.map(history[Y].mean()).fillna(mean60), test.historical)


def replay_selection(audit, train, predict, weights, attempts, output, config):
    test = select_by_keys(output, predict)
    audit.close('reversal_rank_rule_on_all_keys', centered(predict.rev, predict), test.rev_rule)
    audit.close('cfo_rank_rule_on_all_keys', centered(predict.cfo, predict), test.cfo_rule)
    audit.close('blend_rank_rule_on_all_keys', centered((predict.rev + predict.cfo) / 2, predict), test.blend_rule)
    for attempt in attempts:
        name = attempt['model']
        cols = config['selection']['model_variants'][name]
        spec = config['selection']['ridge']
        audit.check('selection_settings_and_status', attempt['status'] == 'complete' and
                    attempt['ridge'] == spec and attempt['predictors'] == cols, name)
        audit.check('selection_cfo_counts', int(train[CFO].notna().sum()) == attempt['cfo_observed_training_rows'] and
                    int(predict[CFO].notna().sum()) == attempt['cfo_observed_prediction_rows'], name)
        beta = np.array([attempt['coefficients'][column] for column in cols])
        intercept = attempt['intercept']
        check_ridge_gradient(audit, name, train[cols].to_numpy(), train.d, weights, beta, intercept, spec['alpha'])
        forecast = predict[cols].to_numpy() @ beta + intercept
        audit.close(name + '_prediction_replay', centered(forecast, predict), test[name])


def replay_probability(audit, train, predict, monthly, weights, record, attempts, output, config):
    spec = config['probability']
    target = train[Y].le(spec['threshold']).to_numpy()
    dates = monthly.index[-spec['window']:]
    history = train.loc[train.signal_date.isin(dates)].copy()
    window_event = history[Y].le(spec['threshold'])
    date_count = history.signal_date.value_counts()
    mass = 1 / (len(dates) * history.signal_date.map(date_count))
    probability = mass[window_event].sum()
    tail_mean = (mass[window_event] * history.loc[window_event, Y]).sum() / probability
    other_mean = (mass[~window_event] * history.loc[~window_event, Y]).sum() / (1 - probability)
    expected_mean = monthly.loc[dates].mean()
    audit.close('total_expectation_in_completed_history', expected_mean, probability * tail_mean + (1 - probability) * other_mean)
    history_log = record['historical_window']
    audit.check('probability_completed_dates_and_rows', history_log['dates'] == dates.tolist() and
                history_log['first_date'] == dates[0] and history_log['last_date'] == dates[-1] and
                history_log['rows'] == len(history) and history_log['loss_rows'] == int(window_event.sum()))
    audit.check('probability_history_end_and_availability', history_log['latest_label_end'] == history.label_end_date.max() and
                history_log['latest_label_available'] == history.label_available_at.max().isoformat())
    for name, value in [('prob_hist', probability), ('mu_loss', tail_mean), ('mu_other', other_mean), ('mean', expected_mean)]:
        audit.close('historical_probability_moment_' + name, value, history_log[name])

    test = select_by_keys(output, predict)
    audit.close('probability_historical_replay', np.full(len(test), probability), test.prob_hist)
    audit.close('binary_history_mean_equals_level_mean60', np.full(len(test), expected_mean), test.exp_hist)
    for attempt in attempts:
        name = attempt['model']
        cols = spec['features'][name.removeprefix('prob_')]
        audit.check('probability_settings_and_status', attempt['settings'] == spec['logistic'] and
                    attempt['status'] == 'complete' and history_log['dates'] == dates.tolist() and
                    not attempt['warnings'] and 0 < attempt['iterations'][0] < spec['logistic']['max_iter'] and
                    attempt['fit_at'] == record['fit_at'], name)
        transform = attempt['standardization']
        audit.check('probability_transform_columns', transform['columns'] == cols, name)
        x = train[cols].to_numpy()
        relative_mass = weights / weights.sum()
        center = relative_mass @ x
        spread = np.sqrt(relative_mass @ (x - center) ** 2)
        spread[spread <= 1e-12] = 1
        audit.close(name + '_training_weighted_center', center, transform['center'])
        audit.close(name + '_training_weighted_scale', spread, transform['scale'])
        beta = np.asarray(attempt['coefficients'][0])
        intercept = attempt['intercept'][0]
        forecast = expit((predict[cols].to_numpy() - center) / spread @ beta + intercept)
        audit.close(name + '_prediction_coefficient_replay', forecast, test[name])
        train_x = (x - center) / spread
        fit_error = (expit(train_x @ beta + intercept) - target) * relative_mass
        gradient = np.r_[fit_error.sum(), train_x.T @ fit_error + beta / (spec['logistic']['C'] * weights.sum())]
        audit.close(name + '_objective_gradient', np.zeros(len(cols) + 1), gradient, atol=2e-6)

    for name in ('hist', 'risk', 'signals'):
        scores = test['prob_' + name]
        audit.check('probabilities_are_between_zero_and_one', scores.between(0, 1).all(), name)
        audit.close('binary_conditional_forecast_' + name, other_mean + scores * (tail_mean - other_mean), test['exp_' + name])


LEVELS = ['level_zero', 'level_mean60', 'level_ewma12', 'level_ridge']
SHRINK = ['sh_full', 'sh_half', 'sh_n24']
MODELS = ['res_ridge_rev', 'res_ridge_cfo', 'res_ridge_both']
RULES = ['rev_rule', 'cfo_rule', 'blend_rule']
PROBABILITIES = ['prob_hist', 'prob_risk', 'prob_signals']
METRICS = ['mse', 'mae', 'bias', 'rank_ic', 'spread', 'brier', 'logloss', 'auc', 'observed_rate', 'forecast']


def spearman(score, target):
    if len(score) < 2 or np.ptp(score) == 0 or np.ptp(target) == 0:
        return np.nan
    return np.corrcoef(rankdata(score), rankdata(target))[1, 0]


def reproduce_monthly(grid, loss_cutoff):
    records = []
    for date, cross_section in grid.groupby('signal_date'):
        known = cross_section.loc[cross_section.label_observed]
        if known.empty:
            continue
        y = known[Y].to_numpy()
        level = np.mean(y)

        def emit(track, model, count=len(y), **measures):
            records.append({'date': date, 'track': track, 'model': model, 'known': count, **measures})

        def errors(forecast, actual):
            err = forecast - actual
            return {'mse': np.mean(err * err), 'mae': np.mean(np.abs(err)), 'bias': np.mean(err)}

        for model in LEVELS:
            score = cross_section[model].iloc[0]
            emit('level', model, actual=level, forecast=score, **errors(score, level))
            emit('raw', model, **errors(known[model].to_numpy(), y))
        for model in ['historical', 'exp_hist', 'exp_risk', 'exp_signals']:
            emit('raw', model, **errors(known[model].to_numpy(), y))
        for model in SHRINK + MODELS:
            emit('raw', 'mean_plus_' + model, **errors((known.level_mean60 + known[model]).to_numpy(), y))
        emit('selection', 'zero', mse=np.var(y))

        for track, full in [('selection', cross_section), ('cfo_selection', cross_section.loc[cross_section[CFO].notna()])]:
            assessed = full.loc[full.label_observed]
            realized = assessed[Y].to_numpy()
            n = len(full) // 5
            for model in ['historical', *SHRINK, *MODELS, *RULES]:
                score = assessed[model].to_numpy()
                order = np.lexsort((full.source_symbol.to_numpy(), full.security_id.to_numpy(), -full[model].to_numpy()))
                returns = full[Y].to_numpy()[order]
                endpoints = np.r_[returns[:n], returns[-n:]] if n else np.empty(0)
                missing = np.isnan(endpoints).sum()
                measures = {
                    'rank_ic': spearman(score, realized), 'quintile_size': n, 'quintile_missing': missing,
                    'spread': returns[:n].mean() - returns[-n:].mean() if n and not missing else np.nan,
                }
                if track == 'selection' and model not in RULES:
                    measures['mse'] = np.var(score - realized)
                emit(track, model, len(realized), **measures)

        is_event = y <= loss_cutoff
        positive = is_event.sum()
        negative = len(y) - positive
        for model in PROBABILITIES:
            probability = known[model].to_numpy()
            chosen = np.where(is_event, probability, 1 - probability)
            loss = -np.log(np.clip(chosen, 1e-12, 1 - 1e-12)).mean()
            auc = ((rankdata(probability)[is_event].sum() - positive * (positive + 1) / 2)
                   / (positive * negative)) if positive and negative else np.nan
            emit('probability', model, brier=np.mean((probability - is_event) ** 2), logloss=loss,
                 auc=auc, observed_rate=is_event.mean(), forecast=probability.mean())
    return pd.DataFrame(records)


def compare_table(audit, name, expected, actual, index):
    expected = expected.set_index(index).sort_index()
    actual = actual.set_index(index).sort_index()
    audit.check(name + '_keys', expected.index.equals(actual.index) and expected.index.is_unique)
    audit.check(name + '_fields', set(expected.columns) == set(actual.columns))
    for column in expected.columns:
        audit.close(name + '_' + column, expected[column], actual[column])


def summarize_monthly(monthly):
    records = []
    for (track, model), frame in monthly.groupby(['track', 'model']):
        records.append({
            'track': track, 'model': model, **{metric: frame[metric].mean() for metric in METRICS},
            'scored_months': len(frame), 'rank_months': frame.rank_ic.notna().sum(),
            'spread_months': frame.spread.notna().sum(), 'mean_known_rows': frame.known.mean(),
        })
    summary = pd.DataFrame(records)
    raw = summary.loc[summary.track.eq('raw'), 'mse']
    for base in ['historical', 'level_mean60']:
        score = summary.loc[summary.track.eq('raw') & summary.model.eq(base), 'mse'].item()
        summary.loc[raw.index, 'r2_vs_' + base] = 1 - raw / score
    return summary


def replay_contrasts(audit, expected, actual, config):
    families = {
        'level_mse': ('level', 'mse'), 'centered_mse': ('selection', 'mse'),
        'rank_ic': ('selection', 'rank_ic'), 'cfo_rank_ic': ('cfo_selection', 'rank_ic'),
        'brier': ('probability', 'brier'),
    }
    items = config['evaluation']['primary']
    settings = config['evaluation']['bootstrap']
    dates = sorted(expected.date.unique())
    n = len(dates)
    rng = np.random.default_rng(settings['seed'])
    length = settings['block_months']
    block_count = (n + length - 1) // length
    simulations = []
    for _ in range(settings['reps']):
        starts = rng.integers(0, n, size=block_count)
        replicate = [((start + i) % n) for start in starts for i in range(length)]
        simulations.append(replicate[:n])
    sims = np.asarray(simulations, dtype=int)
    alpha = 1 - settings['interval']
    p = np.array([alpha / 2, 1 - alpha / 2, alpha / (2 * len(items)), 1 - alpha / (2 * len(items))])
    rows = []
    for metric, todo, baseline in items:
        track, column = families[metric]
        scores = expected.loc[expected.track.eq(track)].set_index(['model', 'date'])[column]
        current = scores.loc[todo].reindex(dates)
        if baseline == 'zero' and column == 'rank_ic':
            effect = current
        elif column == 'rank_ic':
            effect = current - scores.loc[baseline].reindex(dates)
        else:
            effect = scores.loc[baseline].reindex(dates) - current
        sample = np.nanmean(effect.to_numpy()[sims], axis=1)
        lo, hi, family_lo, family_hi = np.quantile(sample[np.isfinite(sample)], p)
        rows.append(dict(metric=metric, candidate=todo, control=baseline, months=effect.notna().sum(),
                         effect_improvement=effect.mean(), ci95_low=lo, ci95_high=hi,
                         family_ci95_low=family_lo, family_ci95_high=family_hi))
    compare_table(audit, 'prespecified_contrasts', pd.DataFrame(rows), actual, ['metric', 'candidate', 'control'])


def replay_calibration(audit, observed, actual, threshold):
    weight = 1 / observed.signal_date.map(observed.signal_date.value_counts()).to_numpy()
    outcomes = observed[Y].le(threshold).to_numpy()
    bins = np.arange(11) / 10
    records = []
    for model in PROBABILITIES:
        scores = observed[model].to_numpy()
        bucket = np.minimum(np.searchsorted(bins, scores, side='right') - 1, 9)
        for index in sorted(set(bucket)):
            members = bucket == index
            mass = weight[members].sum()
            records.append(dict(model=model, bin_low=bins[index], bin_high=bins[index + 1], rows=members.sum(),
                                months=len(set(observed.signal_date.to_numpy()[members])), date_weight=mass,
                                mean_probability=weight[members] @ scores[members] / mass,
                                observed_rate=weight[members] @ outcomes[members] / mass))
    compare_table(audit, 'weighted_calibration', pd.DataFrame(records), actual, ['model', 'bin_low', 'bin_high'])


def replay_evaluation(audit, grid, out, config, folders, freeze):
    manifest = read(out / 'run.json')
    audit.check('assessment_did_not_fit', manifest['status'] == 'complete' and manifest['fits'] == 0)
    audit.check('assessment_kept_frozen_configuration', manifest['hashes'] == freeze)
    for entry in manifest['outputs']:
        file = out / entry['file']
        audit.check('assessment_output_digest', file.stat().st_size == entry['bytes'] and
                    digest(file) == entry['sha256'], entry['file'])

    observed = grid.loc[grid.label_observed]
    threshold = config['probability']['threshold']
    events = observed[Y].le(threshold)
    coverage = read(out / 'coverage.json')
    statistics = {'forecast_rows': len(grid), 'forecast_months': grid.signal_date.nunique(),
                  'label_rows': len(observed), 'label_months': observed.signal_date.nunique(),
                  'cfo_label_rows': int(observed[CFO].notna().sum()), 'loss_event_rows': int(events.sum()),
                  'forecast_key_sha256': key_digest(grid)}
    for key, value in statistics.items():
        audit.check('assessment_coverage_from_sources', coverage[key] == value == manifest['coverage'][key], key)
    for lane, folder in folders.items():
        forecast_file = folder / 'predictions.parquet'
        entry = coverage['sources'][lane]
        audit.check('assessment_used_reviewed_forecasts', (ROOT / entry['path']) == forecast_file and
                    digest(forecast_file) == entry['sha256'] and entry == manifest['coverage']['sources'][lane], lane)

    monthly = reproduce_monthly(grid, threshold)
    compare_table(audit, 'monthly_metrics', monthly, pd.read_csv(out / 'monthly.csv'), ['date', 'track', 'model'])
    compare_table(audit, 'summary_metrics', summarize_monthly(monthly), pd.read_csv(out / 'summary.csv'), ['track', 'model'])
    first_period = monthly.date.lt('2018-01-01')
    periods = pd.concat([summarize_monthly(monthly.loc[first_period]).assign(period='2014-2017'),
                         summarize_monthly(monthly.loc[~first_period]).assign(period='2018-2021')])
    compare_table(audit, 'subperiod_metrics', periods, pd.read_csv(out / 'subperiods.csv'), ['period', 'track', 'model'])
    replay_contrasts(audit, monthly, pd.read_csv(out / 'contrasts.csv'), config)
    replay_calibration(audit, observed, pd.read_csv(out / 'calibration.csv'), threshold)

    raw = monthly.loc[monthly.track.eq('raw')].pivot(index='date', columns='model', values='mse')
    audit.close('assessment_history_probability_mean_mse_identity', raw.exp_hist, raw.level_mean60)
    auc = monthly.loc[(monthly.track.eq('probability') & monthly.model.eq('prob_hist')), 'auc'].dropna()
    audit.close('constant_annual_probability_auc_is_half', np.repeat(0.5, len(auc)), auc)
    date_masses = 1 / (observed.signal_date.map(observed.signal_date.value_counts()) * statistics['label_months'])
    event_mass = date_masses[events].sum()
    moments = {'mean': float(date_masses @ observed[Y]), 'event_rate': float(event_mass),
               'mean_if_event': float(date_masses[events] @ observed.loc[events, Y] / event_mass),
               'mean_if_other': float(date_masses[~events] @ observed.loc[~events, Y] / (1 - event_mass))}
    audit.close('assessment_empirical_moment_identity', moments['mean'],
                event_mass * moments['mean_if_event'] + (1 - event_mass) * moments['mean_if_other'])
    realized_level = monthly.loc[monthly.track.eq('level') & monthly.model.eq('level_zero')].set_index('date').actual
    associations = {}
    for track in ['selection', 'cfo_selection']:
        dates = monthly.loc[monthly.track.eq(track) & monthly.model.eq('cfo_rule')].set_index('date')
        associations[track] = {
            f'spearman_cohort_return_vs_{metric}': float(dates[metric].corr(realized_level, method='spearman'))
            for metric in ['rank_ic', 'spread']
        }
    statistics['missing_outcome_rows'] = len(grid) - len(observed)
    statistics['realized_bin_moments_equal_date_weight'] = moments
    statistics['cfo_sort_quality_vs_cohort_return_descriptive'] = associations
    return statistics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for lane in ('level', 'selection', 'probability', 'evaluation'):
        parser.add_argument('--' + lane, default=RUNS / lane / 'run01', type=Path)
    args = parser.parse_args()
    audit = Audit()
    freeze = read(RESEARCH / 'prefit.json')
    config = read(RESEARCH / 'protocol.json')
    audit.check('protocol_digest', digest(RESEARCH / 'protocol.json') == freeze['protocol_sha256'])
    audit.check('recorded_prefit_id_and_fit_count', freeze['id'] == config['id'] and freeze['fits_before_freeze'] == 0)
    release = {entry['path']: entry['sha256'] for entry in read(DATA / 'manifest.json')['files']}
    for name, expected in {**freeze['inputs'], **freeze['code']}.items():
        audit.check('prefit_digests', digest(ROOT / name) == expected, name)
        if name in release:
            audit.check('prefit_agrees_with_release', release[name] == expected, name)

    panel, calendar = load_panel(audit, release)
    folders = {name: getattr(args, name).resolve() for name in ('level', 'selection', 'probability')}
    fold_budgets = {'level': ('fitted_models', 'level_ridge'), 'selection': ('fits', 'residual_ridge'),
                    'probability': ('fits', 'logistic')}
    years = list(range(config['calendar']['start'], config['calendar']['end'] + 1))
    grid = panel.loc[panel.signal_date.str[:4].astype(int).isin(years)].copy()
    grid_digest = key_digest(grid)
    outputs, fit_counts = {}, {}
    for lane, folder in folders.items():
        budget, method = fold_budgets[lane]
        output, count = load_run(audit, folder, freeze, config, lane, budget)
        outputs[lane], fit_counts[lane] = output, count
        audit.check('lane_fits_match_budget', count == config['budget'][method], lane)
        audit.check('forecast_grid_includes_missing_outcomes', key_digest(output) == grid_digest, lane)
        grid = grid.merge(output, on=KEYS, validate='one_to_one')
    audit.check('total_model_count_matches_budget', sum(fit_counts.values()) == config['budget']['total'])

    selection = read(folders['selection'] / 'attempts.json')
    probability = read(folders['probability'] / 'attempts.json')
    for attempts, lane, models in [(selection, 'selection', MODELS), (probability, 'probability', PROBABILITIES[1:])]:
        audit.check('fit_logs_match_budget_and_design', sorted((attempt['year'], attempt['model']) for attempt in attempts)
                    == sorted((year, model) for year in years for model in models) and len(attempts) == fit_counts[lane], lane)
    frozen_folds = {record['year']: record for record in freeze['folds']}
    probability_folds = {record['year']: record for record in read(folders['probability'] / 'folds.json')}
    audit.check('eight_fixed_fold_years', sorted(frozen_folds) == sorted(probability_folds) == years)
    for year in years:
        level_record = read(folders['level'] / f'fold_{year}.json')
        prob_record = probability_folds[year]
        selection_year = [attempt for attempt in selection if attempt['year'] == year]
        probability_year = [attempt for attempt in probability if attempt['year'] == year]
        references = {'prefit': frozen_folds[year], 'level': level_record['timing'], 'probability': prob_record,
                      **{attempt['model']: attempt for attempt in selection_year}}
        train, predict, monthly, weights = independent_fold(audit, panel, calendar, year, references)
        replay_level(audit, train, predict, monthly, level_record, outputs['level'], config)
        replay_selection(audit, train, predict, weights, selection_year, outputs['selection'], config)
        replay_probability(audit, train, predict, monthly, weights, prob_record, probability_year, outputs['probability'], config)

    evaluation = args.evaluation.resolve()
    statistics = replay_evaluation(audit, grid, evaluation, config, folders, freeze)
    result = {
        'id': config['id'], 'status': 'pass' if not audit.failures else 'failed', 'fits_performed_in_review': 0,
        'checks': sum(audit.checks.values()), 'failures': audit.failures, 'checks_by_name': dict(sorted(audit.checks.items())),
        'max_absolute_errors': dict(sorted(audit.errors.items())), 'evaluated_fits_by_lane': fit_counts,
        'evaluated_runs': {name: folder.relative_to(ROOT).as_posix() for name, folder in {**folders, 'evaluation': evaluation}.items()},
        'provenance': {'review_sha256': digest(Path(__file__)), 'freeze_sha256': digest(RESEARCH / 'prefit.json'),
                       'protocol_sha256': digest(RESEARCH / 'protocol.json')},
        'statistics': statistics,
        'scope': 'Checks canonical release data, frozen forecast provenance, coefficients, dating and evaluation arithmetic. '
                 'Release availability conventions and the development data limitations still apply.',
    }
    (RESEARCH / 'review.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps({'status': result['status'], 'checks': result['checks'], 'failures': audit.failures}))
    if audit.failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
