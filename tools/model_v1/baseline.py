"""Prespecified historical, momentum and return-regression controls."""
import json
from time import perf_counter
import traceback
import warnings

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from threadpoolctl import threadpool_limits

from common import KEYS, date_weights, dump, finish_run, load_context, make_fold, prep, start_run, utc_now


def main():
    ctx = load_context()
    out = start_run(ctx,'base')
    attempts = 0
    predictions = []
    audits = []
    def log(record):
        with (out/'fit_attempts.jsonl').open('a',encoding='utf8') as stream:
            stream.write(json.dumps(record,allow_nan=False)+'\n')
    try:
        with threadpool_limits(limits=2):
            for entry in ctx.schedule:
                year = entry['year']
                fold = make_fold(ctx,year)
                train, signal = fold.train, fold.predict
                audit = fold.audit
                rows = signal[KEYS + ['signal_at_utc']].copy()
                for field in ['base_fit_at_utc','train_label_available_max_at_utc','train_label_end_max_date']:
                    rows[field] = audit[field]
                window = sorted(train.signal_date.unique())[-60:]
                history = train[train.signal_date.isin(window)]
                fallback = history.groupby('signal_date').y.mean().mean()
                rows['historical'] = signal.security_id.map(history.groupby('security_id').y.mean()).fillna(fallback)
                rows['momentum'] = signal.momentum_252
                y = train.y.to_numpy()
                weights = date_weights(train)
                full = prep(train,ctx.predictors)
                market = prep(train,ctx.predictors[:7])
                dump(out/f'fold_{year}.json', {'timing':audit,'historical_fallback':float(fallback),
                    'historical_missing_assets':int((~signal.security_id.isin(history.security_id)).sum()),
                    'preprocess_full':full.state,'preprocess_market':market.state})
                for name, cls, scaler in [('ridge_raw',Ridge,full),('hgb_raw',HistGradientBoostingRegressor,full),('ridge_market',Ridge,market)]:
                    params = ctx.config['baselines'][name]
                    xtrain, xtest = scaler.transform(train), scaler.transform(signal)
                    model = cls(**params)
                    log({'year':year,'model':name,'status':'started','at':utc_now(),'parameters':params})
                    attempts += 1
                    started = perf_counter()
                    with warnings.catch_warnings(record=True) as captured:
                        warnings.simplefilter('always')
                        model.fit(xtrain,y,sample_weight=weights)
                    estimate = model.predict(xtest)
                    if not np.isfinite(estimate).all():
                        raise ValueError(f'Nonfinite output for {year} {name}')
                    rows[name] = estimate
                    joblib.dump(model,out/f'{name}_{year}.joblib',compress=3)
                    log({'year':year,'model':name,'status':'complete','fit_seconds':perf_counter()-started,
                         'warnings':[str(w.message) for w in captured]})
                predictions.append(rows)
                audits.append(audit)
                print(year, audit['training_rows'],len(signal),flush=True)
        frame = pd.concat(predictions,ignore_index=True)
        frame.to_parquet(out/'predictions.parquet',index=False)
        finish_run(out,ctx,{'status':'complete','fits':attempts,'folds':audits,'prediction_rows':len(frame)})
    except BaseException:
        finish_run(out,ctx,{'status':'failed','fit_attempts_started':attempts,'errors':[traceback.format_exc()]})
        raise
    print(out)

if __name__ == '__main__':
    main()
