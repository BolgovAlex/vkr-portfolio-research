"""Fixed rank-regression candidates for the common S05 v1 protocol.

This module never reads outcome files and has no automatic training entrypoint.
The caller is responsible for the frozen protocol, admissible temporal folds,
and train-only preprocessing. Predictions are relative scores, not USD returns.
"""
from __future__ import annotations

import time
import warnings
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge


def rank_target(y_raw, dates):
    """Mean-zero within-date midrank of already completed training outcomes.

    The training caller must supply the same observed outcome rows to every
    model. This function refuses missing labels instead of silently dropping
    a different subset. Average ranks resolve equal realized returns.
    """
    target=np.asarray(y_raw,dtype=float)
    dates=np.asarray(dates)
    if target.ndim!=1 or dates.ndim!=1 or len(target)!=len(dates):
        raise ValueError('Targets and dates must be aligned one-dimensional arrays')
    if not len(target) or not np.isfinite(target).all():
        raise ValueError('Rank training labels must be finite and nonempty')
    frame=pd.DataFrame({'date':dates,'y':target})
    if frame.date.isna().any() or frame.date.astype(str).eq('').any():
        raise ValueError('Every rank training label requires a nonempty date')
    count=frame.groupby('date',sort=False).y.transform('size').to_numpy()
    if (count<2).any():raise ValueError('Rank targets require at least two known outcomes per date')
    result=(frame.groupby('date',sort=False).y.rank(method='average').to_numpy()-0.5)/count-0.5
    if np.max(np.abs(pd.Series(result).groupby(frame.date).mean().to_numpy()))>1e-14:
        raise ValueError('Midrank target failed its mean-zero identity')
    return result


def make_estimator(family, parameters):
    """Use only the caller's frozen parameters, with no internal tuning."""
    params=dict(parameters)
    if family=='rank_ridge':return Ridge(**params)
    if family=='rank_hgb':
        if params.get('early_stopping') is not False:
            raise ValueError('Random internal HGB early stopping is prohibited')
        return HistGradientBoostingRegressor(**params)
    raise ValueError('Unsupported ranking family: '+str(family))


def fit_predict(family,X_train,y_raw,train_dates,X_predict,sample_weight,parameters):
    """Fit one predeclared candidate on prepared arrays; return score and audit.

    No evaluation labels are accepted. Folds, immutable input/version records,
    model serialization and per-attempt logs are handled by the common runner.
    """
    x=np.asarray(X_train,dtype=float);xp=np.asarray(X_predict,dtype=float)
    weight=np.asarray(sample_weight,dtype=float)
    if x.ndim!=2 or xp.ndim!=2 or x.shape[1]!=xp.shape[1]:
        raise ValueError('Prepared train and prediction arrays must share features')
    if not np.isfinite(x).all() or not np.isfinite(xp).all():
        raise ValueError('Shared preprocessing must produce finite arrays')
    y=rank_target(y_raw,train_dates)
    if len(x)!=len(y) or weight.shape!=y.shape or not np.isfinite(weight).all() or (weight<=0).any():
        raise ValueError('Targets, weights and training rows must agree')
    model=make_estimator(family,parameters)
    started=time.perf_counter()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        model.fit(x,y,sample_weight=weight)
    elapsed=time.perf_counter()-started
    predictions=np.asarray(model.predict(xp),dtype=float)
    if predictions.shape!=(len(xp),) or not np.isfinite(predictions).all():
        raise ValueError('Rank estimator did not produce one finite score per key')
    train_predictions=np.asarray(model.predict(x),dtype=float)
    date_weight=pd.DataFrame({'date':np.asarray(train_dates),'weight':weight}).groupby('date').weight.sum()
    diagnostic={'family':family,'target':'mean_zero_within_date_midrank',
        'parameters':model.get_params(deep=False),'training_rows':len(x),
        'training_dates':int(pd.Series(train_dates).nunique()),'prediction_rows':len(xp),
        'feature_count':x.shape[1],'sample_weight_mean':float(weight.mean()),
        'date_weight_sum_min':float(date_weight.min()),'date_weight_sum_max':float(date_weight.max()),
        'fit_seconds':elapsed,'weighted_train_rank_mse':float(np.average((y-train_predictions)**2,weights=weight)),
        'warnings':[{'category':w.category.__name__,'message':str(w.message)} for w in caught],
        'n_iter':int(model.n_iter_) if family=='rank_hgb' else None,
        'score_is_return_forecast':False,'evaluation_labels_read':False}
    return predictions,model,diagnostic
