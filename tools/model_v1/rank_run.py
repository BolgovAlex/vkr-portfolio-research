"""Execute fixed rank-regression folds only after the common prefit freeze."""
from __future__ import annotations

from pathlib import Path
from datetime import datetime,timezone
import argparse
import hashlib
import json
import traceback

import numpy as np
import pandas as pd
import joblib
from threadpoolctl import threadpool_limits

from ranking import rank_target,make_estimator,fit_predict


def key_digest(frame,keys):
    content=frame[keys].sort_values(keys).to_csv(index=False,lineterminator='\n')
    return hashlib.sha256(content.encode('utf8')).hexdigest()


def self_check():
    """Fixed arithmetic/guard examples; never fits and never loads real labels."""
    checks=[]
    def check(name,condition):checks.append({'check':name,'passed':bool(condition)})
    check('three_monotone_midrank_values',np.allclose(rank_target([1,2,3],['a']*3),[-1/3,0,1/3],atol=1e-15))
    check('all_ties_zero_and_dates_independent',np.allclose(rank_target([9,9,9,2,4],['a','a','a','b','b']),[0,0,0,-.25,.25],atol=1e-15))
    r=rank_target([1,2,3,4],['a']*4)
    check('permutation_equivariance',np.allclose(rank_target([3,1,4,2],['a']*4),r[[2,0,3,1]]))
    for name,y,dates in [('missing_label_rejected',[1,np.nan],['a','a']),('one_asset_date_rejected',[1],['a']),('missing_date_rejected',[1,2],['a',None])]:
        try:rank_target(y,dates);ok=False
        except ValueError:ok=True
        check(name,ok)
    try:make_estimator('rank_hgb',{'early_stopping':'auto'});ok=False
    except ValueError:ok=True
    check('internal_random_validation_rejected',ok)
    result={'status':'PASS' if all(c['passed'] for c in checks) else 'FAIL','checks':checks,'models_fitted':0,'real_outcome_files_read':False}
    print(json.dumps(result))
    if result['status']!='PASS':raise SystemExit(1)
    return result


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--check',action='store_true');args=parser.parse_args()
    if args.check:self_check();return
    # Deferred import allows mathematical checks before common.py is frozen.
    from common import load_context,make_fold,prep,date_weights,KEYS,start_run,finish_run,dump
    ctx=load_context();out=start_run(ctx,'ranking')
    modeldir=out/'models';modeldir.mkdir(exist_ok=False)
    logpath=out/'fit_attempts.jsonl';audits=[];parts=[];started=0;completed=0
    def log(record):
        with logpath.open('a',encoding='utf8') as f:f.write(json.dumps(record,ensure_ascii=False,allow_nan=False,default=str)+'\n')
    try:
        schedule={int(entry['year']):entry for entry in ctx.schedule}
        for year in range(2014,2022):
            if year not in schedule:raise ValueError('The frozen schedule lacks year '+str(year))
            fold=make_fold(ctx,year)
            train=fold.train;predict=fold.predict
            if train.duplicated(KEYS).any() or predict.duplicated(KEYS).any():raise ValueError('Duplicate common fold keys')
            if 'y' in predict.columns:raise ValueError('Prediction input must not expose future targets')
            scaler=prep(train,ctx.predictors)
            xt=scaler.transform(train);xp=scaler.transform(predict)
            weight=date_weights(train)
            fold_output=predict[KEYS].copy()
            fold_output['base_fit_at_utc']=str(schedule[year]['fit_at'])
            fold_audit={'year':year,'fold_audit':fold.audit,'training_key_sha256':key_digest(train,KEYS),'prediction_key_sha256':key_digest(predict,KEYS),'preprocessor':scaler.state,'fits':[]}
            dump(out/f'fold_{year}_preprocessor.json',fold_audit)
            for family in ('rank_ridge','rank_hgb'):
                parameters=dict(ctx.config['ranking'][family])
                attempt={'year':year,'family':family,'parameters':parameters,'fit_at_utc':str(schedule[year]['fit_at']),'training_key_sha256':fold_audit['training_key_sha256'],'prediction_key_sha256':fold_audit['prediction_key_sha256'],'started_at':datetime.now(timezone.utc).isoformat(),'status':'started'}
                log(attempt);started+=1
                try:
                    with threadpool_limits(limits=2):
                        score,model,diagnostic=fit_predict(family,xt,train['y'].to_numpy(float),train.signal_date.to_numpy(),xp,weight,parameters)
                    modelpath=modeldir/f'{year}_{family}.joblib'
                    joblib.dump(model,modelpath,compress=3)
                    fold_output[family]=score
                    attempt.update(status='completed',ended_at=datetime.now(timezone.utc).isoformat(),diagnostic=diagnostic,model_file=modelpath.relative_to(out).as_posix(),model_sha256=hashlib.sha256(modelpath.read_bytes()).hexdigest())
                    completed+=1;log(attempt);fold_audit['fits'].append(attempt)
                    print(json.dumps({'year':year,'family':family,'status':'completed','training_rows':len(train),'prediction_rows':len(predict),'fit_seconds':diagnostic['fit_seconds']}),flush=True)
                except BaseException as error:
                    attempt.update(status='failed',ended_at=datetime.now(timezone.utc).isoformat(),error=repr(error),traceback=traceback.format_exc())
                    log(attempt);raise
            parts.append(fold_output);audits.append(fold_audit)
            dump(out/f'fold_{year}_audit.json',fold_audit)
        predictions=pd.concat(parts,ignore_index=True)
        if predictions.duplicated(KEYS).any():raise ValueError('Duplicate final prediction keys')
        if not np.isfinite(predictions[['rank_ridge','rank_hgb']].to_numpy(float)).all():raise ValueError('Nonfinite rank score')
        predictions.to_parquet(out/'predictions.parquet',index=False,compression='zstd')
        details={'status':'completed','families':['rank_ridge','rank_hgb'],'target':'mean_zero_within_date_midrank','predictions_are_return_forecasts':False,'models_fitted':completed,'fits_started':started,'failed_fits':started-completed,'prediction_rows':len(predictions),'prediction_key_sha256':key_digest(predictions,KEYS),'folds':audits,'full_label_file_loaded_by_context':True,'future_outcomes_passed_as_predictors_or_fit_labels':False}
        finish_run(out,ctx,details)
        print(json.dumps({'status':'completed','out':str(out),'models_fitted':completed,'prediction_rows':len(predictions)}),flush=True)
    except BaseException as error:
        dump(out/'failure.json',{'status':'failed','fits_started':started,'fits_completed':completed,'error':repr(error),'traceback':traceback.format_exc(),'all_attempts_preserved':True})
        raise


if __name__=='__main__':main()
