"""Score saved forecasts on common dates and rows, using the frozen contrasts."""
import argparse
from pathlib import Path
import traceback

import numpy as np
import pandas as pd

from common import KEYS, check_freeze, dump, finish_run, key_hash, load_context, sha, start_run

SERIES = {
    'base': ['historical','momentum','ridge_raw','ridge_market','hgb_raw'],
    'ranking': ['rank_ridge','rank_hgb'],
    'neural': ['mlp_primary','mlp_adam'],
    'stacking': ['mean3','stack3','mean4','stack4'],
}
ORDER_ONLY = {'momentum','rank_ridge','rank_hgb'}


def series_and_outcomes(ctx, paths):
    years = ctx.config['calendar']
    grid = ctx.panel.loc[ctx.panel.signal_date.str[:4].astype(int).between(years['eval_start'],years['end']),
                         KEYS + ['y','label_observed','label_end_date','label_available_at_utc']].copy()
    expected_keys = key_hash(grid)
    inputs = {}
    for lane, path in paths.items():
        result = pd.read_parquet(path)
        sub = result[result.signal_date.str[:4].astype(int).between(years['eval_start'],years['end'])]
        if sub.duplicated(KEYS).any() or key_hash(sub) != expected_keys:
            raise ValueError(f'Forecast keys do not match frozen common grid: {lane}')
        columns = SERIES[lane]
        if not np.isfinite(sub[columns].to_numpy()).all():
            raise ValueError(f'Nonfinite predictions: {lane}')
        grid = grid.merge(sub[KEYS+columns],on=KEYS,validate='one_to_one')
        inputs[lane] = {'path':str(path.resolve().relative_to(Path(__file__).resolve().parents[2])), 'sha256':sha(path)}
    return grid,inputs


def monthly_metrics(grid):
    outcomes = []
    for date, section in grid.groupby('signal_date',sort=True):
        observed = section[section.label_observed]
        for model in sum(SERIES.values(),[]):
            row={'date':date,'model':model,'prediction_rows':len(section),'known_rows':len(observed)}
            row.update(rank_ic=np.nan,mse=np.nan,mae=np.nan,bias=np.nan,pearson=np.nan,
                       quintile_spread=np.nan,quintile_missing=0,quintile_size=0)
            if len(observed) > 1:
                y, prediction = observed.y, observed[model]
                if y.nunique()>1 and prediction.nunique()>1:
                    row['rank_ic']=float(y.rank().corr(prediction.rank()))
                    row['pearson']=float(y.corr(prediction))
                if model not in ORDER_ONLY:
                    error = prediction-y
                    row.update(mse=float((error**2).mean()),mae=float(error.abs().mean()),bias=float(error.mean()))
            count = len(section)//5
            ranked = section.sort_values([model,'security_id','source_symbol'],ascending=[False,True,True])
            top,bottom = ranked.iloc[:count], ranked.iloc[-count:]
            missing = int(top.y.isna().sum()+bottom.y.isna().sum())
            row.update(quintile_size=count,quintile_missing=missing)
            if count and not missing:
                row['quintile_spread']=float(top.y.mean()-bottom.y.mean())
            outcomes.append(row)
    return pd.DataFrame(outcomes)


def aggregates(monthly, grid):
    baseline = monthly[monthly.model.eq('historical')].mse.mean()
    rows=[]
    for model, cols in monthly.groupby('model',sort=False):
        row={'model':model,'rank_ic_months':int(cols.rank_ic.notna().sum()),
             'ic_positive_share':float(cols.rank_ic.dropna().gt(0).mean()),'spread_months':int(cols.quintile_spread.notna().sum()),
             'spread_months_missing_among_observed':int((cols.known_rows.gt(0)&cols.quintile_missing.gt(0)).sum())}
        row.update({name:float(cols[name].mean()) for name in ['rank_ic','mse','mae','bias','pearson','quintile_spread']})
        row['r2_vs_historical']=1.0-row['mse']/baseline
        if model not in ORDER_ONLY:
            data=grid[grid.label_observed]
            weights=1/data.groupby('signal_date').signal_date.transform('size').to_numpy()
            x,y=data[model].to_numpy(),data.y.to_numpy()
            x0,y0=np.average(x,weights=weights),np.average(y,weights=weights)
            var=np.average((x-x0)**2,weights=weights)
            slope=np.average((x-x0)*(y-y0),weights=weights)/var if var>0 else np.nan
            row['calibration_slope']=float(slope)
            row['calibration_intercept']=float(y0-slope*x0)
        rows.append(row)
    return pd.DataFrame(rows)


def contrasts(monthly, config):
    settings=config['evaluation']['bootstrap']
    variants=config['evaluation']['primary_contrasts']
    additional=[('mse',name,control) for name in ['stack3','stack4'] for control in ['historical','ridge_raw','hgb_raw','mlp_primary'] if name!='stack3' or control!='mlp_primary']
    additional += [('mse','ridge_raw','ridge_market'),('rank_ic','rank_ridge','momentum'),('rank_ic','rank_hgb','momentum'),
                   ('rank_ic','ridge_raw','ridge_market')]
    dates=sorted(monthly.loc[monthly.known_rows.gt(0),'date'].unique())
    size=len(dates)
    block=settings['block_months']
    rng=np.random.default_rng(settings['seed'])
    starts=rng.integers(size,size=(settings['reps'],(size+block-1)//block))
    index=((starts[:,:,None]+np.arange(block))%size).reshape(settings['reps'],-1)[:,:size]
    rows=[]
    for i,(metric,candidate,control) in enumerate(variants+additional):
        table=monthly.pivot(index='date',columns='model',values=metric).reindex(dates)
        delta=(table[candidate]-table[control]).to_numpy()
        if metric=='mse':
            delta=-delta
        bootstrap=np.nanmean(delta[index],axis=1)
        bootstrap=bootstrap[np.isfinite(bootstrap)]
        alpha=1-settings['interval']
        lower,upper=np.quantile(bootstrap,[alpha/2,1-alpha/2])
        adjusted_low,adjusted_high=np.quantile(bootstrap,[alpha/(2*len(variants)),1-alpha/(2*len(variants))])
        primary=i<len(variants)
        rows.append({'metric':metric,'candidate':candidate,'control':control,'primary':primary,
                     'months':int(np.isfinite(delta).sum()),'effect_candidate_improvement':np.nanmean(delta),
                     'ci95_low':lower,'ci95_high':upper,'family_ci95_low':adjusted_low if primary else np.nan,
                     'family_ci95_high':adjusted_high if primary else np.nan})
    return pd.DataFrame(rows)


def main():
    parser=argparse.ArgumentParser()
    for name in SERIES:
        parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args()
    ctx=load_context()
    check_freeze(ctx)
    out=start_run(ctx,'evaluation')
    try:
        grid,inputs=series_and_outcomes(ctx,vars(args))
        month=monthly_metrics(grid)
        overall=aggregates(month,grid)
        year=(month.assign(year=month.date.str[:4])
              .groupby(['year','model'],sort=True)[['rank_ic','mse','mae','quintile_spread']].mean().reset_index())
        for name, frame in [('monthly',month),('metrics',overall),('yearly',year),('contrasts',contrasts(month,ctx.config))]:
            frame.to_csv(out/f'{name}.csv',index=False)
        dump(out/'comparison.json',{'prediction_inputs':inputs,'score_rows':len(grid),
            'label_rows':int(grid.label_observed.sum()),'label_months':int(grid[grid.label_observed].signal_date.nunique()),
            'prediction_months':int(grid.signal_date.nunique()),'common_key_sha256':key_hash(grid),
            'first_signal':grid.signal_date.min(),'last_signal':grid.signal_date.max(),
            'missing_labels_by_date':grid[~grid.label_observed].groupby('signal_date').size().to_dict()})
        finish_run(out,ctx,{'status':'complete','fits':0,'forecast_inputs':inputs})
        print(overall[['model','rank_ic','mse','r2_vs_historical','quintile_spread']].to_string(index=False))
    except BaseException:
        finish_run(out,ctx,{'status':'failed','fits':0,'errors':[traceback.format_exc()]})
        raise

if __name__=='__main__':
    main()
