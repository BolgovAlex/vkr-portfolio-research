#!/usr/bin/env python3
"""Repeat the frozen M04 forecasts and test feature-prefix independence."""
import argparse
import hashlib
import json
import platform
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd
import pyarrow
from threadpoolctl import threadpool_limits
from tools.s09 import m04_forecast_pair as m


ROOT = Path(__file__).resolve().parents[2]
REFERENCE = '1b38c2bc3ac427160d0902803cd57e9029532c50'
REFERENCE_BLOBS = {
    'tools/s09/m04_forecast_pair.py': '1d75961112ced1f4bb3ce6c2f8ea0d997a2bb8cf',
    'research/completion/m04_forecast_pair/protocol.json': '2dda40cc70d8d94d7c8edea593b073ecb286bfe7',
    'research/completion/m04_forecast_pair/forecasts.csv': 'c00d971cf96548a15d8f387fa059430d8c0288fd',
}


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def run():
    for path, expected in REFERENCE_BLOBS.items():
        content = (ROOT / path).read_bytes()
        blob = hashlib.sha1(b'blob ' + str(len(content)).encode('ascii') + b'\0' + content).hexdigest()
        assert blob == expected, path
    protocol = m.load_json(m.PROTOCOL)
    boundary = pd.Timestamp(protocol['fit_at_utc'])
    calendar, grid, train, inputs, labels, future, windows, params, config = m.model_inputs(protocol)
    forecast, _ = m.predict(future, windows, params)
    columns = m.KEY + [f'relative_{name}' for name in m.PAIR]
    saved_path = m.OUT / 'forecasts.csv'
    saved = pd.read_csv(saved_path, dtype={'security_id': str}, parse_dates=['signal_date'], float_precision='round_trip')
    assert len(saved) == len(forecast) == 3448
    assert not saved.duplicated(m.KEY).any() and not forecast.duplicated(m.KEY).any()
    pd.testing.assert_frame_equal(saved[columns], forecast[columns], check_exact=True)
    rebuilt_csv = forecast[columns].to_csv(index=False, lineterminator='\n').encode()
    assert rebuilt_csv == saved_path.read_bytes()

    assert len(grid) == config['calendar']['window_months'] == 60
    assert train.signal_at_utc.lt(boundary).all() and train.label_ready_at_utc.lt(boundary).all()
    assert grid.cohort_available_at_utc.lt(boundary).all()
    assert future.signal_at_utc.gt(boundary).all()
    # Revisions arriving exactly at or after the cutoff cannot enter the fixed fit
    late = labels.loc[labels.y.notna()].head(10)
    assert len(late) == 10
    for offset in (pd.Timedelta(0), pd.Timedelta(days=1)):
        for magnitude in (-999.0, 999.0):
            modified = pd.concat([labels, late.assign(label_ready_at_utc=boundary + offset, y=magnitude)], ignore_index=True)
            new_params, new_train = m.fit(inputs, modified, boundary, config)
            pd.testing.assert_frame_equal(new_train, train, check_exact=True)
            for name in m.PAIR:
                np.testing.assert_array_equal(new_params[name], params[name])

    dates = sorted(pd.Timestamp(day) for day in windows)
    assert len(dates) == protocol['signal_count'] == 12
    # Include the next observed month-end in the released development input,
    # without adding a forecast window or reading its outcomes
    extra_date = calendar.loc[(calendar.index > dates[-1]) & (calendar.index <= pd.Timestamp(protocol['last_development_session'])) & calendar.is_month_end].index[0]
    extra = m.feature_panel(m.roster(extra_date, extra_date))
    assert len(extra) > 0 and extra.signal_at_utc.gt(boundary).all()
    extended = pd.concat([future, extra], ignore_index=True)
    extended_forecast, _ = m.predict(extended, windows, params)
    pd.testing.assert_frame_equal(forecast, extended_forecast, check_exact=True)
    checks = []
    for day in dates:
        changed = extended.copy()
        newer = changed.signal_date.gt(day)
        changed.loc[newer, ['reversal', 'cfo', 'blend']] *= -1
        trial, _ = m.predict(changed, windows, params)
        before = forecast.loc[forecast.signal_date.le(day)]
        after = trial.loc[trial.signal_date.le(day)]
        pd.testing.assert_frame_equal(before, after, check_exact=True)
        diffs = (trial[[f'relative_{name}' for name in m.PAIR]].to_numpy()
                 != forecast[[f'relative_{name}' for name in m.PAIR]].to_numpy())
        rows_changed = int(diffs.any(axis=1).sum())
        assert not diffs[forecast.signal_date.le(day).to_numpy()].any()
        assert newer.any()
        mutated_cells = int((changed.loc[newer, ['reversal', 'cfo', 'blend']].to_numpy() != extended.loc[newer, ['reversal', 'cfo', 'blend']].to_numpy()).sum())
        assert mutated_cells > 0
        if day != dates[-1]:
            assert rows_changed > 0
        else:
            assert rows_changed == 0  # No forecast windows after this date
        group = forecast.loc[forecast.signal_date.eq(day)]
        checks.append({'signal_date': str(day.date()), 'current_forecasts': int(forecast.signal_date.eq(day).sum()),
                       'prefix_forecasts_unchanged': len(before), 'later_input_rows': int(newer.sum()),
                       'later_feature_cells_changed': mutated_cells, 'later_forecast_rows_changed': rows_changed, 'forecast_cfo_unknown': int(group[m.EXACT].isna().sum())})

    # Change one observed, already available CFO value at the first date; rerun feature_panel
    first = dates[0]
    observed = future.loc[future.signal_date.eq(first) & future[m.EXACT].notna()].sort_values('security_id')
    assert len(observed) > 1
    selected = observed.iloc[0]
    lo, hi = observed[m.EXACT].min(), observed[m.EXACT].max()
    assert lo < hi
    replacement = lo - (hi - lo + 1.0) if selected[m.EXACT] >= observed[m.EXACT].median() else hi + (hi - lo + 1.0)
    fundamentals = pd.read_parquet(m.FUNDAMENTALS)
    selector = fundamentals.signal_date.eq(str(first.date())) & fundamentals.security_id.eq(selected.security_id)
    assert selector.sum() == 1 and fundamentals.loc[selector, m.EXACT].iloc[0] == selected[m.EXACT]
    fundamentals.loc[selector, m.EXACT] = replacement
    with TemporaryDirectory(prefix='m04-cfo-control-') as folder:
        control_path = Path(folder) / 'fundamentals.parquet'
        fundamentals.to_parquet(control_path, index=False)
        with patch.object(m, 'FUNDAMENTALS', control_path):
            control_features = m.feature_panel(m.roster(dates[0], dates[-1]))
    control, _ = m.predict(control_features, windows, params)
    ctrl_diff = control[[f'relative_{name}' for name in m.PAIR]].to_numpy() - forecast[[f'relative_{name}' for name in m.PAIR]].to_numpy()
    by_date = forecast.signal_date.eq(first).to_numpy()
    assert np.any(ctrl_diff[by_date] != 0)
    assert np.all(ctrl_diff[~by_date] == 0)
    assert selected.available_date <= str(first.date())

    paths = [m.PROTOCOL, saved_path, m.ADMISSIONS, m.DAILY, m.DAILY_MANIFEST, m.FEATURES, m.FUNDAMENTALS,
             m.CALENDAR, m.TRANSFER, m.frozen.PROTOCOL, Path(m.__file__), Path(m.frozen.__file__), Path(m.gate.__file__), Path(__file__)]
    result = {
        'reference_revision_for_verified_git_blobs': REFERENCE,
        'verified_git_blobs': REFERENCE_BLOBS,
        'reserved_outcomes_read': False,
        'runtime': {'python': platform.python_version(), 'numpy': np.__version__, 'pandas': pd.__version__, 'pyarrow': pyarrow.__version__},
        'fit_cutoff_utc': boundary.isoformat(), 'training_months': len(grid), 'training_rows': len(train),
        'training_candidate_rows': len(labels), 'training_labels_unknown': int(labels.y.isna().sum()),
        'training_max_label_ready_utc': train.label_ready_at_utc.max().isoformat(),
        'late_same_key_label_tests': 4, 'late_tests_identical_training_and_coefficients': True,
        'forecast_rows_exact_keys_and_values': len(forecast), 'forecast_csv_byte_identical': True,
        'forecast_cfo_unknown': int(forecast[m.EXACT].isna().sum()),
        'forecast_feature_cohort_rows': len(future), 'forecast_feature_cohort_cfo_unknown': int(future[m.EXACT].isna().sum()),
        'extra_future_date': str(extra_date.date()), 'extra_future_rows': len(extra), 'extra_future_cfo_unknown': int(extra[m.EXACT].isna().sum()),
        'mutation': 'Multiply reversal, cfo and blend by -1 only for dates strictly after the tested date, as in the original first-signal test',
        'checks': checks,
        'positive_control': {'signal_date': str(first.date()), 'security_id': str(selected.security_id),
            'available_date': selected.available_date, 'original_cfo': float(selected[m.EXACT]), 'replacement_cfo': float(replacement),
            'selection': 'first security_id with observed CFO; move outside observed range to opposite side of median',
            'affected_forecast_rows_on_date': int(np.any(ctrl_diff[by_date] != 0, axis=1).sum()),
            'max_abs_difference_by_model': {name: float(np.max(np.abs(ctrl_diff[by_date, i]))) for i, name in enumerate(m.PAIR)},
            'later_forecasts_unchanged': True},
        'limitations': ['Last-date mutation uses the next observed feature cohort, but no later M04 forecast window exists to show a changed forecast',
                        'Tests operate on derived feature rows, not all possible source revisions, future universe or future outcomes',
                        'Conditional development-window check, not independent historical execution or full S09.2'] ,
        'sha256': {p.relative_to(ROOT).as_posix(): digest(p) for p in paths},
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    output = parser.parse_args().output
    with threadpool_limits(limits=1):
        result = run()
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    print(json.dumps({k: result[k] for k in ('training_rows', 'forecast_rows_exact_keys_and_values', 'forecast_cfo_unknown', 'positive_control')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
