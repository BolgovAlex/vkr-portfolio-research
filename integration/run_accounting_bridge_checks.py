"""Run I1 acceptance and legacy B regressions without modifying old packages."""
from pathlib import Path
import csv
import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from integration.ledger_adapter import LedgerAdapter, B, D


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    out=ROOT/'runs/accounting_risk_bridge';out.mkdir(parents=True,exist_ok=True)
    started=datetime.now(timezone.utc).isoformat()
    original=ROOT/'.research_work/round2_replay/B'
    old_hashes={p.relative_to(original).as_posix():sha(p) for p in original.rglob('*') if p.is_file() and '__pycache__' not in str(p)}
    results=[]
    with tempfile.TemporaryDirectory(prefix='vkr-i1-regressions-') as temporary:
        copy=Path(temporary)/'B';shutil.copytree(original,copy,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        shutil.copy2(ROOT/'integration/corporate_events_i1.py',copy/'corporate_events.py')
        for name,cwd,args in [('package_b_regressions',copy,['discover','-s','tests','-v']),
                              ('bridge_tests',ROOT,['discover','-s','tests','-p','test_accounting_risk_bridge.py','-v'])]:
            result=subprocess.run([sys.executable,'-S','-m','unittest',*args],cwd=cwd,capture_output=True,text=True,encoding='utf8',errors='replace')
            log=result.stdout+result.stderr
            (out/(name+'.txt')).write_text(log,encoding='utf8')
            count=re.search(r'Ran (\d+) tests?',log)
            results.append({'suite':name,'exit_code':result.returncode,'tests':int(count.group(1)) if count else None,'log':name+'.txt'})
    assert old_hashes=={p.relative_to(original).as_posix():sha(p) for p in original.rglob('*') if p.is_file() and '__pycache__' not in str(p)}
    assert all(x['exit_code']==0 for x in results),results
    evidence=B.Evidence(B.EvidenceStatus.SYNTHETIC,'I1 acceptance fixture')
    def price(value,phase=B.Phase.OPEN):
        return B.Price(D(value),B.PriceBasis.NOMINAL,evidence,executable=True,observed_at=B.Moment('2020-01-02',phase))
    a=LedgerAdapter([B.Instrument('X','X')],cash='200')
    final=a.run_day('2020-01-02',{'X':price('100')},lambda s:[('X',D(2),'0')],{'X':price('110',B.Phase.CLOSE)})
    rows=[{'case':'open_trade_close',**x} for x in a.trace]
    b=LedgerAdapter([B.Instrument('X','X')],cash='90',risky_fraction='.5',positions={'X':'1'},
                    marks={'X':B.Price(D(0),B.PriceBasis.NOMINAL,evidence)})
    b.apply_event(B.DividendEntitlement(event_id='div',when=B.Moment('2020-01-02',B.Phase.BEFORE_OPEN),evidence=evidence,instrument_id='X',amount_per_nominal_share=D(10),pay_date='2020-01-02',claim_id='c',ex_date='2020-01-02'))
    b.mark('2020-01-02',{'X':price('0')})
    before=b.snapshot()
    b.apply_event(B.PayClaim(event_id='pay',when=B.Moment('2020-01-02',B.Phase.PAYMENT),evidence=evidence,claim_id='c'))
    after=b.snapshot()
    rows.extend({'case':'claim_reserve',**x} for x in b.trace)
    with (out/'ledger.csv').open('w',encoding='utf8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=['case','kind','day','phase','active_cash','reserve','receivables','nav','positions'])
        writer.writeheader()
        for row in rows:
            row['positions']=json.dumps(row['positions'],sort_keys=True);writer.writerow(row)
    report={'id':'I1-accounting-risk-bridge-20261117','status':'passed_I1_acceptance',
            'started_at':started,'ended_at':datetime.now(timezone.utc).isoformat(),
            'python':platform.python_version(),'tests':results,'total_tests':sum(x['tests'] for x in results),
            'acceptance':{'open100_buy2_close110_nav':str(final.nav),'before_payment_active':str(before.active_cash),
                          'before_payment_reserve':str(before.reserve),'before_payment_receivable':str(before.receivables),
                          'after_payment_active':str(after.active_cash),'after_payment_reserve':str(after.reserve),
                          'shared_historical_scenario_core':True,'source_package_B_unchanged':True},
            'code_sha256':{p:sha(ROOT/p) for p in ['integration/ledger_adapter.py','integration/corporate_events_i1.py','integration/run_accounting_bridge_checks.py','tests/test_accounting_risk_bridge.py','integration/calendar_contract.json']},
            'source_B_sha256':old_hashes['corporate_events.py'],
            'prior_fixture_attempts':[{'status':'failed','cause':'Dated initial fixture mark omitted as_of','fix':'Initial as_of supplied'},
                                      {'status':'failed','cause':'Dividend ex-right fixture lacked a fresh ex-right mark','fix':'Explicit ex-right OPEN mark supplied; unknown NAV guard preserved'}],
            'limits':['Synthetic acceptance, not a historical portfolio performance test.','A6 VaR fitting/simulation orchestration is not replaced here; the shared scenario entry point and explicit float bridge are ready for that subsequent integration.','Technical float-return scenario assumes next OPEN equals prior CLOSE and price returns contain no distributions.','Fractional mode permits fractional trades; corporate distribution/cash-in-lieu conventions remain those of B.']}
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({'status':report['status'],'total_tests':report['total_tests'],'acceptance':report['acceptance']}))


if __name__=='__main__':main()
