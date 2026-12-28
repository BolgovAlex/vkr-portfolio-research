"""Fixed expanded-fundamental ablation. No portfolio or final-test selection."""
from pathlib import Path
import argparse
import importlib.util
import json
import hashlib
import os
import time
from datetime import datetime, timezone

for name in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS']:
    os.environ[name]='2'

import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/fund_models_20261117'
CONFIG=OUT/'protocol.json'
BASECODE=ROOT/'.research_work/first_research/forecast/run_forecast_pilot.py'
spec=importlib.util.spec_from_file_location('frozen_forecast_r2',BASECODE)
base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
base.imports()


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):h.update(block)
    return h.hexdigest()


def dump(path,d):
    path.write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')


def read_checked(path,expected,**kwargs):
    assert sha(path)==expected, f'Input hash mismatch: {path}'
    frame=pd.read_csv(path,**kwargs)
    assert sha(path)==expected, f'Input changed during reading: {path}'
    return frame


def new_mask(frame):
    day=pd.to_datetime(frame['signal_date'])
    filed=pd.to_datetime(frame['source_filed'])
    available=pd.to_datetime(frame['available_date'])
    end=pd.to_datetime(frame['period_end'])
    age=pd.to_numeric(frame['reporting_age_days'])
    return ((filed<day)&(available<=day)&(day<pd.Timestamp('2022-01-01'))
            &(end<pd.Timestamp('2022-01-01'))&age.between(0,550)
            &((day-end).dt.days==age)&np.isfinite(frame['value']))


def load_panel(cfg):
    hashes=cfg['frozen_inputs']
    paths=cfg['study_inputs']
    p=ROOT/paths['prepared_panel']
    panel=read_checked(p,hashes[paths['prepared_panel']])
    for col in ['signal_date','label_date','feature_available_at','signal_at','label_end','label_available_at']:
        panel[col]=pd.to_datetime(panel[col],utc=col.endswith('_at') or col=='label_end')
    assert panel.signal_date.max()<pd.Timestamp('2022-01-01')
    assert not panel.duplicated(['instrument_id','signal_date']).any()
    assert set(panel.instrument_id).isdisjoint({'research_symbol:CTRA','research_symbol:FB'})
    oldpath=ROOT/paths['old_features'];old=read_checked(oldpath,hashes[paths['old_features']],parse_dates=['signal_date'])
    assert not old.duplicated(['instrument_id','signal_date']).any()
    assert (pd.to_datetime(old.source_filed)<old.signal_date).all()
    assert (pd.to_datetime(old.feature_available_at,utc=True)<=pd.to_datetime(old.signal_date,utc=True)+pd.Timedelta(hours=23)).all()
    assert old.f_reporting_age_days.between(0,550).all()
    assert (old.signal_date<pd.Timestamp('2022-01-01')).all()
    newpath=ROOT/paths['new_features'];new=read_checked(newpath,hashes[paths['new_features']])
    new_admission=json.loads((ROOT/paths['new_admission']).read_text(encoding='utf8'))
    assert new_admission['data_sha256']==hashes[paths['new_features']]
    assert new_mask(new).all(), 'Unavailable/stale/new feature value'
    assert not new.duplicated(['instrument_id','signal_date','feature']).any()
    assert set(new.feature)==set(cfg['expanded_feature_names'])
    assert sha(ROOT/paths['new_admission'])==hashes[paths['new_admission']]
    assert sha(ROOT/paths['old_admission'])==hashes[paths['old_admission']]
    new['signal_date']=pd.to_datetime(new.signal_date)
    wide=new.pivot(index=['instrument_id','signal_date'],columns='feature',values='value').reset_index()
    wide=wide.rename(columns={x:'new_'+x for x in cfg['expanded_feature_names']})
    panel=panel.merge(old[['instrument_id','signal_date']+cfg['old_feature_names']],on=['instrument_id','signal_date'],how='left',validate='one_to_one')
    panel=panel.merge(wide,on=['instrument_id','signal_date'],how='left',validate='one_to_one')
    # No forward fill of missing cells; source views already have their as-of gate.
    assert len(panel)==83280
    columns=cfg['old_feature_names']+['new_'+x for x in cfg['expanded_feature_names']]
    assert not np.isinf(panel[columns].to_numpy(dtype=float)).any()
    coverage={x:{'finite_rows':int(panel[x].notna().sum()),'missing_fraction':float(panel[x].isna().mean())} for x in columns}
    coverage['all_panel_rows']=len(panel);coverage['new_source_rows']=len(new)
    coverage['new_source_age_max']=int(new.reporting_age_days.max())
    coverage['new_source_filed_max']=str(new.source_filed.max())
    return panel,coverage


def causal_checks(cfg):
    checks=base.self_checks(cfg)
    synthetic=pd.DataFrame({'signal_date':['2018-01-31']*4,'source_filed':['2018-01-30','2018-01-31','2018-01-30','2018-01-30'],
        'available_date':['2018-01-31','2018-02-01','2018-02-01','2018-01-31'],'period_end':['2017-12-31']*4,
        'reporting_age_days':[31,31,31,551],'value':[1.,1.,1.,1.]})
    assert new_mask(synthetic).tolist()==[True,False,False,False]
    checks['checks'].append('expanded filed/availability/age gate; future filings rejected; no cross-feature fill')
    checks['checks'].append('all groups use one unchanged marketeligible frame; missingness not a row filter')
    return checks


def bootstrap(metrics,cfg):
    contrasts=[]
    for family in ['ridge','hgb']:
        for first,second in [('market','new5'),('old4','all9')]:
            baseline=metrics[metrics.model==family+'_'+first].set_index('signal_date').MSE
            expanded=metrics[metrics.model==family+'_'+second].set_index('signal_date').MSE
            assert baseline.index.equals(expanded.index)
            a,b=baseline.to_numpy(),expanded.to_numpy();n=len(a)
            assert n==59
            rng=np.random.default_rng(cfg['budget']['seed'])
            diffs=[];relative=[]
            length=cfg['bootstrap']['block_months']
            for _ in range(cfg['bootstrap']['resamples']):
                starts=rng.integers(0,n,size=int(np.ceil(n/length)))
                inds=np.concatenate([(start+np.arange(length))%n for start in starts])[:n]
                diffs.append(float((b[inds]-a[inds]).mean()))
                relative.append(float(1-b[inds].mean()/a[inds].mean()))
            contrasts.append({'family':family,'base_group':first,'expanded_group':second,
                'MSE_difference_expanded_minus_base':float((b-a).mean()),
                'relative_MSE_reduction':float(1-b.mean()/a.mean()),
                'MSE_difference_CI95':[float(x) for x in np.quantile(diffs,[.025,.975])],
                'relative_MSE_reduction_CI95':[float(x) for x in np.quantile(relative,[.025,.975])],
                'months_improved':int((b<a).sum()),'months':n,
                'intervals':'Unadjusted exploratory circular moving-block bootstrap; not four independent confirmatory discoveries'})
    return contrasts


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--mode',choices=['prepare','run'],default='prepare')
    parser.add_argument('--expected-config-sha256');parser.add_argument('--run-id',default='run01');args=parser.parse_args()
    cfg=json.loads(CONFIG.read_text(encoding='utf8'))
    assert sha(BASECODE)==cfg['base_code_sha256']
    if args.mode=='run':
        assert cfg['run_authorization']['status']=='accepted_for_exploratory_run'
        assert sha(CONFIG)==args.expected_config_sha256
    begin=time.perf_counter();panel,coverage=load_panel(cfg);checks=causal_checks(cfg)
    checks.update(configuration_sha256=sha(CONFIG),code_sha256=sha(Path(__file__)))
    if args.mode=='prepare':
        probe=base.Study(cfg,OUT)
        pred,annual=probe.annual(panel,[2017,2021],[],cfg['split']['last_scored_signal_month'],cfg['market_features'],'market_preflight')
        assert pred[np.isfinite(pred.target)].groupby('signal_date').size().min()>=200
        # Coverage only: no outcome value metric is persisted at preflight.
        preflight={'status':'passed_no_estimator_fit','rows':len(panel),'forecast_rows':len(pred),
            'known_label_rows':int(pred.target.notna().sum()),'dates':int(pred.signal_date.nunique()),
            'annual':annual,'coverage':coverage,'config_sha256':sha(CONFIG),'code_sha256':sha(Path(__file__)),'model_fits':0}
        dump(OUT/'preflight.json',preflight);dump(OUT/'causal_checks.json',checks)
        print(json.dumps({'status':'prepared_no_fit','config_sha256':sha(CONFIG),'code_sha256':sha(Path(__file__))}));return
    run=ROOT/'runs/fund_models_20261117'/args.run_id
    assert not run.exists(),'Never overwrite a completed/failed run'
    run.mkdir(parents=True)
    manifest={'status':'running','started_at':datetime.now(timezone.utc).isoformat(),'config_sha256':sha(CONFIG),
        'code_sha256':sha(Path(__file__)),'frozen_inputs':cfg['frozen_inputs'],'models_fitted':0,'errors':[]}
    dump(run/'frozen_config.json',cfg);dump(run/'causal_checks.json',checks);dump(run/'coverage.json',coverage)
    base.model_imports()
    study=base.Study(cfg,run)
    try:
        variants=[]
        for group,columns in cfg['feature_groups'].items():
            variants.extend([(f'ridge_{group}','ridge',10000.,columns),(f'hgb_{group}','hgb',7,columns)])
        pred,annual=study.annual(panel,[2017,2021],variants,cfg['split']['last_scored_signal_month'],cfg['market_features'],'market_expanded')
        assert study.fits==40
        pred.to_csv(run/'predictions.csv.gz',index=False,compression='gzip')
        metrics,summary=base.scores(pred)
        metrics.to_csv(run/'metrics_by_date.csv',index=False)
        contrasts=bootstrap(metrics,cfg)
        yearly=[]
        for (year,model),g in metrics.groupby([pd.to_datetime(metrics.signal_date).dt.year,'model']):
            yearly.append({'year':int(year),'model':model,'MSE':float(g.MSE.mean()),'MAE':float(g.MAE.mean()),
                'OOS_R2':float(1-g.MSE.sum()/g.benchmark_MSE.sum()),'mean_rank_IC':None if g.rank_IC.isna().all() else float(g.rank_IC.mean()),'dates':len(g)})
        pd.DataFrame(yearly).to_csv(run/'metrics_by_year.csv',index=False)
        dump(run/'summary.json',{'status':'completed_exploratory_model_ablation','metrics':summary,'paired_contrasts':contrasts,
            'annual_admission':annual,'fits':study.fits,'elapsed_seconds':time.perf_counter()-begin,'limits':cfg['study_limits']})
        import sklearn,sys
        dump(run/'environment.json',{'python':sys.version,'numpy':np.__version__,'pandas':pd.__version__,'sklearn':sklearn.__version__})
        manifest['status']='completed';manifest['models_fitted']=study.fits
    except Exception as e:
        manifest['status']='failed';manifest['models_fitted']=study.fits;manifest['errors'].append(str(e));raise
    finally:
        manifest['ended_at']=datetime.now(timezone.utc).isoformat()
        manifest['outputs']=[{'file':p.name,'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(run.iterdir()) if p.is_file()]
        dump(run/'run_manifest.json',manifest)
    print(json.dumps({'status':manifest['status'],'fits':study.fits,'run':str(run)}))


if __name__=='__main__':main()
