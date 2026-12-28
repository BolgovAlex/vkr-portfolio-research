"""Serialize only dated inputs. The execution worker never loads the annual panel."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import common as c
from common import need
sys.path.insert(0,str(c.BASE))
import numpy as np
import pandas as pd
from datetime import date
from types import SimpleNamespace
from research.mop_dynamic_policy.annual_replay import run as annual
from tools.s09.s04_economic_rights import RightsTape, SpinOff, ledger
nominal = annual.nominal
day = date.fromisoformat
SIGNAL = ['signal_date','security_id','next_scheduled_session','signal_at_utc','close_nominal_candidate_usd']
MARK = 'nominal_close_candidate_usd'


def pack(label, market, settings, rights, study):
    marks,actions,signals,clocks,releases,cta,halts,access,universe,_ = market
    days=set(clocks)
    ids={k for s in signals.values() for k in s.security_id}
    def event(t,k,x):
        need(x.security_id==k and x.date.date()==t and (not x.signal_date or pd.Timestamp(x.signal_date).date()<=t),'event source date '+str((t,x.signal_date)))
        return dict(date=str(t),security_id=k,cash_usd=x.cash_usd,split_ratio=x.split_ratio,
                    payable_on=None if pd.isna(x.payable_on) else str(x.payable_on.date()),
                    cash_failure=bool(x.cash_failure),basis_failure=bool(x.basis_failure),
                    event_status=str(x.event_status),event_evidence=str(x.event_evidence))
    def amount(x):
        return None if pd.isna(x) else float(x)
    return dict(label=label,
        settings={k:settings[k] for k in ('first_session','last_session','last_signal',
                  'commission_bps_per_side','limit_band','cash_interest_rate','initial_capital_usd')},
        clocks={str(t):str(v) for t,v in clocks.items()},
        marks=[[str(t.date()),k,amount(p),str(status)] for (t,k),p,status in
               marks[[MARK,'quote_status']].itertuples(index=True,name=None)],
        events={str(t):{k:event(t,k,x) for k,x in items.items()} for t,items in actions.items() if t in days},
        signals={str(t):[[str(ts.date()),k,str(nxt.date()),str(at),amount(p)]
                 for ts,k,nxt,at,p in s[SIGNAL].itertuples(index=False,name=None)] for t,s in signals.items()},
        releases={str(t):str(v) for t,v in releases.items() if t in days},
        cta=sorted([str(t),k,float(v)] for (t,k),v in cta.items() if t in days),
        halted_source='published',
        halts=sorted([str(t),k] for t,k in halts if t in days),
        access=sorted([str(t),k] for t,k in access if t in days),
        universe=sorted(x.instrument_id for x in universe if x.instrument_id in ids|rights.locked_ids),
        spin=sorted([str(t),k,g.child,g.numerator,g.denominator] for (t,k),g in rights.spin_offs.items()),
        fractions=sorted([str(t),k,v] for (t,k),v in rights.split_fractions.items()),
        valuation=sorted([str(t),k] for t,k in rights.valuation_only),
        study={str(t):[list(names),prob.tolist(),matrices['history'].tolist()]
               for t,(names,prob,matrices) in study.items() if t in signals})


def unpack(d):
    dates={t:day(t) for t in d['clocks']}
    clocks={dates[t]:pd.Timestamp(v) for t,v in d['clocks'].items()}
    marks=pd.DataFrame(d['marks'],columns=['date','security_id',MARK,'quote_status'])
    marks['date']=pd.to_datetime(marks['date'])
    marks=marks.set_index(['date','security_id'],verify_integrity=True)
    signals={}
    for t,rows in d['signals'].items():
        s=pd.DataFrame(rows,columns=SIGNAL)
        for k in ('signal_date','next_scheduled_session','signal_at_utc'):
            s[k]=pd.to_datetime(s[k],utc=(k=='signal_at_utc'))
        signals[dates[t]]=s
    def action(x):
        return SimpleNamespace(**{**x,'date':pd.Timestamp(x['date']),
               'payable_on':pd.Timestamp(x['payable_on']) if x['payable_on'] else pd.NaT})
    events={dates[t]:{k:action(x) for k,x in group.items()} for t,group in d['events'].items()}
    def pairs(name):
        return {(dates[t],k) for t,k in d[name]}
    rights=RightsTape(spin_offs={(dates[t],k):SpinOff(child,num,den) for t,k,child,num,den in d['spin']},
                      valuation_only=frozenset(pairs('valuation')),
                      split_fractions={(dates[t],k):v for t,k,v in d['fractions']})
    tape=(marks,events,signals,clocks,{dates[t]:day(v) for t,v in d['releases'].items()},
          {(dates[t],k):v for t,k,v in d['cta']},pairs('halts'),pairs('access'),
          [ledger.Instrument(k,k) for k in d['universe']],())
    study={dates[t]:(tuple(names),np.array(prob),{'history':np.array(x)})
           for t,(names,prob,x) in d['study'].items()}
    return tape,d['settings'],rights,study
