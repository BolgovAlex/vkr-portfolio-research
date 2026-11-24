"""Compare a causal 24-cohort forecast with the frozen M04 development forecast."""

import argparse
import gzip
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd

from tools.s09 import m04_forecast_pair as pair
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m04_historical_forecast_pair'
PROTOCOL = OUT / 'protocol.json'
BASELINE = 'historical_mean'
ML = 'ml_joint'
CLOSE_LABEL_FIELDS = ['entry_date', 'exit_date', 'confirmation_date', 'label_ready_at_utc', 'y']


def historical_at(labels, grid, current, protocol):
    day = current.signal_date.iat[0]
    decision_time, = current.signal_at_utc.unique()
    width = protocol['calendar_cohorts']
    eligible_cohorts = grid.loc[(grid.index < day) & grid.cohort_available_at_utc.lt(decision_time)]
    cohorts = eligible_cohorts.tail(width).index
    assert len(cohorts) == width
    ready = labels.loc[labels.signal_date.isin(cohorts) & labels.security_id.isin(current.security_id)
                       & labels.y.notna() & labels.label_ready_at_utc.lt(decision_time)]
    assert not ready.duplicated(pair.KEY).any()
    assert np.isfinite(ready.y).all()
    estimates = ready.groupby('security_id').agg(
        historical_observed_cohorts=('y', 'size'),
        historical_unshrunk_mean=('y', 'mean'),
        historical_latest_label_ready_at_utc=('label_ready_at_utc', 'max'),
    )
    counts = current.security_id.map(estimates.historical_observed_cohorts).fillna(0).astype(int)
    assert counts.le(width).all()
    means = current.security_id.map(estimates.historical_unshrunk_mean).where(
        counts.eq(protocol['minimum_observed_cohorts_per_security'])
    )
    shrinkage = protocol['shrinkage_to_current_roster']
    center = float(means.mean())
    assert np.isfinite(center)
    return current.assign(
        first_history_cohort=cohorts[0], last_history_cohort=cohorts[-1],
        historical_observed_cohorts=counts,
        historical_latest_label_ready_at_utc=current.security_id.map(estimates.historical_latest_label_ready_at_utc),
        historical_unshrunk_mean=means, historical_roster_center=center,
        forecast_historical_mean=(1 - shrinkage) * means + shrinkage * center,
    )


def check_timing(labels, grid, current, protocol, expected):
    decision_time, = current.signal_at_utc.unique()
    windows = labels.signal_date.between(expected.first_history_cohort.iat[0], expected.last_history_cohort.iat[0])
    probe = labels.loc[windows & labels.y.notna() & labels.security_id.isin(current.security_id)].head(1)
    assert len(probe) == 1
    modified = pd.concat([
        labels,
        probe.assign(y=1000, label_ready_at_utc=decision_time),
        probe.assign(y=-1000, label_ready_at_utc=decision_time + pd.Timedelta(seconds=1)),
        probe.assign(y=2000, signal_date=expected.first_history_cohort.iat[0] - pd.offsets.MonthEnd()),
    ], ignore_index=True)
    pd.testing.assert_frame_equal(historical_at(modified, grid, current, protocol), expected)


def rank_ic(forecast, observed):
    if forecast.nunique() < 2 or observed.nunique() < 2:
        return np.nan
    return float(forecast.rank().corr(observed.rank()))


def score(group):
    available_history = group.forecast_historical_mean.notna()
    available_target = group.y.notna()
    common = group.loc[available_history & available_target]
    assert len(common) >= 2
    centered_y = common.y - common.y.mean()
    result = {
        'signal_date': group.signal_date.iat[0].date().isoformat(),
        'entry_close': group.entry_date.iat[0].date().isoformat(),
        'exit_close': group.exit_date.iat[0].date().isoformat(),
        'signal_at_utc': group.signal_at_utc.iat[0].isoformat(),
        'first_history_cohort': group.first_history_cohort.iat[0].date().isoformat(),
        'last_history_cohort': group.last_history_cohort.iat[0].date().isoformat(),
        'latest_history_label_ready_at_utc': group.historical_latest_label_ready_at_utc.max().isoformat(),
        'eligible_roster': len(group),
        'historical_forecasts': int(available_history.sum()),
        'observed_targets': int(available_target.sum()),
        'common_labels': len(common),
        'missing_history_only': int((~available_history & available_target).sum()),
        'missing_target_only': int((available_history & ~available_target).sum()),
        'missing_both': int((~available_history & ~available_target).sum()),
        'history_count_distribution': {str(key): int(count) for key, count in
                                       group.historical_observed_cohorts.value_counts().sort_index().items()},
    }
    for name in (BASELINE, ML):
        values = common[f'forecast_{name}']
        centered = values - values.mean()
        result[f'{name}_centered_mse'] = float(((centered - centered_y) ** 2).mean())
        result[f'{name}_rank_ic'] = rank_ic(centered, centered_y)
    result['ml_mse_improvement'] = result[f'{BASELINE}_centered_mse'] - result[f'{ML}_centered_mse']
    result['ml_rank_ic_improvement'] = result[f'{ML}_rank_ic'] - result[f'{BASELINE}_rank_ic']
    return result


def run(protocol):
    reference = ROOT / protocol['reference']
    original = load_json(reference / 'summary.json')
    quality = load_json(reference / 'forecast_evaluation.json')
    prior_protocol = original['protocol']
    forecast_file = reference / 'forecasts.csv'
    digest = sha256(forecast_file.read_bytes()).hexdigest()
    assert digest == original['forecasts_csv_sha256'] == quality['forecast_sha256']
    forecast = pd.read_csv(forecast_file, parse_dates=['signal_date'], float_precision='round_trip')
    forecast = forecast[[*pair.KEY, 'relative_ml_joint']].rename(columns={'relative_ml_joint': 'forecast_ml_joint'})
    assert len(forecast) == original['signal_rows'] and not forecast.duplicated(pair.KEY).any()
    assert np.isfinite(forecast.forecast_ml_joint).all()
    assert prior_protocol['horizon_sessions'] == 21
    forecast_dates = pd.DatetimeIndex(forecast.signal_date.unique()).sort_values()
    assert len(forecast_dates) == prior_protocol['signal_count']
    calendar = pair.calendar_inputs()
    candidates = calendar.loc[protocol['candidate_first_signal']:forecast_dates[-1]]
    grid = pair.schedule(calendar, candidates.index[candidates.is_month_end], prior_protocol['horizon_sessions'])
    development_end = pd.Timestamp(prior_protocol['last_development_session'])
    assert grid.exit_date.le(development_end).all() and grid.confirmation_date.le(development_end).all()
    current = pair.roster(grid.index.min(), grid.confirmation_date.max())
    actual = pair.labels(current, grid, calendar)
    evaluated = forecast.merge(actual, on=pair.KEY, how='left', validate='one_to_one', indicator=True)
    assert evaluated._merge.eq('both').all()
    target_receipt = evaluated[[*pair.KEY, *CLOSE_LABEL_FIELDS]].to_csv(index=False, lineterminator='\n')
    target_hash = sha256(target_receipt.encode()).hexdigest()
    assert target_hash == quality['optional_labels_csv_sha256']
    assert int(evaluated.y.notna().sum()) == quality['common_observed_labels']

    forecasts_at_signal = forecast.merge(current[[*pair.KEY, 'signal_at_utc']], on=pair.KEY,
                                         how='left', validate='one_to_one')
    assert forecasts_at_signal.signal_at_utc.eq(forecasts_at_signal.signal_date.map(calendar.signal_at_utc)).all()
    pieces = []
    for _, group in forecasts_at_signal.groupby('signal_date', sort=True):
        calculated = historical_at(actual, grid, group, protocol)
        check_timing(actual, grid, group, protocol, calculated)
        pieces.append(calculated)
    panel = pd.concat(pieces, ignore_index=True).merge(evaluated[[*pair.KEY, *CLOSE_LABEL_FIELDS]],
                                                      on=pair.KEY, validate='one_to_one')
    assert panel[pair.KEY].equals(evaluated[pair.KEY])
    known = panel.historical_latest_label_ready_at_utc.notna()
    assert panel.loc[known, 'historical_latest_label_ready_at_utc'].lt(panel.loc[known, 'signal_at_utc']).all()
    panel['common_scored'] = panel.forecast_historical_mean.notna() & panel.y.notna()
    details = [score(group) for _, group in panel.groupby('signal_date', sort=True)]
    frequency = {row['signal_date']: row.pop('history_count_distribution') for row in details}
    metrics = pd.DataFrame(details)
    rank_pairs = metrics.loc[metrics.ml_rank_ic_improvement.notna()]
    csv_metrics = metrics.to_csv(index=False, lineterminator='\n')
    csv_panel = panel.to_csv(index=False, lineterminator='\n')
    compressed = BytesIO()
    with gzip.GzipFile(fileobj=compressed, mode='wb', mtime=0) as stream:
        stream.write(csv_panel.encode())
    report = {
        'protocol': protocol,
        'frozen_forecast_sha256': digest, 'existing_target_panel_sha256': target_hash,
        'evaluation_months': len(metrics),
        'rank_ic_paired_months': len(rank_pairs),
        'horizon_sessions_after_next_close': prior_protocol['horizon_sessions'],
        'coverage': {name: int(metrics[name].sum()) for name in (
            'eligible_roster', 'historical_forecasts', 'observed_targets', 'common_labels',
            'missing_history_only', 'missing_target_only', 'missing_both',
        )},
        'full_history_counts_by_month': frequency,
        'equal_month_centered_mse': {name: float(metrics[f'{name}_centered_mse'].mean()) for name in (BASELINE, ML)},
        'equal_month_rank_ic': {
            name: float(rank_pairs[f'{name}_rank_ic'].mean()) if len(rank_pairs) else None for name in (BASELINE, ML)
        },
        'ml_minus_history_rank_ic': float(rank_pairs.ml_rank_ic_improvement.mean()) if len(rank_pairs) else None,
        'historical_minus_ml_centered_mse': float(metrics.ml_mse_improvement.mean()),
        'months_ml_lower_mse': int(metrics.ml_mse_improvement.gt(0).sum()),
        'months_ml_higher_rank_ic': int(rank_pairs.ml_rank_ic_improvement.gt(0).sum()),
        'late_at_boundary_later_and_outside_window_label_mutations_preserved_predictions': True,
        'metrics_csv_sha256': sha256(csv_metrics.encode()).hexdigest(),
        'panel_csv_sha256': sha256(csv_panel.encode()).hexdigest(),
        'inputs': [file_info(path) for path in (forecast_file, reference / 'summary.json', reference / 'forecast_evaluation.json',
                                                pair.ADMISSIONS, pair.DAILY, pair.CALENDAR, PROTOCOL)],
        'code': [file_info(path) for path in (Path(__file__), Path(pair.__file__))],
    }
    return csv_metrics, compressed.getvalue(), report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    metrics, panel, report = run(load_json(PROTOCOL))
    monthly = OUT / 'metrics_by_month.csv'
    common = OUT / 'scoring_panel.csv.gz'
    summary = OUT / 'summary.json'
    if args.check:
        assert monthly.read_bytes() == metrics.encode()
        assert gzip.decompress(common.read_bytes()) == gzip.decompress(panel)
        assert load_json(summary) == report
    else:
        monthly.write_text(metrics, encoding='utf-8')
        common.write_bytes(panel)
        save_json(summary, report)
    print(report['coverage'], report['equal_month_centered_mse'], report['equal_month_rank_ic'])


if __name__ == '__main__':
    main()
