from pathlib import Path
import sys, json, unittest, io, hashlib
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
OUT=ROOT/'research/iterations/i2_resolution_20261117'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def main():
    suite=unittest.defaultTestLoader.discover(str(ROOT/'tests'),pattern='test_event_research_i2.py')
    stream=io.StringIO();result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
    (OUT/'test_log.txt').write_text(stream.getvalue(),encoding='utf8')
    anchors=json.loads((OUT/'nominal_anchor_checks.json').read_text(encoding='utf8'))
    report={'status':'passed' if result.wasSuccessful() and anchors['status']=='passed' else 'failed',
            'event_tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'OHLC_anchor_checks':len(anchors['checks']),
            'scope':'Continuous-share research event cases only, actual quantities and nominal anchor prices; no reconstructed broker cash-in-lieu and no global price-panel admission',
            'code_hashes':{p:sha(ROOT/p) for p in ['integration/event_research_i2.py','integration/corporate_events_i1.py','tests/test_event_research_i2.py','tools/i2_resolution/build_resolution.py','tools/i2_resolution/run_checks.py']},
            'input_hashes':{p:sha(ROOT/p) for p in ['data/pilot_us_stocks/prices_daily.csv','.research_work/stock_data_audit/yahoo_pilot_PFE.json','.research_work/stock_data_audit/yahoo_pilot_AAPL.json','data/iterations/i2_resolution_20261117/nominal_2020_cases.csv']}}
    (OUT/'test_report.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')
    print(json.dumps({'status':report['status'],'tests':result.testsRun,'OHLC_checks':len(anchors['checks'])}))
    return 0 if report['status']=='passed' else 1

if __name__=='__main__':raise SystemExit(main())
