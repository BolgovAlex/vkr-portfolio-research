"""Independent S04 verification: primary PDF cells, source transform and policy guards."""
from pathlib import Path
from decimal import Decimal as D
import csv,hashlib,json,re,subprocess,sys
from datetime import date,datetime,timezone

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from integration import corporate_events_i1 as B
from integration.event_research_i2 import FractionalResearchLedger,DistributionSession,CasePriceAdapter

OUT=ROOT/'archive/history/roadmap_review_20261117'/('i2_independent_review_r3.json' if '--r3' in sys.argv else 'i2_independent_review_r2.json' if '--r2' in sys.argv else 'i2_independent_review.json')
DATA=ROOT/'data/iterations/i2_resolution_20261117'
RESULT=ROOT/'research/iterations/i2_resolution_20261117'
checks=[]
def check(name,condition):checks.append({'check':name,'passed':bool(condition)})
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def expect(name,kind,fn):
    try:fn()
    except kind:check(name,True)
    else:check(name,False)
def evidence(day,phase=B.Phase.OPEN):return B.Evidence(B.EvidenceStatus.SYNTHETIC,'independent control',available_at=B.Moment(day,phase))
def price(value,day,phase=B.Phase.OPEN,executable=False):
    return B.Price(D(value),B.PriceBasis.NOMINAL,evidence(day,phase),observed_at=B.Moment(day,phase),executable=executable)
def make_session():
    l=FractionalResearchLedger([B.Instrument('PFE','PFE'),B.Instrument('VTRS','VTRS')],cash=0,positions={'PFE':100},marks={'PFE':price('37.33','2020-11-16',B.Phase.CLOSE)},as_of=B.Moment('2020-11-16',B.Phase.CLOSE))
    l.apply(B.SpinOff(event_id='distribution',when=B.Moment('2020-11-17',B.Phase.BEFORE_OPEN),evidence=evidence('2020-11-17',B.Phase.BEFORE_OPEN),parent_id='PFE',child_id='VTRS',ratio=D('.1240788849'),ex_date='2020-11-17',delivered=False))
    for i,(symbol,value) in enumerate([('PFE','36.49'),('VTRS','15.39')]):
        p=price(value,'2020-11-17');l.apply(B.SetMark(event_id='mark17'+symbol,when=B.Moment('2020-11-17',B.Phase.OPEN,i),evidence=p.evidence,instrument_id=symbol,price=p))
    return DistributionSession(l)
def reveal20(s):
    s.release('VTRS','2020-11-20',evidence('2020-11-20',B.Phase.BEFORE_OPEN))
    for i,(symbol,value) in enumerate([('PFE','36.75'),('VTRS','18.32')]):
        p=price(value,'2020-11-20');s._ledger.apply(B.SetMark(event_id='mark20'+symbol,when=B.Moment('2020-11-20',B.Phase.OPEN,i),evidence=p.evidence,instrument_id=symbol,price=p))


def main():
    assert not OUT.exists(),'Preserve previous review output'
    report=json.loads((RESULT/'test_report.json').read_text(encoding='utf8'))
    hashes={}
    hashes[(RESULT/'test_report.json').relative_to(ROOT).as_posix()]=digest(RESULT/'test_report.json')
    for name,h in report['code_hashes'].items():
        hashes[name]=digest(ROOT/name);check('reported_code_hash:'+name,hashes[name]==h)
    check('actual_author_test_report_passed',report['status']=='passed' and report['event_tests']==25 and report['OHLC_anchor_checks']==40)
    log=(RESULT/'test_log.txt').read_text(encoding='utf8')
    check('actual_author_25test_log', 'Ran 25 tests' in log and '\nOK' in log)
    i1=json.loads((ROOT/'runs/accounting_risk_bridge/report.json').read_text(encoding='utf8'))
    check('I1_70_tests_actual_prior_report',i1['status']=='passed_I1_acceptance' and i1['total_tests']==70)
    for name,h in i1['code_sha256'].items():check('I1_code_unchanged:'+name,digest(ROOT/name)==h)
    nominal=list(csv.DictReader((DATA/'nominal_2020_cases.csv').open(encoding='utf8')))
    idx={(x['ticker'],x['date']):x for x in nominal}
    check('234unique_case_rows',len(idx)==len(nominal)==234)
    for symbol,effective,expected in [('PFE','2020-11-17',D('1.054')),('AAPL','2020-08-31',D(4))]:
        source_path=ROOT/f'data/snapshot/stock_data_audit/yahoo_pilot_{symbol}.json'
        response=json.loads(source_path.read_text(encoding='utf8'))['chart']['result'][0]
        facts=[x for x in response['events']['splits'].values() if datetime.fromtimestamp(x['date'],timezone.utc).date().isoformat()==effective]
        check('source_provider_factor_unique:'+symbol,len(facts)==1)
        check('source_provider_factor_ratio:'+symbol,D(str(facts[0]['numerator']))/D(str(facts[0]['denominator']))==expected)
        hashes[source_path.relative_to(ROOT).as_posix()]=digest(source_path)
    source=list(csv.DictReader((ROOT/'data/pilot_us_stocks/prices_daily.csv').open(encoding='utf8')))
    sourceidx={(x['ticker'],x['date']):x for x in source}
    for key,row in idx.items():
        sym,day=key;factor=D(4) if sym=='AAPL' and day<'2020-08-31' else D('1.054') if sym=='PFE' and day<'2020-11-17' else D(1)
        for field in ['open','high','low','close']:
            check('source_reverse_transform:'+':'.join(key)+':'+field,D(row[field])==D(sourceidx[key][field])*factor)
    # Independent extraction from primary PDFs, never importing authored parser.
    independent=[]
    pdftotext=r'C:\Users\bolgo\AppData\Local\Programs\MiKTeX\miktex\bin\x64\pdftotext.exe'
    for p in sorted((DATA/'sources').glob('bvl_*.pdf')):
        day=p.stem[-8:];day=f'{day[:4]}-{day[4:6]}-{day[6:]}'
        text=subprocess.check_output([pdftotext,'-layout','-enc','UTF-8',str(p),'-']).decode('utf8')
        hashes[p.relative_to(ROOT).as_posix()]=digest(p)
        for page_no,page in enumerate(text.split('\f'),1):
            for line in page.splitlines():
                fields=line.split()
                if len(fields)<5 or fields[0] not in {'US7170811035','US0378331005'}:continue
                sym=fields[1]
                dates=[i for i,x in enumerate(fields) if re.fullmatch(r'\d{2}/\d{2}/\d{2}',x)]
                assert len(dates)==1,(p,sym,line)
                values=fields[dates[0]+1:dates[0]+5]
                for name,value in zip(['open','close','high','low'],values):
                    delta=abs(D(idx[(sym,day)][name])-D(value))
                    check('primary_PDF_anchor:'+sym+':'+day+':'+name,delta<=D('.0051'))
                    independent.append({'symbol':sym,'day':day,'field':name,'primary_value':value,'difference_usd':str(delta),'page':page_no,'source_pdf':p.relative_to(ROOT).as_posix()})
    check('40primary_cells_10symbol_days',len(independent)==40 and len({(x['symbol'],x['day']) for x in independent})==10)
    s=make_session();st,nav=s.retrospective_state()
    check('parent_quantity_unchanged',st.positions['PFE']==100)
    check('child_fractional_security_quantity',st.positions['VTRS']==D('12.40788849'))
    check('no_CIL_receivable_or_cash',not st.receivables and st.cash==0)
    check('child_locked_before_delivery',st.sellable.get('VTRS',0)==0)
    check('nominal_NAV_independent_arithmetic',nav.total==D(100)*D('36.49')+D('12.40788849')*D('15.39'))
    for day in ['2020-11-17','2020-11-18','2020-11-19']:
        expect('blackout_policy_'+day,B.UnconfirmedData,lambda d=day:s.policy_snapshot(d))
    expect('cannot_disable_exact_term_blackout',B.UnconfirmedData,lambda:DistributionSession(s._ledger,usable_from='2020-11-17',delivery_day='2020-11-17'))
    expect('cannot_shift_blackout_later',B.UnconfirmedData,lambda:DistributionSession(s._ledger,blackout_from='2020-11-18'))
    expect('no_early_delivery',B.UnavailableSale,lambda:s.release('VTRS','2020-11-19',evidence('2020-11-19')))
    other=make_session();reveal20(s)
    check('separate_paths_no_shared_delivery',other._ledger.state.sellable.get('VTRS',0)==0 and s._ledger.state.sellable['VTRS']==D('12.40788849'))
    p=price('36.75','2020-11-20',executable=True)
    before=s._ledger.state
    unknown=B.Price(D('36.75'),B.PriceBasis.NOMINAL,evidence('2020-11-20'),executable=True)
    action=lambda px,event:B.Trade(event_id=event,when=B.Moment('2020-11-20',B.Phase.TRADE),evidence=px.evidence,instrument_id='PFE',quantity=-1,price=px)
    expect('undated_price_rejected',B.UnconfirmedData,lambda:s.policy_trade(action(unknown,'undated')))
    future=price('99','2020-11-20',B.Phase.CLOSE,True)
    expect('future_Close_cannot_fill_Trade',B.UnconfirmedData,lambda:s.policy_trade(action(future,'future')))
    check('rejected_trades_preserve_state',s._ledger.state==before)
    before_journal=s._ledger.journal
    for kind,available in [('undated',None),('future',B.Moment('2020-11-20',B.Phase.CLOSE))]:
        event=B.Trade(event_id='invalid_order_'+kind,when=B.Moment('2020-11-20',B.Phase.TRADE),
            evidence=B.Evidence(B.EvidenceStatus.SYNTHETIC,'independent invalid order evidence',available_at=available),
            instrument_id='PFE',quantity=-1,price=p)
        expect('order_evidence_'+kind+'_rejected',B.UnconfirmedData,lambda e=event:s.policy_trade(e))
        check('order_evidence_'+kind+'_atomic',s._ledger.state==before and s._ledger.journal==before_journal)
    s.policy_trade(action(p,'valid_parent_sale'))
    check('negative_quantity_valid_sale_is_not_forbidden',s._ledger.state.positions['PFE']==99 and s._ledger.state.cash==D('36.75'))
    adapter=CasePriceAdapter()
    expect('adjusted_close_not_executable',B.PriceBasisError,lambda:adapter.price('PFE','2020-11-16','adjclose'))
    expect('VTRS_proxy_not_an_admitted_fill',B.UnconfirmedData,lambda:adapter.price('VTRS','2020-11-20'))
    expect('whole_broker_mode_unsupported',B.UnsupportedConvention,lambda:FractionalResearchLedger([],cash=0,data_mode=B.DataMode.HISTORICAL))
    whole=B.Ledger([B.Instrument('PFE','PFE')],cash=0)
    expect('whole_ledger_not_silently_converted',B.UnsupportedConvention,lambda:DistributionSession(whole))
    incomplete=FractionalResearchLedger([B.Instrument('PFE','PFE')],cash=0,positions={'PFE':1})
    expect('unknown_NAV_fails_not_partial_capital',B.IncompleteValuation,lambda:incomplete.valuation())
    # Inspect a saved visual: table23 headers identify US$ Open/Close/High/Low;
    # PFE row onNov17 also shows priorNov16close37.33. This was read via view_image.
    failures=[x for x in checks if not x['passed']]
    result={'status':'passed' if not failures else 'failed','scope':'Independent S04 PDF-cell/source-transform and executable policy-guard review, not a broker-account reconstruction or global nominal-market admission',
        'code_input_hashes':hashes,'checks_count':len(checks),'checks':checks,'failed_checks':failures,'independent_primary_cells':independent,
        'primary_visual_inspection':'bvl_20201117_page16.png inspected: table23foreign exchanges, USDcolumns Open Close High Low; PFE prior37.33, current36.49/36.04/36.5/35.82',
        'issues_found_and_resolved':['Root found undated execution price bypass; author guarded observation/evidence timing.','Review found configurable blackout bypass; author bound this case to Nov17blackout/Nov20exact-term usability.','Final author selfreview found order-evidence timing hole; unknown/future order evidence now rejects atomically.'],
        'limits':['DeliveryNov20 is a stated research convention, not proved broker delivery.','Continuous VTRS entitlement replaces fractional cash only in this separate model; no fabricated actual CIL.','Forty independent primary cells validate the case transform, not every cell of a global stock history.','Exact proprietary Nasdaq adjustment remains unknown and that segment is rejected.','No repeated I1/full authored test run: existing actual70+25logs and matching code hashes checked; this review independently executed additional controls.']}
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({'status':result['status'],'checks':len(checks),'failures':failures,'primary_cells':len(independent)}))
    return bool(failures)


if __name__=='__main__':raise SystemExit(main())
