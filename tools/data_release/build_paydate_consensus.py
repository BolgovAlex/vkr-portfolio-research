"""Retrospective cash-date evidence. No price features and no model fitting."""
from pathlib import Path
from html.parser import HTMLParser
from datetime import date,datetime,timezone
import csv,json,re,hashlib

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'data/release_v1/dividends'
RAW=OUT/'raw'
REPORT=ROOT/'research/data_release_v1/dividends'

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,obj):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
def csvout(p,rows,fields):
    with p.open('w',encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)

class TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.rows=[];self.row=None;self.cell=None;self.headers=[];self.title=[];self.in_title=False
    def handle_starttag(self,tag,attrs):
        if tag=='title':self.in_title=True
        if tag=='tr':self.row=[]
        if tag in ('td','th') and self.row is not None:self.cell=[]
    def handle_data(self,data):
        if self.cell is not None:self.cell.append(data)
        if self.in_title:self.title.append(data)
    def handle_endtag(self,tag):
        if tag=='title':self.in_title=False
        if tag in ('td','th') and self.cell is not None:
            self.row.append(' '.join(' '.join(self.cell).split()));self.cell=None
        if tag=='tr' and self.row is not None:
            self.rows.append(self.row);self.row=None;self.cell=None

def parse_page(path):
    parser=TableParser();parser.feed(path.read_text(encoding='utf8'))
    parsed=[];invalid=[]
    for cells in parser.rows:
        if len(cells)<3 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',cells[0]):continue
        # Avoid all valuation/earnings/price tables: strict two ISO dates and amount cell.
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',cells[1]):
            if '2007-01-01'<=cells[0]<='2021-12-31':invalid.append({'ex_date':cells[0],'reason':'payment_date_absent','cells':json.dumps(cells)})
            continue
        try:
            ex=date.fromisoformat(cells[0]);pay=date.fromisoformat(cells[1])
        except ValueError:continue
        if not '2007-01-01'<=ex.isoformat()<='2021-12-31':continue
        amount=re.search(r'(?:US\$|\$)?\s*([0-9]+(?:\.[0-9]+)?)',cells[2].replace(',',''))
        if not amount:
            invalid.append({'ex_date':ex.isoformat(),'reason':'amount_absent','cells':json.dumps(cells)});continue
        if pay<ex or (pay-ex).days>180:
            invalid.append({'ex_date':ex.isoformat(),'reason':'payment_before_ex_or_over180days','cells':json.dumps(cells)});continue
        currency=re.search(r'\b(USD|GBP|EUR|CAD|CHF|AUD|SEK|DKK|NOK|GBp)\b',cells[2])
        parsed.append({'ex_date':ex.isoformat(),'pay_date':pay.isoformat(),'provider_amount_diagnostic':float(amount[1]),'provider_amount_text':cells[2],'provider_currency_explicit':currency[1] if currency else ''})
    return parsed,invalid,' '.join(parser.title)

def main():
    REPORT.mkdir(parents=True,exist_ok=True)
    queue=list(csv.DictReader((OUT/'request_queue.csv').open(encoding='utf8')))
    observations=[];sources=[];invalid=[]
    for request in queue:
        # Rebase absolute collection paths so a clone is portable.
        path=RAW/Path(request['raw_file']).name
        meta_path=Path(str(path)+'.metadata.json')
        meta=json.loads(meta_path.read_text(encoding='utf-8-sig')) if meta_path.exists() else {}
        status=meta.get('status','not_collected')
        rec={k:request[k] for k in ('symbol','source_symbol','site','url')}
        rec.update({'status':status,'http_status':meta.get('http_status'),'raw_file':path.relative_to(ROOT).as_posix(),'sha256':'','parsed_rows':0})
        if path.exists():
            rec['sha256']=sha(path)
            assert not meta.get('sha256') or rec['sha256']==meta['sha256']
            parsed,bad,title=parse_page(path);rec['title']=title;rec['parsed_rows']=len(parsed)
            for r in parsed:observations.append({**rec,**r})
            for r in bad:invalid.append({**rec,**r})
        sources.append(rec)
    indexed={}
    for obs in observations:indexed.setdefault((obs['symbol'],obs['ex_date']),{}).setdefault(obs['site'],[]).append(obs)
    admitted=[];quarantine=[]
    primary=json.loads((OUT/'pfe_primary_check.json').read_text(encoding='utf8'))
    overrides={(r['symbol'],r['ex_date']):r for r in primary['facts']}
    for (symbol,ex),sites in sorted(indexed.items()):
        a=sites.get('digrin',[]);b=sites.get('dividendhistory',[])
        a_dates={r['pay_date'] for r in a};b_dates={r['pay_date'] for r in b}
        base={'provider_symbol':symbol,'ex_date':ex,'digrin_pay_dates':'|'.join(sorted(a_dates)),'dividendhistory_pay_dates':'|'.join(sorted(b_dates)),
              'digrin_amount_diagnostic':a[0]['provider_amount_diagnostic'] if len(a)==1 else '',
              'dividendhistory_amount_diagnostic':b[0]['provider_amount_diagnostic'] if len(b)==1 else '',
              'digrin_currency_explicit':a[0]['provider_currency_explicit'] if len(a)==1 else '',
              'digrin_amount_text':a[0]['provider_amount_text'] if len(a)==1 else '',
              'digrin_source_file':a[0]['raw_file'] if a else '', 'dividendhistory_source_file':b[0]['raw_file'] if b else '',
              'digrin_sha256':a[0]['sha256'] if a else '', 'dividendhistory_sha256':b[0]['sha256'] if b else '',
              'usable_as_signal_predictor':False,'nominal_amount_admitted':False}
        if (symbol,ex) in overrides:
            o=overrides[(symbol,ex)]
            admitted.append({**base,'pay_date':o['pay_date'],'pay_date_source_tier':'primary_issuer_override','primary_source_file':'data/release_v1/dividends/pfe_primary_check.json','reason':'primary_resolves_secondary_disagreement'})
        elif len(a)==len(b)==1 and a_dates==b_dates and a[0]['provider_currency_explicit']=='USD':
            admitted.append({**base,'pay_date':a[0]['pay_date'],'pay_date_source_tier':'two_secondary_vendors_agree_not_primary_certification','primary_source_file':'','reason':'exact_ex_and_pay_date_agreement'})
        else:
            reason='payment_date_disagreement' if a and b else 'only_one_vendor_has_event'
            if len(a)>1 or len(b)>1:reason='duplicate_ex_date_requires_manual_resolution'
            if len(a)==1 and a[0]['provider_currency_explicit']!='USD':reason='digrin_currency_not_explicit_USD_or_wrong_listing'
            quarantine.append({**base,'reason':reason})
    fields=['provider_symbol','ex_date','pay_date','pay_date_source_tier','primary_source_file','digrin_pay_dates','dividendhistory_pay_dates','digrin_amount_diagnostic','dividendhistory_amount_diagnostic','digrin_currency_explicit','digrin_amount_text','digrin_source_file','dividendhistory_source_file','digrin_sha256','dividendhistory_sha256','usable_as_signal_predictor','nominal_amount_admitted','reason']
    csvout(OUT/'paydates_consensus.csv',admitted,fields)
    csvout(OUT/'paydate_quarantine.csv',quarantine,[c for c in fields if c not in ('pay_date','pay_date_source_tier','primary_source_file')])
    csvout(OUT/'source_register.csv',sources,['symbol','source_symbol','site','url','status','http_status','raw_file','sha256','parsed_rows','title'])
    csvout(OUT/'parsed_observations.csv',observations,['symbol','source_symbol','site','url','raw_file','sha256','ex_date','pay_date','provider_amount_diagnostic','provider_amount_text','provider_currency_explicit'])
    csvout(OUT/'invalid_rows.csv',invalid,['symbol','site','raw_file','ex_date','reason','cells'])
    assert len({(r['provider_symbol'],r['ex_date']) for r in admitted})==len(admitted)
    assert all(r['pay_date']>=r['ex_date'] and r['usable_as_signal_predictor'] is False for r in admitted)
    assert all(r['digrin_pay_dates']==r['dividendhistory_pay_dates']==r['pay_date'] and r['digrin_currency_explicit']=='USD' for r in admitted if r['pay_date_source_tier'].startswith('two_'))
    summary={'status':'passed','requested_pages':len(queue),'downloaded_pages':sum(bool(s['sha256']) for s in sources),'parsed_observations':len(observations),'admitted_pay_dates':len(admitted),'admitted_symbols':len({r['provider_symbol'] for r in admitted}),'quarantined_events':len(quarantine),'invalid_date_rows':len(invalid),'primary_overrides':sum(r['pay_date_source_tier']=='primary_issuer_override' for r in admitted),'models_fitted':0}
    dump(REPORT/'checks.json',summary)
    dump(REPORT/'contract.json',{'use':'Retrospective accounting metadata only. No forecast availability assertion. Nominal cash amount must separately match daily Yahoo or issuer primary evidence. Dividendhistory amounts are never used as nominal cash.','tier':'Two public secondary vendors can share errors; consensus is conditional evidence, not primary issuer certification. Conflicts/missing dates excluded unless explicit primary override.','payment':'Published issuer payable date can be a weekend. Spendable cash is moved to the next eligible trading session under an explicit convention, not claimed broker observation.','duplicates':'Duplicate same-ex-date rows quarantined, not summed or silently chosen.','future':'Ex-date must lie2007-2021; payment can settle a historical entitlement after terminal date; no future price or fundamental features are ingested.','no_dividend_inference':'Missing a vendor table never proves that a company paid no dividends.'})
    files=[p for p in OUT.iterdir() if p.is_file() and p.suffix!='.json']+[OUT/'pfe_primary_check.json',REPORT/'checks.json',REPORT/'contract.json']
    dump(OUT/'component_manifest.json',{'component':'dividends','created_at':datetime.now(timezone.utc).isoformat(),'counts':summary,'code_sha256':sha(Path(__file__)),'pointers':{'paydates':'data/release_v1/dividends/paydates_consensus.csv','quarantine':'data/release_v1/dividends/paydate_quarantine.csv'},'files':[{'path':p.relative_to(ROOT).as_posix(),'sha256':sha(p),'bytes':p.stat().st_size} for p in files]})
    print(json.dumps(summary))

if __name__=='__main__':main()
