"""Calendar, benchmark and cash-reference inputs only. No model fitting."""
from pathlib import Path
from datetime import datetime,timezone
import hashlib,json,platform
import numpy as np
import pandas as pd
import exchange_calendars as xcals

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'data/release_v1/market_inputs'
REPORT=ROOT/'research/data_release_v1/market_inputs'


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for b in iter(lambda:stream.read(1048576),b''):h.update(b)
    return h.hexdigest()


def dump(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')


def main():
    if (OUT/'manifest.json').exists():raise FileExistsError('Preserve completed market input snapshot')
    OUT.mkdir(parents=True,exist_ok=True);REPORT.mkdir(parents=True,exist_ok=True)
    calendar=xcals.get_calendar('XNYS',start='2007-01-01',end='2021-12-31')
    schedule=calendar.schedule[['open','close']].copy().rename_axis('session_date').reset_index()
    schedule['session_date']=pd.to_datetime(schedule.session_date).dt.strftime('%Y-%m-%d')
    schedule=schedule.rename(columns={'open':'open_at_utc','close':'close_at_utc'})
    # Conservative research availability; actual source first-vintage times are unknown.
    schedule['daily_bar_available_at_utc']=schedule.session_date+'T22:00:00+00:00'
    month_end=schedule.groupby(schedule.session_date.str[:7]).session_date.transform('last')
    schedule['is_month_end']=schedule.session_date.eq(month_end)
    schedule['monthly_signal_at_utc']=np.where(schedule.is_month_end,schedule.session_date+'T23:00:00+00:00','')
    expected=set(schedule.session_date)
    assert '2007-01-02' not in expected  # President Ford national mourning closure.
    assert '2012-10-29' not in expected and '2012-10-30' not in expected
    assert '2018-12-05' not in expected
    assert '2021-12-31' in expected
    assert all(pd.to_datetime(schedule.close_at_utc,utc=True)<pd.to_datetime(schedule.daily_bar_available_at_utc,utc=True))
    schedule.to_csv(OUT/'sessions.csv',index=False)
    monthly=schedule.assign(month=schedule.session_date.str[:7]).groupby('month',as_index=False).last()
    monthly.to_csv(OUT/'monthly_signals.csv',index=False)

    source=ROOT/'.research_work/data_audit/yahoo_SPY.json'
    raw=json.loads(source.read_text(encoding='utf8'))['chart']['result'][0]
    quote=raw['indicators']['quote'][0];adjusted=raw['indicators']['adjclose'][0]['adjclose']
    all_dates=pd.to_datetime(raw['timestamp'],unit='s',utc=True).strftime('%Y-%m-%d')
    spy=pd.DataFrame({'date':all_dates,'close_provider':quote['close'],'adjusted_close':adjusted})
    spy=spy[spy.date.between('2007-01-01','2021-12-31')].copy().sort_values('date')
    assert not spy.date.duplicated().any() and set(spy.date)==expected
    assert np.isfinite(spy.adjusted_close).all() and (spy.adjusted_close>0).all()
    spy['total_return_proxy']=spy.adjusted_close.pct_change(fill_method=None)
    spy['benchmark_id']='SPY_analytical_total_return_proxy'
    spy['execution_admitted']=False
    spy.to_csv(OUT/'benchmark_daily.csv',index=False)
    spy_month=monthly[['month','session_date']].merge(spy,left_on='session_date',right_on='date',how='left',validate='one_to_one')
    assert spy_month.adjusted_close.notna().all()
    spy_month['next_month_total_return_proxy']=spy_month.adjusted_close.shift(-1)/spy_month.adjusted_close-1
    spy_month['label_end_date']=spy_month.date.shift(-1)
    spy_month['label_available_at_utc']=spy_month.label_end_date.fillna('')
    keep=spy_month.label_end_date.notna()
    spy_month.loc[keep,'label_available_at_utc']=spy_month.loc[keep,'label_end_date']+'T22:00:00+00:00'
    spy_month['right_censored']=~keep
    spy_month.to_csv(OUT/'benchmark_monthly_labels.csv',index=False)

    rfsource=ROOT/'data/pilot_us_stocks/rf_daily_percent.csv'
    rf=pd.read_csv(rfsource,dtype={'date':str})
    rf['date']=pd.to_datetime(rf.date,format='%Y%m%d').dt.strftime('%Y-%m-%d')
    rf=rf[rf.date.between('2007-01-01','2021-12-31')].copy()
    assert not rf.date.duplicated().any() and set(rf.date)==expected
    rf['cash_return_fraction']=rf.rf_percent/100
    assert np.isfinite(rf.cash_return_fraction).all() and (rf.cash_return_fraction>-1).all()
    rf['role']='realized_research_cash_proxy_not_promised_account_rate'
    rf['usable_as_contemporaneous_signal_feature']=False
    rf.to_csv(OUT/'cash_daily.csv',index=False)
    rfm_source=ROOT/'data/pilot_us_stocks/rf_monthly_percent.csv'
    rfm=pd.read_csv(rfm_source,dtype={'date':str});rfm=rfm[rfm.date.between('200701','202112')].copy()
    rfm['month']=rfm.date.str[:4]+'-'+rfm.date.str[4:]
    assert set(rfm.month)==set(monthly.month) and not rfm.month.duplicated().any()
    rfm['cash_return_fraction']=rfm.rf_percent/100
    rfm['usable_as_contemporaneous_signal_feature']=False
    rfm.to_csv(OUT/'cash_monthly.csv',index=False)
    comparison=rf.assign(month=rf.date.str[:7]).groupby('month').cash_return_fraction.apply(lambda s:float(np.prod(1+s)-1)).rename('compounded_daily').reset_index().merge(rfm[['month','cash_return_fraction']],on='month')
    comparison['difference_daily_minus_monthly']=comparison.compounded_daily-comparison.cash_return_fraction
    lower=rf.assign(month=rf.date.str[:7]).groupby('month').cash_return_fraction.apply(lambda s:float(np.prod(1+s-0.00005)-1))
    upper=rf.assign(month=rf.date.str[:7]).groupby('month').cash_return_fraction.apply(lambda s:float(np.prod(1+s+0.00005)-1))
    comparison['daily_rounding_lower']=comparison.month.map(lower)
    comparison['daily_rounding_upper']=comparison.month.map(upper)
    comparison['rounding_intervals_overlap']=(comparison.daily_rounding_lower<=comparison.cash_return_fraction+0.00005)&(comparison.daily_rounding_upper>=comparison.cash_return_fraction-0.00005)
    assert comparison.rounding_intervals_overlap.all()
    comparison.to_csv(REPORT/'rf_daily_monthly_rounding.csv',index=False)

    contract={
        'calendar':'XNYS exchange_calendars4.13.3; NASDAQ common regular sessions use same calendar; actual dated UTC open/close retained',
        'window':['2007-01-01','2021-12-31'],'first_vintage_known':False,
        'daily_availability':'22:00UTC conservative post-close research convention, including early closes; not exact first-published timestamp',
        'signal':'23:00UTC at actual last market session of month',
        'calendar_crosscheck':'Every session matches saved SPY quote dates and French daily RF dates exactly; irregular closures checked',
        'benchmark':'SPY adjusted close ratio, analytical total-return proxy; distributions and fund expense are not deducted/added a second time',
        'cash':'French daily/monthly RF in percent divided by100; not annualized percentage and not promised broker yield',
        'rf_comparison':'Daily and monthly files are independently rounded; exact compounding equality is not forced',
        'signal_features':'Realized RF and realized benchmark labels are outcome/reference inputs; not contemporaneously available predictors. A lagged-rate predictor needs its own publication contract.',
        'costs':'Commission/slippage schedules are explicit research configuration, not reconstructed brokerage data; no invented paid feed',
        'units':'USD prices, ordinary fractional returns; nominal execution not admitted from benchmark prices',
        'no_fitting':True,
        'sources':{
            'calendar':'https://github.com/gerrymanoim/exchange_calendars/tree/v4.13.3',
            'calendar_docs':'https://github.com/gerrymanoim/exchange_calendars/blob/master/README.md',
            'rf':'https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html',
            'spy':'https://query1.finance.yahoo.com/v8/finance/chart/SPY?period1=1167609600&period2=1767225600&interval=1d&events=div%2Csplits&includeAdjustedClose=true'}}
    dump(REPORT/'contract.json',contract)
    summary={'status':'passed','session_rows':len(schedule),'months':len(monthly),'benchmark_rows':len(spy),'rf_rows':len(rf),'calendar_spy_rf_dates_identical':True,'irregular_closure_checks':5,'valid_monthly_benchmark_labels':int(keep.sum()),'right_censored_months':int((~keep).sum()),'max_RF_rounding_gap_fraction':float(comparison.difference_daily_minus_monthly.abs().max()),'models_fitted':0}
    dump(REPORT/'checks.json',summary)
    inputs=[source,rfsource,rfm_source,ROOT/'.research_work/data_audit/french_factors_daily.zip',ROOT/'.research_work/data_audit/french_factors_monthly.zip']
    files=[p for p in OUT.iterdir() if p.is_file()]+[p for p in REPORT.iterdir() if p.is_file()]
    dump(OUT/'manifest.json',{'scope':'Data-only market reference/calendar release','created_at':datetime.now(timezone.utc).isoformat(),'code_sha256':sha(Path(__file__)),
        'environment':{'python':platform.python_version(),'numpy':np.__version__,'pandas':pd.__version__,'exchange_calendars':xcals.__version__},
        'inputs':[{'path':p.relative_to(ROOT).as_posix(),'sha256':sha(p),'bytes':p.stat().st_size} for p in inputs],
        'files':[{'path':p.relative_to(ROOT).as_posix(),'sha256':sha(p),'bytes':p.stat().st_size} for p in sorted(files)]})
    print(json.dumps(summary))


if __name__=='__main__':main()
