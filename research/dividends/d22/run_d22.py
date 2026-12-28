#!/usr/bin/env python3
"""D22: условное календарное право на фиксированных входах штаба"""
import argparse
from bisect import bisect_left,bisect_right
import collections
import csv
from datetime import date,timedelta
from decimal import Decimal,InvalidOperation
import hashlib
import io
import itertools
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[3]
HERE=Path(__file__).resolve().parent
HQ='a7544aed6d6a698286250bd105d0628d1f9bab8d'
CALC='7a9cc32c47c1c735b99aad30b4bc79d62409d4d1'
MANIFEST_SHA='0b14f8b6396f66cfd4a89c48b67eaf0a2d6ebe42f20feadb040c4ef036702e50'
PROTOCOL_SHA='a647cc973065c7e9c63e5b8f81ab80086b88f227a1f9c8c788325843e87a9bdb'
EXPECTED={
 'HQ_REVIEW_R17.md':'27559f3c0d68651a5e93cabf29a0533255dca18f89884162c7c58696d0fe1895',
 'events.csv':'bd82854acb88889f8a90aacb727191d8c87efa82209b21850a937e17baa82e35',
 'windows.csv':'477795857be0b119c167b984b43364cabc5fd392473457f874a57911c3d1774c',
 'calendar.csv':'a0a1ddec3ba9daeb0b59ac9d701b0119f571fdc9c33b627b1db0f0fdc3a8c90b',
}
UNKNOWN='UNKNOWN'
SERIES='ABCD'
SHIFTS=tuple(range(-3,4))
CHANGE_FIELDS=('m3','m2','m1','ex','p1','p2','p3')
Q=Decimal('0.0001')


def require(condition,message):
    if not condition:raise ValueError(message)


def digest(raw):return hashlib.sha256(raw).hexdigest()


def rows(raw):return list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))


def output_csv(records):
    require(bool(records),'empty output')
    out=io.StringIO(newline='');w=csv.DictWriter(out,fieldnames=list(records[0]),lineterminator='\n');w.writeheader();w.writerows(records)
    return out.getvalue().encode()


def integer(value):
    if value in ('',UNKNOWN,None):return None
    require(isinstance(value,str) and re.fullmatch(r'-?\d+',value) is not None,'non-integer quantity')
    return int(value)


def rate(value):
    if value in ('',UNKNOWN,None):return None
    try:amount=Decimal(value)
    except InvalidOperation:raise ValueError('invalid gross rate')
    require(amount.is_finite() and amount>=0 and amount.as_tuple().exponent>=-4,'gross rate precision or sign')
    return amount


def number(value):
    if value is None:return UNKNOWN
    if value==0:value=abs(value)
    return format(value.quantize(Q),'f')


def text(value):return UNKNOWN if value is None else str(value)


def yesno(value):return UNKNOWN if value is None else ('YES' if value else 'NO')


def parse_date(value):
    if value in ('',UNKNOWN,None):return None
    try:result=date.fromisoformat(value)
    except (ValueError,TypeError):raise ValueError('invalid date')
    require(2019<=result.year<=2021,'date outside allowed period')
    return result.isoformat()


def load_inputs():
    manifest_raw=(HERE/'inputs.json').read_bytes()
    require(digest(manifest_raw)==MANIFEST_SHA,'manifest hash')
    require(digest((HERE/'PROTOCOL.md').read_bytes())==PROTOCOL_SHA,'protocol hash')
    manifest=json.loads(manifest_raw);require(set(manifest)==set(EXPECTED),'manifest keys')
    result={}
    for name in EXPECTED:
        pin=manifest[name];path='research/hq_reviews/r17/'+name
        require(pin.get('path')==path and pin.get('revision')==HQ,'input path or revision')
        if name.endswith('.csv'):require(pin.get('hq_calculation_revision')==CALC,'input calculation revision')
        source = HERE / 'task.txt' if name == 'HQ_REVIEW_R17.md' else ROOT / path
        raw = source.read_bytes()
        require(digest(raw)==EXPECTED[name]==pin.get('sha256') and len(raw)==pin.get('bytes'),'input hash or size '+name)
        result[name]=raw
    return result


class Calendar:
    def __init__(self,records):
        require(bool(records),'calendar empty')
        self.bydate={}
        for item in records:
            day=parse_date(item['date']);require(day is not None and day not in self.bydate,'calendar duplicate')
            require(item['xnys_trading_session'] in ('0','1') and item['candidate_standard_equity_settlement_day'] in ('0','1'),'calendar flag')
            self.bydate[day]=item
        self.days=sorted(self.bydate)
        require(len(self.days)==len(records),'calendar duplicate')
        require(all(date.fromisoformat(b)-date.fromisoformat(a)==timedelta(days=1) for a,b in zip(self.days,self.days[1:])),'calendar gap')
        self.trading=[d for d in self.days if self.bydate[d]['xnys_trading_session']=='1']
        self.settlement=[d for d in self.days if self.bydate[d]['candidate_standard_equity_settlement_day']=='1']
        self.index={d:i for i,d in enumerate(self.trading)}
        for day in self.trading:
            item=self.bydate[day]
            require(item['standard_lag']=='2','unexpected settlement lag')
            settlement=parse_date(item['candidate_settlement_date'])
            opening=parse_date(item['candidate_first_open_with_proceeds'])
            if settlement is not None and settlement<=self.days[-1]:
                index=bisect_right(self.settlement,day)
                if index+1<len(self.settlement):require(self.settlement[index+1]==settlement,'T+2 calendar inconsistency')
            if settlement is not None and opening is not None and settlement<=self.days[-1]:
                index=bisect_right(self.trading,settlement)
                if index<len(self.trading):require(self.trading[index]==opening,'model opening inconsistency')

    def shifted(self,central,offset):
        index=self.index.get(central)
        if index is None or not 0<=index+offset<len(self.trading):return None
        return self.trading[index+offset]

    def comparison(self,record):
        record=parse_date(record)
        if record is None or not self.days[0]<=record<=self.days[-1]:return None,None,None,'OUTSIDE_CALENDAR'
        preceding=[d for d in self.trading if d<record]
        if not preceding:return None,None,None,'NO_PRIOR_SESSION'
        candidates=[];missing=[]
        for day in preceding:
            settled=parse_date(self.bydate[day]['candidate_settlement_date'])
            if settled is None:missing.append(day)
            elif settled<=record:candidates.append(day)
        if not candidates:return None,None,preceding[-1],'NO_SETTLED_SESSION'
        last=candidates[-1]
        if any(day>last for day in missing):return None,None,preceding[-1],'MISSING_SETTLEMENT'
        index=self.index[last]+1
        following=self.trading[index] if index<len(self.trading) else None
        if following is None:return last,None,preceding[-1],'CALENDAR_END'
        return last,following,preceding[-1],'OK'

    def payment_dates(self,payable):
        payable=parse_date(payable)
        if payable is None or not self.days[0]<=payable<=self.days[-1]:return None,None,'OUTSIDE_CALENDAR'
        index=bisect_left(self.settlement,payable)
        if index>=len(self.settlement):return None,None,'NO_SETTLEMENT'
        settled=self.settlement[index];trade_index=bisect_right(self.trading,settled)
        if trade_index>=len(self.trading):return settled,None,'NO_FOLLOWING_OPEN'
        return settled,self.trading[trade_index],'OK'


def positions(opening,changes):
    require(len(changes)==7,'window length')
    current=opening;result={}
    for i,shift in enumerate(SHIFTS):
        result[shift]=current
        change=changes[i]
        current=None if current is None or change is None else current+change
    return result,current


def assess_windows(events,windows,calendar):
    eventmap={(r['security_id'],r['ex_date_queue']):r for r in events}
    require(len(eventmap)==len(events)==30,'event keys')
    require(len(windows)==120,'window count')
    windowmap={}
    for item in windows:
        key=(item['security_id'],item['ex_date'],item['series'])
        require(key not in windowmap and item['series'] in SERIES,'window duplicate or series')
        windowmap[key]=item
    require(set(windowmap)=={(sid,ex,series) for sid,ex in eventmap for series in SERIES},'window coverage')
    output=[];scenarios=[];amounts={}
    for (sid,ex),event in eventmap.items():
        require(parse_date(ex)==ex,'event ex missing')
        unit_rate=rate(event['gross_usd_per_historical_share'])
        for series in SERIES:
            item=windowmap[(sid,ex,series)];opening=integer(item['opening_units']);changes=[integer(item[k]) for k in CHANGE_FIELDS]
            units,after_p3=positions(opening,changes)
            candidate={k:calendar.shifted(ex,k) for k in SHIFTS}
            amounts[(sid,ex,series)]={k:(unit_rate*units[k] if unit_rate is not None and units[k] is not None and candidate[k] is not None else None) for k in SHIFTS}
            a=amounts[(sid,ex,series)];central=a[0]
            for k in SHIFTS:
                reason='CALENDAR_EDGE_OR_NONTRADING_EX' if candidate[k] is None else ('INPUT_UNKNOWN' if a[k] is None else 'NONE')
                scenarios.append({'security_id':sid,'symbol':event['symbol'],'ex_date_queue':ex,'series':series,
                                  'shift_sessions':k,'assumed_ex_date':text(candidate[k]),'units_before_assumed_ex':text(units[k]) if candidate[k] is not None else UNKNOWN,
                                  'gross_usd_per_historical_share':text(unit_rate),'conditional_gross_usd':number(a[k]),
                                  'difference_from_central_usd':number(a[k]-central if a[k] is not None and central is not None else None),
                                  'record_status':event['record_status'],'account_credit_time':UNKNOWN,'account_available_amount':UNKNOWN,'unknown_reason':reason})
            complete=all(a[k] is not None for k in SHIFTS)
            minimum=min(a.values()) if complete else None;maximum=max(a.values()) if complete else None
            output.append({'security_id':sid,'symbol':event['symbol'],'ex_date_queue':ex,'series':series,'record_status':event['record_status'],
                           'opening_units':text(opening),**{field:text(change) for field,change in zip(CHANGE_FIELDS,changes)},
                           **{'units_shift_'+str(k):text(units[k]) if candidate[k] is not None else UNKNOWN for k in SHIFTS},
                           **{'gross_shift_'+str(k):number(a[k]) for k in SHIFTS},
                           'units_after_p3':text(after_p3),'min_gross_usd':number(minimum),'max_gross_usd':number(maximum),
                           'min_shift':text(next((k for k in SHIFTS if a[k]==minimum),None)) if complete else UNKNOWN,
                           'max_shift':text(next((k for k in SHIFTS if a[k]==maximum),None)) if complete else UNKNOWN,
                           'minus_one_changes_amount':yesno(a[-1]!=central if a[-1] is not None and central is not None else None),
                           'plus_one_changes_amount':yesno(a[1]!=central if a[1] is not None and central is not None else None),
                           'any_one_day_changes_amount':yesno((a[-1]!=central or a[1]!=central) if a[-1] is not None and a[1] is not None and central is not None else None),
                           'constant_all_seven':yesno(minimum==maximum if complete else None),'status':'COMPLETE' if complete else 'UNKNOWN'})
    require(len(output)==120 and len(scenarios)==840,'scenario cardinality')
    return output,scenarios,amounts


def calendar_outputs(events,calendar):
    compared=[];payments=[]
    for event in events:
        ex=event['ex_date_queue'];record=parse_date(event['record_date']);last,standard,simple,status=calendar.comparison(record)
        other=event['prior_other_venue_ex'];other=None if other in ('',UNKNOWN) else parse_date(other)
        rdata=calendar.bydate.get(record,{}) if record else {}
        record_kind=('TRADING_AND_SETTLEMENT' if rdata.get('xnys_trading_session')=='1' and rdata.get('candidate_standard_equity_settlement_day')=='1' else
                     'TRADING_NOT_SETTLEMENT' if rdata.get('xnys_trading_session')=='1' else 'NONTRADING' if rdata else UNKNOWN)
        compared.append({'security_id':event['security_id'],'symbol':event['symbol'],'ex_date_queue':ex,'record_date':text(record),'record_status':event['record_status'],
                         'last_trade_settling_by_record':text(last),'settlement_for_last_trade':calendar.bydate[last]['candidate_settlement_date'] if last else UNKNOWN,
                         'conditional_standard_ex':text(standard),'simple_trade_before_record':text(simple),'other_venue_ex':text(other),
                         'standard_matches_queue':yesno(standard==ex if standard else None),'simple_matches_queue':yesno(simple==ex if simple else None),
                         'other_matches_queue':yesno(other==ex if other else None),
                         'standard_matches_simple':yesno(standard==simple if standard and simple else None),
                         'standard_matches_other':yesno(standard==other if standard and other else None),
                         'record_calendar_kind':record_kind,'calendar_status':status,
                         'primary_exchange_ex_status':event['primary_exchange_ex_status'],'interpretation':'CONDITIONAL_T_PLUS_2_NOT_SOURCE_CERTIFICATION'})
        payable=event['scheduled_pay_date'];qualifier=event['scheduled_pay_qualifier']
        require(qualifier in ('PAYABLE','ON_OR_BEFORE'),'payable qualifier')
        settlement,opening,pstatus=calendar.payment_dates(payable)
        paid=event['issuer_paid_date'] or UNKNOWN
        if paid!=UNKNOWN:parse_date(paid)
        payments.append({'security_id':event['security_id'],'symbol':event['symbol'],'ex_date_queue':ex,'record_status':event['record_status'],
                         'scheduled_pay_date':payable or UNKNOWN,'scheduled_pay_qualifier':qualifier,
                         'payment_interpretation':'ASSUME_PAYMENT_ON_DEADLINE_NOT_EARLIEST' if qualifier=='ON_OR_BEFORE' else 'ASSUME_PAYMENT_ON_PAYABLE_DATE',
                         'first_settlement_on_or_after_scheduled':text(settlement),'first_trade_open_after_settlement':text(opening),'calendar_status':pstatus,
                         'issuer_reported_paid_date':paid,'issuer_reported_paid_period':event['issuer_paid_period'],
                         'account_credit_time':UNKNOWN,'account_available_time':UNKNOWN,'account_available_amount':UNKNOWN,
                         'account_status':event['account_status'],'timezone':UNKNOWN,'interpretation':'HYPOTHETICAL_CALENDAR_NOT_ACCOUNT_CREDIT'})
    return compared,payments


def aggregates(events,windows,amounts):
    keys=[(r['security_id'],r['ex_date_queue']) for r in events];uniform=[];series_rows=[];pair_rows=[];witness=[]
    windows_by_series={s:[w for w in windows if w['series']==s] for s in SERIES}
    for series in SERIES:
        totals={}
        for k in SHIFTS:
            values=[amounts[(sid,ex,series)][k] for sid,ex in keys]
            totals[k]=sum(values,Decimal(0)) if all(x is not None for x in values) else None
            uniform.append({'series':series,'shift_sessions':k,'events':len(keys),'conditional_total_gross_usd':number(totals[k])})
        complete=all(totals[k] is not None for k in SHIFTS)
        lows=[];highs=[]
        for sid,ex in keys:
            x=list(amounts[(sid,ex,series)].values())
            lows.append(min(x) if all(v is not None for v in x) else None)
            highs.append(max(x) if all(v is not None for v in x) else None)
        individual_complete=all(v is not None for v in lows+highs)
        lo=min(totals.values()) if complete else None;hi=max(totals.values()) if complete else None
        w=windows_by_series[series];all_windows_complete=all(r['status']=='COMPLETE' for r in w)
        series_rows.append({'series':series,'events':len(keys),'central_gross_usd':number(totals[0]),
                            'uniform_min_usd':number(lo),'uniform_min_shifts':'|'.join(str(k) for k in SHIFTS if totals[k]==lo) if complete else UNKNOWN,
                            'uniform_max_usd':number(hi),'uniform_max_shifts':'|'.join(str(k) for k in SHIFTS if totals[k]==hi) if complete else UNKNOWN,
                            'individual_min_usd':number(sum(lows,Decimal(0)) if individual_complete else None),
                            'individual_max_usd':number(sum(highs,Decimal(0)) if individual_complete else None),
                            'minus_one_changes_windows':sum(r['minus_one_changes_amount']=='YES' for r in w) if all_windows_complete else UNKNOWN,
                            'plus_one_changes_windows':sum(r['plus_one_changes_amount']=='YES' for r in w) if all_windows_complete else UNKNOWN,
                            'either_one_day_changes_windows':sum(r['any_one_day_changes_amount']=='YES' for r in w) if all_windows_complete else UNKNOWN,
                            'constant_all_seven_windows':sum(r['constant_all_seven']=='YES' for r in w) if all_windows_complete else UNKNOWN,
                            'status':'COMPLETE' if complete and individual_complete else 'UNKNOWN'})
    for left,right in itertools.combinations(SERIES,2):
        minima=[];maxima=[]
        for sid,ex in keys:
            diff={k:(amounts[(sid,ex,left)][k]-amounts[(sid,ex,right)][k] if amounts[(sid,ex,left)][k] is not None and amounts[(sid,ex,right)][k] is not None else None) for k in SHIFTS}
            complete=all(v is not None for v in diff.values())
            lo=min(diff.values()) if complete else None;hi=max(diff.values()) if complete else None
            minshift=next((k for k in SHIFTS if diff[k]==lo),None) if complete else None
            maxshift=next((k for k in SHIFTS if diff[k]==hi),None) if complete else None
            witness.append({'series_left':left,'series_right':right,'security_id':sid,'ex_date_queue':ex,
                            'minimum_difference_usd':number(lo),'minimum_shift':text(minshift),
                            'maximum_difference_usd':number(hi),'maximum_shift':text(maxshift),'status':'COMPLETE' if complete else 'UNKNOWN'})
            minima.append(lo);maxima.append(hi)
        complete=all(v is not None for v in minima+maxima)
        pair_rows.append({'series_left':left,'series_right':right,'events':len(keys),'minimum_difference_usd':number(sum(minima,Decimal(0)) if complete else None),
                          'maximum_difference_usd':number(sum(maxima,Decimal(0)) if complete else None),'status':'COMPLETE' if complete else 'UNKNOWN',
                          'assumption':'ONE_SHARED_SHIFT_PER_EVENT_FOR_BOTH_SERIES'})
    require(len(uniform)==28 and len(series_rows)==4 and len(pair_rows)==6 and len(witness)==180,'aggregate cardinality')
    return uniform,series_rows,pair_rows,witness


def calculate(raw):
    events=rows(raw['events.csv']);windows=rows(raw['windows.csv']);calendar=Calendar(rows(raw['calendar.csv']))
    require(len(events)==30 and len(windows)==120 and len(calendar.days)==487,'input cardinality')
    compared,payments=calendar_outputs(events,calendar)
    windows_out,scenarios,amounts=assess_windows(events,windows,calendar)
    uniform,series_rows,pair_rows,witness=aggregates(events,windows_out,amounts)
    summary={'events':len(compared),'windows':len(windows_out),'scenarios':len(scenarios),'series':len(series_rows),'pairs':len(pair_rows),'pair_witnesses':len(witness),
             'standard_ex_matches':sum(x['standard_matches_queue']=='YES' for x in compared),
             'simple_ex_matches':sum(x['simple_matches_queue']=='YES' for x in compared),
             'other_venue_known':sum(x['other_matches_queue']!=UNKNOWN for x in compared),
             'other_venue_matches':sum(x['other_matches_queue']=='YES' for x in compared),
             'zero_units_scenarios':sum(x['units_before_assumed_ex']=='0' for x in scenarios),
             'unknown_scenarios':sum(x['conditional_gross_usd']==UNKNOWN for x in scenarios),
             'one_day_changed_windows':sum(x['any_one_day_changes_amount']=='YES' for x in windows_out),
             'constant_all_seven_windows':sum(x['constant_all_seven']=='YES' for x in windows_out),
             'on_or_before_events':sum(x['scheduled_pay_qualifier']=='ON_OR_BEFORE' for x in payments),
             'issuer_reported_paid_dates':sum(x['issuer_reported_paid_date']!=UNKNOWN for x in payments),
             'account_credit_known':sum(x['account_credit_time']!=UNKNOWN for x in payments),
             'scope':'CONDITIONAL_GROSS_RIGHTS_FIXED_INPUTS_NOT_ACCOUNT_CASH_OR_RETURN'}
    return {'calendar_comparison.csv':compared,'payment_calendar.csv':payments,'windows_result.csv':windows_out,
            'scenarios.csv':scenarios,'uniform_totals.csv':uniform,'series_summary.csv':series_rows,
            'pair_bounds.csv':pair_rows,'pair_witnesses.csv':witness},summary


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--write',action='store_true');parser.add_argument('--check',action='store_true');args=parser.parse_args()
    require(args.write!=args.check,'choose exactly one of --write or --check')
    raw=load_inputs();records,summary=calculate(raw)
    artifacts={name:output_csv(value) for name,value in records.items()}
    artifacts['summary.json']=(json.dumps(summary,ensure_ascii=False,indent=2,sort_keys=True)+'\n').encode()
    for name,payload in artifacts.items():
        target=HERE/name
        if args.write:target.write_bytes(payload)
        else:require(target.read_bytes()==payload,'output mismatch '+name)
    print(json.dumps({'status':'PASS',**summary},sort_keys=True))


if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,FileNotFoundError,json.JSONDecodeError) as error:
        print('FAIL',str(error),file=sys.stderr);sys.exit(1)
