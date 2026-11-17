"""Fixed rules and yearly residual Ridge for the S05 selection comparison."""

import traceback

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

from shared import KEYS, center, context, date_weights, dump, finish, fold_for, start


MODELS = {
    'res_ridge_rev': ['rev'],
    'res_ridge_cfo': ['cfo'],
    'res_ridge_both': ['rev', 'cfo'],
}
COLUMNS = ['rev_rule', 'cfo_rule', 'blend_rule', *MODELS]


def run():
    ctx = context()
    out = start(ctx, 'selection')
    attempts = []
    forecasts = []
    ridge = ctx.config['selection']['ridge']
    try:
        for entry in ctx.schedule:
            year = entry['year']
            fold = fold_for(ctx, year)
            train, predict = fold.train, fold.predict
            rows = predict[KEYS].copy()
            rows['rev_rule'] = predict.rev
            rows['cfo_rule'] = predict.cfo
            rows['blend_rule'] = (predict.rev + predict.cfo) / 2
            weights = date_weights(train)
            for name, predictors in MODELS.items():
                attempt = {
                    **fold.audit, 'year': year, 'model': name, 'predictors': predictors,
                    'ridge': ridge, 'status': 'started',
                    'cfo_observed_training_rows': int(train.cfo_observed.sum()),
                    'cfo_observed_prediction_rows': int(predict.cfo_observed.sum()),
                }
                attempts.append(attempt)
                dump(out / 'attempts.json', attempts)
                model = Ridge(**ridge)
                model.fit(train[predictors].to_numpy(), train.y_centered.to_numpy(), sample_weight=weights)
                rows[name] = model.predict(predict[predictors].to_numpy())
                attempt.update(
                    status='complete',
                    coefficients=dict(zip(predictors, model.coef_.tolist())),
                    intercept=float(model.intercept_),
                )
                dump(out / 'attempts.json', attempts)

            for name in COLUMNS:
                rows[name] = center(rows[name].to_numpy(), rows.signal_date)
            forecasts.append(rows[KEYS + COLUMNS])

        predictions = pd.concat(forecasts, ignore_index=True)
        if len(predictions) != 38383 or predictions.duplicated(KEYS).any():
            raise ValueError('Incorrect selection prediction coverage')
        if not np.isfinite(predictions[COLUMNS].to_numpy()).all():
            raise ValueError('Non-finite selection prediction')
        max_mean = predictions.groupby('signal_date')[COLUMNS].mean().abs().max().max()
        if max_mean > 1e-12 or len(attempts) != 24:
            raise ValueError('Incorrect selection centering or fit count')
        predictions.to_parquet(out / 'predictions.parquet', index=False)
        finish(out, {'status': 'complete', 'fits': len(attempts), 'rows': len(predictions),
                     'cross_section_mean_max_error': float(max_mean)})
    except Exception:
        error = traceback.format_exc()
        if attempts and attempts[-1]['status'] == 'started':
            attempts[-1].update(status='failed', error=error)
            dump(out / 'attempts.json', attempts)
        finish(out, {'status': 'failed', 'errors': [error]})
        raise


if __name__ == '__main__':
    run()
