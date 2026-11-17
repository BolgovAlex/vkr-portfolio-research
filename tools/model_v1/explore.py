"""Descriptive v1 checks after the frozen forecast comparison, without fitting."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from common import KEYS, load_context


def ic(prediction, actual):
    if prediction.nunique() < 2 or actual.nunique() < 2:
        return np.nan
    return prediction.rank().corr(actual.rank())


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--monthly',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args()
    ctx=load_context()
    path=args.output_dir
    path.mkdir(parents=True,exist_ok=False)
    panel=ctx.panel[ctx.panel.signal_date.str[:4].astype(int).between(2014,2021)]
    rows=[]
    for date, month in panel.groupby('signal_date'):
        for feature in ctx.predictors:
            cells=month.loc[month.label_observed & month[feature].notna()]
            rows.append({'date':date,'feature':feature,'signal_rows':len(month),
                'known_feature_rows':int(month[feature].notna().sum()),'joint_rows':len(cells),
                'rank_ic':ic(cells[feature],cells.y) if len(cells)>=20 else np.nan})
    per_month=pd.DataFrame(rows)
    per_month.to_csv(path/'feature_monthly.csv',index=False)
    overview=per_month.groupby('feature',sort=False).agg(
        ic_months=('rank_ic','count'),ic_mean=('rank_ic','mean'),ic_median=('rank_ic','median'),
        avg_joint_rows=('joint_rows','mean'))
    overview['coverage']=per_month.groupby('feature').apply(
        lambda group:group.known_feature_rows.sum()/group.signal_rows.sum(),include_groups=False)
    overview.to_csv(path/'feature_overview.csv')
    # Regime marker is visible at the signal: median 63-session trailing stock return.
    regime=panel.groupby('signal_date').momentum_63.median().rename('momentum_63_cross_section_median')
    monthly=pd.read_csv(args.monthly).join(regime,on='date',validate='many_to_one')
    monthly['regime']=np.where(monthly.momentum_63_cross_section_median<0,'negative_trailing','nonnegative_trailing')
    grouped=monthly.groupby(['regime','model']).agg(
        rank_ic=('rank_ic','mean'),rank_ic_months=('rank_ic','count'),mse=('mse','mean'),mse_months=('mse','count'))
    grouped.to_csv(path/'trailing_regimes.csv')
    monthly[['date','regime','momentum_63_cross_section_median']].drop_duplicates().to_csv(path/'regime_dates.csv',index=False)
    print(overview.to_string())
    print(grouped.loc[(slice(None),['historical','ridge_raw','rank_ridge','stack4','mlp_primary']),:].to_string())

if __name__=='__main__':
    main()
