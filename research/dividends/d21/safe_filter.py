#!/usr/bin/env python3
"""D21 structured filtering: never log or return fields from rejected source rows."""
import datetime as dt
from decimal import Decimal, InvalidOperation
import html
import re
import unicodedata
from urllib.parse import unquote, urlsplit

DATE_FIELDS={'ex','record','payable','declaration','issuer_paid'}
OTHER_FIELDS={'gross','listing'}
LISTINGS={'XNYS','XNAS','ARCX','XASE','XHMB','XDUS','UNKNOWN'}
QUALIFIERS={'EXACT','ON_OR_BEFORE','UNKNOWN'}


def _date(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):
        return None
    try:
        day=dt.date.fromisoformat(value)
    except ValueError:
        return None
    return value if dt.date(2019,1,1)<=day<=dt.date(2021,12,31) else None


def _number(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d{1,4}(?:\.\d{1,6})?',value):
        return None
    try:
        return value if Decimal(value)>0 else None
    except InvalidOperation:
        return None


def filter_rows(rows, allowed):
    """Return only whitelisted scalar data; no output, logging or exception payloads."""
    result=[]
    rejected=0
    for row in rows:
        if type(row) is not dict:
            rejected+=1
            continue
        sid=row.get('security_id'); ex=row.get('ex_date'); symbol=row.get('symbol')
        kind=row.get('field'); value=row.get('value'); security_class=row.get('security_class')
        qualifier=row.get('qualifier','UNKNOWN')
        if not all(isinstance(item,str) for item in (sid,ex,symbol,kind,security_class,qualifier)):
            rejected+=1
            continue
        expected=allowed.get((sid,ex))
        if expected is None or symbol!=expected.get('symbol') or security_class!=expected.get('security_class'):
            rejected+=1
            continue
        if kind in DATE_FIELDS:
            parsed=_date(value)
        elif kind=='gross':
            parsed=_number(value)
        elif kind=='listing':
            parsed=value if isinstance(value,str) and value in LISTINGS else None
        else:
            parsed=None
        if parsed is None or qualifier not in QUALIFIERS:
            rejected+=1
            continue
        if kind=='issuer_paid' and (qualifier!='EXACT' or row.get('proof_class')!='ISSUER_EXPLICIT_PAID'):
            rejected+=1
            continue
        result.append({'security_id':sid,'ex_date':ex,'symbol':symbol,'security_class':security_class,
                       'field':kind,'value':parsed,'qualifier':qualifier,
                       'event_match':'MATCHES_TARGET' if kind=='ex' and parsed==ex else ('CONFLICT_UNBOUND' if kind=='ex' else 'NOT_EX')})
    return result,{'accepted':len(result),'rejected':rejected}


def known_before_decision(published, decision):
    """A timestamp needs both a timezone and a publication no later than decision."""
    if not isinstance(published,str) or not isinstance(decision,str) or not published or not decision:
        return 'UNKNOWN'
    try:
        p=dt.datetime.fromisoformat(published.replace('Z','+00:00'))
        d=dt.datetime.fromisoformat(decision.replace('Z','+00:00'))
        if p.tzinfo is None or d.tzinfo is None:
            return 'UNKNOWN'
    except (ValueError,TypeError):
        return 'UNKNOWN'
    if not 2019<=d.year<=2021:
        return 'UNKNOWN'
    return 'YES' if p<=d else 'NO'


def filter_urls(rows, authorized):
    """Allow only exact, pre-bound historical URLs; never reveal rejected links."""
    accepted=[]
    rejected=0
    for row in rows:
        if type(row) is not dict:
            rejected+=1
            continue
        sid=row.get('security_id');ex=row.get('ex_date');symbol=row.get('symbol')
        security_class=row.get('security_class');url=row.get('url')
        if not all(isinstance(x,str) for x in (sid,ex,symbol,security_class,url)):
            rejected+=1
            continue
        if _date(ex)!=ex or not ex.startswith('2020-'):
            rejected+=1
            continue
        expected=authorized.get((sid,ex))
        if type(expected) is not dict or symbol!=expected.get('symbol') or security_class!=expected.get('security_class'):
            rejected+=1
            continue
        urls=expected.get('urls')
        if type(urls) is not dict or url not in urls:
            rejected+=1
            continue
        meta=urls[url]
        if type(meta) is not dict or meta.get('event_specific') is not True or meta.get('document_year') not in (2019,2020,2021):
            rejected+=1
            continue
        decoded=url
        for _ in range(8):
            next_value=unicodedata.normalize('NFKC',html.unescape(unquote(decoded)))
            if next_value==decoded:
                break
            decoded=next_value
        else:
            rejected+=1
            continue
        try:
            parts=urlsplit(decoded)
        except ValueError:
            rejected+=1
            continue
        if (len(url)>2048 or any(ord(c)<32 or ord(c)==127 for c in decoded)
                or parts.scheme!='https' or not parts.hostname or parts.username or parts.password
                or re.search(r'20(?:2[2-9]|[3-9][0-9])',decoded) or re.search(r'%[0-9a-fA-F]{2}',decoded)):
            rejected+=1
            continue
        accepted.append({'security_id':sid,'ex_date':ex,'symbol':symbol,'security_class':security_class,'url':url})
    return accepted,{'accepted':len(accepted),'rejected':rejected}
