"""Readable cross-run raw-target diagnostics on exactly the same saved rows."""
from pathlib import Path
import json,hashlib
import numpy as np
import pandas as pd
from scipy.stats import spearmanr

ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    a=ROOT/'runs/model_families_20261117/run02/raw_predictions.csv.gz'
    b=ROOT/'runs/missingness_20261117/run02/predictions.csv.gz'
    raw=pd.read_csv(a,parse_dates=['signal_date']);mask=pd.read_csv(b,parse_dates=['signal_date'])
    assert raw[['instrument_id','signal_date']].equals(mask[['instrument_id','signal_date']])
    np.testing.assert_allclose(raw.target,mask.target,rtol=0,atol=1e-12,equal_nan=True)
    methods={}
    for column in raw:
        if column.startswith('pred_'):
            family=column[5:]
            name=family+'_all9' if family in ['ridge','elastic_net','huber','extra_trees','hgb','mlp'] else family
            methods[name]=('main40',raw[column].to_numpy())
    for column in ['pred_ridge_market','pred_hgb_market','pred_ridge_new5','pred_hgb_new5','pred_ridge_mask','pred_hgb_mask']:
        methods[column[5:]]= ('availability10_or_frozen_reference',mask[column].to_numpy())
    rows=[]
    for name,(origin,prediction) in methods.items():
        frame=raw[['signal_date','target','pred_historical','pred_zero']].copy();frame['forecast']=prediction
        metrics=[]
        for day,g in frame.groupby('signal_date',sort=True):
            g=g[np.isfinite(g.target)]
            error=g.forecast.to_numpy()-g.target.to_numpy()
            mse=float(np.mean(error**2));mean_error=float(np.mean(error));centered=float(np.var(error))
            ic=None if np.ptp(g.forecast)==0 else float(spearmanr(g.forecast,g.target).statistic)
            metrics.append({'MSE':mse,'MAE':float(np.mean(np.abs(error))),'bias':mean_error,'IC':ic,
                            'historical_MSE':float(np.mean((g.pred_historical-g.target)**2)),
                            'zero_MSE':float(np.mean(g.target**2)),
                            'common_error_squared':mean_error**2,'centered_error_variance':centered})
        d=pd.DataFrame(metrics)
        rows.append({'method':name,'origin':origin,'known_labels':int(raw.target.notna().sum()),'dates':len(d),
                     'MSE':d.MSE.mean(),'MAE':d.MAE.mean(),'bias':d.bias.mean(),
                     'R2_vs_asset_historical':1-d.MSE.sum()/d.historical_MSE.sum(),
                     'R2_vs_zero_raw':1-d.MSE.sum()/d.zero_MSE.sum(),
                     'mean_rank_IC':d.IC.mean(),
                     'common_error_squared':d.common_error_squared.mean(),
                     'centered_error_variance':d.centered_error_variance.mean(),
                     'common_fraction_of_MSE':d.common_error_squared.mean()/d.MSE.mean()})
    table=pd.DataFrame(rows).sort_values('MSE',kind='stable')
    table.to_csv(OUT/'fair_raw_comparison.csv',index=False)
    lookup=table.set_index('method')
    fraction=lambda model:float(lookup.loc[model,'common_fraction_of_MSE'])
    old=pd.read_csv(ROOT/'runs/missingness_20261117/run02/error_decomposition_summary.csv').set_index('model')
    np.testing.assert_allclose(lookup.loc['historical','MSE'],old.loc['historical','MSE'],rtol=0,atol=1e-14)
    summary={'common_support':{'emitted':len(raw),'known_labels':int(raw.target.notna().sum()),'dates':59},
             'historical_common_fraction':fraction('historical'),
             'ridge_all9_common_fraction':fraction('ridge_all9'),
             'mask_vs_values':{'ridge_mask_MSE':float(lookup.loc['ridge_mask','MSE']),
                               'ridge_values_and_mask_MSE':float(lookup.loc['ridge_new5','MSE']),
                               'hgb_mask_MSE':float(lookup.loc['hgb_mask','MSE']),
                               'hgb_values_and_mask_MSE':float(lookup.loc['hgb_new5','MSE'])},
             'inputs':{a.relative_to(ROOT).as_posix():sha(a),b.relative_to(ROOT).as_posix():sha(b)},
             'limit':'Pure descriptive reuse of common raw target and stored forecasts. The sorted point estimates are not a new model selection or portfolio test.'}
    (OUT/'fair_comparison_summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n',encoding='utf8')
    print(json.dumps(summary))


if __name__=='__main__':main()
