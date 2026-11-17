"""Independent offline QA using stdlib; never imports builders or model libraries."""
from pathlib import Path
from datetime import date,datetime
import csv,json,hashlib,re,html

ROOT=Path(__file__).resolve().parents[2]
checks=[]
def rows(name):
    with (ROOT/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def check(name,condition,count=1):
    checks.append({'name':name,'passed':bool(condition),'observations':count})
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

sessions=rows('data/release_v1/market_inputs/sessions.csv')
monthly=rows('data/release_v1/market_inputs/monthly_signals.csv')
bydate={r['session_date']:r for r in sessions}
check('unique3777daily_sessions',len(bydate)==len(sessions)==3777,len(sessions))
check('unique180monthly_sessions',len(monthly)==len({r['month'] for r in monthly})==180,len(monthly))
check('timestamps_strictly_after_actual_close',all(datetime.fromisoformat(r['daily_bar_available_at_utc'])>datetime.fromisoformat(r['close_at_utc']) for r in sessions),len(sessions))
check('monthly_timestamp_only_monthend',sum(bool(r['monthly_signal_at_utc']) for r in sessions)==180 and all((r['is_month_end']=='True')==bool(r['monthly_signal_at_utc']) for r in sessions),len(sessions))
check('actual_calendar_endpoints',all(r['session_date']==max(d for d in bydate if d.startswith(r['month'])) for r in monthly),len(monthly))
rf=rows('data/release_v1/market_inputs/cash_daily.csv')
check('RF_percent_divided100',all(abs(float(r['rf_percent'])/100-float(r['cash_return_fraction']))<1e-16 and r['usable_as_contemporaneous_signal_feature']=='False' for r in rf),len(rf))
rounding=rows('research/data_release_v1/market_inputs/rf_daily_monthly_rounding.csv')
check('RF_rounding_intervals_overlap',all(float(r['daily_rounding_lower'])<=float(r['cash_return_fraction'])+0.00005 and float(r['daily_rounding_upper'])>=float(r['cash_return_fraction'])-0.00005 for r in rounding),len(rounding))
bench=rows('data/release_v1/market_inputs/benchmark_daily.csv')
check('SPY_identical_sessions',set(r['date'] for r in bench)==set(bydate),len(bench))
check('SPY_total_return_recomputed',all(abs(float(bench[i]['adjusted_close'])/float(bench[i-1]['adjusted_close'])-1-float(bench[i]['total_return_proxy']))<1e-14 for i in range(1,len(bench))),len(bench)-1)

pay=rows('data/release_v1/dividends/paydates_consensus.csv')
source=rows('data/release_v1/dividends/source_register.csv')
pagecache={};bad=[];header_bad=[];sourcehash=0
for r in source:
    if not r['sha256']:continue
    path=ROOT/r['raw_file'];raw=path.read_text(encoding='utf8')
    if sha(path)!=r['sha256']:bad.append({'path':r['raw_file'],'reason':'source_hash'})
    sourcehash+=1
    extracted={}
    for tr in re.findall(r'<tr\b[^>]*>(.*?)</tr\s*>',raw,flags=re.I|re.S):
        cells=[' '.join(html.unescape(re.sub(r'<[^>]+>',' ',c)).split()) for c in re.findall(r'<t[dh]\b[^>]*>(.*?)</t[dh]\s*>',tr,flags=re.I|re.S)]
        if len(cells)>=3 and re.fullmatch(r'\d{4}-\d{2}-\d{2}',cells[0]) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',cells[1]):extracted.setdefault(cells[0],[]).append(cells[1])
    pagecache[r['raw_file']]=extracted
    # Evidence used must actually describe dividends/payment dates, not another ISO table.
    if int(r['parsed_rows']) and not (re.search(r'dividend',raw,re.I) and re.search(r'pay(?:ment|out|able)?\s*(?:date|</)',raw,re.I)):
        header_bad.append(r['raw_file'])
for r in pay:
    if r['pay_date_source_tier'].startswith('two_'):
        if r['digrin_currency_explicit']!='USD' or not re.search(r'\bUSD\b',r['digrin_amount_text']):bad.append({'symbol':r['provider_symbol'],'reason':'unconfirmed_currency_or_wrong_listing'})
        a=pagecache.get(r['digrin_source_file'],{}).get(r['ex_date'],[])
        b=pagecache.get(r['dividendhistory_source_file'],{}).get(r['ex_date'],[])
        if a!=[r['pay_date']] or b!=[r['pay_date']]:bad.append({'symbol':r['provider_symbol'],'ex_date':r['ex_date'],'reason':'raw_table_does_not_exactly_match'})
    else:
        prim=json.loads((ROOT/r['primary_source_file']).read_text(encoding='utf8'))
        if not any(f['symbol']==r['provider_symbol'] and f['ex_date']==r['ex_date'] and f['pay_date']==r['pay_date'] for f in prim['facts']):bad.append({'symbol':r['provider_symbol'],'reason':'primary_override_not_supported'})
check('dividend_source_hashes',not any(x['reason']=='source_hash' for x in bad),sourcehash)
check('separate_regex_parser_reproduces_paydates',not bad,len(pay))
check('paydate_columns_have_dividend_context',not header_bad,len(pagecache))
check('no_cash_amount_or_predictor_admission',all(r['usable_as_signal_predictor']=='False' and r['nominal_amount_admitted']=='False' for r in pay),len(pay))
check('cash_dates_valid_within_ex_window',all('2007-01-01'<=r['ex_date']<='2021-12-31' and 0<=(date.fromisoformat(r['pay_date'])-date.fromisoformat(r['ex_date'])).days<=180 for r in pay),len(pay))
check('cash_unique_symbol_ex',len({(r['provider_symbol'],r['ex_date']) for r in pay})==len(pay),len(pay))
pfe=[r for r in pay if r['provider_symbol']=='PFE' and r['ex_date']=='2021-05-06']
check('PFE_conflict_resolved_by_primary',len(pfe)==1 and pfe[0]['pay_date']=='2021-06-04' and pfe[0]['dividendhistory_pay_dates']=='2021-06-06' and pfe[0]['pay_date_source_tier']=='primary_issuer_override')
result={'status':'PASS' if all(c['passed'] for c in checks) else 'FAIL','checks':checks,'errors':bad,'header_context_errors':header_bad,'models_fitted':0,'method':'Separate stdlib regex source-table extraction; no builder imports. Calendar and RF arithmetic independently recomputed.'}
dest=ROOT/'research/data_release_v1/market_dividends_review.json'
dest.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({'status':result['status'],'checks':len(checks),'failed':[c['name'] for c in checks if not c['passed']],'errors':len(bad),'header_errors':len(header_bad),'paydates':len(pay)}))
raise SystemExit(result['status']!='PASS')
