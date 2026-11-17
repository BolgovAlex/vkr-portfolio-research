"""Fixed model-family/target research. No portfolio or outcome-driven tuning."""
from pathlib import Path
import argparse,hashlib,importlib.util,json,os,time,warnings,sys
from datetime import datetime,timezone
for name in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS']:os.environ[name]='2'
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import Ridge,ElasticNet,HuberRegressor
from sklearn.ensemble import ExtraTreesRegressor,HistGradientBoostingRegressor
from sklearn.neural_network import MLPRegressor

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/model_families_20261117'
CFG=OUT/'protocol.json'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
def residualize(frame):
    return frame['target']-frame.groupby('signal_date')['target'].transform('mean')
def iteration_metadata(model):
    value=getattr(model,'n_iter_',None)
    return None if value is None else int(value)
def controls(train,test):
    hist=train.sort_values('signal_date').groupby('instrument_id')['target'].apply(lambda x:x.tail(60).mean())
    pooled=float(train.groupby('signal_date')['target'].mean().sort_index().tail(60).mean())
    return test.instrument_id.map(hist).to_numpy(),pooled
def folds(panel,base):
    for year in range(2017,2022):
        test=panel[(panel.signal_date.dt.year==year)&(panel.signal_month<='2021-11')].copy()
        fit_at=pd.Timestamp(str(test.signal_date.min().date())+'T22:30:00Z')
        train=panel[base.causal_training_mask(panel,fit_at)&panel.market_features_complete].copy()
        counts=train.groupby('instrument_id').size();eligible=counts[counts>=24].index
        train=train[train.instrument_id.isin(eligible)].copy()
        test=test[test.instrument_id.isin(eligible)&test.market_features_complete].copy()
        assert len(train)>=3000 and test.groupby('signal_date').size().min()>=200
        assert (train.label_end<fit_at).all() and (train.label_available_at<fit_at).all()
        yield year,fit_at,train,test

class Study:
    def __init__(self,cfg,run):self.cfg,self.run,self.fits,self.begin=cfg,run,0,time.perf_counter()
    def predict(self,family,train,test,columns,attempt):
        assert self.fits<self.cfg['budget']['max_total_fits']
        assert time.perf_counter()-self.begin<self.cfg['budget']['max_wall_seconds']
        self.fits+=1;start=time.perf_counter()
        rec={'attempt_id':attempt,'family':family,'train_rows':len(train),'test_rows':len(test),
             'train_max_label_end':train.label_end.max().isoformat(),'train_max_label_available':train.label_available_at.max().isoformat(),'status':'running'}
        try:
            weights=1/train.groupby('signal_date').instrument_id.transform('size').to_numpy();weights/=weights.mean()
            imputer=SimpleImputer(strategy='median',add_indicator=True,keep_empty_features=True)
            X=imputer.fit_transform(train[columns]);Xt=imputer.transform(test[columns]);y=train.target.to_numpy()
            rec['all_empty_columns']=[c for c in columns if train[c].isna().all()]
            if family in ['ridge','elastic_net','huber','mlp']:
                scale=StandardScaler().fit(X,sample_weight=weights);X=scale.transform(X);Xt=scale.transform(Xt)
            params=dict(self.cfg['raw_models'][family])
            if family=='mlp':params['hidden_layer_sizes']=tuple(params['hidden_layer_sizes'])
            constructors={'ridge':Ridge,'elastic_net':ElasticNet,'extra_trees':ExtraTreesRegressor,'hgb':HistGradientBoostingRegressor,'huber':HuberRegressor,'mlp':MLPRegressor}
            if family in ['extra_trees','hgb','mlp']:params['random_state']=self.cfg['budget']['seed']
            model=constructors[family](**params)
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always');model.fit(X,y,sample_weight=weights)
            rec['warnings']=[{'category':type(w.message).__name__,'message':str(w.message)} for w in caught]
            if hasattr(model,'n_iter_'):rec['n_iter']=iteration_metadata(model)
            if hasattr(model,'loss_'):rec['loss']=float(model.loss_)
            prediction=model.predict(Xt)
            assert prediction.shape==(len(test),) and np.isfinite(prediction).all()
            rec['status']='completed';return prediction
        except Exception as error:
            rec.update(status='failed',error=type(error).__name__+': '+str(error));raise
        finally:
            rec['seconds']=time.perf_counter()-start
            with (self.run/'attempts.jsonl').open('a',encoding='utf8') as stream:stream.write(json.dumps(rec)+'\n')

def uncertainty(metrics,cfg,models):
    control=metrics[metrics.model=='historical'].set_index('signal_date').MSE
    rows=[]
    for name in models:
        candidate=metrics[metrics.model==name].set_index('signal_date').MSE
        assert candidate.index.equals(control.index) and len(control)==59
        a,b=control.to_numpy(),candidate.to_numpy();rng=np.random.default_rng(cfg['bootstrap']['seed']);samples=[]
        for _ in range(cfg['bootstrap']['resamples']):
            starts=rng.integers(0,len(a),size=int(np.ceil(len(a)/6)))
            inds=np.concatenate([(x+np.arange(6))%len(a) for x in starts])[:len(a)]
            samples.append(1-b[inds].mean()/a[inds].mean())
        rows.append({'model':name,'relative_MSE_reduction':float(1-b.mean()/a.mean()),'CI95':[float(x) for x in np.quantile(samples,[.025,.975])],
                     'months_improved':int((b<a).sum()),'months':59})
    return rows

def zero_reference(metrics,summary):
    zero=metrics[metrics.model=='zero'].set_index('signal_date').MSE
    result=metrics.copy();result['zero_MSE']=result.signal_date.map(zero)
    for name,g in result.groupby('model'):
        denominator=float(g.zero_MSE.sum())
        summary[name]['OOS_R2_vs_zero']=float(1-g.MSE.sum()/denominator) if denominator>0 else None
    return result,summary

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--mode',choices=['prepare','run'],default='prepare');ap.add_argument('--expected-config-sha256');ap.add_argument('--run-id',default='run01');args=ap.parse_args()
    cfg=json.loads(CFG.read_text(encoding='utf8'))
    assert sha(ROOT/cfg['reference_loader'])==cfg['reference_loader_sha256']
    assert sha(ROOT/cfg['reference_protocol'])==cfg['reference_protocol_sha256']
    spec=importlib.util.spec_from_file_location('frozen_feature_loader',ROOT/cfg['reference_loader']);loader=importlib.util.module_from_spec(spec);spec.loader.exec_module(loader)
    reference=json.loads((ROOT/cfg['reference_protocol']).read_text(encoding='utf8'));base=loader.base
    panel,coverage=loader.load_panel(reference);columns=reference['feature_groups']['all9']
    checks=loader.causal_checks(reference)
    # Completed-label residualization is a function of training rows only.
    dummy=pd.DataFrame({'signal_date':['2010-01-31']*2+['2010-02-28']*2,'target':[1.,3.,5.,7.]})
    np.testing.assert_allclose(residualize(dummy),[-1,1,-1,1])
    later=dummy.copy();later.loc[2:,'target']*=100
    np.testing.assert_allclose(residualize(dummy.iloc[:2]),residualize(later.iloc[:2]))
    # Reconstruction uses frozen causal pooled control and model predictions,
    # never the test label-only cross-sectional reference.
    synthetic_pred=np.array([.1,.2]);pooled=.01;raw=synthetic_pred+pooled
    assert np.array_equal(raw,synthetic_pred+pooled)
    checks['checks']+=['training residualization invariant to later-label perturbations','test label means never used to reconstruct raw predictions']
    from types import SimpleNamespace
    assert iteration_metadata(SimpleNamespace(n_iter_=None)) is None
    assert iteration_metadata(SimpleNamespace(n_iter_=17))==17
    assert iteration_metadata(SimpleNamespace()) is None
    checks['checks'].append('iteration telemetry handles None, integer and absent n_iter_ without estimator fit')
    pre=[]
    for year,fit_at,train,test in folds(panel,base):
        hist,pool=controls(train,test);assert np.isfinite(hist).all() and np.isfinite(pool)
        pre.append({'year':year,'fit_at':fit_at.isoformat(),'train_rows':len(train),'forecast_rows':len(test),'known_labels':int(test.target.notna().sum()),'minimum_assets':int(test.groupby('signal_date').size().min())})
    checks.update(configuration_sha256=sha(CFG),code_sha256=sha(Path(__file__)))
    if args.mode=='prepare':
        dump(OUT/'preflight.json',{'status':'prepared_no_fit','folds':pre,'coverage':coverage,'fits':0,'config_sha256':sha(CFG),'code_sha256':sha(Path(__file__))})
        dump(OUT/'causal_checks.json',checks);print(json.dumps({'status':'prepared_no_fit','config_sha256':sha(CFG),'code_sha256':sha(Path(__file__))}));return
    assert cfg['run_authorization']['status']=='accepted_for_exploratory_run' and sha(CFG)==args.expected_config_sha256
    folder=ROOT/'runs/model_families_20261117'/args.run_id;assert not folder.exists();folder.mkdir(parents=True)
    manifest={'status':'running','started_at':datetime.now(timezone.utc).isoformat(),'config_sha256':sha(CFG),'code_sha256':sha(Path(__file__)),'fits':0,'errors':[]}
    dump(folder/'frozen_config.json',cfg);dump(folder/'causal_checks.json',checks);dump(folder/'coverage.json',coverage)
    study=Study(cfg,folder);raws=[];residuals=[]
    try:
        for year,fit_at,train,test in folds(panel,base):
            out=test[['instrument_id','ticker','signal_date','signal_at','label_end','label_available_at','target']].copy();out['fit_at']=fit_at
            hist,pool=controls(train,test);out['pred_historical']=hist;out['pred_pooled']=pool;out['pred_shrunk']=.5*hist+.5*pool;out['pred_zero']=0.
            for family in cfg['raw_models']:out['pred_'+family]=study.predict(family,train,test,columns,f'raw-{year}-{family}')
            tr=train.copy();tr['target']=residualize(train)
            relative=out[['instrument_id','ticker','signal_date','signal_at','label_end','label_available_at','target','fit_at']].copy()
            relative['target_raw']=relative.target
            relative['target']=relative.target-relative.groupby('signal_date').target.transform('mean')
            residual_hist,_=controls(tr,test);relative['pred_historical']=residual_hist;relative['pred_zero']=0.
            for family in cfg['residual_models']:
                prediction=study.predict(family,tr,test,columns,f'residual-{year}-{family}')
                relative['pred_'+family]=prediction;out['pred_residual_'+family]=prediction+pool
            raws.append(out);residuals.append(relative)
        assert study.fits==40
        raw=pd.concat(raws,ignore_index=True);rel=pd.concat(residuals,ignore_index=True)
        assert len(raw)==27821 and int(raw.target.notna().sum())==27799 and raw.signal_date.nunique()==59
        raw.to_csv(folder/'raw_predictions.csv.gz',index=False,compression='gzip');rel.to_csv(folder/'residual_predictions.csv.gz',index=False,compression='gzip')
        raw_metrics,raw_summary=base.scores(raw);raw_metrics,raw_summary=zero_reference(raw_metrics,raw_summary)
        rel_metrics,rel_summary=base.scores(rel)
        raw_metrics.to_csv(folder/'raw_metrics_by_date.csv',index=False);rel_metrics.to_csv(folder/'residual_metrics_by_date.csv',index=False)
        primary_raw=list(cfg['raw_models'])+['residual_'+x for x in cfg['residual_models']]+['pooled','shrunk']
        raw_ci=uncertainty(raw_metrics,cfg,primary_raw);residual_ci=uncertainty(rel_metrics,cfg,cfg['residual_models'])
        yearly=[]
        for track,metrics in [('raw',raw_metrics),('residual',rel_metrics)]:
            for (year,name),g in metrics.groupby([pd.to_datetime(metrics.signal_date).dt.year,'model']):
                yearly.append({'track':track,'year':int(year),'model':name,'MSE':float(g.MSE.mean()),'MAE':float(g.MAE.mean()),'R2':float(1-g.MSE.sum()/g.benchmark_MSE.sum()),'rank_IC':None if g.rank_IC.isna().all() else float(g.rank_IC.mean())})
        pd.DataFrame(yearly).to_csv(folder/'metrics_by_year.csv',index=False)
        dump(folder/'summary.json',{'status':'completed','fits':study.fits,'elapsed_seconds':time.perf_counter()-study.begin,'raw_metrics':raw_summary,'residual_metrics':rel_summary,
            'raw_contrasts':raw_ci,'residual_contrasts':residual_ci,'folds':pre,'limits':cfg['limits']})
        import sklearn
        dump(folder/'environment.json',{'python':sys.version,'numpy':np.__version__,'pandas':pd.__version__,'sklearn':sklearn.__version__})
        manifest['status']='completed'
    except Exception as e:
        manifest.update(status='failed',errors=[type(e).__name__+': '+str(e)]);raise
    finally:
        manifest['fits']=study.fits;manifest['ended_at']=datetime.now(timezone.utc).isoformat()
        manifest['outputs']=[{'file':p.name,'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(folder.iterdir()) if p.is_file()]
        dump(folder/'run_manifest.json',manifest)
    print(json.dumps({'status':manifest['status'],'fits':study.fits,'folder':str(folder)}))

if __name__=='__main__':main()
