"""Read saved development forecasts and quantify two design questions without fitting."""

import csv
from itertools import combinations
from math import expm1, log1p, sqrt
from statistics import NormalDist

import numpy as np
import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, save_json


OUT = ROOT / 'research/depth_review'
KEYS = ['security_id', 'source_symbol', 'signal_date']
FORECASTS = {
    'runs/s05_final/run01/predictions.parquet': ('y', 'label_observed', 'label_end_date', 'level', 'historical',
                                                'fixed_blend', 'ml_joint'),
    'runs/model_v1/base/run01/predictions.parquet': ('ridge_raw', 'hgb_raw'),
    'runs/model_v1/neural/run01/predictions.parquet': ('mlp_primary',),
    'runs/model_v1/stacking/run01/predictions.parquet': ('stack3', 'mean3'),
}


def forecast_diagnostics():
    sources = [(ROOT / path, fields) for path, fields in FORECASTS.items()]
    first, fields = sources[0]
    support = pd.read_parquet(first, columns=[*KEYS, *fields])
    assert support.signal_date.max() == '2021-12-31'
    assert support.loc[support.label_observed, 'label_end_date'].max() <= '2021-12-31'
    for path, columns in sources[1:]:
        stored = pd.read_parquet(path, columns=[*KEYS, *columns], filters=[('signal_date', '>=', '2014-01-01'),
                                                                          ('signal_date', '<=', '2021-12-31')])
        support = support.merge(stored, on=KEYS, validate='one_to_one', how='left')
    fields = ['historical', 'level', 'fixed_blend', 'ml_joint', 'ridge_raw', 'hgb_raw', 'mlp_primary', 'mean3', 'stack3']
    assert len(support) == 38383 and support[fields].notna().all().all()
    observed = support.loc[support.label_observed, ['signal_date', 'y', *fields]]
    assert len(observed) == 37919 and observed.signal_date.nunique() == 95
    forecasts = []
    for field in fields:
        mse, within, level = [], [], []
        ranks, variations = [], []
        for _, month in observed.groupby('signal_date', sort=True):
            y, forecast = month.y, month[field]
            error = y - forecast
            mse.append((error**2).mean())
            within.append(((y-y.mean() - (forecast-forecast.mean()))**2).mean())
            level.append(error.mean()**2)
            variations.append(forecast.std(ddof=0) / y.std(ddof=0))
            if forecast.nunique() > 1:
                ranks.append(y.rank().corr(forecast.rank()))
        np.testing.assert_allclose(np.asarray(within)+level, mse, atol=2e-18)
        forecasts.append({'method': field, 'mse': float(np.mean(mse)), 'within_month_component': float(np.mean(within)),
                          'mean_level_component': float(np.mean(level)), 'mean_forecast_std_to_outcome_std': float(np.mean(variations)),
                          'rank_ic': float(np.mean(ranks)) if ranks else None, 'months_with_signed_rank': len(ranks)})
    pairs = []
    for a, b in combinations(('historical', 'fixed_blend', 'ml_joint', 'ridge_raw', 'hgb_raw', 'mlp_primary', 'stack3'), 2):
        forecast_corr, error_corr = [], []
        for _, month in observed.groupby('signal_date', sort=True):
            if month[a].nunique() > 1 and month[b].nunique() > 1:
                forecast_corr.append(month[a].rank().corr(month[b].rank()))
            error_corr.append((month.y-month[a]).corr(month.y-month[b]))
        pairs.append({'first': a, 'second': b, 'mean_within_month_forecast_rank_corr': float(np.mean(forecast_corr)),
                      'rank_months': len(forecast_corr), 'mean_within_month_error_corr': float(np.mean(error_corr))})
    return {'scope': 'descriptive on the previously used v1 development cohort, no new estimates or selection',
            'months_evaluated': 95, 'predictions': 38383, 'observed_labels': 37919, 'missing_labels': 464,
            'reserved_outcomes_opened': False, 'model_fits': 0, 'inputs': [file_info(path) for path, _ in sources],
            'methods': forecasts, 'pairs': pairs}


def design_sensitivity():
    normal = NormalDist()
    margin = log1p(0.005) / 12
    for n in (48, 96, 144):
        for sigma in (0.0025, 0.005, 0.01, 0.02):
            for rho in (0.0, 0.25, 0.5):
                covariance = n + 2*sum((n-lag)*rho**lag for lag in range(1, n))
                se = sigma*sqrt(covariance) / n
                cutoff = max(margin, normal.inv_cdf(0.975)*se)
                annual_at_80 = expm1(12*(cutoff + normal.inv_cdf(0.8)*se))
                yield {'monthly_observations': n, 'hypothetical_monthly_sd': sigma, 'hypothetical_ar1': rho,
                       'monthly_se_of_mean': se, 'annual_effect_for_80pct_probability': annual_at_80,
                       'probability_at_annual_0_5pct': 1-normal.cdf((cutoff-margin)/se),
                       'probability_at_annual_2pct': 1-normal.cdf((cutoff-log1p(.02)/12)/se)}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    check = forecast_diagnostics()
    check['code'] = file_info(ROOT / 'tools/depth_review_checks.py')
    save_json(OUT / 'ensemble_diagnostics.json', check)
    rows = list(design_sensitivity())
    with (OUT / 'evaluation_precision.csv').open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    print('95 development dates, 21 forecast pairs, 36 hypothetical precision cases')


if __name__ == '__main__':
    main()
