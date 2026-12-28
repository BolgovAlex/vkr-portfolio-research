#!/usr/bin/env python3
"""D20: bounded replay of a fixed queue, no portfolio books or strategy outcomes."""
import argparse
import collections
import copy
import csv
import datetime as dt
from decimal import Decimal
import gzip
import hashlib
import html
import io
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = 'f434111fe22c259a61ba0f2f3e01042a452af96c'
EXPECTED_QUEUE = '9162727c1f9e6654433bf0d48408b337dbcf523d064483373a0b1bd4d74cc949'
EXPECTED_HQ = '725441219037b0193874d3c422363d31d53e12bdffb7e53af3b6531ebc8a2c73'
UNKNOWN = 'UNKNOWN'
INDEXED_TERMS = {'fe_press','gis_jul','cl_history'}
EXCHANGE_TERMS = {'nasdaq_KMB','nasdaq_XEL','nasdaq_CHRW','nasdaq_MDLZ'}
ID_SOURCES = {s:'id_'+s.lower() for s in ('PAYX','PEP','WMT','PFE','WEC','XEL','VZ','MCD','MRK','MDLZ','JNJ','KMB','BR','ATO','AJG')}
ISSUER_PAID_PROOFS = {
    ('CUSIP.931142103','2020-03-19'):('wmt_paid','2020-04-06'),
    ('CUSIP.931142103','2020-05-07'):('wmt_paid','2020-06-01'),
    ('CUSIP.931142103','2020-08-13'):('wmt_paid','2020-09-08'),
    ('CUSIP.205887102','2020-08-03'):('cag_10q','2020-09-03'),
    ('CUSIP.30040W108','2020-09-16'):('es_10q','2020-09-30'),
    ('CUSIP.22160K105','2020-10-29'):('cost_paid_10q','2020-11-13'),
    ('CUSIP.363576109','2020-12-03'):('ajg_10k','2020-12-18'),
}
PAID_TEXT_CHECKS = {
    'wmt_paid':r'dividend installments payable on April 6, 2020, June 1, 2020, and September 8, 2020 were paid as scheduled',
    'cost_paid_10q':r'dividend in the amount of \$ ?0\.70 per share, which was paid on November 13, 2020',
    'cag_10q':r'On September 3, 2020, the Company paid a quarterly dividend payment of \$0\.2125 per share',
    'es_10q':r'approved a common share dividend payment of \$0\.5675 per share, which was paid on September 30, 2020',
    'ajg_10k':r'On December 18, 2020, we paid a fourth quarter dividend of \$0\.45 per common share',
}


def fail(message):
    raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_csv(data):
    return list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))))


def emit_csv(rows, fields):
    out = io.StringIO(newline='')
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def git_bytes(path):
    return subprocess.check_output(['git', 'show', BASE + ':' + path], cwd=ROOT)


def require(condition, message):
    if not condition:
        fail(message)


def iso_mdy(s):
    return dt.datetime.strptime(s, '%m/%d/%Y').date().isoformat()


def validate(queue, evidence):
    require(len(queue)==50 and len(evidence)==50, 'queue/evidence size')
    qkeys = [(r['security_id'],r['ex_date']) for r in queue]
    require(len(set(qkeys))==50, 'duplicate CUSIP + ex')
    qmap = {(r['symbol'],r['ex_date']):r for r in queue}
    require(len(qmap)==50, 'duplicate ticker + ex')
    ekeys = [(r['symbol'],r['ex_date']) for r in evidence]
    require(len(set(ekeys))==50 and set(ekeys)==set(qmap), 'evidence keys')
    for r in evidence:
        q = qmap[(r['symbol'],r['ex_date'])]
        require(r['scheduled_pay']==q['model_pay_date'], 'pay mismatch '+r['symbol'])
        require(Decimal(r['gross_usd'])==Decimal(q['model_usd_per_share']), 'gross mismatch '+r['symbol'])
        require(r['ex_date'][:4]=='2020', 'event outside approved year')
        for field in ('declared','record_date','scheduled_pay','issuer_paid_date'):
            if r[field]!=UNKNOWN:
                x=dt.date.fromisoformat(r[field])
                require(x.year<=2021, 'date outside approved scope')
        require(r['declared']==UNKNOWN or r['declared']<=r['ex_date'], 'declaration after ex '+r['symbol'])
        require(r['ex_date']<=r['record_date']<=r['scheduled_pay'], 'ex, record, payable order '+r['symbol'])
        expected=ISSUER_PAID_PROOFS.get((q['security_id'],r['ex_date']),(UNKNOWN,UNKNOWN))
        require((r['issuer_paid_source'],r['issuer_paid_date'])==expected, 'issuer payment proof does not match CUSIP + ex + source + date '+r['symbol'])
    require(qmap[('T','2020-10-08')]['model_usd_per_share']=='0.52', 'T nominal double scaling')
    require(sum(r['symbol']=='CAG' and r['ex_date']=='2020-08-03' for r in queue)==1, 'CAG duplicate')


def check_manifest(manifest):
    data = {}
    for name,pin in manifest.items():
        if name=='queue': raw=(HERE/'terra_b_2020.csv').read_bytes()
        elif name=='hq_inputs': raw=(HERE/'hq_inputs.json').read_bytes()
        elif name=='hq_task': raw=(ROOT/'research/hq_reviews/r15/HQ_REVIEW_R15.md').read_bytes()
        elif name=='hq_verify': raw=(HERE/'hq_verify.py').read_bytes()
        else:
            require(pin['git_revision']==BASE,'base revision')
            raw=git_bytes(pin['path'])
            blob=subprocess.check_output(['git','rev-parse',BASE+':'+pin['path']],cwd=ROOT,text=True).strip()
            require(blob==pin['git_blob'],'Git blob '+name)
        require(digest(raw)==pin['sha256'],'SHA-256 '+name)
        data[name]=raw
    require(digest(data['queue'])==EXPECTED_QUEUE,'HQ queue pin')
    require(digest(data['hq_inputs'])==EXPECTED_HQ,'HQ manifest pin')
    return data


def check_sources(registry, data, source_dir):
    ids={r['id'] for r in registry}
    require(len(ids)==len(registry),'duplicate source ID')
    checked=0
    for r in registry:
        require('observed_utc' in r and 'url' in r and 'state' in r and 'sha256' in r,'source receipt fields')
        if r['state']=='RETRIEVED_BASE_GIT':
            raw=git_bytes(r['git_path'])
            require(digest(raw)==r['sha256'],'BASE source hash '+r['id'])
            checked+=1
        elif r['state'] in ('RETRIEVED','RETRIEVED_RENDERED_NOT_ORIGINAL') and source_dir:
            raw=(source_dir/r['local_raw_name']).read_bytes()
            require(digest(raw)==r['sha256'] and len(raw)==r['bytes'],'external source hash '+r['id'])
            checked+=1
        elif r['state'] not in ('RETRIEVED','RETRIEVED_BASE_GIT','RETRIEVED_RENDERED_NOT_ORIGINAL'):
            require(r['sha256']==UNKNOWN,'unknown document promoted to verified '+r['id'])
    return ids,checked


def check_paid_text(source_dir):
    if source_dir is None:
        return 0
    for source_id,pattern in PAID_TEXT_CHECKS.items():
        raw=(source_dir/source_id).read_text(errors='replace')
        text=html.unescape(re.sub(r'<[^>]+>',' ',raw))
        text=re.sub(r'\s+',' ',text)
        require(re.search(pattern,text,re.I) is not None, 'issuer paid text '+source_id)
    return len(PAID_TEXT_CHECKS)


def check_rendered_terms(source_dir):
    if source_dir is None:
        return 0
    cases={
        'fe_press_web_render.txt':('11/8/2019 4:30 PM ET','$0.39','March 1, 2020','February 7, 2020'),
        'mdlz_press_web_render.txt':('December 2, 2020 at 3:15 PM EST','$0.315','Class A common stock','January 14, 2021','December 31, 2020'),
    }
    for name,expected in cases.items():
        text=(source_dir/name).read_text()
        require(all(item in text for item in expected),'rendered issuer terms '+name)
    return len(cases)


def validate_account_fact(row, registry):
    fields=('account_holding_before_ex','account_gross_amount','account_credit_date_time',
            'withholding_and_currency_conversion','available_date_time','available_timezone','available_amount','available_currency')
    if all(row[k]==UNKNOWN for k in fields):
        require(row['account_credit_scope']==UNKNOWN and row['account_credit_source']==UNKNOWN, 'source without account fact')
        return
    require(row['account_credit_scope']=='RESEARCH_ACCOUNT', 'foreign or unidentified account')
    if row['account_credit_date_time']!=UNKNOWN and row['issuer_paid_date']!=UNKNOWN:
        credited=dt.datetime.fromisoformat(row['account_credit_date_time'])
        require(credited.tzinfo is not None, 'credit timezone missing')
        require(credited.date()>=dt.date.fromisoformat(row['issuer_paid_date']) or row['account_credit_basis']=='BROKER_ADVANCE_WITH_DOCUMENT', 'credit before issuer payment without documented advance')
    # No account statement is among the authorized D20 inputs, so no known
    # account fact can be promoted even by changing a registry label
    fail('no authenticated research account statement among D20 inputs')


def grade(r, registry):
    terms=r['terms_source'].split(';')
    if r['declared']==UNKNOWN: declaration='UNKNOWN'
    elif r['symbol']=='FE': declaration='ISSUER_WEB_RENDER_2019_NO_HTML'
    elif r['symbol']=='MDLZ': declaration='ISSUER_WEB_RENDER_2020_NO_PDF'
    elif r['symbol']=='GIS' and any(x in INDEXED_TERMS for x in terms): declaration='INDEX_ONLY_NO_BYTES'
    elif r['symbol'] in ('BMY','CL','CAG'): declaration='INDEX_ONLY_NO_BYTES'
    elif all(x in EXCHANGE_TERMS or x in {'chrw_press','mdlz_press'} for x in terms): declaration='EXCHANGE_SNAPSHOT_2026'
    else: declaration='ISSUER_DOCUMENT_CAPTURED'
    if r['symbol']=='FE': terms_status='ISSUER_WEB_RENDER_NO_RAW_HTML_PLUS_FACTBOOK'
    elif r['symbol']=='MDLZ': terms_status='ISSUER_WEB_RENDER_NO_RAW_PDF_PLUS_EXCHANGE'
    elif r['symbol'] in ('GIS','CL') and any(x in INDEXED_TERMS for x in terms): terms_status='INDEX_ONLY_NO_BYTES'
    elif r['symbol']=='BMY': terms_status='ISSUER_10Q_AMOUNT_ONLY_REST_INDEX'
    elif r['symbol']=='PFE': terms_status='RECORD_INDEX_ONLY_OTHER_TERMS_ISSUER_10Q'
    elif r['symbol']=='CAG': terms_status='ISSUER_PAID_10Q_DECLARATION_INDEX'
    elif all(x in EXCHANGE_TERMS or x in {'chrw_press','mdlz_press'} for x in terms): terms_status='EXCHANGE_SNAPSHOT_2026'
    else: terms_status='ISSUER_DOCUMENT_CAPTURED'
    return declaration,terms_status


def first_unknown(r,identity,decl_status,terms_status):
    if identity=='TICKER_ONLY_CUSIP_LINK_UNCONFIRMED':
        return ('Связь тикера и CUSIP для исследуемого выпуска', 'Первичный документ может относиться к другому выпуску', 'Регуляторный документ с CUSIP и классом на дату события')
    if r['symbol']=='GILD' and r['declared']==UNKNOWN:
        return ('Дата решения совета директоров GILD', 'Дату провайдера 26.10 нельзя считать подтвержденным моментом возникновения информации', 'Протокол решения или датированное первичное уведомление эмитента')
    if decl_status in ('UNKNOWN','INDEX_ONLY_NO_BYTES'):
        return ('Дата объявления или байты документа эмитента', 'Не подтверждены условия и их доступность на дату решения', 'Датированная копия объявления с условиями и хешем')
    if 'WEB_RENDER' in terms_status:
        return ('Исходные байты объявления эмитента', 'Нельзя проверить хеш оригинального документа и его полную версию', 'Исходный HTML эмитента или удостоверенная архивная копия')
    if 'INDEX' in terms_status:
        return ('Часть условий из индекса без исходных байтов', 'Сумма или дата права могут быть неверны', 'Исходное объявление эмитента с реквизитами')
    if r['ex_scope'] in ('OTHER_VENUE_UNRESOLVED','OTHER_VENUE_DATE_FIELD','INDEX_ONLY','SECONDARY_ONLY'):
        return ('Ex исследуемого рынка не подтвержден первичным документом', 'Право и окно учета могут сдвинуться', 'Архив уведомления основной биржи для того же CUSIP')
    if r['ex_scope']=='OTHER_VENUE_SAME_ISIN':
        return ('Ex основной биржи и применимость котировки другой площадки', 'Разные даты площадок могут сдвинуть право', 'Уведомление основной биржи или депозитария по тому же CUSIP')
    return ('Фактическое владение до ex на исследуемом счете', 'Условное право может отсутствовать или иметь иную сумму', 'Позиции и сделки счета с датами расчета и корпоративным журналом')


def build(queue,evidence,registry,data):
    validate(queue,evidence)
    qmap={(r['symbol'],r['ex_date']):r for r in queue}
    source_map={r['id']:r for r in registry}
    for r in evidence:
        for k in ('terms_source','ex_source','issuer_paid_source'):
            for source_id in r[k].split(';'):
                require(source_id==UNKNOWN or source_id in source_map,'missing source '+source_id)
    # Compare only the 50 fixed ex dates, never show unrelated price or result rows
    events=read_csv(gzip.decompress(data['events']))
    keys=set(qmap)
    e0=collections.defaultdict(list)
    for r in events:
        key=(r['source_symbol'],r['event_date'])
        if key in keys and r['event_type']=='dividends': e0[key].append(r)
    require(set(e0)==keys and all(len(v)==1 for v in e0.values()),'provider event matching')
    provider_decl_compared=0
    provider_record_compared=0
    for r in evidence:
        provider=e0[(r['symbol'],r['ex_date'])][0]
        if provider['record_date']:
            require(provider['record_date']==r['record_date'],'provider record mismatch '+r['symbol']);provider_record_compared+=1
        if provider['payment_date']:
            require(provider['payment_date']==r['scheduled_pay'],'provider payable mismatch '+r['symbol'])
        if provider['declaration_date'] and r['declared']!=UNKNOWN:
            require(provider['declaration_date']==r['declared'],'provider declaration mismatch '+r['symbol']);provider_decl_compared+=1
    gild_provider=e0[('GILD','2020-12-14')][0]
    require(gild_provider['declaration_date']=='2020-10-26' and next(r for r in evidence if r['symbol']=='GILD')['declared']==UNKNOWN,'GILD provider declaration requires primary verification')
    consensus=collections.defaultdict(list)
    for r in read_csv(data['paydates_consensus']):
        key=(r['provider_symbol'],r['ex_date'])
        if key in keys: consensus[key].append(r)
    matched=0
    for r in queue:
        key=(r['symbol'],r['ex_date']); cs=consensus[key]
        if r['source_grade'].startswith('two_secondary'):
            require(any(x['pay_date']==r['model_pay_date'] for x in cs),'secondary pay-date '+str(key));matched+=1
    overlays=[r for r in read_csv(data['cash_overlay_r3']) if r['symbol']=='T' and r['date']=='2020-10-08']
    require(len(overlays)==1 and Decimal(overlays[0]['amount_usd'])==Decimal('.52') and overlays[0]['pay_date']=='2020-11-02','T overlay')
    terms=[r for r in read_csv(data['dividend_terms']) if r['source_symbol']=='MRK' and r['event_date'] in ('2020-06-12','2020-12-14') and r['event_type']=='dividends']
    require(len(terms)==2,'MRK pinned terms count')
    for term in terms:
        candidate=next(r for r in evidence if r['symbol']=='MRK' and r['ex_date']==term['event_date'])
        require(candidate['record_date']==term['record_date'] and candidate['scheduled_pay']==term['pay_date'] and Decimal(candidate['gross_usd'])==Decimal(term['amount_or_ratio']),'MRK pinned terms mismatch')
    nasdaq_count=0
    for sym in ('CHRW','KMB','PEP','WMT','XEL','MDLZ'):
        payload=json.loads(data['nasdaq_'+sym])['data']['dividends']['rows']
        for r in (v for v in evidence if v['symbol']==sym):
            z=[x for x in payload if x.get('exOrEffDate') and iso_mdy(x['exOrEffDate'])==r['ex_date']]
            require(len(z)==1,'NASDAQ unique '+sym+' '+r['ex_date']);z=z[0]
            require(iso_mdy(z['declarationDate'])==r['declared'],'NASDAQ declared '+sym)
            require(iso_mdy(z['recordDate'])==r['record_date'],'NASDAQ record '+sym)
            require(iso_mdy(z['paymentDate'])==r['scheduled_pay'],'NASDAQ pay '+sym)
            require(Decimal(z['amount'].replace('$',''))==Decimal(r['gross_usd']) and z['currency']=='USD','NASDAQ amount '+sym)
            nasdaq_count+=1
    sessions=sorted(r['session_date'] for r in read_csv(data['sessions']) if r['session_date'][:4]=='2020')
    next_sessions={d:next(x for x in sessions if x>d) for d in ('2020-03-01','2020-12-20')}
    require(next_sessions=={'2020-03-01':'2020-03-02','2020-12-20':'2020-12-21'},'next trading sessions')
    diffs=[]; result=[]
    for r in evidence:
        q=qmap[(r['symbol'],r['ex_date'])]; provider=e0[(r['symbol'],r['ex_date'])][0]
        model=Decimal(r['gross_usd']); raw=Decimal(provider['provider_amount'])
        nominal=Decimal(provider['nominal_amount']) if provider['nominal_amount'] else None
        if raw!=model or (nominal is not None and abs(nominal-model)>Decimal('0.00000005')):
            diffs.append({'symbol':r['symbol'],'ex_date':r['ex_date'],'CUSIP':q['security_id'],'model_usd':str(model),'provider_raw_usd':str(raw),'provider_legacy_nominal_usd':str(nominal) if nominal is not None else UNKNOWN,'interpretation':('T_ALREADY_NOMINAL_DO_NOT_SCALE' if r['symbol']=='T' else ('WMT_HISTORICAL_ISSUER_054_VS_PROVIDER_018' if r['symbol']=='WMT' else ('PROVIDER_PRECISION_ROUNDED_4TH_DECIMAL' if r['symbol'] in ('HRL','CAG','WEC','PEP','ES','VZ') else 'RAW_PROVIDER_DIFFERS_FROM_HISTORICAL_NOMINAL'))) })
        scope=r['ex_scope']; symbol=r['symbol']
        other_identity={'DG':'duess_2020-04-06','GIS':'duess_2020-07-09','HRL':'duess_2020-10-16','CHRW':'hamburg_2020-06-04'}
        identity=('SAME_ISIN_OTHER_VENUE' if scope=='OTHER_VENUE_SAME_ISIN' or symbol=='CHRW' else ('SEC_NAME_CUSIP_CROSSWALK' if symbol in ID_SOURCES else ('SAME_ISIN_DIFFERENT_2020_EVENT' if symbol in other_identity else 'TICKER_ONLY_CUSIP_LINK_UNCONFIRMED')))
        identity_source=(other_identity[symbol] if symbol=='CHRW' or identity=='SAME_ISIN_DIFFERENT_2020_EVENT' else (r['ex_source'] if identity=='SAME_ISIN_OTHER_VENUE' else ID_SOURCES.get(symbol,UNKNOWN)))
        decl_status,terms_status=grade(r,source_map)
        first,impact,unlock=first_unknown(r,identity,decl_status,terms_status)
        actual=r['issuer_paid_date']
        next_session=next_sessions.get(r['scheduled_pay'],UNKNOWN)
        publication_date={('EXPD','2020-05-29'):'2020-05-06',('MCD','2020-11-30'):'2020-10-08',('GILD','2020-12-14'):'2020-10-28',('AEE','2020-12-08'):'2020-10-09',('MRK','2020-06-12'):'2020-05-26',('MRK','2020-12-14'):'2020-11-17',('RSG','2020-12-31'):'2020-10-27',('D','2020-12-03'):'2020-11-04',('FE','2020-02-06'):'2019-11-08',('MDLZ','2020-12-30'):'2020-12-02'}.get((symbol,r['ex_date']),UNKNOWN)
        result.append({
          'security_id':q['security_id'],'symbol':symbol,'class':'Class A common' if symbol=='MDLZ' else 'common',
          'identity_status':identity,'identity_source':identity_source+(';id_mdlz_class' if symbol=='MDLZ' else ''),
          'class_evidence':'SEC_CLASS_A_CROSSWALK_2021' if symbol=='MDLZ' else 'ISSUER_OR_SEC_COMMON_OR_QUEUE_CROSSWALK',
          'declaration_date':r['declared'],'declaration_evidence_status':decl_status,'provider_declaration_date':provider['declaration_date'] or UNKNOWN,
          'declaration_disagreement':'PROVIDER_CANDIDATE_2020_10_26_NOT_PRIMARY_CERTIFIED_PUBLICATION_2020_10_28' if symbol=='GILD' else 'NONE_IDENTIFIED',
          'ex_date':r['ex_date'],'ex_source':r['ex_source'],'ex_scope':scope,
          'record_date':r['record_date'],'scheduled_pay_date':r['scheduled_pay'],'scheduled_pay_qualifier':'ON_OR_BEFORE' if symbol=='DG' else 'PAYABLE',
          'currency':'USD','gross_per_historical_share':r['gross_usd'],'terms_source':r['terms_source'],'terms_status':terms_status,
          'terms_locator':'Dividend for '+symbol+'; declaration '+r['declared']+'; record '+r['record_date']+'; payable '+r['scheduled_pay']+'; USD '+r['gross_usd']+' per share; each source may support only part of fields',
          'ex_locator':r['detail']+'; event '+r['ex_date'],
          'document_publication_date':publication_date,'document_publication_time':{'FE':'16:30','MDLZ':'15:15'}.get(symbol,UNKNOWN),'document_publication_timezone':'America/New_York' if symbol in ('FE','MDLZ') else UNKNOWN,
          'issuer_paid_date':actual,'issuer_paid_source':r['issuer_paid_source'],
          'issuer_paid_period':'2020-Q1' if symbol=='FE' else 'NOT_APPLICABLE','issuer_paid_period_source':'fe_10k' if symbol=='FE' else 'NOT_APPLICABLE',
          'issuer_paid_time':UNKNOWN,'issuer_paid_timezone':UNKNOWN,
          'issuer_payment_unknown_reason':'Нет записи платежного агента или эмитента о точном перечислении и времени',
          'issuer_payment_unknown_effect':'Не установлено прохождение первого звена платежной цепочки',
          'issuer_payment_unlock':'Датированный отчет эмитента и платежного агента с временем и зоной',
          'publication_unknown_reason':'Время или дата публикации не извлечены либо исходные байты недоступны',
          'publication_unknown_effect':'Не подтверждена доступность сведений на точный момент сигнала',
          'publication_unknown_unlock':'Датированная архивная копия источника и журнал публикации с часовым поясом',
          'next_trading_session_after_sunday':next_session if symbol in ('FE','D') else 'NOT_APPLICABLE',
          'first_settlement_session':'2020-03-02' if symbol=='FE' else ('2020-12-21' if symbol=='D' else 'NOT_APPLICABLE'),
          'settlement_session_status':'PLANNED_FROM_DTC_2019_ANTICIPATED_CALENDAR_RENDER_NOT_ACTUAL_OPERATION' if symbol in ('FE','D') else 'NOT_APPLICABLE',
          'settlement_calendar_source':'dtc_holidays_render' if symbol in ('FE','D') else UNKNOWN,
          'account_holding_before_ex':UNKNOWN,'account_gross_amount':UNKNOWN,'account_credit_date_time':UNKNOWN,
          'account_credit_scope':UNKNOWN,'account_credit_source':UNKNOWN,'account_credit_basis':UNKNOWN,
          'withholding_and_currency_conversion':UNKNOWN,'available_date_time':UNKNOWN,'available_timezone':UNKNOWN,'available_amount':UNKNOWN,'available_currency':UNKNOWN,
          'first_unknown':first,'effect_of_unknown':impact,'unlock_condition':unlock,
          'account_fields_unknown_reason':'Нет выписки, корпоративного журнала, налоговых удержаний и правил доступности конкретного счета',
          'account_fields_effect':'Фактическая сумма и момент повторного использования денег не установлены',
          'account_fields_unlock':'Выписка, сделки и позиции счета, записи депозитария и брокера, применимые правила расчета',
          'original_HQ_grade':q['source_grade'],'provider_raw_usd':provider['provider_amount'],'provider_legacy_nominal_usd':provider['nominal_amount'] or UNKNOWN,'detail':r['detail']})
    for row in result:
        validate_account_fact(row,registry)
    require(len(diffs)==15,'15 provider amount discrepancies')
    require(nasdaq_count==10 and matched==33,'source comparison counts')
    require(next(r for r in result if r['symbol']=='MRK' and r['scheduled_pay_date']=='2021-01-08')['ex_date']=='2020-12-14','MRK boundary')
    require(next(r for r in result if r['symbol']=='MDLZ')['ex_date']=='2020-12-30','MDLZ boundary')
    require(all(r['issuer_paid_date']==UNKNOWN for r in result if r['symbol'] in ('FE','D')),'Sunday issuer payment unknown')
    return result,diffs,{'queue':len(queue),'secondary_pay_agreements':matched,'nasdaq_event_matches':nasdaq_count,'mrk_pinned_term_matches':len(terms),'provider_declarations_compared':provider_decl_compared,'provider_records_compared':provider_record_compared,'provider_differences_raw_or_legacy':len(diffs),'provider_raw_differences':sum(Decimal(r['provider_raw_usd'])!=Decimal(r['model_usd']) for r in diffs),'issuer_paid_exact':sum(x['issuer_paid_date']!=UNKNOWN for x in result),'ex_scope':dict(collections.Counter(x['ex_scope'] for x in result)),'terms_status':dict(collections.Counter(x['terms_status'] for x in result)),'identity_status':dict(collections.Counter(x['identity_status'] for x in result)),'next_trading_sessions':next_sessions}


def negative_tests(queue,evidence,registry,result,data):
    def rejects(label,fn):
        try:fn()
        except (ValueError, AssertionError, KeyError):return
        fail('negative control did not reject '+label)
    a=copy.deepcopy(queue);a[1]=a[0]; rejects('duplicate key',lambda:validate(a,evidence))
    a=copy.deepcopy(evidence); next(r for r in a if r['symbol']=='T')['gross_usd']='0.68848';rejects('T double scaling',lambda:validate(queue,a))
    a=copy.deepcopy(evidence);next(r for r in a if r['symbol']=='CAG')['gross_usd']='0.213';rejects('CAG rounding',lambda:validate(queue,a))
    a=copy.deepcopy(evidence);next(r for r in a if r['symbol']=='FE')['issuer_paid_date']='2020-03-02';rejects('fabricated Sunday transfer',lambda:validate(queue,a))
    a=copy.deepcopy(evidence);next(r for r in a if r['symbol']=='MDLZ')['record_date']='2022-01-01';rejects('closed year',lambda:validate(queue,a))
    a=copy.deepcopy(registry); next(r for r in a if r['state'] not in ('RETRIEVED','RETRIEVED_BASE_GIT','RETRIEVED_RENDERED_NOT_ORIGINAL'))['sha256']='0'*64
    rejects('invented source hash',lambda:check_sources(a,{},None))
    a=copy.deepcopy(evidence);next(r for r in a if r['symbol']=='AJG')['issuer_paid_date']='2020-11-18';rejects('wrong issuer paid date',lambda:validate(queue,a))
    a=copy.deepcopy(evidence);z=next(r for r in a if r['symbol']=='GILD');z['issuer_paid_source']='ajg_10k';z['issuer_paid_date']='2020-12-30';rejects('foreign issuer paid source',lambda:validate(queue,a))
    a=copy.deepcopy(evidence);next(r for r in a if r['symbol']=='AJG')['issuer_paid_source']='id_mdlz';rejects('unrelated document as payment',lambda:validate(queue,a))
    a=copy.deepcopy(evidence);next(r for r in a if r['symbol']=='RSG' and r['ex_date']=='2020-12-31')['record_date']='2020-01-03';rejects('record before ex',lambda:validate(queue,a))
    a=copy.deepcopy(evidence);next(r for r in a if r['symbol']=='RSG' and r['ex_date']=='2020-12-31')['declared']='2021-01-14';rejects('declaration after ex',lambda:validate(queue,a))
    a=copy.deepcopy(next(r for r in result if r['symbol']=='COST'));a['account_credit_scope']='OTHER_ACCOUNT';a['account_credit_source']='other_broker';a['account_credit_date_time']='2020-11-14T12:00:00+00:00';rejects('foreign account',lambda:validate_account_fact(a,registry))
    a=copy.deepcopy(next(r for r in result if r['symbol']=='COST'));a['account_credit_scope']='RESEARCH_ACCOUNT';a['account_credit_source']='fake_statement';a['account_credit_date_time']='2020-11-12T12:00:00+00:00';rejects('credit before issuer payment',lambda:validate_account_fact(a,registry))
    a=copy.deepcopy(next(r for r in result if r['symbol']=='COST'));a['account_credit_scope']='RESEARCH_ACCOUNT';a['account_credit_source']='id_mdlz';a['account_credit_date_time']='2020-11-14T12:00:00+00:00'
    b=copy.deepcopy(registry);next(r for r in b if r['id']=='id_mdlz')['scope']='VERIFIED_RESEARCH_ACCOUNT_STATEMENT';rejects('relabel public source as account evidence',lambda:validate_account_fact(a,b))
    a=copy.deepcopy(evidence);next(r for r in a if r['symbol']=='GILD')['declared']='2020-10-28';rejects('GILD publication treated as declaration',lambda:build(queue,a,registry,data))
    return 15


def main():
    p=argparse.ArgumentParser(); p.add_argument('--write',action='store_true');p.add_argument('--check',action='store_true');p.add_argument('--source-dir',type=Path);args=p.parse_args()
    require(args.write != args.check,'choose exactly one of --write or --check')
    queue=read_csv((HERE/'terra_b_2020.csv').read_bytes()); evidence=read_csv((HERE/'evidence_input.csv').read_bytes())
    manifest=json.loads((HERE/'input_manifest.json').read_text());registry=json.loads((HERE/'source_registry.json').read_text())
    validate(queue,evidence); data=check_manifest(manifest);ids,checked=check_sources(registry,data,args.source_dir)
    paid_text_checked=check_paid_text(args.source_dir)
    rendered_terms_checked=check_rendered_terms(args.source_dir)
    result,diffs,stats=build(queue,evidence,registry,data);stats['negative_controls']=negative_tests(queue,evidence,registry,result,data)
    artifacts={'dividend_register.csv':emit_csv(result,list(result[0])),'provider_differences.csv':emit_csv(diffs,list(diffs[0])),'check_summary.json':(json.dumps(stats,ensure_ascii=False,indent=2,sort_keys=True)+'\n').encode()}
    for name,expected in artifacts.items():
        pth=HERE/name
        if args.write:pth.write_bytes(expected)
        else:require(pth.read_bytes()==expected,'output differs '+name)
    print(json.dumps({'status':'PASS','stats':stats,'source_hashes_checked':checked,'source_receipts':len(registry),'external_source_bytes_checked':bool(args.source_dir),'issuer_paid_documents_text_checked':paid_text_checked,'rendered_issuer_terms_checked':rendered_terms_checked,'disclaimer':'author verification, not independent review'},ensure_ascii=False,sort_keys=True))

if __name__=='__main__':
    try:main()
    except (ValueError,AssertionError,KeyError,FileNotFoundError,subprocess.CalledProcessError) as e:
        print('FAIL:',e,file=sys.stderr);sys.exit(1)
