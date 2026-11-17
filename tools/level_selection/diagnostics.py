"""Descriptive follow-up after the fixed S05 comparisons."""
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from shared import KEYS, RUNS, context, dump, finish, start


def main():
    ctx=context()
    out=start(ctx,'diagnostics')
    probability=pd.read_parquet(RUNS/'probability/run01/predictions.parquet')
    frame=probability.merge(ctx.panel[KEYS+['y','label_observed','volatility_63_annualized']],
                            on=KEYS,validate='one_to_one')
    threshold=ctx.config['probability']['threshold']
    rows=[]
    for date, month in frame.loc[frame.label_observed].groupby('signal_date'):
        event=month.y.le(threshold)
        if event.nunique()<2:
            continue
        rows.append({'date':date,'volatility_auc':roc_auc_score(event,month.volatility_63_annualized),
                     'logistic_auc':roc_auc_score(event,month.prob_risk)})
    volatility=pd.DataFrame(rows)
    volatility['delta']=volatility.logistic_auc-volatility.volatility_auc
    volatility.to_csv(out/'volatility_auc.csv',index=False)

    raw=pd.read_csv(RUNS/'evaluation/run01/monthly.csv')
    dates=sorted(raw.date.unique())
    n=len(dates)
    spec=ctx.config['evaluation']['bootstrap']
    block=spec['block_months']
    rng=np.random.default_rng(spec['seed'])
    starts=rng.integers(n,size=(spec['reps'],(n+block-1)//block))
    indexes=((starts[:,:,None]+np.arange(block))%n).reshape(len(starts),-1)[:,:n]
    extras=[]
    for track in ['selection','cfo_selection']:
        table=raw.loc[raw.track.eq(track)].pivot(index='date',columns='model',values='rank_ic').reindex(dates)
        for reference in ['rev_rule','historical']:
            delta=(table.blend_rule-table[reference]).to_numpy()
            lo,hi=np.quantile(np.nanmean(delta[indexes],axis=1),[.025,.975])
            extras.append({'track':track,'candidate':'blend_rule','control':reference,
                           'months':int(np.isfinite(delta).sum()),'mean_delta_ic':np.nanmean(delta),
                           'ci95_low_descriptive':lo,'ci95_high_descriptive':hi})
    pd.DataFrame(extras).to_csv(out/'blend_pairwise.csv',index=False)
    values={'status':'complete','fits':0,'stage':'descriptive_after_main_comparison',
            'auc_dates':len(volatility),'volatility_auc_mean':volatility.volatility_auc.mean(),
            'risk_logistic_auc_mean':volatility.logistic_auc.mean(),
            'max_abs_auc_delta':volatility.delta.abs().max()}
    dump(out/'summary.json',values)
    finish(out,values)
    print(values)
    print(pd.DataFrame(extras).to_string(index=False))

if __name__=='__main__':
    main()
