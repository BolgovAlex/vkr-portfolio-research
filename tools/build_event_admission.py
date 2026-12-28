"""Build canonical event inputs and audit price bases; never infer nominal fills."""
from pathlib import Path
from decimal import Decimal as D
from datetime import datetime, timezone
import csv
import json
import hashlib

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data/validated_pilot'
REPORT = ROOT / 'research/iterations/i2_data_20261117'


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf8')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    current=ROOT/'research/contracts/data_admission.json'
    if current.exists() and json.loads(current.read_text(encoding='utf8')).get('canonical_stage')=='S04':
        raise SystemExit('Historical partial-audit builder: current S04 admission is preserved. Use tools/i2_resolution/build_resolution.py for the supported case mode.')
    OUT.mkdir(exist_ok=True, parents=True)
    REPORT.mkdir(exist_ok=True, parents=True)
    sources = {
        'apple': {'url': 'https://investor.apple.com/dividend-history/default.aspx', 'read': '2020 rows and unadjusted dividend amount convention; web tool 2026-11-17', 'direct_snapshot': 'HTTP403; web content readable'},
        'pfe_complete': {'url': 'https://www.pfizer.com/news/press-release/press-release-detail/pfizer-completes-transaction-combine-its-upjohn-business', 'publication_date': '2020-11-16', 'read': 'distribution ratio approximate0.124079; parent quantities unchanged; VTRS regular trading startsNov17'},
        'pfe_rights': {'url': 'https://www.pfizer.com/news/press-release/press-release-detail/pfizer-announces-details-when-issued-and-ex-distribution', 'publication_date': '2020-11-05', 'read': 'regular-way rights attached throughNov16; ex-distribution beginsNov17; WI regimes distinct'},
        'occ_ratio': {'url': 'https://infomemo.theocc.com/infomemos?number=47861', 'publication_date': '2020-11-19', 'read': 'page1 lines0-21: final ratio0.1240788849; fractional cash unknown; separate CUSIPs', 'direct_snapshot': 'HTTP403; PDF text read through web tool'},
        'aapl_ex_notice': {'url':'https://www.nasdaq.com/articles/apple-inc.-aapl-ex-dividend-date-scheduled-for-august-07-2020-2020-08-06','publication_date':'2020-08-06','read':'lines8-12: exAug7, cash0.82 payableAug13, previousAug5close440.25'},
        'pfe_dividends': {'url':'https://investors.pfizer.com/Investors/stock-dividend/dividend-split-history/default.aspx','read':'2020cashdividend table; exact historical announcement times not admitted here'},
        'aapl_price_raw': {'path':'data/snapshot/stock_data_audit/nasdaq_full_AAPL.json','sha256':digest(ROOT/'data/snapshot/stock_data_audit/nasdaq_full_AAPL.json')},
    }
    dump(REPORT/'source_register.json', sources)
    events = [
        {'id':'aapl_cash_aug2020','type':'cash_dividend','instrument_id':'US0378331005','ex_date':'2020-08-07','record_date':'2020-08-10','payable_date':'2020-08-13','amount_nominal_usd':'0.82','source':'apple','availability':'declaration2020-07-30; exdate from Nasdaq2020-08-06 notice','price_basis_required':'nominal_old_share'},
        {'id':'aapl_split2020','type':'split','instrument_id':'US0378331005','record_date':'2020-08-24','legal_date':'2020-08-28','trading_effective_date':'2020-08-31','ratio':'4','source':'apple','availability':'declaration2020-07-30'},
        {'id':'aapl_cash_nov2020','type':'cash_dividend','instrument_id':'US0378331005','ex_date':'2020-11-06','record_date':'2020-11-09','payable_date':'2020-11-12','amount_nominal_usd':'0.205','source':'apple','availability':'declaration2020-10-29'},
        {'id':'pfe_cash_aug2020','type':'cash_dividend','instrument_id':'US7170811035','ex_date':'2020-07-30','payable_date':'2020-09-01','amount_nominal_usd':'0.38','source':'pfe_dividends','availability':'historical publication time unadmitted; retrospective event only'},
        {'id':'pfe_cash_nov2020','type':'cash_dividend','instrument_id':'US7170811035','ex_date':'2020-11-05','payable_date':'2020-12-01','amount_nominal_usd':'0.38','source':'pfe_dividends','availability':'historical publication time unadmitted; retrospective event only'},
        {'id':'pfe_upjohn2020','type':'spinoff','parent_id':'US7170811035','child_id':'US92556V1061','legal_distribution_date':'2020-11-16','rights_detach_date':'2020-11-17','record_date':'2020-11-13','ratio_exact':'0.1240788849','ratio_approximate':'0.124079','approximate_publication_date':'2020-11-16','exact_publication_date':'2020-11-19','exact_decision_available_from_conservative':'2020-11-20','source':'occ_ratio','parent_quantity_multiplier':'1','fractional_cash_amount':None,'broker_delivery_date':None,'forecast_input_on_ex_date_admitted':False},
    ]
    (OUT/'events.jsonl').write_text(''.join(json.dumps(x, ensure_ascii=False)+'\n' for x in events), encoding='utf8')
    with (OUT/'instruments.csv').open('w',newline='',encoding='utf8') as stream:
        writer=csv.writer(stream);writer.writerow(['instrument_id','symbol','currency','cusip'])
        writer.writerows([['US0378331005','AAPL','USD','037833100'],['US7170811035','PFE','USD','717081103'],['US92556V1061','VTRS','USD','92556V106']])
    observations=[]
    for ticker in ['AAPL','PFE','VTRS']:
        path=(ROOT/'data/snapshot/stock_data_audit/nasdaq_full_AAPL.json' if ticker=='AAPL' else OUT/'raw'/f'{ticker}_nasdaq_full.json')
        raw=json.loads(path.read_text(encoding='utf8'))
        for row in raw['data']['tradesTable']['rows']:
            day=datetime.strptime(row['date'],'%m/%d/%Y').date().isoformat()
            if not '2020-07-01' <= day <= '2020-12-15':continue
            item={'date':day,'ticker':ticker,**{key:str(D(row[key].replace('$','').replace(',',''))) for key in ['open','high','low','close']},'basis':'provider_historical_basis_unadmitted','executable':False,'source_path':path.relative_to(ROOT).as_posix()}
            observations.append(item)
    observations.sort(key=lambda r:(r['date'],r['ticker']))
    with (OUT/'prices_candidate.csv').open('w',newline='',encoding='utf8') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(observations[0]));writer.writeheader();writer.writerows(observations)
    rows=list(csv.DictReader((ROOT/'data/pilot_us_stocks/prices_daily.csv').open(encoding='utf8')))
    yahoo={(x['ticker'],x['date']):x for x in rows if '2020-07-01' <= x['date'] <= '2020-12-15'}
    comparisons=[]
    for item in observations:
        key=(item['ticker'],item['date'])
        if key in yahoo:
            comparisons.append({'ticker':key[0],'date':key[1],'nasdaq_close':item['close'],'yahoo_close':yahoo[key]['close'],'ratio':str(D(item['close'])/D(yahoo[key]['close']))})
    with (REPORT/'provider_price_comparison.csv').open('w',newline='',encoding='utf8') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(comparisons[0]));writer.writeheader();writer.writerows(comparisons)
    # Independent amount arithmetic, not a fabricated historical cash account.
    checks={
        'aapl_august_entitlement_100_old':str(D(100)*D('.82')),
        'aapl_august_entitlement_in_split_units':str(D(400)*D('.205')),
        'aapl_post_split_quantity_100_old':str(D(100)*4),
        'pfe_parent_quantity_100':str(D(100)),
        'vtrs_total_entitlement_per100pfe':str(D(100)*D('.1240788849')),
        'vtrs_whole_units_per100pfe':'12',
        'vtrs_fraction_per100pfe':str(D(100)*D('.1240788849')-12),
        'approximate_ratio_cannot_replace_exact':D(100)*D('.124079') != D(100)*D('.1240788849'),
        'cash_in_lieu_not_assumed_zero':events[-1]['fractional_cash_amount'] is None,
        'pfe1054_rejected_as_split':events[-1]['parent_quantity_multiplier']=='1',
        'exact_ratio_unavailable_to_nov17_decision':events[-1]['exact_decision_available_from_conservative']>'2020-11-17',
    }
    assert D(checks['aapl_august_entitlement_100_old'])==D(checks['aapl_august_entitlement_in_split_units'])
    assert checks['vtrs_total_entitlement_per100pfe']=='12.4078884900'
    dump(REPORT/'independent_event_arithmetic.json',{'status':'passed','checks':checks,'scope':'Actual published event parameters, hypothetical quantities, no market-price or historical cash-account admission'})
    conventions={
        'currency':'USD','quantity_primary':'historical nominal units','adjusted_close':'forecast-return proxy only, never executable; do not add dividend cash to total-return proxy',
        'calendar':'BEFORE_OPEN corporate action -> OPEN -> TRADE -> CLOSE -> PAYMENT; close unavailable to opening instruction',
        'execution':'verified nominal Open required; no adjusted or unknown basis fills',
        'cash':'T+0 trade cash is an explicit research approximation; dividend at payment phase cannot fund earlier trade',
        'reserve':'not tradable; settled inflows allocated by fixed episode active fraction; receivables never settled cash',
        'spinoff':'PFE unchanged, VTRS separate; held external assets persist outside selection universe',
        'whole_mode':'12VTRS plus unknown CIL for100PFE; unknown CIL stops NAV, no zero-imputation',
        'continuous_research_mode':'fractional holdings are a separate model assumption, never a claim of actual broker fractional delivery',
        'availability':'effective, publication, conservative decision availability, delivery and cash availability stored separately; later exact ratio cannot enter earlier forecast',
        'scenario_generator':{'basis':'joint nominal ex-event price paths plus explicitly modeled future cash/events','event_knowledge':'future realized event list not exposed to policy; only simulated announcements according to defined publication mechanism','prohibition':'total-return shock plus separately added dividends/spinoff value is forbidden','admission':'contract only; complete generator not implemented'},
        'full_snapshot':'raw history may include later data; derived cases restricted2020, no fitting/selection on2022-2025',
    }
    dump(ROOT/'research/contracts/event_conventions.json',conventions)
    admission={'status':'PARTIAL_I2_NOT_CLOSED','event_parameters':'canonicalized_and_independently_checked','event_case_scope':'2020AAPL/PFE/VTRS','price_rows':len(observations),'source_prices_as_nominal':'NOT_ADMITTED','nominal_backtest_allowed':False,
        'missing':['documented unit/adjustment basis for every OHLC field including pre-spinPFE','independent nominal OHLC reconciliation around both events','actual CIL amount/payment and delivery, or separately tested fractional research accounting'],
        'deferred_to_later_iteration':'Full scenario generator; I2 defines its input contract only',
        'source_register':'iterations/i2_data_20261117/source_register.json','arithmetic':'iterations/i2_data_20261117/independent_event_arithmetic.json','why_not_closed':'Primary events and candidate independent quotes are available, but numerical provider agreement does not establish nominal units. The I2 nominal market-data acceptance remains unmet.'}
    dump(ROOT/'research/contracts/data_admission.json',admission)
    files=[p for p in OUT.rglob('*') if p.is_file() and p.name!='manifest.json']
    dump(OUT/'manifest.json',{'status':'canonical_event_inputs_and_quarantined_price_candidates','scope':'not admitted executable market data','files':[{'path':p.relative_to(ROOT).as_posix(),'bytes':p.stat().st_size,'sha256':digest(p)} for p in sorted(files)],'source_snapshots_have_later_rows':True,'nasdaq_success_url_template':'https://api.nasdaq.com/api/quote/{symbol}/historical?assetclass=stocks&fromdate=2007-01-01&todate=2025-12-31&limit=5000','retained_failed_queries':'M/D date query: HTTP200/business400; short ISO2020 window: business200/zero rows; all original responses retained in raw/'})
    print(json.dumps({'status':'completed_I2_admission_audit','rows':len(observations),'arithmetic':'passed','I2_closed':False}))


if __name__=='__main__':main()
