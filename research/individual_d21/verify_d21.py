#!/usr/bin/env python3
"""Rebuild the D21 STOP register from published, bounded inputs only."""
import argparse
import collections
import copy
import csv
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys

from safe_filter import filter_rows, known_before_decision

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
BASE='f434111fe22c259a61ba0f2f3e01042a452af96c'
PINS={
 'queue.csv':'39bbeb0c0f16494ffaacc4c2f2c86285cd2c80d915a7afe886846926d7e39eb5',
 'source_claims.csv':'8a722b67023b84fedb77fff659e594a26a0630ddb6000ef5747e7fbb2db4a7b6',
 'new_sources.json':'bde18323281667c9885f55f5aa0f31fde12428fe696213ba67edb245994013e5',
 'nasdaq_attempts.json':'36e8e5aea895b25d1069f7eff2ef78c374997131e1a1a30628242d1ad292ec32',
 'attempts_extra.csv':'84e7ce123363d89a9b7b9dd6d4bdb6f87478203f36e28578a683f2f19e47987f',
}
PRIOR_SHA='effea13d5fad42ad94e630237e128306a85070d29a2cda28980dd0e7bd09e4c4'
PRIOR_SOURCES_SHA='db5481bab09013a807f8146887590316fd1caab049a896aaca8f38ab2157ac17'
HQ_SHA='905bdd6c7e86450f994ea5387246a224220768016f633efbb8f340d83448c983'
SESSIONS_SHA='0d452023f1d2dc6af0c342fcf69de00c7c3f1eb5050cecc12a78302b98c3b655'
SCOPES={'dg_q3':'ISSUER_LISTING','br_press':'ISSUER_LISTING','d21_ato_10k':'SEC_LISTING','d21_ajg_8k':'SEC_LISTING',
        'd21_ajg_history_2021':'ISSUER_HISTORY','d21_cl_history_render':'ISSUER_HISTORY',
        'd21_gis_apr_sec':'ISSUER_ANNOUNCEMENT','d21_gis_jul_render':'ISSUER_ANNOUNCEMENT'}
PRIORITY={('DG','2020-01-06'),('BR','2020-09-14'),('ATO','2020-11-27'),('AJG','2020-12-03')}
UNKNOWN='UNKNOWN'


def require(ok,message):
    if not ok:raise ValueError(message)


def sha(raw):return hashlib.sha256(raw).hexdigest()


def read_csv(raw):return list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))


def csv_bytes(rows):
    out=io.StringIO(newline='');w=csv.DictWriter(out,fieldnames=list(rows[0]),lineterminator='\n');w.writeheader();w.writerows(rows)
    return out.getvalue().encode()


def inputs():
    data={name:(HERE/name).read_bytes() for name in PINS}
    for name,value in data.items():require(sha(value)==PINS[name],'input hash '+name)
    prior=(ROOT/'research/individual_d20/dividend_register.csv').read_bytes()
    sources=(ROOT/'research/individual_d20/source_registry.json').read_bytes()
    hq=(ROOT/'research/hq_reviews/r16/HQ_REVIEW_R16.md').read_bytes()
    require(sha(prior)==PRIOR_SHA and sha(sources)==PRIOR_SOURCES_SHA and sha(hq)==HQ_SHA,'pinned HQ or D20 inputs')
    require(data['queue.csv']==(ROOT/'research/hq_reviews/r16/terra_b.csv').read_bytes(),'HQ queue')
    calendar=subprocess.check_output(['git','show',BASE+':data/release_v1/market_inputs/sessions.csv'],cwd=ROOT)
    require(sha(calendar)==SESSIONS_SHA,'calendar input')
    return data,prior,sources,calendar


def validate(queue,prior,claims,sources):
    require(len(queue)==30 and len({(x['security_id'],x['ex_date']) for x in queue})==30,'queue size or duplicate')
    q={(x['security_id'],x['ex_date']):x for x in queue}
    old=[x for x in prior if (x['security_id'],x['ex_date']) in q]
    require(len(old)==30 and len({(x['security_id'],x['ex_date']) for x in old})==30,'D20 event coverage')
    oldmap={(x['security_id'],x['ex_date']):x for x in old}
    allowed={key:{'symbol':r['symbol'],'security_class':'COMMON'} for key,r in q.items()}
    filtered,counts=filter_rows(claims,allowed)
    require(counts['accepted']==len(claims) and counts['rejected']==0,'claims filter')
    require(len({(x['security_id'],x['ex_date'],x['field'],x['source_id']) for x in claims})==len(claims),'duplicate claim')
    for r in claims:
        key=(r['security_id'],r['ex_date']);p=oldmap[key];source=r['source_id']
        require(source in sources and SCOPES.get(source)==r['source_scope'],'claim source scope')
        require((r['field']=='listing' and r['source_scope'] in ('ISSUER_LISTING','SEC_LISTING')) or
                (r['field'] in ('ex','record','payable','gross') and r['source_scope'] in ('ISSUER_HISTORY','ISSUER_ANNOUNCEMENT')),'claim type')
        expected={'ex':r['ex_date'],'record':p['record_date'],'payable':p['scheduled_pay_date'],'gross':p['gross_per_historical_share']}
        if r['field'] in expected:
            require(Decimal(r['value'])==Decimal(expected[r['field']]) if r['field']=='gross' else r['value']==expected[r['field']],'claim terms mismatch')
    for x in queue:
        p=oldmap[(x['security_id'],x['ex_date'])]
        require(p['symbol']==x['symbol'] and p['scheduled_pay_date']==x['model_pay_date'] and p['scheduled_pay_qualifier']==x['qualifier'],'D20 terms mismatch')
    return q,oldmap


def build(queue,oldmap,claims,attempts,calendar):
    bykey=collections.defaultdict(list)
    for r in claims:bykey[(r['security_id'],r['ex_date'])].append(r)
    sessions={x['session_date'] for x in read_csv(calendar) if x['session_date'].startswith('2020-')}
    probe={x['symbol']:x for x in attempts}
    expected={x['symbol'] for x in queue}-{'DG','BR','ATO','AJG'}
    require(len(probe)==len(attempts)==19 and set(probe)==expected,'Nasdaq probe coverage')
    require(all(x['state']=='UNAVAILABLE' and x['error']=='TIMEOUT' and not x['facts'] for x in attempts),'Nasdaq probe state')
    result=[]
    for x in queue:
        key=(x['security_id'],x['ex_date']);p=oldmap[key];item=bykey[key]
        listing=[z for z in item if z['field']=='listing']
        history=[z for z in item if z['field']=='ex' and z['source_scope']=='ISSUER_HISTORY']
        require(len(listing)<=1 and len(history)<=1,'ambiguous new claim')
        if history:
            source=history[0]['source_id'];group=[z for z in item if z['source_id']==source]
            require({z['field'] for z in group}=={'ex','record','payable','gross'},'issuer event linkage incomplete')
        gis=x['symbol']=='GIS'
        pub={'2020-04-08':'2020-01-27','2020-07-09':'2020-06-30'}.get(x['ex_date'],UNKNOWN) if gis else p['document_publication_date']
        declaration=UNKNOWN if gis else p['declaration_date']
        corroborating=next((z['source_id'] for z in item if z['field']=='record' and z['source_id'].startswith('d21_')),None)
        record_sources=p['terms_source']+(';' + corroborating if corroborating else '')
        row={
          'security_id':x['security_id'],'ex_date_queue':x['ex_date'],'symbol':x['symbol'],'security_class':'COMMON',
          'identity_status_d20':p['identity_status'],'identity_source_d20':p['identity_source'],
          'primary_listing_mic':listing[0]['value'] if listing else UNKNOWN,'primary_listing_source':listing[0]['source_id'] if listing else UNKNOWN,
          'primary_listing_status':('D20_ACCEPTED_ORIGINAL_NOT_RECHECKED' if x['symbol'] in ('DG','BR') else 'PRE_STOP_RECEIPT_ORIGINAL_NOT_RECHECKED') if listing else 'UNKNOWN',
          'listing_unknown_reason':'Нет проверенной привязки основной площадки на дату события' if not listing else 'NOT_APPLICABLE',
          'listing_unknown_effect':'Нельзя подтвердить применимость ex конкретной площадки' if not listing else 'NOT_APPLICABLE',
          'listing_unlock':'Датированный issuer или SEC документ с тикером, классом и площадкой' if not listing else 'NOT_APPLICABLE',
          'prior_other_venue_ex':x['ex_date'] if x['ex_scope']=='OTHER_VENUE_SAME_ISIN' else UNKNOWN,
          'prior_other_venue_source':p['ex_source'] if x['ex_scope']=='OTHER_VENUE_SAME_ISIN' else UNKNOWN,
          'us_calendar_session':'YES' if x['ex_date'] in sessions else 'NO',
          'calendar_right_equivalence':'UNKNOWN',
          'issuer_history_ex':history[0]['value'] if history else UNKNOWN,'issuer_history_source':history[0]['source_id'] if history else UNKNOWN,
          'issuer_history_status':'PRE_STOP_AGENT_OBSERVATION_REVIEW_PENDING' if history else 'NOT_FOUND_OR_NOT_CHECKED',
          'primary_exchange_ex':UNKNOWN,'primary_exchange_ex_source':UNKNOWN,'primary_exchange_ex_status':'UNKNOWN',
          'decision_time_utc':UNKNOWN,'source_available_before_decision':known_before_decision(None,None),
          'causal_unknown_reason':'Очередь не содержит подтвержденного времени решения и публикации каждой версии',
          'causal_unknown_effect':'Ретроспективное свидетельство не подтверждает доступ на момент решения',
          'causal_unlock':'Датированная версия источника и время решения с часовым поясом',
          'declaration_date':declaration,'document_publication_date':pub,
          'declaration_status':'EXACT_BOARD_DATE_UNKNOWN_PUBLICATION_ONLY' if gis else p['declaration_evidence_status'],
          'provider_declaration_candidate':p['provider_declaration_date'],
          'declaration_disagreement':p['declaration_disagreement'],
          'record_date':p['record_date'],'record_source':record_sources,'record_status':p['terms_status']+(';PRE_STOP_CORROBORATION_NOT_RECHECKED' if corroborating else ''),
          'scheduled_pay_date':p['scheduled_pay_date'],'scheduled_pay_qualifier':p['scheduled_pay_qualifier'],'payable_source':record_sources,
          'payable_status':p['terms_status']+(';PRE_STOP_CORROBORATION_NOT_RECHECKED' if corroborating else ''),
          'gross_usd_per_historical_share':p['gross_per_historical_share'],
          'issuer_paid_date':p['issuer_paid_date'],'issuer_paid_source':p['issuer_paid_source'],
          'issuer_paid_period':p['issuer_paid_period'] if x['symbol']=='FE' else 'NOT_APPLICABLE',
          'issuer_paid_period_source':p['issuer_paid_period_source'] if x['symbol']=='FE' else 'NOT_APPLICABLE',
          'issuer_paid_status':'ISSUER_REPORTED_DATE' if p['issuer_paid_date']!=UNKNOWN else ('ISSUER_REPORTED_QUARTER_ONLY' if x['symbol']=='FE' else 'UNKNOWN'),
          'issuer_paid_unknown_reason':'Нет записи эмитента или платежного агента с точной датой' if p['issuer_paid_date']==UNKNOWN else 'NOT_APPLICABLE',
          'issuer_paid_unknown_effect':'Нельзя установить фактическое первое звено платежа' if p['issuer_paid_date']==UNKNOWN else 'NOT_APPLICABLE',
          'issuer_paid_unlock':'Датированный платежный отчет эмитента или платежного агента' if p['issuer_paid_date']==UNKNOWN else 'NOT_APPLICABLE',
          'account_credit_time':UNKNOWN,'account_amount':UNKNOWN,'account_currency':UNKNOWN,'available_time':UNKNOWN,'available_amount':UNKNOWN,
          'account_status':'UNKNOWN_NO_RESEARCH_ACCOUNT_EVIDENCE',
          'cash_unknown_reason':'Нет привязанных проводок и правил доступности исследуемого счета',
          'cash_effect':'Нельзя подтвердить сумму и момент повторного использования',
          'cash_unlock':'Позиции и сделки счета, журнал депозитария и брокера, применимые удержания и правила доступности',
          'ex_unknown_reason':'Нет проверенного уведомления основной биржи для точного CUSIP и события',
          'ex_effect':'Нельзя подтвердить дату права на основной площадке и ее причинную доступность',
          'ex_unlock':'Датированное уведомление NYSE или Nasdaq с CUSIP, классом, датой ex и временем доступности',
          'search_stage':'PRIORITY_PARTIAL' if (x['symbol'],x['ex_date']) in PRIORITY else 'PARTIAL_STOP_AFTER_FILTER_INCIDENT',
          'nasdaq_attempt':'TIMEOUT' if x['symbol'] in probe else ('DG_TIMEOUT_REUSED' if x['symbol']=='DG' else 'PRIORITY_ROUTE_SEE_LOG'),
          'd20_scope':x['ex_scope']}
        result.append(row)
    require(sum(r['prior_other_venue_ex']!=UNKNOWN for r in result)==26,'26 other venues')
    require(sum(r['issuer_history_ex']!=UNKNOWN for r in result)==2,'two pre-stop issuer observations')
    require(sum(r['issuer_paid_date']!=UNKNOWN for r in result)==4,'four issuer-reported paid dates')
    require(all(r['primary_exchange_ex']==UNKNOWN and r['available_amount']==UNKNOWN for r in result),'unknown claims')
    require(sum(r['scheduled_pay_qualifier']=='ON_OR_BEFORE' for r in result)==3,'DG qualifier')
    summary={'status':'STOP_PARTIAL','queue':len(result),'priority_partially_checked':4,'other_venue_ex':26,
             'issuer_history_pre_stop_observations':2,'direct_exchange_ex_confirmed':0,'issuer_reported_paid_dates':4,
             'account_availability_confirmed':0,'nasdaq_distinct_timeouts':19,'remaining_events_not_fully_searched':26,
             'reason':'source-filter incident; empty approved source allowlist; HQ decision and source-specific review pending'}
    return result,summary


def negative_tests(queue,prior,claims,sources):
    def rejected(name,fn):
        try:fn()
        except (ValueError,KeyError):return
        raise ValueError('negative test accepted '+name)
    q=copy.deepcopy(queue);q[-1]=q[0].copy();rejected('duplicate event',lambda:validate(q,prior,claims,sources))
    c=copy.deepcopy(claims);c[0]['security_class']='PREFERRED';rejected('other class',lambda:validate(queue,prior,c,sources))
    c=copy.deepcopy(claims);c[0]['source_scope']='ISSUER_HISTORY';rejected('wrong source role',lambda:validate(queue,prior,c,sources))
    c=copy.deepcopy(claims);next(x for x in c if x['symbol']=='AJG' and x['field']=='gross')['value']='0.46';rejected('wrong event amount',lambda:validate(queue,prior,c,sources))
    require(known_before_decision('2021-01-01T10:00:00Z','2020-01-01T10:00:00Z')=='NO','late snapshot')
    return 5


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--write',action='store_true');parser.add_argument('--check',action='store_true');args=parser.parse_args()
    require(args.write!=args.check,'choose --write or --check')
    data,prior_raw,old_sources_raw,calendar=inputs()
    queue=read_csv(data['queue.csv']);prior=read_csv(prior_raw);claims=read_csv(data['source_claims.csv'])
    sources={x['id']:x for x in json.loads(old_sources_raw)+json.loads(data['new_sources.json'])}
    q,oldmap=validate(queue,prior,claims,sources)
    extra=read_csv(data['attempts_extra.csv'])
    require(len(extra)==47 and all((r['symbol'],r['ex_date']) in {(x['symbol'],x['ex_date']) for x in queue} for r in extra),'extra attempt scope')
    rows,summary=build(queue,oldmap,claims,json.loads(data['nasdaq_attempts.json']),calendar)
    summary['extra_attempt_records']=len(extra)
    summary['negative_controls']=negative_tests(queue,prior,claims,sources)
    artifacts={'register.csv':csv_bytes(rows),'summary.json':(json.dumps(summary,ensure_ascii=False,indent=2,sort_keys=True)+'\n').encode()}
    for name,expected in artifacts.items():
        p=HERE/name
        if args.write:p.write_bytes(expected)
        else:require(p.read_bytes()==expected,'output mismatch '+name)
    print(json.dumps(summary,ensure_ascii=False,sort_keys=True))


if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,FileNotFoundError,subprocess.CalledProcessError) as error:
        print('FAIL',str(error),file=sys.stderr);sys.exit(1)
