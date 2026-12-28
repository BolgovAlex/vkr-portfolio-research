"""Transfer walk-forward downside probabilities into synchronous historical block laws."""

from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import brentq

from tools.s06_scenarios import weighted_crps
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s06/breadth_tilt'
KEY = ['signal_date', 'security_id']


def weights_at(breadth, tilt):
    mass = np.exp(tilt * (breadth - breadth.mean()))
    return mass / mass.sum()


def match_breadth(breadth, wanted, limit):
    low = weights_at(breadth, -limit) @ breadth
    high = weights_at(breadth, limit) @ breadth
    if high - low < 1e-12:
        return weights_at(breadth, 0), 0
    if wanted <= low:
        return weights_at(breadth, -limit), -limit
    if wanted >= high:
        return weights_at(breadth, limit), limit
    tilt = brentq(lambda value: weights_at(breadth, value) @ breadth - wanted, -limit, limit)
    return weights_at(breadth, tilt), tilt


def check_formulas():
    breadth = np.array([.1, .3, .6])
    for requested in (.25, .4):
        mass, size = match_breadth(breadth, requested, 8.)
        np.testing.assert_allclose(mass @ breadth, requested, atol=1e-12)
        assert np.sign(size) == np.sign(requested - breadth.mean())
    assert match_breadth(breadth, 1., 8.)[1] == 8.
    np.testing.assert_allclose(match_breadth(np.ones(5), 0., 8.)[0], .2)


def main():
    check_formulas()
    protocol_path = OUT / 'protocol.json'
    rule = load_json(protocol_path)
    prediction = ROOT / rule['prediction_artifact']
    panel = ROOT / rule['s02_daily_release']
    window_file = panel / 'development_signal_windows.parquet'
    daily_file = panel / 'development_warmup_closes.parquet'
    calendar_file = ROOT / 'data/long_history/market/sessions.csv'
    panel_manifest = panel / 'manifest.json'
    known_hashes = {item['path']: item['sha256'] for item in load_json(panel_manifest)['outputs']}
    inputs = [file_info(path) for path in (window_file, daily_file, panel_manifest, calendar_file, prediction,
                                           protocol_path, ROOT / 'tools/s06_scenarios.py')]
    assert all(known_hashes[item['path']] == item['sha256'] for item in inputs[:2])
    start, end = map(pd.Timestamp, (rule['first_signal'], rule['development_end']))
    calendar = pd.read_csv(calendar_file, usecols=['date', 'is_month_end'], parse_dates=['date'])
    sessions = pd.DatetimeIndex(calendar.loc[calendar.date.le(end), 'date'])
    month_end = calendar.loc[calendar.date.le(end) & calendar.is_month_end, 'date'].tolist()
    next_session_end = dict(zip(month_end[:-1], month_end[1:]))
    columns = ['prob_history', 'prob_oof']
    predictions = pd.read_parquet(prediction, columns=[*KEY, 'label_end_date', 'fit_at_utc',
                                                        'signal_at_utc', 'y', *columns])
    assert pd.to_datetime(predictions.signal_date).max() <= end
    predictions['signal_date'] = pd.to_datetime(predictions.signal_date)
    predictions['label_end_date'] = pd.to_datetime(predictions.label_end_date).dt.tz_localize(None).dt.normalize()
    assert predictions.loc[predictions.y.notna(), 'label_end_date'].le(end).all()
    predictions = predictions.loc[predictions.signal_date.ge(start)].dropna(subset=columns)
    assert predictions[columns].ge(0).all().all() and predictions[columns].le(1).all().all()
    assert pd.to_datetime(predictions.fit_at_utc, utc=True).le(
        pd.to_datetime(predictions.signal_at_utc, utc=True)).all()
    windows = pd.read_parquet(window_file)
    matched = predictions.merge(windows, on=KEY, validate='one_to_one')
    daily = pd.read_parquet(daily_file, columns=['session_date', 'provider_ticker', 'adjusted_close_archive'])
    assert daily.session_date.max() <= end
    matrix = daily.pivot(index='session_date', columns='provider_ticker', values='adjusted_close_archive')
    matrix = matrix.reindex(sessions)
    scored, checks = [], []
    skipped = {'at_development_end': 0, 'too_few_securities': 0}
    for signal, names in matched.groupby('signal_date', sort=True):
        target_end = next_session_end.get(signal)
        if target_end is None:
            skipped['at_development_end'] += 1
            continue
        if len(names) < rule['minimum_securities']:
            skipped['too_few_securities'] += 1
            continue
        assert names.loc[names.y.notna(), 'label_end_date'].eq(target_end).all()
        assert names.provider_ticker.is_unique and names.first_session.nunique() == 1
        pos = sessions.get_loc(signal)
        h = sessions.get_loc(target_end) - pos
        first = sessions.get_loc(names.first_session.iat[0])
        history = matrix[names.provider_ticker].iloc[first:pos + 1].to_numpy()
        assert len(history) == 253 and np.isfinite(history).all() and (history > 0).all()
        block_returns = history[h:] / history[:-h] - 1
        threshold = rule['downside_threshold']
        breadth = (block_returns <= threshold).mean(axis=1)
        limit = rule['tilt_lambda_limit']
        laws = {'equal_joint': (weights_at(breadth, 0), 0),
                'history_tilt': match_breadth(breadth, float(names.prob_history.mean()), limit),
                'ml_tilt': match_breadth(breadth, float(names.prob_oof.mean()), limit)}
        low = names.y.le(threshold).mean()
        high = low + names.y.isna().mean()
        row = {'signal_date': signal.date().isoformat(), 'label_end_date': target_end.date().isoformat(),
               'securities': len(names), 'observed': int(names.y.notna().sum()), 'blocks': len(breadth),
               'observed_breadth_low': low, 'observed_breadth_high': high,
               'history_target': names.prob_history.mean(), 'ml_target': names.prob_oof.mean()}
        for method, (weights, tilt) in laws.items():
            np.testing.assert_allclose(weights.sum(), 1, atol=1e-12)
            row[method + '_breadth'] = float(weights @ breadth)
            row[method + '_ess'] = float(1 / (weights @ weights))
            row[method + '_lambda'] = tilt
            if row['observed'] == len(names):
                row[method + '_breadth_crps'] = weighted_crps(breadth, weights, low)
                row[method + '_return_crps'] = weighted_crps(block_returns.mean(axis=1), weights, names.y.mean())
        if signal.strftime('%Y-%m-%d') in {'2014-01-31', '2020-03-31', '2021-11-30'}:
            changed_labels = names.assign(y=-1000)
            for method, name in (('history_tilt', 'prob_history'), ('ml_tilt', 'prob_oof')):
                np.testing.assert_array_equal(laws[method][0],
                                              match_breadth(breadth, changed_labels[name].mean(), limit)[0])
            checks.append(row['signal_date'])
        for control in ('history_tilt', 'equal_joint'):
            a, b = row['ml_tilt_breadth'], row[control + '_breadth']
            endpoints = [(a - bound) ** 2 - (b - bound) ** 2 for bound in (low, high)]
            row[control + '_delta_lower'] = min(endpoints)
            row[control + '_delta_upper'] = max(endpoints)
        scored.append(row)

    scores = pd.DataFrame(scored)
    usable = scores.loc[scores.observed.ge(scores.securities * rule['minimum_outcome_fraction_for_bounds'])]
    assert len(usable) > 0 and len(checks) == 3
    complete = usable.loc[usable.observed.eq(usable.securities)]
    delta = {control: usable[[control + '_delta_lower', control + '_delta_upper']].mean().tolist()
             for control in ('history_tilt', 'equal_joint')}
    scores_path = OUT / 'scores.csv'
    scores.to_csv(scores_path, index=False, float_format='%.11g')
    report = {'development_end': str(end.date()), 'prediction_rows': len(predictions),
              'matched_rows': len(matched), 'skipped_dates': skipped, 'forecast_dates': len(scores),
              'bounded_score_dates': len(usable), 'complete_outcome_dates': len(complete),
              'score_bounds_ml_minus_control': delta, 'passed': bool(delta['history_tilt'][1] < 0),
              'average_ess': scores.filter(regex='_ess$').mean().to_dict(),
              'complete_mean_crps': complete.filter(regex='_crps$').mean().dropna().to_dict(),
              'future_label_checks': checks, 'inputs': inputs,
              'code': file_info(Path(__file__)), 'outputs': [file_info(scores_path)]}
    save_json(OUT / 'result.json', report)
    print({key: value for key, value in report.items() if key not in ('inputs', 'outputs', 'code')})


if __name__ == '__main__':
    main()
