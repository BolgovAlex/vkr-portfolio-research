"""Data-only release. No fitting, optimization, padding or outcome-based selection."""
from pathlib import Path
import csv, json, hashlib, math, re, datetime as dt
from functools import lru_cache
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'data/release_v1/prices'; RAW=OUT/'raw'
REP=ROOT/'research/data_release_v1/prices'; REP.mkdir(parents=True,exist_ok=True)
START='2007-01-01'; END='2021-12-31'
VERIFIED_QUANTITY_EVENTS={(r['source_symbol'],r['event_date']):float(r['ratio']) for r in csv.DictReader((OUT/'verified_quantity_events.csv').open(encoding='utf8'))}
def quantity_verified(t,d,r):return (t,d) in VERIFIED_QUANTITY_EVENTS and abs(r-VERIFIED_QUANTITY_EVENTS[(t,d)])<1e-9
def cash_tolerance(amount):return max(0.000051,abs(amount)*1e-5)
def jread(p):
    try:return json.loads(p.read_text(encoding='utf8'))
    except (OSError,ValueError):return None
def result(p):
    try:return jread(p)['chart']['result'][0]
    except (KeyError,TypeError,IndexError):return None
@lru_cache(maxsize=5000)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def rel(p):return p.relative_to(ROOT).as_posix()
def date(ts):return (dt.datetime(1970,1,1,tzinfo=dt.timezone.utc)+dt.timedelta(seconds=int(ts))).date().isoformat()
def ordinary(r):
    return any(abs(r-x)<1e-6 for x in [0.05,0.1,0.125,0.2,0.25,1/3,0.5,2/3,1.25,1.5,2,3,4,5,6,7,8,10,12,15,20])
def dparse(s):
    try:return dt.datetime.strptime(s,'%m/%d/%Y').date().isoformat()
    except (ValueError,TypeError):return ''

def main():
    master=pd.read_csv(ROOT/'data/release_v1/identity/security_master.csv',keep_default_na=False)
    sessions=pd.read_csv(ROOT/'data/release_v1/market_inputs/sessions.csv')['session_date'].tolist()
    session_set=set(sessions); pos={d:i for i,d in enumerate(sessions)}
    month_ends=pd.Series(sessions).groupby(pd.Series(sessions).str[:7]).last().to_dict()
    old=jread(ROOT/'data/first_research_us/price_inputs/manifest.json')
    oldmap={x['ticker']:x for x in old['instruments']}
    consensus_p=ROOT/'data/release_v1/dividends/paydates_consensus.csv'
    consensus=pd.read_csv(consensus_p,keep_default_na=False).to_dict('records') if consensus_p.exists() else []
    consensus_lookup={(x['provider_symbol'],x['ex_date']):x for x in consensus}
    observations_p=ROOT/'data/release_v1/dividends/parsed_observations.csv'
    observations=pd.read_csv(observations_p,keep_default_na=False).to_dict('records') if observations_p.exists() else []
    digrin_usd={(x['symbol'],x['ex_date']) for x in observations if x['site']=='digrin' and set(re.findall(r'\b[A-Z]{3}\b',x['provider_amount_text']))=={'USD'}}
    primary_overrides=pd.read_csv(OUT/'primary_cash_overrides.csv').to_dict('records')
    primary_lookup={(x['source_symbol'],x['provider_ex_date']):x for x in primary_overrides}
    fallback=pd.concat([pd.read_csv(ROOT/'data/first_research_us/price_inputs/prices_daily.csv.gz'),pd.read_csv(ROOT/'research/iterations/data_identity_20261117/additional_historical_prices.csv.gz')],ignore_index=True)
    source_register=[]; events=[]; coverage=[]; chunks=[]; monthly=[]; corrections=[]
    independent=result(OUT/'independent/UA_nasdaq.json')
    ua=jread(OUT/'independent/UA_nasdaq.json') or {}
    ua_rows=((ua.get('data') or {}).get('tradesTable') or {}).get('rows') or []
    ua_anchor=next((x for x in ua_rows if x.get('date')=='05/05/2021'),None)
    for ident in master.to_dict('records'):
        t=ident['source_symbol']; p=RAW/f'daily_{t}.json'; a=result(p)
        if not a or not a.get('timestamp') or a.get('meta',{}).get('instrumentType')!='EQUITY' or a.get('meta',{}).get('currency')!='USD':
            o=oldmap.get(t,{})
            if o.get('source_kind')=='yahoo_chart':p=ROOT/o['source']['raw_file'];a=result(p)
            else:a=None
        y=bool(a and a.get('timestamp'))
        future_p=RAW/f'future_{t}.json'; future=result(future_p)
        if y:
            provider=a['meta']['symbol'];q=a['indicators']['quote'][0]
            adj=a['indicators'].get('adjclose',[{}])[0].get('adjclose',[])
            n=len(a['timestamp'])
            frame=pd.DataFrame({'date':[date(x) for x in a['timestamp']],**{k:q.get(k,[None]*n) for k in ['open','high','low','close','volume']},'adjclose':adj if len(adj)==n else [None]*n})
            kind='yahoo_1d'; sourcehash=sha(p)
        else:
            frame=fallback[fallback.ticker==t][['date','open','high','low','close','volume','adjclose']].copy()
            provider=ident['provider_symbol'];kind='unverified_archived_fallback'
            p=ROOT/('data/first_research_us/price_inputs/prices_daily.csv.gz' if t in oldmap else 'research/iterations/data_identity_20261117/additional_historical_prices.csv.gz');sourcehash=sha(p)
        frame=frame[(frame.date>=START)&(frame.date<=END)].sort_values('date').drop_duplicates('date').reset_index(drop=True)
        before=len(frame)
        lower_bound=ident['valid_from']
        if y and a['meta'].get('firstTradeDate'):lower_bound=max(lower_bound,date(a['meta']['firstTradeDate']))
        frame=frame[(frame.date>=lower_bound)&(frame.date<ident['valid_to_exclusive'])&frame.date.isin(session_set)].copy()
        for c in ['open','high','low','close','adjclose','volume']:frame[c]=pd.to_numeric(frame[c],errors='coerce')
        frame['open_original']=frame['open'];frame['low_original']=frame['low']
        if t=='UA' and ua_anchor:
            idx=frame.index[frame.date=='2021-05-05']
            for i in idx:
                def amount(k):return float(str(ua_anchor[k]).replace('$','').replace(',',''))
                if abs(frame.loc[i,'close']-amount('close'))<0.01 and abs(frame.loc[i,'high']-amount('high'))<0.01 and frame.loc[i,'open']<frame.loc[i,'low']:
                    for field in ['open','high','low','close']:
                        if abs(frame.loc[i,field]-amount(field))>0.005:
                            original=float(frame.loc[i,field]);frame.loc[i,field]=amount(field)
                            corrections.append({'source_symbol':t,'date':'2021-05-05','field':field,'original':original,'corrected':amount(field),'evidence_file':rel(OUT/'independent/UA_nasdaq.json'),'evidence_sha256':sha(OUT/'independent/UA_nasdaq.json'),'rule':'independent_same_close_and_high_units; no fitted scale'})
        splits=[]; dividends=[]
        if y:
            for obj,src,period in [(a,p,'pre2022'),(future,future_p,'normalization_metadata_only_2022plus')]:
                if not obj:continue
                for ek,items in obj.get('events',{}).items():
                    if period!='pre2022' and ek!='splits':continue
                    for e in items.values():
                        ed=date(e['date'])
                        if (period=='pre2022' and ed>'2021-12-31') or (period!='pre2022' and ed<'2022-01-01'):continue
                        row={'source_symbol':t,'security_id':ident['security_id'],'provider_symbol':provider,'event_date':ed,'event_type':ek,'provider_amount':e.get('amount'),'provider_ratio':None,'event_classification':'cash_ex_date_only' if ek=='dividends' else 'unclassified','source_file':rel(src),'source_sha256':sha(src),'metadata_scope':period,'payment_date':'','record_date':'','declaration_date':'','nominal_amount':None,'cash_match':False,'cash_source_file':'','cash_source_sha256':''}
                        if ek=='splits':
                            r=float(e.get('numerator',1))/float(e.get('denominator',1));row['provider_ratio']=r;row['event_classification']='ordinary_ratio_candidate' if ordinary(r) else 'synthetic_or_complex_normalization_factor_not_quantity_split';splits.append((ed,r))
                            row['quantity_event_primary_verified']=quantity_verified(t,ed,r)
                        elif ek=='dividends':dividends.append(row)
                        events.append(row)
        splits=sorted(set(splits));full_chain=bool(y and future and future.get('meta',{}).get('symbol')==provider)
        factor=lambda day:math.prod(r for ed,r in splits if ed>day)
        cash_p=RAW/f'nasdaq_div_{t}.json';cash=jread(cash_p) or {}
        cashrows=(((cash.get('data') or {}).get('dividends') or {}).get('rows') or [])
        by_ex={dparse(e.get('exOrEffDate')):e for e in cashrows}
        inperiod=[e for e in dividends if ident['valid_from']<=e['event_date']<ident['valid_to_exclusive']]
        for e in dividends:
            e['nominal_amount']=float(e['provider_amount'])*factor(e['event_date']) if full_chain else None
            cr=by_ex.get(e['event_date'])
            if cr:
                try:amt=float(cr['amount'].replace('$','').replace(',',''))
                except (ValueError,TypeError,KeyError):amt=float('nan')
                pay=dparse(cr.get('paymentDate'));e.update(payment_date=pay,record_date=dparse(cr.get('recordDate')),declaration_date=dparse(cr.get('declarationDate')),cash_source_file=rel(cash_p),cash_source_sha256=sha(cash_p))
                e['cash_match']=bool(e['nominal_amount'] is not None and math.isfinite(amt) and abs(amt-e['nominal_amount'])<=cash_tolerance(amt) and pay and pay>=e['event_date'] and cr.get('currency','USD')=='USD')
                e['cash_amount_independent']=amt
                e['cash_source_tier']='exchange_API_nominal_cash'
                e['cash_currency_independent']=cr.get('currency','unresolved')
            if not e['cash_match']:
                cr=consensus_lookup.get((provider,e['event_date']))
                if cr:
                    try:amt=float(cr['digrin_amount_diagnostic'])
                    except (ValueError,TypeError):amt=float('nan')
                    pay=cr['pay_date']
                    e.update(payment_date=pay,record_date='',declaration_date='',cash_source_file=cr['digrin_source_file'],cash_source_sha256=cr['digrin_sha256'],cash_second_source_file=cr['dividendhistory_source_file'],cash_second_source_sha256=cr['dividendhistory_sha256'],cash_source_tier=cr['pay_date_source_tier'],cash_amount_independent=amt)
                    e['cash_currency_independent']='USD' if (provider,e['event_date']) in digrin_usd else 'non_USD_or_unresolved'
                    e['cash_match']=bool((provider,e['event_date']) in digrin_usd and e['nominal_amount'] is not None and math.isfinite(amt) and abs(amt-e['nominal_amount'])<=cash_tolerance(amt) and pay and pay>=e['event_date'])
            e['cash_match_tolerance_usd']=cash_tolerance(e.get('cash_amount_independent',0)) if math.isfinite(e.get('cash_amount_independent',0)) else None
            override=primary_lookup.get((t,e['event_date']))
            if override and not e['cash_match']:
                amt=float(override['nominal_amount']);proof=ROOT/override['evidence_file']
                e.update(payment_date=override['payment_date'],record_date=override['record_date'],declaration_date=override['declaration_date'],cash_source_file=rel(proof),cash_source_sha256=sha(proof),cash_source_tier='primary_issuer_cash_record;provider_exdate_mapped_not_issuer_exdate',cash_amount_independent=amt,cash_primary_url=override['primary_url'],cash_match_tolerance_usd=cash_tolerance(amt),cash_currency_independent='USD')
                e['cash_match']=bool(e['nominal_amount'] is not None and abs(amt-e['nominal_amount'])<=cash_tolerance(amt) and override['declaration_date']<e['event_date']<=override['record_date']<override['payment_date'])
        if frame.empty:
            coverage.append({'source_symbol':t,'security_id':ident['security_id'],'provider_symbol':provider,'rows':0,'analytical_admitted':False,'execution_admitted':False,'reason':'no_price_rows_in_identity_interval','source_kind':kind});continue
        invalid_adjusted=~(np.isfinite(frame.adjclose)&(frame.adjclose>0))
        ratio=frame.adjclose/frame.adjclose.shift(1);extreme=((ratio<0.2)|(ratio>3)).fillna(False)
        gaps=sum(pos[b]-pos[aa]-1 for aa,b in zip(frame.date,frame.date.iloc[1:]) if pos[b]>pos[aa]+1)
        bad_ohlc=(~np.isfinite(frame[['open','high','low','close']]).all(axis=1))|(frame[['open','high','low','close']]<=0).any(axis=1)|(frame.high+1e-6<frame[['open','close','low']].max(axis=1))|(frame.low-1e-6>frame[['open','close','high']].min(axis=1))
        identity_ok=bool(ident['analytical_admitted']) if not isinstance(ident['analytical_admitted'],str) else ident['analytical_admitted']=='True'
        provider_match=bool(y and provider==ident['provider_symbol'])
        endpoint_complete=frame.date.max()==sessions[-1]
        analytical=bool(identity_ok and y and provider_match and not invalid_adjusted.any() and not extreme.any() and gaps==0 and endpoint_complete)
        complex_event=any(not ordinary(r) for _,r in splits)
        cash_ready=all(e['cash_match'] for e in inperiod)
        blockers=[ed for ed,r in splits if ed>=lower_bound and ((ed<=END and not quantity_verified(t,ed,r)) or (ed>END and not ordinary(r)))]+[e['event_date'] for e in inperiod if not e['cash_match']]+frame.loc[bad_ohlc,'date'].tolist()
        last_blocker=max(blockers) if blockers else ''
        execution_mask=(frame.date>last_blocker)&bool(analytical and full_chain)
        if execution_mask.sum()<253:execution_mask[:]=False
        execution=bool(execution_mask.any());execution_from=frame.loc[execution_mask,'date'].min() if execution else ''
        execution_cash=[e for e in inperiod if execution and e['event_date']>=execution_from]
        reasons=[]
        if not identity_ok:reasons.append('identity_quarantine')
        if not y:reasons.append('archived_price_basis_unverified')
        if not provider_match:reasons.append('provider_identity_mismatch')
        if invalid_adjusted.any():reasons.append('invalid_adjusted_close')
        if extreme.any():reasons.append('unexplained_extreme_adjusted_ratio')
        if gaps:reasons.append('internal_missing_sessions')
        if not endpoint_complete:reasons.append('unresolved_internal_endpoint_no_exit_return')
        if not full_chain:reasons.append('future_normalization_metadata_incomplete')
        if complex_event:reasons.append('complex_distribution_or_source_factor_not_quantity_split')
        if not cash_ready:reasons.append('actual_pay_date_or_nominal_dividend_match_missing')
        if bad_ohlc.any():reasons.append('invalid_OHLC')
        coverage.append({'source_symbol':t,'security_id':ident['security_id'],'provider_symbol':provider,'rows':len(frame),'rows_before_identity_bounds':before,'first_date':frame.date.min(),'last_date':frame.date.max(),'source_kind':kind,'source_file':rel(p) if p else 'archived_panels','source_sha256':sourcehash,'analytical_admitted':analytical,'execution_admitted':execution,'execution_valid_from':execution_from,'execution_rows':int(execution_mask.sum()),'execution_cash_events':len(execution_cash),'execution_cash_matched_events':sum(e['cash_match'] for e in execution_cash),'identity_admitted':identity_ok,'internal_missing_sessions':gaps,'bad_ohlc_days':int(bad_ohlc.sum()),'bad_adjusted_days':int(invalid_adjusted.sum()),'extreme_adjusted_edges':int(extreme.sum()),'cash_events':len(inperiod),'cash_matched_events':sum(e['cash_match'] for e in inperiod),'full_normalization_chain':full_chain,'complex_factor':complex_event,'last_execution_blocker':last_blocker,'reason':';'.join(reasons)})
        frame['source_symbol']=t;frame['provider_symbol']=provider;frame['security_id']=ident['security_id'];frame['source_kind']=kind
        frame=frame.rename(columns={c:c+'_provider' for c in ['open','high','low','close']}).rename(columns={'adjclose':'adjusted_close'})
        frame['source_split_normalization_factor']=frame.date.map(factor) if full_chain else np.nan
        for c in ['open','high','low','close']:frame[c+'_nominal_candidate']=frame[c+'_provider']*frame.source_split_normalization_factor
        frame['analytical_admitted']=analytical;frame['execution_admitted']=execution_mask;frame['ohlc_quality_valid']=~bad_ohlc
        frame['execution_feature_eligible_253']=execution_mask&(execution_mask.cumsum()>=253)
        frame['execution_cohort_id']=ident['security_id']+'@'+execution_from if execution else ''
        frame['return_adjusted_1d']=frame.adjusted_close.pct_change(fill_method=None)
        frame['return_adjusted_1d']=frame.return_adjusted_1d.where(frame.date.map(pos).diff()==1)
        if not analytical:frame['return_adjusted_1d']=np.nan
        for c in ['open','high','low','close']:frame[c+'_nominal']=frame[c+'_nominal_candidate'].where(execution_mask)
        frame=frame.drop(columns=[c+'_nominal_candidate' for c in ['open','high','low','close']])
        frame['daily_bar_available_at_utc']=frame.date.map(dict(zip(sessions,pd.read_csv(ROOT/'data/release_v1/market_inputs/sessions.csv')['daily_bar_available_at_utc'])))
        chunks.append(frame)
        # A month exists only on the common exchange calendar month end. Never last-observation padding.
        last=frame[frame.date.isin(set(month_ends.values()))].copy();last['month']=last.date.str[:7]
        last['month_id']=last.month.str[:4].astype(int)*12+last.month.str[5:].astype(int)
        last['return_adjusted_1m']=last.adjusted_close.pct_change(fill_method=None).where(last.month_id.diff()==1)
        if not analytical:last['return_adjusted_1m']=np.nan
        monthly.append(last[['source_symbol','security_id','provider_symbol','date','month','adjusted_close','return_adjusted_1m','analytical_admitted','execution_admitted']])
        source_register.append({'source_symbol':t,'source_file':rel(p) if p else 'archived_panels','source_sha256':sourcehash,'source_kind':kind,'future_metadata_file':rel(future_p) if future else '', 'future_metadata_sha256':sha(future_p) if future else '', 'future_quote_values_used':False})
    panel=pd.concat(chunks,ignore_index=True);ev=pd.DataFrame(events);cov=pd.DataFrame(coverage);mo=pd.concat(monthly,ignore_index=True)
    for f,df in [('daily_panel.parquet',panel),('monthly_panel.parquet',mo)]:df.to_parquet(OUT/f,index=False,compression='zstd')
    for f,df in [('events.csv.gz',ev),('admission.csv',cov),('source_register.csv',pd.DataFrame(source_register)),('corrections.csv',pd.DataFrame(corrections))]:df.to_csv(OUT/f,index=False)
    strict=panel[panel.execution_admitted].copy();strict.to_parquet(OUT/'execution_admitted_daily.parquet',index=False,compression='zstd')
    panel[panel.analytical_admitted].to_parquet(OUT/'analytical_admitted_daily.parquet',index=False,compression='zstd')
    counts={'requested_symbols':len(master),'symbols_with_rows':int(panel.source_symbol.nunique()),'daily_rows':len(panel),'analytical_symbols':int(cov.analytical_admitted.sum()),'analytical_rows':int(panel.analytical_admitted.sum()),'execution_symbols':int(cov.execution_admitted.sum()),'execution_rows':len(strict),'cash_events':int((ev.event_type=='dividends').sum()),'matched_actual_cash_events':int(ev.cash_match.sum()),'corrections':len(corrections),'models_trained':0}
    files={x.name:{'path':rel(x),'sha256':sha(x),'bytes':x.stat().st_size} for x in OUT.iterdir() if x.is_file() and (x.suffix in ['.parquet','.csv','.gz'] or x.name=='cost_inputs.json')}
    manifest={'component':'prices','version':'release_v1','period':[START,END],'counts':counts,'pointers':{'daily_panel':rel(OUT/'daily_panel.parquet'),'analytical_admitted_daily':rel(OUT/'analytical_admitted_daily.parquet'),'execution_admitted_daily':rel(OUT/'execution_admitted_daily.parquet'),'events':rel(OUT/'events.csv.gz'),'admission':rel(OUT/'admission.csv'),'monthly_panel':rel(OUT/'monthly_panel.parquet'),'corrections':rel(OUT/'corrections.csv'),'source_register':rel(OUT/'source_register.csv')},'files':files,'identity_master_sha256':sha(ROOT/'data/release_v1/identity/security_master.csv'),'calendar_sha256':sha(ROOT/'data/release_v1/market_inputs/sessions.csv'),'schema':{c:str(panel[c].dtype) for c in panel.columns},'limitations':['Analytical admission is a conditional provider adjusted-close research lane, not proof of complete delisting returns or point-in-time universe.','Provider split ratios may encode spinoff normalization; complex factors have no nominal execution admission.','Nominal candidate fields are not executable unless execution_admitted.','Execution lane checks complete retrieved normalization chain, OHLC, identity, and matched actual dividend payment dates; ratios classified ordinary remain source candidates, not independently audited every event.','Raw future responses retained only to extract split normalization metadata; no post2021 quotes used.','Archived fallback and truncated/no-overlap histories retained in quarantine; terminal returns not set to zero.','No observed price at month end means no monthly observation; no padding.','Analytical admitted rows cannot substitute for historical membership admission.']}
    manifest['build_script_sha256']=sha(Path(__file__))
    manifest['cash_amount_tolerance_usd']='max(0.000051,abs(independent_nominal_amount)*0.00001)'
    manifest['quantity_proof_policy']='All in-window source split events cut strict execution unless explicitly primary-verified in verified_quantity_events.csv; ordinary ratio is not quantity proof.'
    manifest['cash_consensus_input']={'path':rel(consensus_p),'sha256':sha(consensus_p)} if consensus_p.exists() else None
    manifest['cash_observations_input']={'path':rel(observations_p),'sha256':sha(observations_p)} if observations_p.exists() else None
    manifest['execution_interval_contract']={'entry':'independent research cohort starting with empty inventory at execution_valid_from','minimum_observed_sessions':253,'feature_eligibility':'execution_feature_eligible_253 requires253 observations inside that execution cohort','no_implicit_transition':'Do not exit/reenter a carried position across an excluded event automatically; no prices, features or cash rights borrowed from before the execution cohort.','blockers':'latest unmatched ex-date, complex source factor, or invalid OHLC; complex post2021 normalization factor blocks all2007-2021 execution rows','payment_dates':'Nasdaq API or exact two-secondary-vendor agreement/primary issuer override; not universal primary certification','cash_amount':'provider cash reversed by complete source normalization chain, checked against nominal candidate from independent source; differently adjusted amounts are not matched'}
    manifest['limitations']=['Conditional provider adjusted-close analytical lane does not prove complete delisting returns or point-in-time universe.','Execution admission is per row and bounded by independent empty-inventory cohort; instrument-level True means at least253 rows, not full-period support.','Complex/spinoff/source factors are not quantity splits; only intervals after excluded events can be admitted, with no carried positions across the exclusion.','Exact agreement of secondary payment dates is conditional, not primary certification; matched nominal amounts may still share upstream data.','Raw future responses contribute only split normalization metadata, never post2021 quote values.','Archived fallback and unresolved endpoints remain quarantined; no zero terminal returns.','Absent exact market month-end means absent monthly observation; no padding.','Membership/publication-asof eligibility and execution/analytical feature warmups are separate gates.']
    (OUT/'component_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf8')
    print(json.dumps(counts,indent=2))

if __name__=='__main__':main()
