"""Build and reconcile calendar, SPY and cash reference for the long history."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'data/long_history/market'
FIRST = '1999-01-01'
START = '2000-01-01'
END = '2025-12-31'
FRENCH = ROOT / '.research_work/data_audit'
SPY = OUT / 'raw/SPY.json'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cash_tables():
    daily = pd.read_csv(FRENCH/'french_factors_daily_first_block.csv',dtype={'date':str},usecols=['date','RF'])
    daily.date=pd.to_datetime(daily.date,format='%Y%m%d').dt.strftime('%Y-%m-%d')
    monthly=pd.read_csv(FRENCH/'french_factors_monthly_first_block.csv',dtype={'date':str},usecols=['date','RF'])
    monthly.date=pd.to_datetime(monthly.date,format='%Y%m').dt.strftime('%Y-%m')
    daily = daily.loc[daily.date.between(FIRST,END)].copy()
    monthly = monthly.loc[monthly.date.between(FIRST[:7],END[:7])].copy()
    for frame in (daily,monthly):
        frame.rename(columns={'RF':'rf_percent'},inplace=True)
        frame['rf_fraction']=frame.rf_percent/100
        assert not frame.date.duplicated().any()
        assert np.isfinite(frame.rf_fraction).all() and frame.rf_fraction.gt(-1).all()
    return daily,monthly


def benchmark():
    response=json.loads(SPY.read_text(encoding='utf8'))['chart']['result'][0]
    assert response['meta']['symbol']=='SPY'
    assert response['meta']['currency']=='USD'
    result=pd.DataFrame({
        'date':pd.to_datetime(response['timestamp'],unit='s',utc=True).strftime('%Y-%m-%d'),
        'close_provider':response['indicators']['quote'][0]['close'],
        'adjusted_close':response['indicators']['adjclose'][0]['adjclose']
    })
    assert result.date.between(FIRST,END).all() and not result.date.duplicated().any()
    assert result.adjusted_close.gt(0).all()
    return result


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    calendar=xcals.get_calendar('XNYS',start=FIRST,end=END)
    sessions=calendar.schedule[['open','close']].rename_axis('date').reset_index()
    sessions.date=sessions.date.dt.strftime('%Y-%m-%d')
    sessions=sessions.rename(columns={'open':'open_at_utc','close':'close_at_utc'})
    sessions['month']=sessions.date.str[:7]
    sessions['is_month_end']=sessions.groupby('month').date.transform('last').eq(sessions.date)
    sessions['in_target_window']=sessions.date.ge(START)
    all_dates=set(sessions.date)
    stress_closures=['2001-09-11','2001-09-12','2001-09-13','2001-09-14','2004-06-11',
                     '2007-01-02','2012-10-29','2012-10-30','2018-12-05','2025-01-09']
    assert not all_dates.intersection(stress_closures)
    assert '2001-09-10' in all_dates and '2001-09-17' in all_dates
    spy=benchmark()
    rf,rf_month=cash_tables()
    market=sessions.merge(spy,on='date',validate='one_to_one',how='outer',indicator='benchmark_match')
    market=market.merge(rf,on='date',validate='one_to_one',how='outer',indicator='rf_match')
    discrepancy=market.loc[~market.benchmark_match.eq('both')|~market.rf_match.eq('both'),
                           ['date','benchmark_match','rf_match']]
    discrepancy.to_csv(OUT/'calendar_discrepancies.csv',index=False)
    assert discrepancy.empty, discrepancy.to_string(index=False)
    market=market.drop(columns=['benchmark_match','rf_match']).sort_values('date')
    market['daily_bar_available_at_utc']=market.date+'T22:00:00+00:00'
    market['signal_at_utc']=np.where(market.is_month_end,market.date+'T23:00:00+00:00','')
    assert pd.to_datetime(market.close_at_utc,utc=True).lt(pd.to_datetime(market.daily_bar_available_at_utc,utc=True)).all()
    market['spy_total_return_proxy']=market.adjusted_close.pct_change(fill_method=None)
    market.to_csv(OUT/'sessions.csv',index=False)

    monthly=market.loc[market.is_month_end,['date','month','adjusted_close','signal_at_utc','in_target_window']].copy()
    monthly['label_end_date']=monthly.date.shift(-1)
    monthly['spy_next_month_total_return_proxy']=monthly.adjusted_close.shift(-1)/monthly.adjusted_close-1
    monthly['label_available_at_utc']=monthly.label_end_date.map(lambda s:s+'T22:00:00+00:00' if isinstance(s,str) else '')
    assert set(monthly.month)==set(rf_month.date)
    monthly=monthly.merge(rf_month.rename(columns={'date':'month'}),on='month',validate='one_to_one')
    monthly=monthly.loc[monthly.in_target_window].copy()
    assert len(monthly)==312
    assert monthly.spy_next_month_total_return_proxy.isna().sum()==1
    monthly.to_csv(OUT/'monthly_signals.csv',index=False)

    files=[OUT/x for x in ['sessions.csv','monthly_signals.csv','calendar_discrepancies.csv']]
    inputs=[SPY,OUT/'raw/SPY.request.json',FRENCH/'french_factors_daily_first_block.csv',
            FRENCH/'french_factors_monthly_first_block.csv',FRENCH/'french_factors_daily.zip',
            FRENCH/'french_factors_monthly.zip']
    def records(paths):
        return [{'path':p.relative_to(ROOT).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)} for p in paths]
    summary={'status':'PASS','created_at_utc':datetime.now(timezone.utc).isoformat(),
             'window':[START,END],'warmup_start':FIRST,'exchange_calendars_version':xcals.__version__,
             'target_sessions':int(market.in_target_window.sum()),
             'warmup_sessions':int((~market.in_target_window).sum()),
             'all_sessions':len(market),'months':len(monthly),'observed_next_month_spy':int(monthly.label_end_date.notna().sum()),
             'calendar_rf_spy_dates_identical':True,'known_closure_checks':stress_closures,
             'first_target_session':market.loc[market.in_target_window,'date'].min(),'last_target_session':market.date.max(),
             'spy_request':json.loads((OUT/'raw/SPY.request.json').read_text(encoding='utf-8-sig')),
             'scope':'SPY retrospective adjusted-close total-return proxy and French cash research proxy. No equity members, nominal executions or protected test admitted by this component.',
             'models_fitted':0,'inputs':records(inputs),'outputs':records(files),'code_sha256':sha(Path(__file__))}
    (OUT/'manifest.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf8')
    print({k:summary[k] for k in ('status','target_sessions','warmup_sessions','months','observed_next_month_spy','first_target_session','last_target_session')})

if __name__=='__main__':
    main()
