"""Evaluate prespecified level, selection and probability forecasts on common v1 keys."""
import argparse
from pathlib import Path
import traceback

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from shared import KEYS, ROOT, check_freeze, context, dump, finish, key_hash, sha, start

LEVEL = ['level_zero','level_mean60','level_ewma12','level_ridge']
SHRINK = ['sh_full','sh_half','sh_n24']
RULES = ['rev_rule','cfo_rule','blend_rule']
RESIDUAL = ['res_ridge_rev','res_ridge_cfo','res_ridge_both']
PROBS = ['prob_hist','prob_risk','prob_signals']
EXPECT = ['exp_hist','exp_risk','exp_signals']
RAW = ['historical',*LEVEL,*[f'mean_plus_{x}' for x in SHRINK+RESIDUAL],*EXPECT]
PREDICTORS = {'level':LEVEL+SHRINK+['historical'],'selection':RULES+RESIDUAL,'probability':PROBS+EXPECT}


def evaluation_grid(ctx, paths):
    boundaries=ctx.config['calendar']
    year=ctx.panel.signal_date.str[:4].astype(int)
    grid=ctx.panel.loc[year.between(boundaries['start'],boundaries['end']),
                       KEYS+['y','label_observed','cfo_observed']].copy()
    expected=key_hash(grid)
    sources={}
    for lane,path in paths.items():
        forecast=pd.read_parquet(path)
        columns=PREDICTORS[lane]
        if len(forecast)!=len(grid) or forecast.duplicated(KEYS).any() or key_hash(forecast)!=expected:
            raise ValueError(f'Forecast keys differ: {lane}')
        if not np.isfinite(forecast[columns].to_numpy(dtype=float)).all():
            raise ValueError(f'Non-finite forecasts: {lane}')
        grid=grid.merge(forecast[KEYS+columns],on=KEYS,validate='one_to_one')
        sources[lane]={'path':path.resolve().relative_to(ROOT).as_posix(),'sha256':sha(path)}
    for name in SHRINK+RESIDUAL:
        grid[f'mean_plus_{name}']=grid.level_mean60+grid[name]
    return grid,sources


def ranks(values,target):
    if len(values)<2 or values.nunique()<2 or target.nunique()<2:
        return np.nan
    return float(values.rank().corr(target.rank()))


def selection_metrics(scored, observed, model):
    # Choose the constituents using the full signal list and deterministic ties.
    n=len(scored)//5
    ordered=scored.sort_values([model,'security_id','source_symbol'],ascending=[False,True,True])
    top,bottom=ordered.iloc[:n],ordered.iloc[-n:]
    missing=int(top.y.isna().sum()+bottom.y.isna().sum())
    return {'rank_ic':ranks(observed[model],observed.y),
            'spread':float(top.y.mean()-bottom.y.mean()) if n and not missing else np.nan,
            'quintile_missing':missing,'quintile_size':n}


def score_months(grid, threshold):
    rows=[]
    for date, month in grid.groupby('signal_date',sort=True):
        observed=month.loc[month.label_observed]
        if observed.empty:
            continue
        level=observed.y.mean()
        centered=observed.y-level
        event=(observed.y<=threshold).to_numpy(dtype=float)

        def add(track,model,known=None,**metrics):
            rows.append({'date':date,'track':track,'model':model,'known':len(observed) if known is None else known,**metrics})

        for name in LEVEL:
            if month[name].nunique()!=1:
                raise ValueError(f'Level forecast differs across stocks for {date} {name}')
            error=float(month[name].iloc[0]-level)
            add('level',name,mse=error**2,mae=abs(error),bias=error,actual=level,forecast=float(month[name].iloc[0]))
        for name in RAW:
            error=observed[name]-observed.y
            add('raw',name,mse=float((error**2).mean()),mae=float(error.abs().mean()),bias=float(error.mean()))
        add('selection','zero',mse=float((centered**2).mean()))
        for name in ['historical',*SHRINK,*RULES,*RESIDUAL]:
            values=selection_metrics(month,observed,name)
            if name not in RULES:
                error=observed[name]-observed[name].mean()-centered
                values['mse']=float((error**2).mean())
            add('selection',name,**values)
        cfo_month=month.loc[month.cfo_observed]
        cfo_observed=cfo_month.loc[cfo_month.label_observed]
        for name in ['historical',*SHRINK,*RULES,*RESIDUAL]:
            values=selection_metrics(cfo_month,cfo_observed,name)
            add('cfo_selection',name,known=len(cfo_observed),**values)
        for name in PROBS:
            probability=observed[name].to_numpy()
            if np.any((probability<0)|(probability>1)):
                raise ValueError('Probability outside [0,1]')
            clipped=np.clip(probability,1e-12,1-1e-12)
            add('probability',name,brier=float(np.mean((probability-event)**2)),
                logloss=float(-np.mean(event*np.log(clipped)+(1-event)*np.log1p(-clipped))),
                auc=float(roc_auc_score(event,probability)) if np.unique(event).size==2 else np.nan,
                observed_rate=float(event.mean()),forecast=float(probability.mean()))
    return pd.DataFrame(rows)


MAPPED = {'level_mse':('level','mse'),'centered_mse':('selection','mse'),
          'rank_ic':('selection','rank_ic'),'cfo_rank_ic':('cfo_selection','rank_ic'),
          'brier':('probability','brier')}


def contrasts(monthly, cfg):
    eval_spec=cfg['evaluation']
    variants=eval_spec['primary']
    bootstrap=eval_spec['bootstrap']
    dates=sorted(monthly.date.unique())
    rng=np.random.default_rng(bootstrap['seed'])
    block=bootstrap['block_months']
    n=len(dates)
    starts=rng.integers(n,size=(bootstrap['reps'],(n+block-1)//block))
    resample=((starts[:,:,None]+np.arange(block))%n).reshape(len(starts),-1)[:,:n]
    alpha=1-bootstrap['interval']
    output=[]
    for metric,name,reference in variants:
        track,column=MAPPED[metric]
        frame=monthly.loc[monthly.track.eq(track)].pivot(index='date',columns='model',values=column).reindex(dates)
        if reference=='zero' and column=='rank_ic':
            effect=frame[name]
        elif column=='rank_ic':
            effect=frame[name]-frame[reference]
        else:
            effect=frame[reference]-frame[name]
        samples=np.nanmean(effect.to_numpy()[resample],axis=1)
        samples=samples[np.isfinite(samples)]
        lo,hi=np.quantile(samples,[alpha/2,1-alpha/2])
        lower,upper=np.quantile(samples,[alpha/len(variants)/2,1-alpha/len(variants)/2])
        output.append({'metric':metric,'candidate':name,'control':reference,'months':effect.count(),
                       'effect_improvement':effect.mean(),'ci95_low':lo,'ci95_high':hi,
                       'family_ci95_low':lower,'family_ci95_high':upper})
    return pd.DataFrame(output)


def calibration(grid,threshold):
    observed=grid.loc[grid.label_observed].copy()
    weights=1/observed.groupby('signal_date').signal_date.transform('size')
    event=observed.y.le(threshold).astype(float)
    rows=[]
    for name in PROBS:
        bin_id=np.minimum((observed[name]*10).astype(int),9)
        for b in range(10):
            mask=bin_id.eq(b)
            w=weights[mask]
            if not mask.any():
                continue
            rows.append({'model':name,'bin_low':b/10,'bin_high':(b+1)/10,'rows':int(mask.sum()),
                         'months':int(observed.loc[mask,'signal_date'].nunique()),
                         'date_weight':float(w.sum()),'mean_probability':float(np.average(observed.loc[mask,name],weights=w)),
                         'observed_rate':float(np.average(event[mask],weights=w))})
    return pd.DataFrame(rows)


def summarize(monthly):
    fields=['mse','mae','bias','rank_ic','spread','brier','logloss','auc','observed_rate','forecast']
    stats=monthly.groupby(['track','model'])[fields].mean()
    stats['scored_months']=monthly.groupby(['track','model']).date.nunique()
    stats['rank_months']=monthly.groupby(['track','model']).rank_ic.count()
    stats['spread_months']=monthly.groupby(['track','model']).spread.count()
    stats['mean_known_rows']=monthly.groupby(['track','model']).known.mean()
    raw=stats.loc['raw','mse']
    for control in ['historical','level_mean60']:
        stats.loc[('raw',slice(None)),f'r2_vs_{control}']=(1-raw/raw[control]).to_numpy()
    return stats.reset_index()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for lane in PREDICTORS:
        parser.add_argument('--'+lane,type=Path,required=True)
    args=parser.parse_args()
    ctx=context()
    check_freeze(ctx)
    out=start(ctx,'evaluation')
    try:
        grid, sources=evaluation_grid(ctx,vars(args))
        cutoff=ctx.config['probability']['threshold']
        monthly=score_months(grid,cutoff)
        total=summarize(monthly)
        subperiods=[]
        for label, window in [('2014-2017',monthly.date.lt('2018')),('2018-2021',monthly.date.ge('2018'))]:
            subperiods.append(summarize(monthly.loc[window]).assign(period=label))
        for name, frame in [('monthly',monthly),('summary',total),('subperiods',pd.concat(subperiods)),
                            ('contrasts',contrasts(monthly,ctx.config)),('calibration',calibration(grid,cutoff))]:
            frame.to_csv(out/f'{name}.csv',index=False)
        meta={'forecast_rows':len(grid),'forecast_months':int(grid.signal_date.nunique()),
              'label_rows':int(grid.label_observed.sum()),'cfo_label_rows':int((grid.cfo_observed & grid.label_observed).sum()),
              'label_months':int(grid.loc[grid.label_observed,'signal_date'].nunique()),
              'loss_event_rows':int((grid.label_observed & grid.y.le(cutoff)).sum()),
              'forecast_key_sha256':key_hash(grid),'sources':sources}
        dump(out/'coverage.json',meta)
        finish(out,{'status':'complete','fits':0,'coverage':meta})
        print(out)
        print(total[['track','model','mse','rank_ic','brier','auc','r2_vs_historical','r2_vs_level_mean60']].to_string(index=False))
    except BaseException:
        finish(out,{'status':'failed','fits':0,'errors':[traceback.format_exc()]})
        raise

if __name__=='__main__':
    main()
