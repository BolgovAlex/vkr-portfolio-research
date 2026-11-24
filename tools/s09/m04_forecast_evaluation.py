"""Score the frozen M04 forecast pair on common observed development labels."""

import argparse
from hashlib import sha256
from pathlib import Path

import pandas as pd

from tools.s09 import m04_forecast_pair as pair
from tools.stage_close.s03 import file_info, load_json, save_json


def run(output):
    path = output / 'forecasts.csv'
    receipt = load_json(output / 'summary.json')
    protocol = receipt['protocol']
    assert sha256(path.read_bytes()).hexdigest() == receipt['forecasts_csv_sha256']
    forecast = pd.read_csv(path, parse_dates=['signal_date'], float_precision='round_trip')
    assert len(forecast) == receipt['signal_rows'] and not forecast.duplicated(pair.KEY).any()
    calendar = pair.calendar_inputs()
    grid = pair.schedule(calendar, pd.DatetimeIndex(forecast.signal_date.unique()).sort_values(), protocol['horizon_sessions'])
    assert grid.exit_date.le(pd.Timestamp(protocol['last_development_session'])).all()
    current = pair.roster(grid.index.min(), grid.confirmation_date.max())
    actual = pair.labels(current, grid, calendar)
    joined = forecast.merge(actual, on=pair.KEY, how='left', validate='one_to_one', indicator=True)
    assert joined._merge.eq('both').all()
    rows = []
    for day, group in joined.groupby('signal_date', sort=True):
        observed = group.loc[group.y.notna()]
        assert not observed.empty
        row = {
            'signal_date': str(day.date()), 'forecast_rows': len(group), 'common_observed_labels': len(observed),
            'target_entry_close': str(grid.at[day, 'entry_date'].date()), 'target_exit_close': str(grid.at[day, 'exit_date'].date()),
            'latest_label_available_at_utc': observed.label_ready_at_utc.max().isoformat(),
        }
        relative_y = observed.y - observed.y.mean()
        for name in pair.PAIR:
            raw = observed[f'relative_{name}']
            prediction = raw - raw.mean()
            row[f'{name}_centered_mse'] = float(((prediction - relative_y) ** 2).mean())
            row[f'{name}_rank_ic'] = float(prediction.rank().corr(relative_y.rank())) if prediction.nunique() > 1 else None
        row['mse_improvement'] = row['fixed_blend_centered_mse'] - row['ml_joint_centered_mse']
        rows.append(row)
    metrics = pd.DataFrame(rows)
    csv = metrics.to_csv(index=False, lineterminator='\n')
    values = joined[[*pair.KEY, 'entry_date', 'exit_date', 'confirmation_date', 'label_ready_at_utc', 'y']].to_csv(
        index=False, lineterminator='\n',
    )
    result = {
        'scope': 'Development comparison on common observed adjusted-close labels. The source and dated issue continuity condition censors targets without changing the forecast roster.',
        'forecast_sha256': receipt['forecasts_csv_sha256'], 'months': len(metrics), 'forecast_rows': len(forecast),
        'common_observed_labels': int(metrics.common_observed_labels.sum()),
        'unobserved_labels': len(forecast) - int(metrics.common_observed_labels.sum()),
        'equal_date_centered_mse': {name: float(metrics[f'{name}_centered_mse'].mean()) for name in pair.PAIR},
        'equal_date_rank_ic': {name: (float(metrics[f'{name}_rank_ic'].mean()) if metrics[f'{name}_rank_ic'].notna().any() else None)
                               for name in pair.PAIR},
        'equal_date_centered_mse_improvement': float(metrics.mse_improvement.mean()),
        'months_ml_lower_centered_mse': int(metrics.mse_improvement.gt(0).sum()),
        'refit_or_tuning_performed': False, 'reserved_outcomes_read': False,
        'metrics_csv_sha256': sha256(csv.encode()).hexdigest(), 'optional_labels_csv_sha256': sha256(values.encode()).hexdigest(),
        'inputs': [file_info(item) for item in (pair.ADMISSIONS, pair.DAILY, pair.CALENDAR)],
    }
    return csv, values, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default=pair.OUT, type=Path)
    parser.add_argument('--labels-output', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    metrics, labels, report = run(args.output)
    rows = args.output / 'forecast_metrics.csv'
    summary = args.output / 'forecast_evaluation.json'
    if args.check:
        assert rows.read_bytes() == metrics.encode() and load_json(summary) == report
        if args.labels_output:
            assert args.labels_output.read_bytes() == labels.encode()
    else:
        rows.write_text(metrics, encoding='utf-8')
        save_json(summary, report)
        if args.labels_output:
            args.labels_output.write_text(labels, encoding='utf-8')
    print(report['common_observed_labels'], report['equal_date_centered_mse'], report['equal_date_rank_ic'])


if __name__ == '__main__':
    main()
