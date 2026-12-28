#!/usr/bin/env python3
"""Read the frozen June 12 tape against the fixed May 29 analytical cohort."""
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from coverage import evaluate
from scanner import read_events
from verify_universe import verify as verify_universe

HERE=Path(__file__).resolve().parent
SOURCE=HERE.parent.parent/'stages/s02/public_window_2026'/'audit.json.gz'
WMT=HERE.parent.parent/'completion'/'s01_wmt_nasdaq_cross'/'extract.c'
WMT_SHA='adee25c9e68ae6264fb8e9eb1e17bdce066bdf42ff2491776b666de229fb1032'
EXTRACT_SHA='c905804527d4478fe2e89178ea57a890bbfb93e924f0e92968b51ae26bc20b8e'
PROTOCOL_SHA='e141047b94aec3c100d4a46b229088f97e56bfa2e0b7c67ca895c04b250ec5c6'
URL='https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/S061226-v50.txt.gz'
ALIASES={'BF-B':'BF.B','BRK-B':'BRK.B'}
TARGETS=('AAPL','MSFT','NVDA','AMZN')


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda:source.read(8*1024*1024),b''):
            h.update(block)
    return h.hexdigest()


def check_reader():
    b=WMT.read_bytes()
    if hashlib.sha256(b).hexdigest()!=WMT_SHA or digest(HERE/'extract.c')!=EXTRACT_SHA or digest(HERE/'PROTOCOL.md')!=PROTOCOL_SHA:
        raise ValueError('frozen reader or protocol hash mismatch')
    old=b'type==\'H\' && !memcmp(p+11,"WMT     ",8)'
    if b.count(old)!=1 or b.replace(old,b'type==\'H\'')!=(HERE/'extract.c').read_bytes():
        raise ValueError('reader differs beyond approved all-symbol H filter')


def main():
    if len(sys.argv)!=2:
        raise SystemExit('usage: python3 run.py /path/to/S061226-v50.txt.gz')
    path=Path(sys.argv[1])
    receipt=json.loads((HERE/'input-receipt.json').read_text())
    expected=('2026-06-12',URL,17894268560,'"cde32cfe443dd1:0"',267)
    actual=(receipt.get('date'),receipt.get('url'),receipt.get('bytes'),receipt.get('etag'),receipt.get('range_responses'))
    if actual!=expected or not re.fullmatch('[0-9a-f]{64}',receipt.get('sha256','')):
        raise ValueError('frozen source receipt metadata mismatch')
    check_reader()
    universe_receipt=json.loads((HERE/'universe-receipt.json').read_text())
    verify_universe(SOURCE,HERE/'universe.csv',universe_receipt)
    with (HERE/'universe.csv').open(newline='') as stream:
        universe=list(csv.DictReader(stream))
    if path.stat().st_size!=receipt['bytes'] or digest(path)!=receipt['sha256']:
        raise ValueError('source archive size or SHA-256 mismatch')
    names={r['ticker'] for r in universe}|set(ALIASES.values())
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        exe=Path(tmp)/'extract'
        subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror',str(HERE/'extract.c'),'-lz','-o',str(exe)],check=True)
        events,meta=read_events(exe,path,names)
    coverage=evaluate(universe,events)
    rows={r['ticker']:r for r in coverage['rows']}
    if len(rows)!=424 or any(name not in rows for name in TARGETS):
        raise ValueError('cohort or fixed four mismatch')
    r_symbols={e['symbol'] for e in events if e['type']=='R'}
    diagnostics=[]
    for original,alias in ALIASES.items():
        item=next(r for r in universe if r['ticker']==original)
        if alias not in r_symbols:
            diagnostics.append({'cohort_ticker':original,'proposed_itch_symbol':alias,
                                'directory_symbol_observed':False,'applied_to_primary_counts':False})
            continue
        alternate=dict(item,ticker=alias)
        row=evaluate([alternate],events)['rows'][0]
        diagnostics.append({'cohort_ticker':original,'proposed_itch_symbol':alias,
                            'directory_symbol_observed':True,'applied_to_primary_counts':False,'diagnostic_row':row})
    result={'source':{'date':receipt['date'],'url':receipt['url'],'archive_bytes':receipt['bytes'],
                      'etag':receipt['etag'],'archive_sha256':receipt['sha256'],
                      'publisher_checksum_listed':receipt.get('publisher_checksum_listed')},
            'input_universe':universe_receipt,
            'method':{'protocol_sha256':PROTOCOL_SHA,'accepted_wmt_reader_sha256':WMT_SHA,
                      'adapted_reader_sha256':EXTRACT_SHA,
                      'adaptation':'WMT H-only filter removed so H is emitted for all tickers',
                      'primary_join':'exact May 29 ticker to ITCH R stock symbol and unique locate',
                      'identity_limit':'ITCH R does not contain CUSIP and does not prove ticker continuity or trade eligibility',
                      'b_limit':'B match number is checked; absence of matching B does not establish individual fill'},
            'flow':meta,'coverage':coverage,'fixed_four':{name:rows[name] for name in TARGETS},
            'class_b_diagnostics':{'applied_to_primary_counts':False,
                'basis':'2025 SEC filing 0002000324-25-004145 and Nasdaq CQS symbol convention; diagnostic only',
                'rows':diagnostics}}
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
