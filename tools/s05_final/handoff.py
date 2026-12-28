"""Check calibration and write the typed transfer contract from a verified run."""

import argparse

import numpy as np
import pandas as pd
from scipy.stats import rankdata

from tools.model_v1.common import ROOT, dump, read, sha


def correlations(predictions):
    records = []
    for date, part in predictions.dropna(subset=['y']).groupby('signal_date'):
        truth = rankdata(part.y)
        values = {}
        for name, score in [('ml_joint', part.ml_joint), ('fixed_blend_numeric', part.fixed_blend),
                            ('fixed_blend_rank', part.reversal + part.cfo)]:
            ranked = rankdata(score)
            values[name] = np.corrcoef(ranked, truth)[0, 1] if np.ptp(ranked) else np.nan
        records.append({'signal_date': date, **values})
    return pd.DataFrame(records)


def verify_calibration(out, predictions):
    quintiles = pd.read_csv(out / 'quintile_calibration.csv')
    expected = []
    for model in quintiles.model.unique():
        per_month = []
        for _, current in predictions.groupby('signal_date'):
            groups = ((rankdata(current[model]) - .5) * 5 / len(current)).astype('int') + 1
            for bucket in np.unique(groups):
                selected = current.loc[groups == bucket, [model, 'y']]
                known = selected.dropna(subset=['y'])
                per_month.append({'quintile': bucket, 'eligible': len(selected), 'observed': len(known),
                                  'forecast': known[model].mean(), 'actual': known.y.mean()})
        for bucket, by_group in pd.DataFrame(per_month).groupby('quintile'):
            forecast, actual = by_group.forecast.mean(), by_group.actual.mean()
            expected.append({'model': model, 'quintile': bucket, 'months': len(by_group),
                             'months_with_outcome': by_group.actual.count(), 'eligible_rows': by_group.eligible.sum(),
                             'observed_rows': by_group.observed.sum(), 'forecast': forecast, 'actual': actual,
                             'bias': forecast - actual})
    cols = quintiles.columns.difference(['model', 'quintile']).to_list()
    keys = ['model', 'quintile']
    actual = quintiles.set_index(keys).sort_index()
    expected = pd.DataFrame(expected).set_index(keys).sort_index()
    if not actual.index.equals(expected.index):
        raise AssertionError('Mismatched quintile calibration keys')
    np.testing.assert_allclose(actual[cols], expected[cols], rtol=0, atol=1e-12, equal_nan=True)

    slopes = pd.read_csv(out / 'calibration_slopes.csv')
    for row in slopes.itertuples(index=False):
        data = predictions.dropna(subset=['y'])
        if row.support == 'observed_cfo':
            data = data.loc[data.cfo_observed]
        x, y, weights = [], [], []
        for _, part in data.groupby('signal_date'):
            a, b = part[row.model].to_numpy(), part.y.to_numpy()
            if row.kind == 'relative':
                a, b = a - a.mean(), b - b.mean()
            x.extend(a)
            y.extend(b)
            weights.extend(np.repeat(1 / len(part), len(part)))
        x, y, weights = np.array(x), np.array(y), np.array(weights)
        if row.kind == 'raw':
            mean_x, mean_y = np.average(x, weights=weights), np.average(y, weights=weights)
            x, y = x - mean_x, y - mean_y
        variance = np.average(x * x, weights=weights)
        slope = np.average(x * y, weights=weights) / variance if variance > 1e-20 else np.nan
        intercept = mean_y - slope * mean_x if row.kind == 'raw' else np.nan
        np.testing.assert_allclose((row.slope, row.intercept, row.forecast_variance),
                                   (slope, intercept, variance), rtol=0, atol=1e-11, equal_nan=True)
    return {'quintile_calibration_rows': len(quintiles), 'calibration_slope_rows': len(slopes)}


def create_handoff(run_id):
    out = ROOT / 'runs/s05_final' / run_id
    report = ROOT / 'research/stages/s05/final'
    frozen = read(report / 'prefit.json')
    run = read(out / 'run.json')
    verification = read(out / 'verification.json')
    if run['status'] != 'complete' or verification['status'] != 'passed':
        raise ValueError('Only a completed and verified run can be transferred')
    outputs = {item['path']: item['sha256'] for item in run['outputs']}
    for name, expected in outputs.items():
        if sha(out / name) != expected:
            raise ValueError(f'Changed output: {name}')
    for path, expected in {**frozen['input_hashes'], **frozen['code_hashes']}.items():
        if sha(ROOT / path) != expected:
            raise ValueError(f'Changed freeze input or code: {path}')
    predictions = pd.read_parquet(out / 'predictions.parquet')
    calibration_audit = verify_calibration(out, predictions)
    ranking = correlations(predictions)
    paired = ranking.dropna(subset=['fixed_blend_numeric'])
    decision = read(out / 'decision.json')
    contrast = pd.read_csv(out / 'contrasts.csv').set_index('control')
    cfo_confirmed = bool(decision['cfo_common_support_mse_difference'] > 0 and contrast.loc['ml_reversal', 'lower'] > 0)
    if str(cfo_confirmed) != str(decision['incremental_cfo_effect_confirmed']):
        raise ValueError('Inconsistent confirmation of CFO effect')
    handoff = {
        'version': 's05_relative_return_ablation_v1',
        'source_run': out.relative_to(ROOT).as_posix(),
        'source_run_sha256': sha(out / 'run.json'),
        'transfer_file': (out / 'transfer.parquet').relative_to(ROOT).as_posix(),
        'transfer_sha256': outputs['transfer.parquet'],
        'restricted_analytical_forecast_only': True,
        'scope': 'v1 retrospective price panel; no nominal execution or delisting claim',
        'source_data_first_vintage_proven': False,
        'candidate': 'ml_joint',
        'role': decision['recommendation'],
        'main_gate_passed': decision['main_gate_passed'],
        'incremental_cfo_effect_confirmed': cfo_confirmed,
        'keys': ['security_id', 'source_symbol', 'signal_date'],
        'horizon': 'current_monthly_close_to_next_calendar_monthly_close',
        'units': 'fractional_simple_return',
        'candidate_relative_column': 'relative_ml_joint',
        'paired_control_relative_column': 'relative_fixed_blend',
        'paired_rule': 'S09 requires a common admitted horizon and portfolio input scope. Use the same scenario base, common level, events, probabilities and every other policy choice. Center each relative column across one common eligible asset vector and add that column to the same scenario base. Check positive gross price outcomes and validate any scope or horizon difference first.',
        'probabilities_provided': False,
        'transfer_rows': len(predictions),
        'rank_ic_comparisons': {
            'raw_fixed_order_all_observed_months': {'months': len(ranking), 'ml_joint': ranking.ml_joint.mean(),
                                                  'fixed_blend_rank': ranking.fixed_blend_rank.mean()},
            'numeric_fixed_blend_common_nonconstant_months': {'months': len(paired),
                'ml_joint': paired.ml_joint.mean(), 'fixed_blend_numeric': paired.fixed_blend_numeric.mean()},
            'months_with_constant_numeric_fixed_blend': ranking.loc[ranking.fixed_blend_numeric.isna(), 'signal_date'].tolist(),
        },
        'calibration_independently_rechecked': calibration_audit,
        'original_decision_type_note': 'The original run serialized one NumPy Boolean as text. This verified contract uses a JSON Boolean. Original files, estimates and decision stay intact.',
        'verification_sha256': sha(out / 'verification.json'),
        'handoff_verifier_sha256': sha(ROOT / 'tools/s05_final/handoff.py'),
    }
    dump(report / 'transfer_contract.json', handoff)
    print(f'Checked {calibration_audit}; wrote typed transfer contract')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id')
    create_handoff(parser.parse_args().run_id)
