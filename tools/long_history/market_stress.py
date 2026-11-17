"""Observed SPY stress episodes on verified long-window reference dates."""
import json
from pathlib import Path
import pandas as pd

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'research/long_history'
STRESS=[
    ('dot_com','2000-01-01','2002-12-31'),
    ('global_financial_crisis','2007-07-01','2009-06-30'),
    ('pandemic','2020-01-01','2020-12-31'),
    ('2022_drawdown','2022-01-01','2022-12-31')
]


def main():
    src=ROOT/'data/long_history/market'
    data=pd.read_csv(src/'sessions.csv')
    episodes=[]
    for name,first,last in STRESS:
        sample=data.loc[data.date.between(first,last)].reset_index(drop=True)
        dd=sample.adjusted_close/sample.adjusted_close.cummax()-1
        trough=int(dd.idxmin())
        peak=int(sample.adjusted_close.iloc[:trough+1].idxmax())
        episodes.append({'episode':name,'start':first,'end':last,'sessions':len(sample),
                         'peak_close_date':sample.date.iloc[peak],'trough_close_date':sample.date.iloc[trough],
                         'max_drawdown':float(dd.iloc[trough])})
    OUT.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(episodes).to_csv(OUT/'spy_stress_periods.csv',index=False)
    print(json.dumps(episodes,indent=2))


if __name__=='__main__':
    main()
