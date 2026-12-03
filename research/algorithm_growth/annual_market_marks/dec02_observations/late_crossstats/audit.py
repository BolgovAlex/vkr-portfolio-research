#!/usr/bin/env python3
"""Offline audit of Nasdaq CrossStats captures against the frozen roster."""
import argparse, csv, hashlib, io, json, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OBS = HERE.parent
ARCHIVE_SHA = "36184df1096f918c6940a7209117ce1acf1369764d1ea9a9a0af3047a97fa2e4"
FILES = {
    'dec01': 'crossstats_20261201.txt',
    'dec02': 'crossstats_20261202.txt',
    'probe0205': 'crossstats_20261202_0205.html',
    'receipt0205': 'receipt_0205.json',
    'receipt0335': 'receipt_0335.json',
    'headers_dec01': 'crossstats_20261201.headers',
}

def sha(b): return hashlib.sha256(b).hexdigest()
def parse_cross(raw):
    lines=[x for x in raw.decode('utf-8-sig').splitlines() if x.strip()]
    rows=list(csv.reader(lines))
    header=[x.strip() for x in rows[0]]
    expected=['Date','Symbol','ListingMarket','OpeningCross','ClosingCross','IntradayCross']
    if header[:6] != expected: raise ValueError(f'bad header {header}')
    data={}; totals=[]; data_rows=0; duplicates=[]; saw_total=False
    for row in rows[2:]:
        vals=[x.strip() for x in row]
        if not vals or len(vals)<6: continue
        date,sym=vals[0],vals[1]
        if sym=='TOTAL':
            totals.append({'opening':int(vals[3]),'closing':int(vals[4]),'intraday':int(vals[5])}); saw_total=True; continue
        if saw_total: raise ValueError('data row appears after terminal TOTAL row')
        if not date.startswith('12/'): continue
        data_rows += 1
        key=(date,sym)
        if key in data: duplicates.append(key)
        data[key]={'opening':int(vals[3]),'closing':int(vals[4]),'intraday':int(vals[5])}
    if duplicates: raise ValueError(f'duplicate date-symbols: {duplicates[:3]}')
    if len(totals)!=1: raise ValueError(f'expected one terminal TOTAL row, found {len(totals)}')
    total=totals[0]
    sums={k:sum(v[k] for v in data.values()) for k in ('opening','closing','intraday')}
    if sums!=total: raise ValueError(f'TOTAL row differs from detail sums: {total} != {sums}')
    return {'header':header[:6], 'data_rows':data_rows, 'unique_keys':len(data), 'duplicates':len(duplicates), 'total_row':total, 'data':data}

def load_archive(path):
    p=Path(path); b=p.read_bytes()
    if ARCHIVE_SHA and sha(b)!=ARCHIVE_SHA: raise ValueError('source archive SHA mismatch')
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        names=set(z.namelist())
        if set(FILES.values())-names: raise ValueError('archive missing required members')
        raw={k:z.read(v) for k,v in FILES.items()}
    return p,sha(b),raw

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--source-archive',required=True)
    ap.add_argument('--check',action='store_true')
    a=ap.parse_args()
    archive,archive_sha,raw=load_archive(a.source_archive)
    proto=json.loads((HERE/'protocol.json').read_text())
    if sha(raw['dec01'])!=proto['frozen_source_sha256']['dec01_crossstats']: raise ValueError('Dec 1 source SHA mismatch')
    if sha(raw['dec02'])!=proto['frozen_source_sha256']['dec02_0335_text']: raise ValueError('Dec 2 source SHA mismatch')
    if sha(raw['probe0205'])!=proto['frozen_source_sha256']['dec02_0205_html']: raise ValueError('02:05 source SHA mismatch')
    root=json.loads(raw['receipt0335']); r={x['name']:x for x in root['responses']}
    rc=json.loads(raw['receipt0205']); r2={x['name']:x for x in rc['responses']}
    for x,body,receipt in [('crossstats',raw['dec02'],r),('crossstats',raw['probe0205'],r2)]:
        rec=receipt[x]
        if sha(body)!=rec['body_sha256'] or len(body)!=rec['body_bytes']: raise ValueError('receipt/body mismatch')
    if r['crossstats']['last_modified']!='Thu, 03 Dec 2026 00:00:08 GMT': raise ValueError('unexpected last modified')
    if r['crossstats']['date_rows']!=4934: raise ValueError('03:35 receipt row count mismatch')
    if r2['crossstats']['status']!=200 or b'Page Not Available' not in raw['probe0205']: raise ValueError('02:05 HTML status/content mismatch')
    with (OBS/'quote_snapshot/results.csv').open(newline='') as f: roster=list(csv.DictReader(f))
    with (OBS/'corporate_actions_crosscheck/classified_marks.csv').open(newline='') as f: classified=list(csv.DictReader(f))
    if sha((OBS/'quote_snapshot/results.csv').read_bytes())!=proto['inputs']['quote_roster_sha256']: raise ValueError('roster SHA mismatch')
    if sha((OBS/'corporate_actions_crosscheck/classified_marks.csv').read_bytes())!=proto['inputs']['classified_marks_sha256']: raise ValueError('classified marks SHA mismatch')
    symbols=[x['symbol'] for x in roster]
    if len(symbols)!=150 or len(set(symbols))!=150: raise ValueError('roster must contain 150 unique symbols')
    mark={x['symbol']:x for x in classified}
    if len(classified)!=150: raise ValueError('expected 150 classified marks')
    d1=parse_cross(raw['dec01']); d2=parse_cross(raw['dec02'])
    k1={s:d1['data'].get(('12/01/2026',s)) for s in symbols}
    k2={s:d2['data'].get(('12/02/2026',s)) for s in symbols}
    matched=[s for s in symbols if k1[s] is not None and k2[s] is not None]
    missing1=[s for s in symbols if k1[s] is None]; missing2=[s for s in symbols if k2[s] is None]
    pos1=[s for s in symbols if k1[s] and k1[s]['closing']>0]
    pos2=[s for s in symbols if k2[s] and k2[s]['closing']>0]
    total1=sum(k1[s]['closing'] for s in symbols if k1[s])
    total2=sum(k2[s]['closing'] for s in symbols if k2[s])
    common1=sum(k1[s]['closing'] for s in matched); common2=sum(k2[s]['closing'] for s in matched)
    outrows=[]
    for s in symbols:
        outrows.append({'symbol':s,'observation_type':mark[s]['observation_type'],'closing_cross_2026_12_01':str(k1[s]['closing']) if k1[s] else '', 'closing_cross_2026_12_02':str(k2[s]['closing']) if k2[s] else '', 'delta_common_cohort':str(k2[s]['closing']-k1[s]['closing']) if k1[s] and k2[s] else '', 'positive_2026_12_01':str(k1[s]['closing']>0).lower() if k1[s] else '', 'positive_2026_12_02':str(k2[s]['closing']>0).lower() if k2[s] else ''})
    examples={}
    for s in ['AAPL','DASH','TECH']:
        examples[s]={'2026-12-01':k1.get(s),'2026-12-02':k2.get(s),'observation_type':mark.get(s,{}).get('observation_type')}
    for date, data in [('2026-12-01',d1['data']),('2026-12-02',d2['data'])]:
        v=data.get(('12/01/2026' if date.endswith('01') else '12/02/2026','SPY'))
        examples.setdefault('SPY',{})[date]=v
    totals={}
    for key in ['2026-12-01','2026-12-02']:
        obj=d1 if key.endswith('01') else d2
        totals[key]={'data_rows':obj['data_rows'],'date_rows_including_total':obj['data_rows']+1,'unique_keys':obj['unique_keys'],'duplicate_keys':obj['duplicates'],'roster_matches':sum(1 for s in symbols if (('12/01/2026' if key.endswith('01') else '12/02/2026'),s) in obj['data']),'positive_closing_cross':len(pos1) if key.endswith('01') else len(pos2),'positive_coverage_denominator':sum(1 for s in symbols if k1[s] is not None) if key.endswith('01') else sum(1 for s in symbols if k2[s] is not None),'roster_closing_cross_sum':str(total1 if key.endswith('01') else total2),'crossstats_total_row':obj['total_row']}
    result={'protocol':'protocol.json','source_archive_sha256':archive_sha,'input_sha256':proto['inputs'],'captures':{'2026-12-01':sha(raw['dec01']),'2026-12-02_0205':sha(raw['probe0205']),'2026-12-02_0335':sha(raw['dec02']),'2026-12-02_0335_last_modified':r['crossstats']['last_modified'],'2026-12-02_0335_observed_utc':r['crossstats']['completed_at_utc']},'layout':{'2026-12-01':{'header_and_separator':True,'terminal_total_row':bool(d1['total_row'])},'2026-12-02_0205':'HTML response, not a parsed CrossStats table','2026-12-02_0335':{'header_and_separator':True,'terminal_total_row':bool(d2['total_row'])}},'totals':totals,'roster_symbol_count':len(symbols),'common_symbol_count':len(matched),'missing_2026-12-01':missing1,'missing_2026-12-02':missing2,'common_149_closing_cross':{'2026-12-01':str(common1),'2026-12-02':str(common2),'delta_2026-12-02_minus_2026-12-01':str(common2-common1)},'tech_separate':{'2026-12-01_closing_cross':str(k1['TECH']['closing']) if k1['TECH'] else None,'2026-12-02_present':k2['TECH'] is not None,'classification':mark['TECH']['observation_type']},'examples':examples,'interpretation':'Positive ClosingCross is aggregate cross share volume only. It is not a price, proof an order filled, execution condition, proceeds, or evidence to raise the strict conclusion.'}
    result_path=HERE/'result.json'; csv_path=HERE/'overlap.csv'
    expected=json.dumps(result,indent=2,sort_keys=True)+'\n'
    csvbuf=io.StringIO(newline=''); w=csv.DictWriter(csvbuf,fieldnames=list(outrows[0])); w.writeheader(); w.writerows(outrows); expected_csv=csvbuf.getvalue().replace('\r\n','\n')
    if a.check:
        if not result_path.exists() or result_path.read_text()!=expected: raise SystemExit('result.json differs; regenerate')
        if not csv_path.exists() or csv_path.read_text()!=expected_csv: raise SystemExit('overlap.csv differs; regenerate')
        print('CHECK OK')
    else:
        result_path.write_text(expected); csv_path.write_text(expected_csv)
        print('WROTE result.json and overlap.csv')

if __name__=='__main__': main()
