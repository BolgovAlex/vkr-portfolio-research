"""Independent raw-to-release price/cash audit; no shared build implementation."""
from pathlib import Path
from html.parser import HTMLParser
from datetime import datetime,timezone
from collections import Counter,defaultdict
import json,csv,hashlib,math,re,random
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3];OUT=ROOT/'research/data_release_v1/independent_price_review';OUT.mkdir(parents=True,exist_ok=True)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def jread(p):return json.loads(p.read_text(encoding='utf8'))
def iso(v):return datetime.fromtimestamp(int(v),timezone.utc).date().isoformat()
def truth(v):return str(v).lower()=='true'
def num(v):return float(str(v).replace('$','').replace(',',''))
def md(v):return datetime.strptime(v,'%m/%d/%Y').date().isoformat()

class Rows(HTMLParser):
    def __init__(self):super().__init__();self.rows=[];self.row=None;self.cell=None
    def handle_starttag(self,t,a):
        if t=='tr':self.row=[]
        elif t in {'td','th'} and self.row is not None:self.cell=[]
    def handle_data(self,d):
        if self.cell is not None:self.cell.append(d)
    def handle_endtag(self,t):
        if t in {'td','th'} and self.cell is not None:self.row.append(' '.join(' '.join(self.cell).split()));self.cell=None
        elif t=='tr' and self.row is not None:self.rows.append(self.row);self.row=None

def main():
    base=ROOT/'data/release_v1/prices';div=ROOT/'data/release_v1/dividends'
    manifest=jread(base/'component_manifest.json');manifest_hash=sha(base/'component_manifest.json')
    panel=pd.read_parquet(base/'daily_panel.parquet');monthly=pd.read_parquet(base/'monthly_panel.parquet')
    events=pd.read_csv(base/'events.csv.gz',keep_default_na=False);admission=pd.read_csv(base/'admission.csv',keep_default_na=False)
    source=pd.read_csv(base/'source_register.csv',keep_default_na=False);master=pd.read_csv(ROOT/'data/release_v1/identity/security_master.csv',keep_default_na=False)
    corrections=pd.read_csv(base/'corrections.csv',keep_default_na=False)
    sessions=pd.read_csv(ROOT/'data/release_v1/market_inputs/sessions.csv');pos={d:i for i,d in enumerate(sessions.session_date)}
    errors=[];counts=Counter();findings=[]
    def check(name,condition,detail=''):
        counts['checks']+=1
        if not bool(condition):errors.append(dict(severity='P0',check=name,detail=str(detail)))
    check('identity frozen hash',manifest['identity_master_sha256']==sha(ROOT/'data/release_v1/identity/security_master.csv'))
    check('calendar frozen hash',manifest['calendar_sha256']==sha(ROOT/'data/release_v1/market_inputs/sessions.csv'))
    for f in manifest['files'].values():check('published file hash '+f['path'],sha(ROOT/f['path'])==f['sha256'])
    check('unique price records',not panel.duplicated(['source_symbol','date']).any())
    check('no post2021 admitted quotes',panel.date.between('2007-01-01','2021-12-31').all())
    check('all quote days are sessions',panel.date.isin(pos).all())
    check('monthly no padding',monthly.date.isin(sessions.groupby(sessions.session_date.str[:7]).session_date.last()).all())
    for symbol,g in monthly[monthly.analytical_admitted].groupby('source_symbol'):
        g=g.sort_values('date');month_number=g.date.str[:4].astype(int)*12+g.date.str[5:7].astype(int)
        expected=g.adjusted_close.pct_change(fill_method=None).where(month_number.diff()==1)
        check('monthly return consecutive months '+symbol,np.allclose(expected,g.return_adjusted_1m,equal_nan=True,rtol=1e-12))
    rawsplits={};grouped={t:g for t,g in panel.groupby('source_symbol')};raw_hashes=[]
    correction_map={(r.source_symbol,r.date,r.field):r for r in corrections.itertuples(index=False)}
    for record in source.itertuples(index=False):
        p=ROOT/record.source_file;check('daily source hash '+record.source_symbol,sha(p)==record.source_sha256)
        if record.source_kind!='yahoo_1d':continue
        obj=jread(p)['chart']['result'][0];ts=[iso(v) for v in obj['timestamp']];q=obj['indicators']['quote'][0]
        rawframe=pd.DataFrame(dict(date=ts,**q));adj=obj['indicators'].get('adjclose',[{}])[0].get('adjclose',[])
        if len(adj)==len(ts):rawframe['adjusted_close']=adj
        else:rawframe['adjusted_close']=np.nan
        g=grouped[record.source_symbol];joined=g.merge(rawframe,on='date',suffixes=('_release','_raw'),how='left',validate='one_to_one')
        check('no fabricated daily date '+record.source_symbol,len(joined)==len(g) and joined.date.isin(ts).all())
        for name in ['open','high','low','close']:
            expected=pd.to_numeric(joined[name],errors='coerce').to_numpy().copy()
            for i,day in enumerate(joined.date):
                correction=correction_map.get((record.source_symbol,day,name))
                if correction:
                    check('correction preserves original raw',math.isclose(expected[i],correction.original,rel_tol=1e-10))
                    evidence=jread(ROOT/correction.evidence_file);anchor=next(z for z in evidence['data']['tradesTable']['rows'] if z['date']=='05/05/2021')
                    check('correction exact independent field',correction.source_symbol=='UA' and correction.field=='low' and correction.corrected==num(anchor['low']))
                    expected[i]=correction.corrected;counts['independent_corrections']+=1
            check('raw '+name+' reconstruction '+record.source_symbol,np.allclose(expected,joined[name+'_provider'],equal_nan=True,rtol=1e-11,atol=1e-10))
        check('raw adjusted reconstruction '+record.source_symbol,np.allclose(joined.adjusted_close_release,joined.adjusted_close_raw,equal_nan=True,rtol=1e-12))
        chain=[]
        for rawobj,scope in [(obj,'pre2022')]:
            for v in rawobj.get('events',{}).get('splits',{}).values():
                if iso(v['date'])<='2021-12-31':chain.append((iso(v['date']),float(v['numerator'])/float(v['denominator'])))
        if record.future_metadata_file:
            fp=ROOT/record.future_metadata_file;check('future metadata hash '+record.source_symbol,sha(fp)==record.future_metadata_sha256)
            future=jread(fp)['chart']['result'][0]
            for v in future.get('events',{}).get('splits',{}).values():
                if iso(v['date'])>='2022-01-01':chain.append((iso(v['date']),float(v['numerator'])/float(v['denominator'])))
        chain=sorted(set(chain));rawsplits[record.source_symbol]=chain
        factors=np.array([math.prod(r for day,r in chain if day>d) for d in g.date])
        if g.source_split_normalization_factor.notna().any():check('full split chain '+record.source_symbol,np.allclose(factors,g.source_split_normalization_factor,rtol=1e-12))
        execmask=g.execution_admitted
        for field in ['open','high','low','close']:
            check('nominal basis '+field+' '+record.source_symbol,np.allclose(g.loc[execmask,field+'_nominal'],g.loc[execmask,field+'_provider']*factors[execmask],rtol=1e-12))
            check('nominal quarantine '+field+' '+record.source_symbol,g.loc[~execmask,field+'_nominal'].isna().all())
        if g.analytical_admitted.any():
            check('no analytical calendar gaps '+record.source_symbol,all(pos[b]-pos[a]==1 for a,b in zip(g.date,g.date.iloc[1:])))
            check('no unresolved endpoint '+record.source_symbol,g.date.iloc[-1]=='2021-12-31')
            expected=g.adjusted_close.to_numpy()[1:]/g.adjusted_close.to_numpy()[:-1]-1
            check('daily returns without dividend duplication '+record.source_symbol,np.allclose(expected,g.return_adjusted_1d.iloc[1:],rtol=1e-12,atol=1e-12))
        counts['raw_price_rows_verified']+=len(g);counts['raw_price_sources_verified']+=1
        raw_hashes.append(dict(path=record.source_file,sha256=record.source_sha256))
    for row in master.itertuples(index=False):
        g=grouped.get(row.source_symbol)
        if g is None:continue
        check('master dates/keys '+row.source_symbol,(g.security_id==row.security_id).all() and (g.date>=row.valid_from).all() and (g.date<row.valid_to_exclusive).all())
    # Recompute source-normalized dividends from raw event amount and all later splits.
    consensus=pd.read_csv(div/'paydates_consensus.csv',keep_default_na=False)
    consensus_map={(r.provider_symbol,r.ex_date):r for r in consensus.itertuples(index=False)}
    parsed=pd.read_csv(div/'parsed_observations.csv',keep_default_na=False)
    html_cache={};currency_warnings=[]
    for e in events[events.event_type=='dividends'].itertuples(index=False):
        chain=rawsplits.get(e.source_symbol,[])
        if e.nominal_amount!='':check('cash source normalization '+e.source_symbol,math.isclose(float(e.nominal_amount),float(e.provider_amount)*math.prod(r for day,r in chain if day>e.event_date),rel_tol=1e-12))
        if not truth(e.cash_match):continue
        amt=float(e.cash_amount_independent);check('nominal cash independently agrees '+e.source_symbol,abs(amt-float(e.nominal_amount))<=max(.000051,abs(amt)*.00001))
        check('cash payment after exdate '+e.source_symbol,bool(e.payment_date) and e.payment_date>=e.event_date)
        check('cash source hash '+e.source_symbol,sha(ROOT/e.cash_source_file)==e.cash_source_sha256)
        if str(e.cash_source_tier).startswith('primary_issuer_cash_record'):
            overrides=pd.read_csv(base/'primary_cash_overrides.csv',keep_default_na=False)
            rows=overrides[(overrides.source_symbol==e.source_symbol)&(overrides.provider_ex_date==e.event_date)]
            check('primary override uniqueness '+e.source_symbol,len(rows)==1)
            if len(rows)==1:
                r=rows.iloc[0]
                check('primary override chronology '+e.source_symbol,r.declaration_date<e.event_date<=r.record_date<r.payment_date==e.payment_date)
                check('primary override amount '+e.source_symbol,float(r.nominal_amount)==amt)
                check('primary override proof file '+e.source_symbol,r.evidence_file==e.cash_source_file)
        elif e.cash_source_tier=='exchange_API_nominal_cash':
            data=jread(ROOT/e.cash_source_file);rows=data['data']['dividends']['rows'];matches=[r for r in rows if r.get('exOrEffDate') and r['exOrEffDate']!='N/A' and md(r['exOrEffDate'])==e.event_date]
            check('exchange cash raw match '+e.source_symbol,any(num(r['amount'])==amt and md(r['paymentDate'])==e.payment_date for r in matches))
        else:
            c=consensus_map[(e.provider_symbol,e.event_date)]
            check('secondary date consensus '+e.source_symbol,e.payment_date==c.pay_date and not truth(c.nominal_amount_admitted))
            check('secondary amount strictly from Digrin '+e.source_symbol,amt==float(c.digrin_amount_diagnostic) and e.cash_source_file==c.digrin_source_file)
            check('never dividendhistory nominal '+e.source_symbol,'dividendhistory_' not in e.cash_source_file)
            rawrows=parsed[(parsed.symbol==e.provider_symbol)&(parsed.ex_date==e.event_date)&(parsed.site=='digrin')]
            check('Digrin exact ex/pay raw observation '+e.source_symbol,len(rawrows)==1 and rawrows.iloc[0].pay_date==c.digrin_pay_dates)
            if len(rawrows)==1 and 'USD' not in rawrows.iloc[0].provider_amount_text:currency_warnings.append(dict(symbol=e.provider_symbol,ex_date=e.event_date,text=rawrows.iloc[0].provider_amount_text))
        counts['matched_cash_events_verified']+=1
    # Broad HTML parser independently checks five random symbols and both providers.
    div_manifest=jread(div/'component_manifest.json')
    for f in div_manifest['files']:check('dividend published file hash '+f['path'],sha(ROOT/f['path'])==f['sha256'])
    chosen=random.Random(20261117).sample(sorted(consensus.provider_symbol.unique().tolist()),5);samples=[]
    for symbol in chosen:
        for site in ['digrin','dividendhistory']:
            path=div/'raw'/f'{site}_{symbol}.html';parser=Rows();parser.feed(path.read_text(encoding='utf8'))
            expected_header=['Ex-dividend date','Payable date','Dividend amount (change)'] if site=='digrin' else ['Ex-Dividend Date','Payout Date','Cash Amount']
            check('dividend table header '+site+' '+symbol,any(r[:3]==expected_header for r in parser.rows))
            idx={(r[0],r[1]):r for r in parser.rows if len(r)>=3 and re.fullmatch(r'\d{4}-\d{2}-\d{2}',r[0]) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',r[1])}
            records=parsed[(parsed.symbol==symbol)&(parsed.site==site)]
            for r in records.itertuples(index=False):check('sample raw table row '+symbol,(r.ex_date,r.pay_date) in idx)
            samples.append(dict(symbol=symbol,site=site,source_file=path.relative_to(ROOT).as_posix(),sha256=sha(path),table_rows=len(records)))
    check('all secondary paydates have no nominal claim',(~consensus.nominal_amount_admitted.astype(str).str.lower().eq('true')).all())
    check('paydate metadata not a predictor',(~consensus.usable_as_signal_predictor.astype(str).str.lower().eq('true')).all())
    quarantine=pd.read_csv(div/'paydate_quarantine.csv',keep_default_na=False)
    unmatched={(r.provider_symbol,r.ex_date) for r in quarantine.itertuples(index=False)}
    check('no quarantined paydate admitted',not set(consensus_map)&unmatched)
    # Check execution dates occur strictly after every unresolved in-history blocker.
    for a in admission.itertuples(index=False):
        g=grouped.get(a.source_symbol)
        if g is None or not g.execution_admitted.any():continue
        start=g.loc[g.execution_admitted,'date'].min()
        if hasattr(a,'last_execution_blocker'):check('interval starts after blocker '+a.source_symbol,not a.last_execution_blocker or start>a.last_execution_blocker)
        inperiod_splits=events[(events.source_symbol==a.source_symbol)&(events.event_type=='splits')&(events.event_date>=start)&(events.event_date<='2021-12-31')]
        check('no unverified quantity event in execution '+a.source_symbol,all(a.source_symbol=='AAPL' and row.event_date in {'2014-06-09','2020-08-31'} for row in inperiod_splits.itertuples(index=False)))
        cash=events[(events.source_symbol==a.source_symbol)&(events.event_type=='dividends')&(events.event_date>=start)&(events.event_date<='2021-12-31')]
        check('all execution interval cash resolved '+a.source_symbol,cash.cash_match.astype(str).str.lower().eq('true').all())
    late=events[(events.event_type=='splits')&(events.event_date>'2021-12-31')]
    complex_events=events[events.event_classification.astype(str).str.contains('not_quantity_split')]
    counts.update(late_split_metadata_events=len(late),complex_normalization_events=len(complex_events),matched_cash_events=int(events.cash_match.astype(str).str.lower().eq('true').sum()),post2021_quote_rows=int((panel.date>'2021-12-31').sum()))
    check('source remains frozen throughout review',sha(base/'component_manifest.json')==manifest_hash)
    findings=[dict(severity='limitation',detail='Adjusted-close analytical lane is conditional vendor data and a reconstructed current cohort, not historical first-vintage membership or complete delisting coverage.'),dict(severity='limitation',detail='Two secondary payment-date vendors may share errors. Matched Digrin/Yahoo nominal amount supports scale consistency; it is not universal primary issuer certification.'),dict(severity='limitation',detail='Ordinary split-ratio candidates are not independent primary verification of every quantity-changing corporate action. Complex source factors are normalization metadata only.'),dict(severity='limitation',detail='Published payable dates can fall on weekends; actual broker receipt and spendable next-session cash remain explicit conventions.')]
    check('all admitted secondary cash is explicitly USD',not currency_warnings,currency_warnings)
    findings.append(dict(severity='reviewed_case',detail='Digrin APTV raw contains GBP entries. Actual consensus+Yahoo intersection had0 nonUSD events; no falsely admitted APTV cash was observed. Explicit USD gate now prevents accidental numeric matches.'))
    findings.append(dict(severity='primary_source_checked',url='https://investor.apple.com/dividend-history/',read_scope='2012-2013 cash rows and2014/2020 split rows',detail='Apple table explicitly uses nominal cash amounts, not split adjusted. Three cash override amounts/dates and split ratios7/4 agree with the issuer table. Ex-dates remain Yahoo-mapped because the issuer table shows declaration/record/payable rather than ex-date.'))
    result=dict(status='FAIL' if errors else 'PASS',admission_scope='PASS only for explicit conditional data lanes, not universal primary certification',errors=errors,findings=findings,counts=dict(counts),seed=20261117,samples=samples,price_manifest_sha256=manifest_hash,dividend_manifest_sha256=sha(div/'component_manifest.json'),code_sha256=sha(Path(__file__)),reviewed_code=[dict(path=p,sha256=sha(ROOT/p)) for p in ['tools/data_release/prices/build_release.py','tools/data_release/build_paydate_consensus.py']],models_fitted=0,raw_hashes=raw_hashes)
    (OUT/'review.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
    print(json.dumps({k:result[k] for k in ['status','errors','counts','samples']},ensure_ascii=True))
    if errors:raise SystemExit(1)
if __name__=='__main__':main()
