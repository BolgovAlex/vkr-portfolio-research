"""Registered missingness-only ablation and descriptive error decomposition."""
from pathlib import Path
import json,hashlib,importlib.util,argparse,time
from datetime import datetime,timezone
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/missingness_20261117'
CONFIG=OUT/'protocol.json'
REF=ROOT/'.research_work/iterations/fund_models_20261117/study.py'
spec=importlib.util.spec_from_file_location('previous_study',REF);previous=importlib.util.module_from_spec(spec);spec.loader.exec_module(previous)
base=previous.base


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,d):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')


def prepare_config():
    assert not CONFIG.exists()
    refconfig=ROOT/'research/iterations/fund_models_20261117/protocol.json'
    pred=ROOT/'runs/fund_models_20261117/run01/predictions.csv.gz'
    cfg={'id':'missingness-ablation-20261117-r1','status':'draft_before_fit','fixed_models':{'ridge_alpha':10000,'hgb_leaves':7},
         'reference_config':refconfig.relative_to(ROOT).as_posix(),'reference_config_sha256':sha(refconfig),'reference_code_sha256':sha(REF),
         'prior_predictions':pred.relative_to(ROOT).as_posix(),'prior_predictions_sha256':sha(pred),
         'objective':'Separate predictive information of five feature availability indicators from values+indicators on identical market support.',
         'fit_budget':10,'seed':20261117,'models':'2 fixed families*5 annual fits, no parameter search',
         'data_period':'Same2007-2021input,2017-2021Novdevelopmentreuse; no2022+ outcomes',
         'masks':'Known at own signal after original filed/availability/freshness gate; no future presence or row filtering',
         'comparison':'market vs market+five missing flags vs previously frozen market+five values/indicators; same emitted rows and common known labels',
         'decomposition':'Descriptive equal-date MSE=mean-error-squared + within-date error variance; no extra fits or selection.',
         'risk_proxy':'Within-date Spearman of trailing daily volatility63 and absolute next-month return, descriptive proxy, not realized volatility forecast.'}
    dump(CONFIG,cfg)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--mode',choices=['init','prepare','run'],required=True);parser.add_argument('--expected-sha');parser.add_argument('--run-id',default='run01');args=parser.parse_args()
    if args.mode=='init':prepare_config();print('Initialized before fitting');return
    cfg=json.loads(CONFIG.read_text(encoding='utf8'))
    assert sha(REF)==cfg['reference_code_sha256']
    refpath=ROOT/cfg['reference_config'];assert sha(refpath)==cfg['reference_config_sha256']
    rcfg=json.loads(refpath.read_text(encoding='utf8'))
    base.model_imports()
    panel,coverage=previous.load_panel(rcfg)
    cols=['new_'+c for c in rcfg['expanded_feature_names']]
    masks=['missing_'+c for c in cols]
    for c,m in zip(cols,masks):panel[m]=panel[c].isna().astype(float)
    assert panel[masks].isin([0.,1.]).all().all()
    rcfg['budget']['max_total_estimator_fits']=10;rcfg['budget']['max_wall_seconds']=900
    if args.mode=='prepare':
        probe=base.Study(rcfg,OUT)
        pred,annual=probe.annual(panel,[2017,2021],[],rcfg['split']['last_scored_signal_month'],rcfg['market_features'],'market_masks_preflight')
        dump(OUT/'preflight.json',{'status':'passed','fits':0,'forecast_rows':len(pred),'known_labels':int(pred.target.notna().sum()),'dates':int(pred.signal_date.nunique()),'configuration_sha256':sha(CONFIG),'code_sha256':sha(Path(__file__)),'annual':annual})
        print('Prepared, no model fit');return
    assert cfg['status']=='accepted_before_fit' and sha(CONFIG)==args.expected_sha
    assert args.run_id and all(c.isalnum() or c in '_-' for c in args.run_id)
    folder=ROOT/'runs/missingness_20261117'/args.run_id;assert not folder.exists();folder.mkdir(parents=True)
    dump(folder/'frozen_config.json',cfg)
    manifest={'status':'running','started_at':datetime.now(timezone.utc).isoformat(),'configuration_sha256':sha(CONFIG),'code_sha256':sha(Path(__file__)),'errors':[]}
    study=base.Study(rcfg,folder)
    try:
        features=rcfg['market_features']+masks
        pred,annual=study.annual(panel,[2017,2021],[('ridge_mask','ridge',10000.,features),('hgb_mask','hgb',7,features)],rcfg['split']['last_scored_signal_month'],rcfg['market_features'],'market_masks')
        assert study.fits==10
        oldpath=ROOT/cfg['prior_predictions'];assert sha(oldpath)==cfg['prior_predictions_sha256']
        old=pd.read_csv(oldpath,parse_dates=['signal_date'])
        assert sha(oldpath)==cfg['prior_predictions_sha256']
        old['signal_date']=pd.to_datetime(old.signal_date)
        assert pred[['instrument_id','signal_date']].equals(old[['instrument_id','signal_date']])
        assert np.allclose(pred.pred_historical,old.pred_historical,rtol=0,atol=1e-12)
        assert np.allclose(pred.target,old.target,equal_nan=True,rtol=0,atol=1e-12)
        for col in ['pred_ridge_market','pred_hgb_market','pred_ridge_new5','pred_hgb_new5']:pred[col]=old[col].to_numpy()
        pred.to_csv(folder/'predictions.csv.gz',index=False,compression='gzip')
        metrics,summary=base.scores(pred);metrics.to_csv(folder/'metrics_by_date.csv',index=False)
        decomposition=[]
        for day,g in pred.groupby('signal_date',sort=True):
            g=g[np.isfinite(g.target)]
            for model in [c for c in g if c.startswith('pred_')]:
                error=g[model].to_numpy()-g.target.to_numpy()
                total=float((error**2).mean());common=float(error.mean()**2);cross=float(((error-error.mean())**2).mean())
                assert np.isclose(total,common+cross,atol=1e-14)
                decomposition.append({'signal_date':str(day.date()),'model':model[5:],'MSE':total,'common_error_squared':common,'cross_section_error_variance':cross})
        dec=pd.DataFrame(decomposition);dec.to_csv(folder/'error_decomposition_by_date.csv',index=False)
        dec.groupby('model')[['MSE','common_error_squared','cross_section_error_variance']].mean().to_csv(folder/'error_decomposition_summary.csv')
        proxy=[]
        keys=pred[['instrument_id','signal_date']]
        joined=keys.merge(panel[['instrument_id','signal_date','daily_volatility_63','target']],validate='one_to_one')
        for day,g in joined.groupby('signal_date'):
            g=g[np.isfinite(g.target)&np.isfinite(g.daily_volatility_63)]
            proxy.append({'signal_date':str(day.date()),'n':len(g),'spearman_past_vol_abs_next_return':float(g.daily_volatility_63.corr(g.target.abs(),method='spearman'))})
        pd.DataFrame(proxy).to_csv(folder/'volatility_proxy_by_date.csv',index=False)
        dump(folder/'summary.json',{'status':'completed','fits':study.fits,'metrics':summary,'annual':annual,'risk_proxy_mean_rank_correlation':float(pd.DataFrame(proxy).spearman_past_vol_abs_next_return.mean()),'limitations':['Retrospective2021cohort, provisional identities, developmentreuse.','Mask-only vs values+indicators is predictive ablation, no causal claim about missingness or issuer quality.','Absolute return is a risk proxy, not measured future realized volatility.','No portfolio/PITwinner or annualVaR claim.']})
        manifest['status']='completed'
    except Exception as exc:manifest['status']='failed';manifest['errors'].append(str(exc));raise
    finally:
        manifest['ended_at']=datetime.now(timezone.utc).isoformat();manifest['fits']=study.fits
        manifest['files']=[{'path':p.relative_to(ROOT).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(folder.iterdir()) if p.is_file()]
        dump(folder/'run_manifest.json',manifest)
    print(json.dumps({'status':manifest['status'],'fits':study.fits}))


if __name__=='__main__':main()
