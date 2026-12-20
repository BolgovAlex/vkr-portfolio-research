#!/usr/bin/env python3
"""Parse mixed HTML tables without printing or returning non-target source text."""
from datetime import datetime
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
        try:return datetime.strptime(value,fmt).date().isoformat()
        except (ValueError,TypeError):pass
    return None


def _header(row):
    normalized=[re.sub(r'[^a-z]+',' ',x.lower()).strip() for x in row]
    result={}
    for i,name in enumerate(normalized):
        if name in ('ex dividend','ex dividend date','ex date'):result['ex']=i
        elif name in ('record','record date'):result['record']=i
        elif name in ('payable','payment','payment date','payable date'):result['payable']=i
        elif name in ('amount','dividend amount','amount per share'):result['gross']=i
        elif name in ('symbol','ticker','ticker symbol'):result['symbol']=i
        elif name in ('class','security class','share class'):result['security_class']=i
        elif name in ('cusip','security id'):result['security_id']=i
    return result if {'ex','record','payable','gross'}<=set(result) else None


def extract_target(document, binding):
    """Return sanitized facts and aggregate counts, or an empty result on parse failure."""
    if not isinstance(document,str) or type(binding) is not dict:
        return [],{'accepted_facts':0,'discarded_rows':0,'status':'INVALID_INPUT'}
    keys=('security_id','ex_date','symbol','security_class')
    if not all(isinstance(binding.get(k),str) for k in keys):
        return [],{'accepted_facts':0,'discarded_rows':0,'status':'INVALID_BINDING'}
    parser=_Tables()
    try:parser.feed(document);parser.close()
    except Exception:return [],{'accepted_facts':0,'discarded_rows':0,'status':'PARSE_ERROR'}
    candidates=[];discarded=0;target_rows=0
    for table in parser.tables:
        headers=None
        for row in table:
            candidate_header=_header(row)
            if candidate_header is not None:
                headers=candidate_header
                continue
            if headers is None:
                discarded+=1;continue
            if len(row)<=max(headers.values()) or _date(row[headers['ex']])!=binding['ex_date']:
                discarded+=1;continue
            if ('symbol' in headers and row[headers['symbol']].strip().upper()!=binding['symbol']):
                discarded+=1;continue
            if 'security_id' in headers and row[headers['security_id']].strip().upper() not in (binding['security_id'],binding['security_id'].removeprefix('CUSIP.')):
                discarded+=1;continue
            if 'security_class' in headers:
                source_class=re.sub(r'[^A-Z]+',' ',row[headers['security_class']].upper()).strip()
                if binding['security_class']!='COMMON' or source_class not in ('COMMON','COMMON STOCK','COMMON SHARES','ORDINARY SHARES'):
                    discarded+=1;continue
            target_rows+=1
            for field in ('ex','record','payable','gross'):
                raw=row[headers[field]]
                value=raw.removeprefix('$').strip() if field=='gross' else _date(raw)
                candidates.append({**{k:binding[k] for k in keys},'field':field,'value':value,'qualifier':'EXACT'})
    allowed={(binding['security_id'],binding['ex_date']):{'symbol':binding['symbol'],'security_class':binding['security_class']}}
    facts,stats=filter_rows(candidates,allowed)
    status=('ONE_TARGET_ROW' if len(facts)==4 else 'TARGET_ROW_INCOMPLETE') if target_rows==1 else ('NO_TARGET_ROW' if target_rows==0 else 'AMBIGUOUS_TARGET_ROWS')
    if target_rows!=1:facts=[]
    return facts,{'accepted_facts':len(facts),'discarded_rows':discarded+stats['rejected'],'status':status}
