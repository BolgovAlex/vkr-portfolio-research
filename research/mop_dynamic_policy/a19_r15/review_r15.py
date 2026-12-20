import base64,csv,hashlib,importlib.util,io,json,os,subprocess,sys
from collections import Counter
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime
from email.utils import format_datetime,parsedate_to_datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
from zipfile import ZipFile
from pypdf import PdfReader

repo,private=[Path(x).resolve() for x in sys.argv[1:]]
out=repo/'research/mop_dynamic_policy/a19_r15'
read=Path.read_bytes
checked='d1e36d053d529f7b8093b728e4ea7bc6f533da71'
env=os.environ.copy(); env['GIT_NO_LAZY_FETCH']='1'
subprocess.run(['git','-C',str(repo),'merge-base','--is-ancestor',checked,'HEAD'],check=True,env=env)
for name in ('PROTOCOL.md','README.md','a20_core.py','collect.py','collect_sources.py',
             'collect_signal_controls.py','collect_tplus1.py','collect_nyse.py',
             'dates.csv','lag_2019.csv','disputed_2020.csv','identity_evidence.csv',
             'evidence.csv','inputs.json','verify.py','verify.log'):
    raw=subprocess.check_output(['git','-C',str(repo),'show',checked+':research/mop_dynamic_policy/a19_r15/'+name],env=env)
    assert read(out/name)==raw,name
load=lambda p: json.loads(read(p))
sha=lambda b: hashlib.sha256(b).hexdigest()
when=lambda s: datetime.fromisoformat(s.replace('Z','+00:00'))
rows=lambda p: list(csv.DictReader(io.StringIO(read(p).decode('utf-8-sig'))))
manifest=out/'inputs.json'; m=load(manifest)
assert sha(read(manifest))=='52a220ed0bbf1d6d9e8d1735a625e24b0c4c4ea0f6a877663f9ed3911d6a9dea'
assert (len(m['base']),len(m['private']))==(14,92)
for key,root in [('base',repo),('private',private)]:
    for p,digest in m[key].items(): assert sha(read(root/p))==digest,p
inputs=load(private/'inputs/inputs.json')
def base(k): return repo/inputs['inputs'][k]['path']
def cross(raw,day):
    table=[tuple(x.strip() for x in r[:6]) for r in list(csv.reader(io.StringIO(raw.decode())))[2:]]
    assert {r[0] for r in table}=={when(day).strftime('%m/%d/%Y')}
    assert len({r[1] for r in table})==len(table) and table[-1][1:3]==('TOTAL','NULL')
    assert all(sum(int(r[i]) for r in table[:-1])==int(table[-1][i]) for i in (3,4,5))
    return {r[1]:(r[2],r[4]) for r in table[:-1]}
cal=rows(base('ses')); days=[r['session_date'] for r in cal]
orders=[[(b[0],x[0]) for b in a['submitted'] for x in b[2]] for a in load(base('orders19'))['books'].values()]
assert sorted(map(len,orders))==[0,131,146,152,155] and all(len(g)==len(set(g)) for g in orders)
q=[]
for s,i in sorted(set().union(*map(set,orders))):
    n=days.index(s)
    q.append(dict(lag=days[n-1],signal=s,signal_at_utc=cal[n]['monthly_signal_at_utc'],execution=days[n+1],security_id=i))
assert q==rows(private/'inputs/terra_a_2019.csv') and len(q)==218 and len({r['security_id'] for r in q})==46
assert {r['signal'] for r in q}=={r['session_date'] for r in cal if '2018-12-01'<=r['session_date']<'2019-12-01' and r['is_month_end']=='True'}
lag={r['lag'] for r in q}; execution={r['execution'] for r in q}; assert len(lag)==len(execution)==12
x={}; sc=private/'source_checks'
for name in ('receipts.json','receipts_signal_controls.json'):
    for r in load(private/'crossstats'/name):
        raw=read(private/'crossstats'/r['filename']); ftp,http=r['ftp'],r['https']
        assert raw==read(private/'crossstats_ftp'/r['filename']) and sha(raw)==ftp['sha256']==http['sha256']
        stamp=when(datetime.strptime(ftp['mdtm_after'],'213 %Y%m%d%H%M%S').isoformat()+'+00:00')
        assert ftp['mdtm_before']==ftp['mdtm_after'] and stamp==parsedate_to_datetime(dict((k.lower(),v) for k,v in http['headers'])['last-modified'])
        x[r['day']]=(cross(raw,r['day']),stamp,sha(raw))
assert len(x)==14
idx={r['date']:r for r in load(base('cnn'))}; assert not lag.intersection(idx) and execution<=idx.keys()
arch={}
with ZipFile(next(repo/p for p in m['base'] if p.endswith('SOURCES_2026-11-29.zip'))) as z:
    for day in execution|{'2020-05-01','2020-08-03'}:
        raw=z.read(idx[day]['file']); assert sha(raw)==idx[day]['sha256']; arch[day]=cross(raw,day)
l=out/'lag_2019.csv'; d=out/'disputed_2020.csv'; actual=rows(l)
assert len(actual)==len(q)
nyse={r['name']:r for r in load(sc/'nyse_2019_receipts.json')}; seen=set()
for k,r in zip(q,actual):
    assert all(r[n]==v for n,v in k.items())
    items,stamp,digest=x[k['lag']]; market,v=items.get(r['earlier_symbol'],('',''))
    assert digest==r['source_sha256'] and stamp==when(r['ftp_mdtm_utc'])<when(r['signal_at_utc'])
    assert (market,v if market=='Q' else '',v if market=='N' else '')==(r['reported_listing_market'],r['nasdaq_q_closing_shares'],r['other_venue_closing_shares'])
    assert arch[r['execution']].get(r['execution_symbol'],('',''))==(r['execution_reported_listing_diagnostic'],r['execution_nasdaq_shares_diagnostic'])
    assert not r['first_publication_utc'] and not r['primary_auction_volume']
    if market=='Q': assert r['strict_availability']=='unknown_first_publication_and_version' and r['next_session_assumption']=='assumed_next_session_not_proven'
    else: assert r['next_session_assumption']=='not_applicable'
    if market=='N':
        name=r['primary_auction_source_id']; receipt=nyse[name]; seen.add(name)
        assert load(sc/name)==[] and receipt['status']==200 and sha(read(sc/name))==receipt['sha256']
        assert parse_qs(urlsplit(receipt['url']).query)==dict(symbol=[r['earlier_symbol']],tradeDate=[when(k['lag']).strftime('%m-%d-%Y')],auctionType=['closing'])
assert len(seen)==len(nyse)==11
assert Counter(r['volume_status'] for r in actual)=={'Q_positive':25,'no_nasdaq_row':178,'outside_Q_zero':7,'outside_Q_positive':4,'unknown_missing_prior_symbol':4}
assert {(r['lag'],r['security_id']) for r in actual if not r['earlier_symbol']}=={('2019-10-30','CUSIP.023608102'),('2019-10-30','CUSIP.30034W106'),('2019-11-27','CUSIP.001055102'),('2019-11-27','CUSIP.744573106')}
pdf=read(sc/'tplus1_wayback_2013.pdf'); assert pdf==read(sc/'nasdaq_cross_fact_2012.pdf')
rec=load(sc/'tplus1_cdx_2013.json')[1]; assert rec[0]=='20130117153857' and rec[3]==base64.b32encode(hashlib.sha1(pdf).digest()).decode()
t=PdfReader(io.BytesIO(pdf)).pages[3].extract_text().lower()
assert all(needle in t for needle in ('share volume','closing cross','t+1 basis'))
assert load(sc/'wayback_cdx_20201127.json')==[] and not load(sc/'wayback_availability_20201127.json')['archived_snapshots'] and load(sc/'arquivo_20201127.json')['estimated_nr_results']==0
d20=rows(d); assert len(d20)==8
for r in d20:
    raw=read(private/'r14_sources/crossstats'/r['source_file'])
    assert raw==read(private/'r14_sources/crossstats_ftp'/r['source_file']) and sha(raw)==r['source_sha256']
    assert cross(raw,r['lag']).get(r['earlier_symbol'],('',''))==(r['reported_listing_market'],r['nasdaq_q_closing_shares'])
    if r['signal_symbol']=='EXPD':
        assert x[r['signal']][0]['EXPD']==('Q',r['signal_nasdaq_shares_diagnostic']) and arch[r['execution']]['EXPD']==('Q',r['execution_nasdaq_shares_diagnostic']) and x[r['signal']][1]>when(r['signal_at_utc'])
    if r['lag']=='2020-11-27':
        assert (when(r['ftp_mdtm_utc'])-when(r['signal_at_utc'])).total_seconds()==256 and r['next_session_assumption']=='blocked_current_version_after_signal'
assert [(r['nasdaq_q_closing_shares'],r['signal_nasdaq_shares_diagnostic'],r['execution_nasdaq_shares_diagnostic']) for r in d20 if r['signal_symbol']=='EXPD']==[('107015','893073','136629'),('75474','273907','124822')]
assert {r['signal_symbol'] for r in d20 if not r['earlier_symbol']}=={'ATO','MDLZ'}
assert {r['signal_symbol'] for r in d20 if r['lag']=='2020-11-27'}=={'AEP','GILD','MDLZ','PEP'}
argv=[str(out/'verify.py'),'--base',str(repo),'--private',str(private),'--check']
assert subprocess.check_output([sys.executable,'-I','-B',*argv])==read(out/'verify.log')
print('PASS: 584 orders, 218 keys, 12 lag dates, 14 FTP/HTTPS pairs, 14 execution reports, 11 NYSE, 8 disputed')
spec=importlib.util.spec_from_file_location('candidate',argv[0]); v=importlib.util.module_from_spec(spec); spec.loader.exec_module(v)
def reject(label,updates,message,pin=None):
    original=Path.read_bytes
    with patch.object(Path,'read_bytes',lambda p: updates[p] if p in updates else original(p)),patch.object(sys,'argv',argv),patch.object(v,'MANIFEST_SHA',pin or v.MANIFEST_SHA),redirect_stdout(io.StringIO()):
        try: v.main()
        except ValueError as exc: assert message in str(exc),(label,str(exc))
        else: raise AssertionError(label)
    print('Отклонена подмена:',label)
def change(label,path,pick,edit):
    table=rows(path); edit(next(r for r in table if pick(r)))
    f=io.StringIO(); w=csv.DictWriter(f,fieldnames=table[0],lineterminator='\n'); w.writeheader(); w.writerows(table)
    reject(label,{path:f.getvalue().encode()},'выход отличается: '+path.name)
change('объем исполнения вместо lag',d,lambda r:r['signal_symbol']=='EXPD',lambda r:r.update(nasdaq_q_closing_shares=r['execution_nasdaq_shares_diagnostic']))
change('запоздалый файл',d,lambda r:r['lag']=='2020-11-27',lambda r:r.update(next_session_assumption='assumed_next_session_not_proven'))
change('смена выпуска',l,lambda r:r['volume_status']=='Q_positive',lambda r:r.update(security_id='CUSIP.000000000'))
change('обратное заполнение тикера',l,lambda r:not r['earlier_symbol'],lambda r:r.update(earlier_symbol=r['execution_symbol']))
change('ноль вместо пропуска Nasdaq',l,lambda r:r['volume_status']=='no_nasdaq_row',lambda r:r.update(nasdaq_q_closing_shares='0'))
change('листинг вне Q',l,lambda r:r['reported_listing_market']=='N',lambda r:r.update(reported_listing_market='Q',nasdaq_q_closing_shares=r['other_venue_closing_shares']))
change('ноль вместо отсутствующего аукциона NYSE',l,lambda r:r['reported_listing_market']=='N',lambda r:r.update(primary_auction_volume='0'))
modified=deepcopy(m); del modified['private']['crossstats/CrossStats20181228.txt']
reject('удаление строки манифеста',{manifest:json.dumps(modified).encode()},'inputs.json')
rp=private/'crossstats/receipts.json'
rr=load(rp); late=when(q[0]['signal_at_utc'])
one=next(r for r in rr if r['day']==q[0]['lag'])
one['ftp']['mdtm_before']=one['ftp']['mdtm_after']=late.strftime('213 %Y%m%d%H%M%S')
one['https']['headers']=[(k,format_datetime(late,usegmt=True) if k.lower()=='last-modified' else value) for k,value in one['https']['headers']]
def source_mutation(label,path,raw,section,error):
    amended=deepcopy(m); amended[section][str(path.relative_to(private if section=='private' else repo))]=sha(raw)
    pinned_bytes=json.dumps(amended).encode()
    reject(label,{manifest:pinned_bytes,path:raw},error,sha(pinned_bytes))
source_mutation('MDTM и Last-Modified на границе решения',rp,json.dumps(rr).encode(),'private','выход отличается: dates.csv')
trans=next(repo/p for p in m['base'] if p.endswith('/transfer_identity_events_2019/result.json'))
tr=load(trans); info=tr['transitions']['WEC']; info['old'],info['current']=info['current'],info['old']
source_mutation('перенос старого CUSIP за дату смены выпуска',trans,json.dumps(tr).encode(),'base','выход отличается: lag_2019.csv')
print('PASS: 10 подмен отклонены')
