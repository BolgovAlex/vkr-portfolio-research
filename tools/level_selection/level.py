"""Annual monthly-level controls and centered historical residuals."""

import traceback

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

from shared import KEYS, context, dump, finish, fold_for, start


PREDICTORS = ['market_mom21', 'market_mom63', 'market_vol63']
LEVELS = ['level_zero', 'level_mean60', 'level_ewma12', 'level_ridge']
SHRINKAGE = ['sh_full', 'sh_half', 'sh_n24']
COLUMNS = [*LEVELS, *SHRINKAGE, 'historical']


def fit_level_fold(train, predict):
    monthly = train.groupby('signal_date', sort=True).y.mean()
    recent = monthly.tail(60)
    if len(recent) != 60:
        raise ValueError('Expected 60 completed months for the historical window')

    xtrain = train.groupby('signal_date')[PREDICTORS].first().loc[monthly.index]
    median = xtrain.median().fillna(0.0)
    filled = xtrain.fillna(median)
    center = filled.mean()
    scale = filled.std(ddof=0).replace(0.0, 1.0)
    model = Ridge(alpha=24.0, solver='cholesky')
    model.fit(((filled - center) / scale).to_numpy(), monthly.to_numpy())

    test_features = predict.groupby('signal_date')[PREDICTORS].first()
    xtest = test_features.fillna(median)
    common = pd.DataFrame(index=xtest.index)
    common['level_zero'] = 0.0
    common['level_mean60'] = recent.mean()
    age = np.arange(len(recent) - 1, -1, -1)
    common['level_ewma12'] = np.average(recent, weights=2.0 ** (-age / 12.0))
    common['level_ridge'] = model.predict(((xtest - center) / scale).to_numpy())

    history = train.loc[train.signal_date.isin(recent.index), ['security_id', 'signal_date', 'y']].copy()
    if history.duplicated(['security_id', 'signal_date']).any():
        raise ValueError('Repeated security within a historical month')
    history['residual'] = history.y - history.signal_date.map(recent)
    stats = history.groupby('security_id').agg(raw_mean=('y', 'mean'),
                                               mean_residual=('residual', 'mean'),
                                               observations=('y', 'size'))
    rows = predict[KEYS].join(common[LEVELS], on='signal_date', validate='many_to_one')
    residual = rows.security_id.map(stats.mean_residual).fillna(0.0)
    count = rows.security_id.map(stats.observations).fillna(0)
    rows['sh_full'] = residual
    rows['sh_half'] = 0.5 * residual
    rows['sh_n24'] = count / (count + 24) * residual
    rows[SHRINKAGE] -= rows.groupby('signal_date')[SHRINKAGE].transform('mean')
    rows['historical'] = rows.security_id.map(stats.raw_mean).fillna(recent.mean())
    center_error = rows.groupby('signal_date')[SHRINKAGE].mean().abs().max().max()
    if center_error > 1e-12 or not np.isfinite(rows[COLUMNS].to_numpy()).all():
        raise ValueError('Invalid level or shrinkage predictions')

    audit = {
        'months_for_level_ridge': len(monthly),
        'ridge_predictors': PREDICTORS,
        'ridge_missing_training_months': xtrain.isna().sum().to_dict(),
        'ridge_missing_prediction_months': test_features.isna().sum().to_dict(),
        'ridge_imputation_median': median.to_dict(),
        'ridge_center': center.to_dict(),
        'ridge_scale': scale.to_dict(),
        'ridge_coefficients': dict(zip(PREDICTORS, model.coef_.tolist())),
        'ridge_intercept': float(model.intercept_),
        'ridge_alpha': model.alpha,
        'window_dates': recent.index.tolist(),
        'window_mean_returns': recent.tolist(),
        'history_security_counts': {str(n): int(total) for n, total in stats.observations.value_counts().sort_index().items()},
        'no_history_prediction_rows': int(count.eq(0).sum()),
        'level_mean60': float(common.level_mean60.iloc[0]),
        'level_ewma12': float(common.level_ewma12.iloc[0]),
        'shrinkage_center_max_error': float(center_error),
    }
    return rows[KEYS + COLUMNS], audit


def main():
    ctx = context()
    out = start(ctx, 'level')
    try:
        predictions = []
        for entry in ctx.schedule:
            year = entry['year']
            if not 2014 <= year <= 2021:
                continue
            fold = fold_for(ctx, year)
            rows, audit = fit_level_fold(fold.train, fold.predict)
            predictions.append(rows)
            dump(out / f'fold_{year}.json', {'timing': fold.audit, **audit})
        result = pd.concat(predictions, ignore_index=True)
        if result.duplicated(KEYS).any() or len(predictions) != 8:
            raise ValueError('Unexpected level forecast fold count or duplicate keys')
        result.to_parquet(out / 'predictions.parquet', index=False)
        finish(out, {'status': 'complete', 'fitted_models': 8, 'prediction_rows': len(result),
                     'prediction_dates': int(result.signal_date.nunique()), 'prediction_columns': COLUMNS})
        print(out)
    except Exception:
        finish(out, {'status': 'failed', 'errors': [traceback.format_exc()]})
        raise


if __name__ == '__main__':
    main()
