#!/usr/bin/env python3
"""Parse only a version-bound table without exposing non-target source text."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
import re
from safe_filter import filter_rows


class _Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables=[];self.table=None;self.row=None;self.cell=None;self.depth=0

    def handle_starttag(self,tag,attrs):
        if tag=='table':
            self.depth+=1
            if self.depth==1:self.table=[]
        elif self.depth==1 and tag=='tr':self.row=[]
        elif self.depth==1 and self.row is not None and tag in ('td','th'):self.cell=[]

    def handle_data(self,data):
        if self.cell is not None:self.cell.append(data)

    def handle_endtag(self,tag):
        if self.depth==1 and tag in ('td','th') and self.cell is not None:
            self.row.append(' '.join(''.join(self.cell).split()));self.cell=None
        elif self.depth==1 and tag=='tr' and self.row is not None:
            self.table.append(self.row);self.row=None;self.cell=None
        elif tag=='table' and self.depth:
            if self.depth==1 and self.table is not None:self.tables.append(self.table);self.table=None
            self.depth-=1


def _date(value):
    for fmt in ('%m/%d/%Y','%Y-%m-%d'):
        try:
            result=datetime.strptime(value,fmt).date()
            return result.isoformat() if 2019<=result.year<=2021 else None
        except (ValueError,TypeError):pass
    return None


def _labels(row):
    return [re.sub(r'[^a-z]+',' ',x.lower()).strip() for x in row]


def _header(row):
    result={};duplicate=False
    for i,name in enumerate(_labels(row)):
        key=None
        if name in ('ex dividend','ex dividend date','ex date'):key='ex'
        elif name in ('record','record date'):key='record'
        elif name in ('payable','payment','payment date','payable date'):key='payable'
        elif name in ('amount','dividend amount','amount per share'):key='gross'
        elif name in ('symbol','ticker','ticker symbol'):key='symbol'
        elif name in ('class','security class','share class','share type','security type','stock type','class of security'):key='security_class'
        elif name in ('cusip','security id'):key='security_id'
        if key:
            if key in result:duplicate=True
            result[key]=i
    required={'ex','record','payable','gross'}
    if not required<=set(result):return None,False
    return result,duplicate


def valid_schema(expected_headers):
    if type(expected_headers) is not list or not expected_headers or not all(isinstance(x,str) for x in expected_headers):return False
    found,duplicate=_header(expected_headers)
    return found is not None and not duplicate and _labels(expected_headers)==expected_headers


def _amount(value):
    if not isinstance(value,str):return None
    value=value.removeprefix('$').strip()
    if not re.fullmatch(r'\d{1,4}(?:\.\d{1,6})?',value):return None
    try:return value if Decimal(value)>0 else None
    except InvalidOperation:return None


def _identity(row,headers,binding):
    if 'symbol' in headers and row[headers['symbol']].strip().upper()!=binding['symbol']:return False
    if 'security_id' in headers and row[headers['security_id']].strip().upper() not in (binding['security_id'],binding['security_id'].removeprefix('CUSIP.')):return False
    if 'security_class' in headers:
        source_class=re.sub(r'[^A-Z]+',' ',row[headers['security_class']].upper()).strip()
        if binding['security_class']!='COMMON' or source_class not in ('COMMON','COMMON STOCK','COMMON SHARES','ORDINARY SHARES'):return False
    return True


def extract_target(document,binding,expected_headers,event_anchor=None):
    """Return typed target facts and counts; no source text or rejected rows."""
    empty=lambda status,discarded=0:([],{'accepted_facts':0,'discarded_rows':discarded,'status':status})
    if not isinstance(document,str) or type(binding) is not dict:return empty('INVALID_INPUT')
    keys=('security_id','ex_date','symbol','security_class')
    if not all(isinstance(binding.get(k),str) for k in keys):return empty('INVALID_BINDING')
    if not valid_schema(expected_headers):return empty('SCHEMA_NOT_BOUND')
    parser=_Tables()
    try:parser.feed(document);parser.close()
    except Exception:return empty('PARSE_ERROR')
    selected=[];discarded=0;schema_seen=False
    for table in parser.tables:
        headers=None
        for row in table:
            candidate_header,duplicate=_header(row)
            if candidate_header is not None:
                if duplicate or _labels(row)!=expected_headers:return empty('SCHEMA_CONFLICT',discarded)
                headers=candidate_header;schema_seen=True;continue
            if headers is None or len(row)<=max(headers.values()):discarded+=1;continue
            if not _identity(row,headers,binding):discarded+=1;continue
            ex=_date(row[headers['ex']]);record=_date(row[headers['record']]);payable=_date(row[headers['payable']]);gross=_amount(row[headers['gross']])
            if ex is None:discarded+=1;continue
            same_terms=None
            if type(event_anchor) is dict and record and payable and gross:
                try:
                    same_terms=(record==event_anchor.get('record_date') and payable==event_anchor.get('payable_date')
                                and Decimal(gross)==Decimal(str(event_anchor.get('gross'))))
                except InvalidOperation:same_terms=False
            matches=ex==binding['ex_date'] or same_terms is True
            if not matches:discarded+=1;continue
            selected.append((ex,record,payable,gross,same_terms))
    if len(selected)!=1:return empty('NO_TARGET_ROW' if not selected and schema_seen else ('SCHEMA_NOT_FOUND' if not selected else 'AMBIGUOUS_TARGET_ROWS'),discarded)
    ex,record,payable,gross,same_terms=selected[0]
    candidates=[]
    for field,value in (('ex',ex),('record',record),('payable',payable),('gross',gross)):
        candidates.append({**{k:binding[k] for k in keys},'field':field,'value':value,'qualifier':'UNKNOWN' if field=='payable' else 'EXACT'})
    allowed={(binding['security_id'],binding['ex_date']):{'symbol':binding['symbol'],'security_class':binding['security_class']}}
    facts,stats=filter_rows(candidates,allowed)
    if len(facts)!=4:status='TARGET_ROW_INCOMPLETE'
    elif not ex<=record<=payable:status='CHRONOLOGY_CONFLICT'
    elif same_terms is False:status='TERMS_CONFLICT'
    elif ex!=binding['ex_date']:status='CONFLICT_EVENT_BOUND'
    else:status='ONE_TARGET_ROW'
    return facts,{'accepted_facts':len(facts),'discarded_rows':discarded+stats['rejected'],'status':status}
