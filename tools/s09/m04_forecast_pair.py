"""Build the frozen S05 sensitivity pair on the released 21-session next-Close label."""

import argparse
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s05_final import run as frozen
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import EXACT, ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m04_forecast_pair'
PROTOCOL = OUT / 'protocol.json'
ADMISSIONS = gate.released.ADMISSIONS
DAILY = gate.released.BARS
DAILY_MANIFEST = gate.released.MANIFEST
FEATURES = ROOT / 'research/data_foundation/s02/price_features.parquet'
FUNDAMENTALS = ROOT / 'research/data_foundation/s03/provenance_development.parquet'
CALENDAR = gate.replay.s06_scenarios.CALENDAR
TRANSFER = ROOT / 'research/stages/s05/final/transfer_contract.json'
KEY = ['signal_date', 'security_id']
PAIR = ('fixed_blend', 'ml_joint')
CFO_FIELDS = [EXACT, 'period_end', 'source_filed', 'available_date']


def calendar_inputs():
    data = pd.read_csv(CALENDAR, usecols=['date', 'is_month_end', 'close_at_utc', 'signal_at_utc',
                                         'daily_bar_available_at_utc'], parse_dates=['date']).set_index('date', verify_integrity=True)
    for column in ('close_at_utc', 'signal_at_utc', 'daily_bar_available_at_utc'):
        data[column] = pd.to_datetime(data[column], utc=True, format='mixed')
    assert data.index.is_monotonic_increasing
    return data


def roster(first, last):
    fields = [*KEY, 'provider_ticker', 'signal_at_utc', 'membership_available_at_utc',
              'ticker_known_at_utc', 'cusip_known_at_utc']
    bounds = [('signal_date', '>=', first), ('signal_date', '<=', last)]
    data = pd.read_parquet(ADMISSIONS, columns=fields, filters=bounds).sort_values(KEY).reset_index(drop=True)
    assert not data.duplicated(KEY).any() and not data.duplicated(['signal_date', 'provider_ticker']).any()
    for source in ('membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc'):
        assert data[source].notna().all() and data[source].le(data.signal_at_utc).all()
    return data


def feature_panel(data):
    first, last = data.signal_date.min(), data.signal_date.max()
    bounds = [('signal_date', '>=', first), ('signal_date', '<=', last)]
    prices = pd.read_parquet(FEATURES, columns=[*KEY, 'momentum_21'], filters=bounds)
    cfo = pd.read_parquet(FUNDAMENTALS, columns=[*KEY, 'signal_at_utc', *CFO_FIELDS],
                         filters=[('signal_date', '>=', first.date().isoformat()), ('signal_date', '<=', last.date().isoformat())])
    cfo['signal_date'] = pd.to_datetime(cfo.signal_date)
    cfo = cfo.rename(columns={'signal_at_utc': 'fundamental_signal_at_utc'})
    features = data.merge(prices, on=KEY, validate='one_to_one').merge(cfo, on=KEY, validate='one_to_one')
    assert len(features) == len(data) and features.fundamental_signal_at_utc.eq(features.signal_at_utc).all()
    known = features.loc[features[EXACT].notna()]
    dates = known.signal_date.dt.strftime('%Y-%m-%d')
    assert known.period_end.le(known.source_filed).all() and known.source_filed.lt(known.available_date).all()
    assert known.available_date.le(dates).all() and np.isfinite(known[EXACT]).all()
    assert np.isfinite(features.momentum_21).all()
    features['reversal'] = -frozen.ranks(features, 'momentum_21')
    features['cfo'] = frozen.ranks(features, EXACT)
    features['blend'] = features.reversal + features.cfo
    return features


def schedule(calendar, dates, horizon):
    months = calendar.index[calendar.is_month_end]
    result = []
    for day in dates:
        position = calendar.index.get_loc(day)
        entry, exit = calendar.index[[position + 1, position + 1 + horizon]]
        confirmation = months[months.searchsorted(exit)]
        assert day < entry < exit <= confirmation
        result.append({'signal_date': day, 'entry_date': entry, 'exit_date': exit, 'confirmation_date': confirmation,
                       'entry_close_at_utc': calendar.at[entry, 'close_at_utc'], 'exit_close_at_utc': calendar.at[exit, 'close_at_utc'],
                       'confirmation_available_at_utc': calendar.at[confirmation, 'signal_at_utc'],
                       'cohort_available_at_utc': max(calendar.at[exit, 'daily_bar_available_at_utc'],
                                                       calendar.at[confirmation, 'signal_at_utc'])})
    return pd.DataFrame(result).set_index('signal_date', verify_integrity=True)


def labels(data, schedule, calendar):
    # A full source-consistent span and dated issue continuity are required for an observed target.
    bars = pd.read_parquet(DAILY, filters=[('session_date', '>=', schedule.index.min()),
                                           ('session_date', '<=', schedule.exit_date.max())])
    good = np.isfinite(bars.adjusted_close_archive) & bars.adjusted_close_archive.gt(0)
    bars = bars.loc[good & bars.assumed_available_at_utc.notna() & bars.source.notna()]
    assert not bars.duplicated(['session_date', 'provider_ticker']).any()
    monthly = {day: frame.set_index('security_id').provider_ticker for day, frame in data.groupby('signal_date')}
    result = []
    for day, dates in schedule.iterrows():
        expected = calendar.loc[day:dates.exit_date].index
        prices = bars.loc[bars.session_date.isin(expected)]
        group = data.loc[data.signal_date.eq(day), [*KEY, 'provider_ticker']].copy()
        grouped = prices.groupby('provider_ticker')
        reliable = grouped.size().eq(len(expected)) & grouped.source.nunique().eq(1)
        available = grouped.assumed_available_at_utc.max()
        quote = prices.pivot(index='session_date', columns='provider_ticker', values='adjusted_close_archive')
        level = quote.loc[dates.exit_date] / quote.loc[dates.entry_date] - 1
        identity = pd.Series(True, index=group.index)
        for confirmation in calendar.loc[(calendar.index > day) & (calendar.index <= dates.confirmation_date) & calendar.is_month_end].index:
            identity &= group.security_id.map(monthly[confirmation]).eq(group.provider_ticker)
        valid = identity & group.provider_ticker.isin(reliable.index[reliable])
        group['y'] = group.provider_ticker.map(level).where(valid)
        group['label_ready_at_utc'] = group.provider_ticker.map(available).clip(lower=dates.cohort_available_at_utc).where(valid)
        group['entry_date'], group['exit_date'] = dates.entry_date, dates.exit_date
        group['confirmation_date'] = dates.confirmation_date
        result.append(group)
    return pd.concat(result, ignore_index=True)


def fit(data, observed, boundary, config):
    usable = observed.loc[observed.y.notna() & observed.label_ready_at_utc.lt(boundary)]
    panel = data.merge(usable, on=[*KEY, 'provider_ticker'], how='inner', validate='one_to_one')
    assert panel.signal_at_utc.lt(boundary).all() and panel.label_ready_at_utc.lt(boundary).all()
    assert panel.signal_date.nunique() == config['calendar']['window_months']
    date_counts = panel.groupby('signal_date').y.transform('size')
    weights = 1 / (panel.signal_date.nunique() * date_counts.to_numpy())
    np.testing.assert_allclose(weights.sum(), 1, rtol=0, atol=1e-14)
    returns = frozen.demean(panel, ['y']).y.to_numpy()
    coefficients = {}
    for name in PAIR:
        fields, multiplier = frozen.DESIGN[name]
        matrix = frozen.demean(panel, fields).to_numpy()
        ridge = multiplier * config['budget']['ridge']
        gram = matrix.T @ (weights[:, None] * matrix) + ridge * np.eye(len(fields))
        rhs = matrix.T @ (weights * returns)
        coefficients[name] = frozen.bounded_coefficients(gram, rhs, config['budget']['upper_slope'])
    return coefficients, panel


def predict(features, windows, coefficients):
    records, month = [], []
    for day, (ids, history) in windows.items():
        day = pd.Timestamp(day)
        part = features.loc[features.signal_date.eq(day)].set_index('security_id', verify_integrity=True).loc[list(ids)]
        assert len(part) == len(ids) and tuple(part.index) == tuple(ids)
        np.testing.assert_allclose(part.momentum_21, history[-1] / history[-22] - 1, rtol=1e-12, atol=1e-13)
        rows = part[['signal_date', 'signal_at_utc', 'provider_ticker', 'momentum_21', EXACT, 'available_date']].copy()
        for name, coefficient in coefficients.items():
            fields, _ = frozen.DESIGN[name]
            design = part[fields].to_numpy()
            values = design @ coefficient
            rows[f'relative_{name}'] = values - values.mean()
            assert abs(rows[f'relative_{name}'].mean()) < 1e-15
        month.append({'signal_date': str(day.date()), 'names': len(rows), 'cfo_observed': int(rows[EXACT].notna().sum()),
                      'maximum_treatment_difference': float((rows.relative_ml_joint - rows.relative_fixed_blend).abs().max())})
        records.append(rows.reset_index())
    return pd.concat(records, ignore_index=True), month


def load_forecasts(path):
    data = pd.read_csv(path, dtype={'security_id': str}, parse_dates=['signal_date'], float_precision='round_trip')
    assert not data.duplicated(KEY).any()
    return {day.date(): {'ids': tuple(part.security_id),
                         **{f'relative_{name}': part[f'relative_{name}'].to_numpy() for name in PAIR}}
            for day, part in data.groupby('signal_date', sort=True)}


def model_inputs(protocol):
    calendar = calendar_inputs()
    boundary = pd.Timestamp(protocol['fit_at_utc'])
    first = pd.Timestamp(protocol['forecast_first_signal'])
    end = pd.Timestamp(protocol['last_development_session'])
    conf = load_json(frozen.PROTOCOL)
    initial = pd.Timestamp(protocol['training_candidate_first_signal'])
    candidates = calendar.loc[initial:first].loc[lambda x: x.is_month_end].index
    grid = schedule(calendar, candidates, protocol['horizon_sessions'])
    grid = grid.loc[grid.cohort_available_at_utc.lt(boundary)].tail(conf['calendar']['window_months'])
    assert len(grid) == conf['calendar']['window_months']
    observed = roster(grid.index.min(), grid.confirmation_date.max())
    assert observed.signal_at_utc.lt(boundary).all()
    training_features = feature_panel(observed.loc[observed.signal_date.isin(grid.index)])
    training_labels = labels(observed, grid, calendar)
    coefficients, train = fit(training_features, training_labels, boundary, conf)

    reference = load_json(gate.replay.PROTOCOL)
    settings = load_json(ROOT / reference['s04_protocol'])
    rule = load_json(ROOT / reference['s06_protocol'])
    assert rule['horizon_sessions'] == protocol['horizon_sessions']
    tape, windows = gate.shared_inputs(settings, rule, end.date())
    assert pd.Timestamp(min(windows)) == first and len(windows) == protocol['signal_count']
    intended = schedule(calendar, pd.DatetimeIndex(windows), protocol['horizon_sessions'])
    assert tuple(intended.entry_date) == tuple(tape[2][day].next_scheduled_session.iat[0] for day in windows)
    assert intended.exit_date.le(end).all()
    future = roster(first, pd.Timestamp(max(windows)))
    assert future.signal_at_utc.gt(boundary).all()
    forecast_features = feature_panel(future)
    return calendar, grid, train, training_features, training_labels, forecast_features, windows, coefficients, conf


def run(protocol):
    calendar, grid, train, inputs, known, future, windows, params, config = model_inputs(protocol)
    forecast, months = predict(future, windows, params)
    # Feed both late versions into the fitter itself, including same-key revisions.
    bound = pd.Timestamp(protocol['fit_at_utc'])
    late = known.loc[known.y.notna()].head(10).assign(label_ready_at_utc=bound)
    for magnitude in (-999.0, 999.0):
        modified = pd.concat([known, late.assign(y=magnitude)], ignore_index=True)
        late_params, late_train = fit(inputs, modified, bound, config)
        assert late_train[KEY].equals(train[KEY])
        for name in PAIR:
            np.testing.assert_array_equal(late_params[name], params[name])
    first = pd.Timestamp(min(windows))
    changed = future.copy()
    newer = changed.signal_date.gt(first)
    changed.loc[newer, ['reversal', 'cfo', 'blend']] *= -1
    changed_forecast, _ = predict(changed, windows, params)
    pd.testing.assert_frame_equal(forecast.loc[forecast.signal_date.eq(first)],
                                  changed_forecast.loc[changed_forecast.signal_date.eq(first)])
    keys = forecast[KEY + [f'relative_{name}' for name in PAIR]]
    csv = keys.to_csv(index=False, lineterminator='\n')
    summaries = []
    for day, group in train.groupby('signal_date'):
        row = grid.loc[day]
        summaries.append({'signal_date': str(day.date()), 'target_entry_close': str(row.entry_date.date()),
                          'target_exit_close': str(row.exit_date.date()), 'identity_confirmed_on': str(row.confirmation_date.date()),
                          'cohort_ready_at_utc': row.cohort_available_at_utc.isoformat(), 'observed_labels': len(group),
                          'latest_actual_label_ready_at_utc': group.label_ready_at_utc.max().isoformat()})
    manifest = load_json(DAILY_MANIFEST)
    transfer = load_json(TRANSFER)
    assert transfer['candidate'] == 'ml_joint' and transfer['role'] == 'single_separate_s09_sensitivity' and not transfer['main_gate_passed']
    assert file_info(ADMISSIONS) in manifest['inputs'] and file_info(FEATURES) in manifest['inputs']
    assert file_info(DAILY) in manifest['outputs']
    s03_verification = load_json(FUNDAMENTALS.parent / 'verification.json')
    assert file_info(FUNDAMENTALS) in s03_verification['outputs']
    receipts = [file_info(file) for file in (ADMISSIONS, DAILY, DAILY_MANIFEST, FEATURES, FUNDAMENTALS, CALENDAR,
                                              TRANSFER, frozen.PROTOCOL, Path(frozen.__file__))]
    result = {'protocol': protocol, 'candidate_role': transfer['role'], 's05_main_gate_passed': transfer['main_gate_passed'],
              'first_historical_daily_price_version_proven': manifest['actual_first_historical_version_verified'],
              'treatment_2020_target_labels_read_by_forecast_build': False, 'reserved_outcomes_read': False,
              'portfolio_roster_loaded_from_m03_conditional_market_tape': True, 'fit_months': len(summaries),
              'fit_rows': len(train), 'max_label_ready_at_utc': train.label_ready_at_utc.max().isoformat(),
              'training_key_sha256': sha256(train[KEY].to_csv(index=False).encode()).hexdigest(),
              'late_label_mutation_preserved_training_and_coefficients': True,
              'future_feature_mutation_preserved_first_signal_forecasts': True,
              'coefficients': {name: dict(zip(frozen.DESIGN[name][0], value.tolist())) for name, value in params.items()},
              'scope': 'Both arms retain identical source data and roster; only slopes differ. Proxy training prices are adjusted 21-session next-Close returns.',
              'signal_rows': len(forecast), 'months': months, 'fit_by_month': summaries,
              'forecasts_csv_sha256': sha256(csv.encode()).hexdigest(), 'inputs': receipts}
    return csv, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--protocol', default=PROTOCOL, type=Path)
    parser.add_argument('--output', default=OUT, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        forecasts, report = run(load_json(args.protocol))
    rows = args.output / 'forecasts.csv'
    summary = args.output / 'summary.json'
    if args.check:
        assert rows.read_bytes() == forecasts.encode()
        assert load_json(summary) == report
    else:
        args.output.mkdir(parents=True, exist_ok=True)
        rows.write_text(forecasts, encoding='utf-8')
        save_json(summary, report)
    print(report['fit_rows'], report['signal_rows'], report['max_label_ready_at_utc'], report['coefficients'])


if __name__ == '__main__':
    main()
