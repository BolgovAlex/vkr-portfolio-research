"""Independent saved-prediction review. Does not import estimators or fit code."""
from pathlib import Path
import argparse,json,hashlib
import numpy as np
import pandas as pd
from scipy.stats import spearmanr

ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def read(name):return json.loads(name.read_text(encoding='utf8'))


def scores(pred):
    records=[]
    for day,g in pred.groupby('signal_date',sort=True):
        keep=np.isfinite(g.target.to_numpy());data=g.loc[keep]
        for col in [c for c in pred if c.startswith('pred_')]:
            y=data.target.to_numpy();x=data[col].to_numpy();b=data.pred_historical.to_numpy()
            ic=None if np.ptp(x)==0 or np.ptp(y)==0 else float(spearmanr(x,y).statistic)
            records.append({'signal_date':day,'model':col[5:],'n':len(data),'MSE':float(np.mean((x-y)**2)),
                'MAE':float(np.mean(np.abs(x-y))),'bias':float(np.mean(x-y)),
                'benchmark_MSE':float(np.mean((b-y)**2)),'rank_IC':ic,'unscored_rows':int((~keep).sum())})
    dates=pd.DataFrame(records);summary={}
    zero=dates[dates.model=='zero'].MSE.sum()
    for model,g in dates.groupby('model',sort=True):
        ic=g.rank_IC.dropna()
        summary[model]={'OOS_R2':float(1-g.MSE.sum()/g.benchmark_MSE.sum()),
            'OOS_R2_vs_zero':float(1-g.MSE.sum()/zero),'MSE':float(g.MSE.mean()),'MAE':float(g.MAE.mean()),
            'bias':float(g.bias.mean()),'mean_rank_IC':None if not len(ic) else float(ic.mean()),
            'median_rank_IC':None if not len(ic) else float(ic.median()),'rank_IC_IQR':None if not len(ic) else float(ic.quantile(.75)-ic.quantile(.25)),
            'rank_IC_dates':len(ic),'dates':len(g),'asset_months_scored':int(g.n.sum())}
    return dates,summary


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--main-run');parser.add_argument('--mask-run');parser.add_argument('--output',default='independent_run_review.json');args=parser.parse_args()
    checks=[];diffs=[];inputs={}
    def check(name,passed,detail=None):
        checks.append({'check':name,'passed':bool(passed),'detail':detail})
    def close(name,a,b):
        if a is None or b is None:check(name,a is None and b is None);return
        d=float(np.max(np.abs(np.asarray(a)-np.asarray(b))));diffs.append(d);check(name,d<1e-11,d)
    panel_path=ROOT/'research/first_research/runs/forecast_pilot_20261117_r2_01/prepared_panel.csv.gz'
    panel=pd.read_csv(panel_path)
    for c in ['signal_date','label_end','label_available_at','feature_available_at','signal_at']:
        panel[c]=pd.to_datetime(panel[c],utc=c!='signal_date')
    inputs[panel_path.relative_to(ROOT).as_posix()]=sha(panel_path)
    def review_frame(folder,filename,label):
        p=folder/filename;inputs[p.relative_to(ROOT).as_posix()]=sha(p)
        frame=pd.read_csv(p,parse_dates=['signal_date'])
        check(label+'unique keys',not frame.duplicated(['instrument_id','signal_date']).any())
        check(label+'emitted/scored/dates',len(frame)==27821 and frame.target.notna().sum()==27799 and frame.signal_date.nunique()==59)
        check(label+'no2022+',frame.signal_date.max()<pd.Timestamp('2022-01-01'))
        cols=[x for x in frame if x.startswith('pred_')]
        check(label+'finite all emitted forecasts',np.isfinite(frame[cols].to_numpy()).all())
        dates,summary=scores(frame)
        return frame,dates,summary
    if args.main_run:
        folder=ROOT/args.main_run;manifest=read(folder/'run_manifest.json');cfg=read(folder/'frozen_config.json');saved=read(folder/'summary.json')
        check('main completed40',manifest['status']=='completed' and manifest['fits']==40)
        check('main exact config',sha(folder/'frozen_config.json')==manifest['config_sha256'])
        raw,dm,sm=review_frame(folder,'raw_predictions.csv.gz','raw ')
        rel,dr,sr=review_frame(folder,'residual_predictions.csv.gz','relative ')
        check('raw-relative common keys',raw[['instrument_id','signal_date']].equals(rel[['instrument_id','signal_date']]))
        known=raw.target.notna();expected=raw.target-raw.groupby('signal_date').target.transform('mean')
        close('relative target arithmetic',rel.loc[known,'target'],expected.loc[known])
        close('relative target raw copy',rel.loc[known,'target_raw'],raw.loc[known,'target'])
        for label,frame,dates,summary,expected_summary,filename in [
            ('raw',raw,dm,sm,saved['raw_metrics'],'raw_metrics_by_date.csv'),
            ('relative',rel,dr,sr,saved['residual_metrics'],'residual_metrics_by_date.csv')]:
            d=pd.read_csv(folder/filename,parse_dates=['signal_date'])
            d=d.sort_values(['signal_date','model']).reset_index(drop=True);calc=dates.sort_values(['signal_date','model']).reset_index(drop=True)
            check(label+'date metric keys',d[['signal_date','model']].equals(calc[['signal_date','model']]))
            for c in ['MSE','MAE','bias','benchmark_MSE','rank_IC']:
                finite=np.isfinite(d[c]);check(label+c+'missing mask',np.array_equal(finite,np.isfinite(calc[c])))
                close(label+'date '+c,d.loc[finite,c],calc.loc[finite,c])
            for model,values in expected_summary.items():
                for metric,value in values.items():close(label+'summary '+model+' '+metric,summary[model][metric],value)
            ci=saved['raw_contrasts' if label=='raw' else 'residual_contrasts']
            base=dates[dates.model=='historical'].MSE.to_numpy()
            for row in ci:
                cand=dates[dates.model==row['model']].MSE.to_numpy();n=len(base);b=cfg['bootstrap']['block_months']
                starts=np.random.default_rng(cfg['bootstrap']['seed']).integers(0,n,size=(cfg['bootstrap']['resamples'],int(np.ceil(n/b))))
                ix=((starts[:,:,None]+np.arange(b))%n).reshape(len(starts),-1)[:,:n]
                values=1-cand[ix].mean(axis=1)/base[ix].mean(axis=1)
                close(label+'CI '+row['model'],row['CI95'],np.quantile(values,[.025,.975]))
                close(label+'gain '+row['model'],row['relative_MSE_reduction'],1-cand.mean()/base.mean())
        attempts=[json.loads(x) for x in (folder/'attempts.jsonl').read_text(encoding='utf8').splitlines()]
        check('forty completed attempts',len(attempts)==40 and all(x['status']=='completed' for x in attempts))
        for year,g in raw.groupby(raw.signal_date.dt.year):
            fit=pd.Timestamp(g.fit_at.iloc[0]);eligible=panel[(panel.signal_at<fit)&(panel.label_end<fit)&(panel.label_available_at<fit)&np.isfinite(panel.target)&(panel.feature_available_at<=panel.signal_at)&panel.market_features_complete].copy()
            counts=eligible.groupby('instrument_id').size();eligible=eligible[eligible.instrument_id.isin(counts[counts>=24].index)]
            hist=eligible.sort_values('signal_date').groupby('instrument_id').target.apply(lambda x:x.tail(60).mean())
            pooled=eligible.groupby('signal_date').target.mean().sort_index().tail(60).mean()
            close(str(year)+' historical',g.pred_historical,g.instrument_id.map(hist))
            close(str(year)+' pooled',g.pred_pooled,np.full(len(g),pooled))
            close(str(year)+' shrunk',g.pred_shrunk,.5*g.pred_historical+.5*pooled)
            residual=eligible.target-eligible.groupby('signal_date').target.transform('mean');tr=eligible.assign(target=residual)
            rh=tr.sort_values('signal_date').groupby('instrument_id').target.apply(lambda x:x.tail(60).mean())
            rr=rel.loc[g.index]
            close(str(year)+' residual historical',rr.pred_historical,rr.instrument_id.map(rh))
            for family in cfg['residual_models']:close(str(year)+' raw reconstruction '+family,g['pred_residual_'+family],rr['pred_'+family]+pooled)
            for attempt in [x for x in attempts if '-'+str(year)+'-' in x['attempt_id']]:
                check(attempt['attempt_id']+'label timing',pd.Timestamp(attempt['train_max_label_end'])<fit and pd.Timestamp(attempt['train_max_label_available'])<fit)
        dm.to_csv(OUT/'independent_main_raw_metrics.csv',index=False);dr.to_csv(OUT/'independent_main_relative_metrics.csv',index=False)
    if args.mask_run:
        folder=ROOT/args.mask_run;manifest=read(folder/'run_manifest.json');saved=read(folder/'summary.json')
        check('mask completed10',manifest['status']=='completed' and manifest['fits']==10)
        pred,dates,summary=review_frame(folder,'predictions.csv.gz','mask ')
        for model,values in saved['metrics'].items():
            for metric,value in values.items():close('mask summary '+model+' '+metric,summary[model][metric],value)
        dec=[]
        for day,g in pred.groupby('signal_date',sort=True):
            g=g[np.isfinite(g.target)]
            for c in [x for x in g if x.startswith('pred_')]:
                e=g[c].to_numpy()-g.target.to_numpy();total=np.mean(e**2);common=np.mean(e)**2;cross=np.var(e)
                close(str(day)+' identity '+c,total,common+cross)
                dec.append({'signal_date':day,'model':c[5:],'MSE':total,'common_error_squared':common,'cross_section_error_variance':cross})
        dec=pd.DataFrame(dec);d=pd.read_csv(folder/'error_decomposition_by_date.csv',parse_dates=['signal_date'])
        for c in ['MSE','common_error_squared','cross_section_error_variance']:close('decomposition '+c,d[c],dec[c])
        joined=pred[['instrument_id','signal_date']].merge(panel[['instrument_id','signal_date','daily_volatility_63','target']],validate='one_to_one')
        means=[]
        for day,g in joined.groupby('signal_date'):
            g=g[np.isfinite(g.target)&np.isfinite(g.daily_volatility_63)]
            means.append(float(spearmanr(g.daily_volatility_63,g.target.abs()).statistic))
        close('risk proxy mean',saved['risk_proxy_mean_rank_correlation'],float(np.mean(means)))
        dates.to_csv(OUT/'independent_mask_metrics.csv',index=False)
    result={'status':'passed' if all(x['passed'] for x in checks) else 'failed','checks':checks,'failed_checks':[x for x in checks if not x['passed']],
        'count':len(checks),'maximum_absolute_difference':max(diffs) if diffs else None,'inputs':inputs,'review_code_sha256':sha(Path(__file__)),
        'scope':'Independent recomputation, no model fits or authored scorer import; source truth/PIT/portfolio usefulness not certified'}
    (OUT/args.output).write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({'status':result['status'],'checks':len(checks),'failures':len(result['failed_checks']),'maximum_difference':result['maximum_absolute_difference']}))
    raise SystemExit(bool(result['failed_checks']))


if __name__=='__main__':main()
