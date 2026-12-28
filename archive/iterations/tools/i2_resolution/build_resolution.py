from pathlib import Path
from decimal import Decimal as D
from datetime import datetime, timezone
import csv, json, re, hashlib, sys, unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
DATA=ROOT/'data/iterations/i2_resolution_20261117'
OUT=ROOT/'research/iterations/i2_resolution_20261117'

def dump(p,d):p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def main():
    OUT.mkdir(exist_ok=True,parents=True)
    source_factor_checks=[]
    for symbol,effective,ratio in [('PFE','2020-11-17',D('1.054')),('AAPL','2020-08-31',D('4'))]:
        source=ROOT/f'.research_work/stock_data_audit/yahoo_pilot_{symbol}.json'
        api=json.loads(source.read_text(encoding='utf8'))['chart']['result'][0]
        in2020=[x for x in api['events']['splits'].values() if datetime.fromtimestamp(x['date'],timezone.utc).year==2020]
        assert len(in2020)==1
        fact=in2020[0]
        assert datetime.fromtimestamp(fact['date'],timezone.utc).date().isoformat()==effective
        assert D(str(fact['numerator']))/D(str(fact['denominator']))==ratio
        source_factor_checks.append({'symbol':symbol,'effective':effective,'ratio':str(ratio),'provider_split_record':fact,'raw_file':source.relative_to(ROOT).as_posix(),'raw_sha256':digest(source),'not_actual_PFE_quantity_split':symbol=='PFE'})
    dump(OUT/'source_factor_checks.json',{'status':'passed','checks':source_factor_checks})
    rows=list(csv.DictReader((ROOT/'data/pilot_us_stocks/prices_daily.csv').open(encoding='utf8')))
    nominal=[]
    for x in rows:
        if x['ticker'] not in {'AAPL','PFE'} or not '2020-07-01'<=x['date']<='2020-12-15':continue
        factor=D('4') if x['ticker']=='AAPL' and x['date']<'2020-08-31' else D('1.054') if x['ticker']=='PFE' and x['date']<'2020-11-17' else D(1)
        nominal.append({'ticker':x['ticker'],'date':x['date'],**{k:str(D(x[k])*factor) for k in ['open','high','low','close']},'reverse_factor':str(factor),'basis':'reconstructed_nominal_case_validated','source':'yahoo_pilot_'+x['ticker'],'volume_admitted':False})
    with (DATA/'nominal_2020_cases.csv').open('w',encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(nominal[0]));w.writeheader();w.writerows(nominal)
    index={(x['ticker'],x['date']):x for x in nominal};anchors=[]
    for p in sorted((DATA/'sources').glob('bvl_*.txt')):
        day=datetime.strptime(p.stem.split('_')[1],'%Y%m%d').date().isoformat()
        for page_no,page in enumerate(p.read_text(encoding='utf8').split('\f'),1):
            for line in page.splitlines():
                match=re.match(r'^\s*US(?:7170811035|0378331005)\s+(PFE|AAPL)\s',line)
                m=re.search(r'\d{2}/\d{2}/\d{2}\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)',line)
                if match and m:
                    sym=match[1]
                    for field,number in zip(['open','close','high','low'],m.groups()):
                        actual=D(index[(sym,day)][field]);diff=abs(actual-D(number))
                        anchors.append({'ticker':sym,'date':day,'field':field,'source_value':number,'reconstructed':str(actual),'difference':str(diff),'tolerance':'0.0051','passed':diff<=D('.0051'),'pdf':str(p.with_suffix('.pdf').relative_to(ROOT)),'page':page_no})
    assert len(anchors)==40 and all(x['passed'] for x in anchors),[x for x in anchors if not x['passed']]
    dump(OUT/'nominal_anchor_checks.json',{'status':'passed','checks':anchors,'scope':'Forty OHLC cells in ten symbol-days from contemporary BVL foreign-market tables; full 234-row input is deterministic reverse split normalization, not independently quoted cell-by-cell'})
    ratio=D('.1240788849')
    contract={'status':'completed_case_research_contract','mode':'continuous_nominal_shares_delayed_delivery_blackout','research_policy_inputs_blocked_dates':['2020-11-17','2020-11-18','2020-11-19'],
        'exact_terms_usable_from':'2020-11-20','delivery_assumption':'all continuousVTRS units released2020-11-20 beforeOpen; model parameter, not observed broker delivery',
        'fractional_cash':'No cash-in-lieu in continuous model. A fractional security is held; actual whole-share broker mode remains unsupported without CIL/delivery records.',
        'ordinary_dividends':'known nominal amounts, separately dated entitlement and payment; no dividend added to adjusted-return series',
        'reconstruction':'Yahoo historical O/H/L/C reverse source-declared synthetic split factors; AAPL4 beforeAug31, PFE1.054 beforeNov17. No Nasdaq-derived multiplier.',
        'price_anchor_scope':'40 independent primary OHLC cells on five dates for AAPL/PFE, tolerance0.0051USD; source volumes excluded',
        'VTRS':'postNov17Nasdaq price observations may be valuation proxies; no preNov17 regular-way fills, no VTRS execution admission from these proxies',
        'Nasdaq_pre_distribution':'excluded from nominal execution: differs from contemporaneous unadjusted prices; internal vendor adjustment formula not established',
        'first_vintage':'not established; source snapshot current, primary historical bulletins archived, no claim of untouched final test',
        'whole_broker_account_reconstruction':False,'global_nominal_equity_panel_admitted':False}
    dump(OUT/'research_contract.json',contract)
    sources=[{'url':'https://documents.bvl.com.pe/pubdif/boldia/'+p.stem.split('_')[1]+'.pdf','file':p.relative_to(ROOT).as_posix(),'sha256':digest(p),'read':'foreign exchange quote tables, rowsAAPL/PFE, OHLC with headings inspected'} for p in (DATA/'sources').glob('bvl_*.pdf')]
    sources.append({'url':'https://s206.q4cdn.com/795948973/files/doc_downloads/viatris/Canadian-Investors-3.23.2021-Update.pdf','file':(DATA/'sources/pfizer_canadian_20210323.pdf').relative_to(ROOT).as_posix(),'sha256':digest(DATA/'sources/pfizer_canadian_20210323.pdf'),'read':'page1footnote1 unadjustedPFEclose37.33; tax-price subtraction formula;VTRSV15.66WI, not regular-wayVTRS'})
    sources.append({'url':'https://finance.yahoo.com/quote/PFE/history/','read':'Close explicitly split-adjusted; localYahoochart splits records1054:1000; reconstruction empirically validated independently in all four OHLC fields'})
    dump(OUT/'sources.json',sources)
    comparison=list(csv.DictReader((ROOT/'research/iterations/i2_data_20261117/provider_price_comparison.csv').open()))
    actual=D(index[('PFE','2020-11-16')]['close'])
    assert abs(actual-D('37.33'))<D('.00001')
    dump(OUT/'price_resolution.json',{'nominal_PFE_close_20201116':str(actual),'primary_nominal_close':'37.33','Yahoo_close':'35.417457580566406','Yahoo_source_factor':'1.054','Nasdaq_close':'36.489','tax_ex_distribution_value':str(D('37.33')-D('.124079')*D('15.66')),
        'explanation':'Yahoo is backward split-normalized with a synthetic1054:1000 price factor, not an increase in actual PFE shares. Nasdaq is differently normalized before the event and does not equal issuer unadjusted or issuer tax ex-value. Use validated Yahoo reverse transform; do not reconcile vendors by arbitrary fitting.',
        'unresolved_vendor_detail':'Exact proprietary Nasdaq backward adjustment formula remains unknown; this provider segment is rejected, not repaired.'})
    print(json.dumps({'status':'nominal_case_reconstruction_passed','rows':len(nominal),'independent_OHLC_checks':len(anchors)}))

if __name__=='__main__':main()
