"""Independent saved-artifact review; no authored scorer import or estimator fits."""
from pathlib import Path
import hashlib
import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
RUN=ROOT/'runs/fund_models_20261117/run01'
OUT=Path(__file__).resolve().parent


def sha(path):
    value=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):value.update(block)
    return value.hexdigest()


def main():
    checks=[];differences=[]
    def check(name,condition,detail=None):
        checks.append({'check':name,'passed':bool(condition),'detail':detail})
    def close(name,actual,expected,tolerance=1e-12):
        if actual is None or expected is None:
            check(name,actual is None and expected is None);return
        a,b=np.asarray(actual,dtype=float),np.asarray(expected,dtype=float)
        delta=float(np.max(np.abs(a-b)))
        differences.append(delta);check(name,delta<=tolerance,{'max_absolute_difference':delta})
    cfg=json.loads((RUN/'frozen_config.json').read_text(encoding='utf8'))
    summary=json.loads((RUN/'summary.json').read_text(encoding='utf8'))
    manifest=json.loads((RUN/'run_manifest.json').read_text(encoding='utf8'))
    check('completed40fits',manifest['status']=='completed' and summary['fits']==40 and manifest['models_fitted']==40)
    check('accepted config exact SHA',sha(RUN/'frozen_config.json')=='91f8b043996521fd686c22a7fa47e5ae0974c185b862fd100ffc7cc9391979e8')
    check('runner exact SHA',sha(ROOT/'archive/workspace/iterations/fund_models_20261117/study.py')=='823fc5c1bcf21877b7e1bdd09118473dc7cee02545b7e64269e37a9fd6473a70')
    for name,value in cfg['frozen_inputs'].items():check('input SHA '+name,sha(ROOT/name)==value)
    pred=pd.read_csv(RUN/'predictions.csv.gz')
    check('unique forecast keys',not pred.duplicated(['instrument_id','signal_date']).any())
    check('registered support',len(pred)==27821 and pred.signal_date.nunique()==59 and pred.target.notna().sum()==27799)
    check('known missing targets preserved',int(pred.target.isna().sum())==22)
    check('no2022 outcomes',pd.to_datetime(pred.label_available_at,utc=True).max()<pd.Timestamp('2022-01-01',tz='UTC'))
    check('registered evaluation signals',pred.signal_month.min()=='2017-01' and pred.signal_month.max()=='2021-11')
    cols=[x for x in pred if x.startswith('pred_')]
    expected={'pred_historical','pred_zero'}|{'pred_'+f+'_'+g for f in ['ridge','hgb'] for g in ['market','old4','new5','all9']}
    check('all8variants plus2controls',set(cols)==expected)
    check('finite on every emitted row',np.isfinite(pred[cols].to_numpy()).all())
    rows=[]
    for day,group in pred.groupby('signal_date',sort=True):
        valid=group[np.isfinite(group.target)]
        y=valid.target.to_numpy();historical=valid.pred_historical.to_numpy()
        for col in cols:
            values=valid[col].to_numpy()
            # Rank-Pearson formulation, independent of the authored scipy scorer.
            rank=None if np.ptp(values)==0 or np.ptp(y)==0 else float(pd.Series(values).rank().corr(pd.Series(y).rank()))
            rows.append({'signal_date':day,'model':col[5:],'n':len(y),'MSE':float(np.mean(np.square(values-y))),
                         'MAE':float(np.mean(np.abs(values-y))),'bias':float(np.mean(values-y)),
                         'benchmark_MSE':float(np.mean(np.square(historical-y))),'rank_IC':rank,
                         'unscored_rows':len(group)-len(valid)})
    date_metrics=pd.DataFrame(rows)
    authored=pd.read_csv(RUN/'metrics_by_date.csv')
    a=date_metrics.sort_values(['signal_date','model']).reset_index(drop=True)
    b=authored.sort_values(['signal_date','model']).reset_index(drop=True)
    check('same metric keys',a[['signal_date','model']].equals(b[['signal_date','model']]))
    for col in ['n','MSE','MAE','bias','benchmark_MSE','unscored_rows']:
        close('all date '+col,a[col].to_numpy(),b[col].to_numpy())
    close('all defined date Rank IC',a.rank_IC.dropna().to_numpy(),b.rank_IC.dropna().to_numpy())
    check('undefinedRankIC mask',a.rank_IC.isna().equals(b.rank_IC.isna()))
    recomputed={}
    for model,g in date_metrics.groupby('model'):
        ic=g.rank_IC.dropna()
        result={'OOS_R2':float(1-g.MSE.sum()/g.benchmark_MSE.sum()),'MSE':float(g.MSE.mean()),'MAE':float(g.MAE.mean()),
                'bias':float(g.bias.mean()),'mean_rank_IC':float(ic.mean()) if len(ic) else None,
                'median_rank_IC':float(ic.median()) if len(ic) else None,
                'rank_IC_IQR':float(ic.quantile(.75)-ic.quantile(.25)) if len(ic) else None,
                'rank_IC_dates':len(ic),'dates':len(g),'asset_months_scored':int(g.n.sum())}
        recomputed[model]=result
        for key,val in result.items():close('summary '+model+' '+key,val,summary['metrics'][model][key])
    # One circular draw matrix, reused for the four registered contrasts.
    n=59;length=6;count=2000
    rng=np.random.default_rng(20261117)
    starts=rng.integers(0,n,size=(count,int(np.ceil(n/length))))
    indices=((starts[:,:,None]+np.arange(length))%n).reshape(count,-1)[:,:n]
    contrasts=[]
    for family in ['ridge','hgb']:
        for first,second in [('market','new5'),('old4','all9')]:
            base=date_metrics[date_metrics.model==family+'_'+first].sort_values('signal_date').MSE.to_numpy()
            expanded=date_metrics[date_metrics.model==family+'_'+second].sort_values('signal_date').MSE.to_numpy()
            delta=(expanded-base)[indices].mean(axis=1)
            relative=1-expanded[indices].mean(axis=1)/base[indices].mean(axis=1)
            result={'family':family,'base_group':first,'expanded_group':second,
                    'MSE_difference_expanded_minus_base':float(np.mean(expanded-base)),
                    'relative_MSE_reduction':float(1-expanded.mean()/base.mean()),
                    'MSE_difference_CI95':np.quantile(delta,[.025,.975]).tolist(),
                    'relative_MSE_reduction_CI95':np.quantile(relative,[.025,.975]).tolist(),
                    'months_improved':int(np.sum(expanded<base)),'months':n}
            original=next(x for x in summary['paired_contrasts'] if x['family']==family and x['base_group']==first)
            for key in ['MSE_difference_expanded_minus_base','relative_MSE_reduction','MSE_difference_CI95','relative_MSE_reduction_CI95','months_improved','months']:
                close('contrast '+family+' '+first+' '+key,result[key],original[key])
            contrasts.append(result)
    # Rebuild every annual training/admission mask from the saved source panel.
    panel=pd.read_csv(ROOT/cfg['study_inputs']['prepared_panel'])
    for col in ['signal_at','label_end','label_available_at','feature_available_at']:
        panel[col]=pd.to_datetime(panel[col],utc=True)
    panel['signal_date']=pd.to_datetime(panel.signal_date)
    attempts=[json.loads(x) for x in (RUN/'attempts.jsonl').read_text(encoding='utf8').splitlines()]
    check('40successfulattempts',len(attempts)==40 and all(x['status']=='completed' for x in attempts))
    annual=[]
    for year in range(2017,2022):
        candidate=panel[(panel.signal_date.dt.year==year)&(panel.signal_month<='2021-11')]
        fit=pd.Timestamp(str(candidate.signal_date.min().date())+'T22:30:00Z')
        mask=((panel.signal_at<fit)&(panel.label_end<fit)&(panel.label_available_at<fit)
              &(panel.feature_available_at<=panel.signal_at)&np.isfinite(panel.target)&panel.market_features_complete)
        train=panel[mask];counts=train.groupby('instrument_id').size()
        eligible=set(counts[counts>=24].index);train=train[train.instrument_id.isin(eligible)]
        test=candidate[candidate.instrument_id.isin(eligible)&candidate.market_features_complete]
        actual=pred[pd.to_datetime(pred.signal_date).dt.year==year]
        keys=lambda frame:set(map(tuple,frame[['instrument_id','signal_date']].assign(signal_date=lambda x:pd.to_datetime(x.signal_date).dt.strftime('%Y-%m-%d')).to_numpy()))
        check(f'{year}exact prediction keys',keys(test)==keys(actual))
        hist=train.sort_values('signal_date').groupby('instrument_id').target.apply(lambda x:np.mean(x.to_numpy()[-60:]))
        close(f'{year}historical control',actual.pred_historical.to_numpy(),actual.instrument_id.map(hist).to_numpy())
        check(f'{year}same fit timestamp',(pd.to_datetime(actual.fit_at,utc=True)==fit).all())
        selected=[x for x in attempts if f'-{year}-' in x['attempt_id']]
        check(f'{year}all8variant receipts',len(selected)==8 and all(x['train_rows']==len(train) and x['predict_rows']==len(test) and pd.Timestamp(x['train_max_label_available_at'])<fit for x in selected))
        annual.append({'year':year,'training_rows':len(train),'prediction_rows':len(test),'fit_at':fit.isoformat(),'latest_training_label':train.label_available_at.max().isoformat()})
    date_metrics.to_csv(OUT/'fund_models_independent_metrics_by_date.csv',index=False)
    result={'id':'independent_fundamental_model_review_20261117','created_at':datetime.now(timezone.utc).isoformat(),
            'status':'passed' if all(x['passed'] for x in checks) else 'failed','checks':checks,'failed':[x for x in checks if not x['passed']],
            'checks_count':len(checks),'maximum_absolute_difference':max(differences),'recomputed_metrics':recomputed,'recomputed_contrasts':contrasts,
            'annual_reconstruction':annual,'review_code_sha256':sha(Path(__file__)),'prediction_sha256':sha(RUN/'predictions.csv.gz'),
            'scope':'No estimator fitting. Independent saved forecast metrics, common support, chronology, fixed budget and block-bootstrap intervals. Not source/PIT or portfolio admission.'}
    (OUT/'fund_models_independent_review.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
    print(json.dumps({'status':result['status'],'checks':len(checks),'failed':result['failed'],'max_difference':result['maximum_absolute_difference']}))
    return bool(result['failed'])


if __name__=='__main__':raise SystemExit(main())
