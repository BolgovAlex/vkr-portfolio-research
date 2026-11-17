"""Verify the time boundaries of recorded backtest inputs, decisions and fills."""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


class TimingViolation(ValueError):
    pass


def timestamp(value):
    parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    if parsed.tzinfo is None:
        raise TimingViolation(f'Timestamp needs an explicit zone: {value}')
    return parsed.astimezone(timezone.utc)


def require(condition, message):
    if not condition:
        raise TimingViolation(message)


def visible_at(records, cutoff):
    """Select known versions of events. Values can be used only after arrival."""
    at=timestamp(cutoff)
    return [row for row in records if timestamp(row['available_at'])<=at]


def check_fit(fit):
    fit_at=timestamp(fit['fit_at'])
    for label in fit['labels']:
        signal=timestamp(label['signal_at'])
        end=timestamp(label['label_end_at'])
        available=timestamp(label['label_available_at'])
        require(signal<end<=available<fit_at,
                f"Label {label['id']} incomplete or unavailable at fit")
        if 'base_fit_at' in label:
            require(timestamp(label['base_fit_at'])<signal,
                    f"OOF base fit must precede its own signal: {label['id']}")
    for item in fit.get('inputs',[]):
        require(timestamp(item['available_at'])<fit_at,
                f"Fit input unavailable: {item['id']}")


def check_decision(decision):
    signal=timestamp(decision['signal_at'])
    submitted=timestamp(decision['submitted_at'])
    fit=timestamp(decision['fit_at'])
    require(fit<=signal<=submitted,'Order submitted before the signal or prediction fitted after it')
    # Validate provenance records, not just the names of feature columns.
    allowed={'feature','universe','scenario','positions','parameters'}
    for item in decision['inputs']:
        require(item['role'] in allowed,f"Invalid decision input role: {item['role']}")
        require(timestamp(item['available_at'])<=signal,f"Future input in decision: {item['id']}")
    fill=decision.get('fill')
    if fill is not None:
        observed=timestamp(fill['price_observed_at'])
        executed=timestamp(fill['executed_at'])
        require(submitted<executed<=observed,'Invalid order / execution / observation sequence')
        if decision.get('execution_mode')=='next_open_fixed_order':
            require(executed==timestamp(decision['next_exchange_open']),
                    'Fill differs from the scheduled exchange opening')


def example_decision(records):
    """Tiny prefix replay demonstrates the required invariance to future records."""
    signal='2020-01-31T23:00:00Z'
    candidates=visible_at(records,signal)
    return sorted((row['id'],row['value']) for row in candidates)


def self_check():
    signal='2020-01-31T23:00:00Z'
    opening='2020-02-03T14:30:00Z'
    order='2020-02-03T14:25:00Z'
    fit='2020-01-31T22:30:00Z'
    items=[{'id':'filing_v1','role':'feature','available_at':'2020-01-30T00:00:00Z','value':3},
           {'id':'filing_v2','role':'feature','available_at':'2020-02-21T00:00:00Z','value':10}]
    results=[]
    def record(name, passed):
        require(passed,name)
        results.append(name)
    def reject(name, func, payload):
        try:
            func(payload)
        except TimingViolation:
            results.append(name)
        else:
            raise AssertionError(name)

    decision={'signal_at':signal,'fit_at':fit,'submitted_at':order,'execution_mode':'next_open_fixed_order',
              'next_exchange_open':opening,'inputs':items[:1],
              'fill':{'executed_at':opening,'price_observed_at':opening}}
    check_decision(decision)
    record('known signal and order before opening',True)
    reject('late filing rejected',check_decision,{**decision,'inputs':items})
    reject('same-open price in decision rejected',check_decision,{**decision,
            'inputs':[{'id':'future_open','role':'feature','available_at':opening}]})
    reject('future universe record rejected',check_decision,{**decision,
            'inputs':[{'id':'future_end_of_series','role':'universe','available_at':opening}]})
    reject('outcome role forbidden even under an early timestamp',check_decision,{**decision,
            'inputs':[{'id':'y','role':'label','available_at':signal}]})
    reject('same timestamp for submission and fill rejected',check_decision,{**decision,'submitted_at':opening})
    reject('nonopening fill rejected for opening convention',check_decision,{**decision,
            'fill':{'executed_at':'2020-02-03T14:31:00Z','price_observed_at':'2020-02-03T14:31:00Z'}})
    check_decision({**decision,'fill':None})
    record('unfilled order remains a decision',True)
    latest={'id':'December','signal_at':'2019-12-31T23:00:00Z','label_end_at':'2020-01-31T21:00:00Z',
            'label_available_at':'2020-01-31T22:00:00Z'}
    check_fit({'fit_at':fit,'labels':[latest]})
    record('same-date concluded and published outcome permitted before fit',True)
    reject('label release at fit instant rejected',check_fit,{'fit_at':fit,
           'labels':[{**latest,'label_available_at':fit}]})
    reject('open overlapping horizon rejected',check_fit,{'fit_at':fit,'labels':[
           {**latest,'label_end_at':opening,'label_available_at':opening}]})
    reject('meta training base fit after its own signal rejected',check_fit,{'fit_at':fit,
           'labels':[{**latest,'base_fit_at':'2020-01-06T22:30:00Z'}]})
    record('future addition deletion or value change leaves prefix unchanged',
           example_decision(items)==example_decision(items[:1])
           ==example_decision([items[0],{**items[1],'value':100_000}]))
    return results


def chronology_preflight():
    calendar_path=ROOT/'data/long_history/market/sessions.csv'
    signal_path=ROOT/'data/long_history/market/monthly_signals.csv'
    with calendar_path.open(encoding='utf8',newline='') as stream:
        sessions=list(csv.DictReader(stream))
    with signal_path.open(encoding='utf8',newline='') as stream:
        signals=list(csv.DictReader(stream))
    by_date={item['date']:i for i,item in enumerate(sessions)}
    checks=[]
    for row in signals:
        pos=by_date[row['date']]
        signal=timestamp(row['signal_at_utc'])
        require(timestamp(sessions[pos]['close_at_utc'])<signal,'Signal is not after its own close')
        if pos+1<len(sessions):
            opening=sessions[pos+1]['open_at_utc']
            require(signal<timestamp(opening),'Next open precedes signal')
            checks.append((row['date'],opening))
    require(len(checks)==311,'Unexpected target session or administrative censor')
    boundary=next((date,opening) for date,opening in checks if date=='2021-12-31')
    require(timestamp(boundary[1]).date().isoformat()=='2022-01-03','Unexpected final-block boundary')
    final_signals=[row for row in signals if row['date']>='2022-01-01']
    require(len(final_signals)==48,'Unexpected number of calendar months in the final historical candidate block')
    return {
        'calendar_sha256':hashlib.sha256(calendar_path.read_bytes()).hexdigest(),
        'monthly_signals_checked':len(signals),'signal_to_open_pairs_checked':len(checks),
        'proposed_first_historical_test_open':boundary[1],
        'proposed_historical_test_calendar_months':len(final_signals),
        'last_signal_without_next_open_in_snapshot':signals[-1]['date'],
        'scope':'Calendar chronology only; no portfolio, eligible instrument or fill confirmation.'
    }


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trace',type=Path,help='JSON with fits and decisions keyed separately')
    parser.add_argument('--output',type=Path,help='Save self-check and calendar verification report')
    args=parser.parse_args()
    if args.trace:
        payload=json.loads(args.trace.read_text(encoding='utf8'))
        fits,decisions=payload['fits'],payload['decisions']
        for part in fits:
            check_fit(part)
        for part in decisions:
            check_decision(part)
        print(json.dumps({'status':'PASS','fits_checked':len(fits),'decisions_checked':len(decisions)}))
        return
    checks=self_check()
    report={'status':'PASS','fixture_checks':len(checks),'fixtures':checks,'calendar':chronology_preflight(),
            'models_fitted':0,'portfolio_backtests_run':0}
    if args.output:
        args.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')
    print(json.dumps(report))


if __name__=='__main__':
    main()
