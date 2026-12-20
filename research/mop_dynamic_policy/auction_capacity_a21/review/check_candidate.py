import csv, io, json, os, sys, itertools
from collections import Counter
from decimal import Decimal as D
from datetime import datetime
from hashlib import sha256, sha1
from subprocess import check_output
hq,base,repo=sys.argv[1:4]
mod='research/mop_dynamic_policy/auction_capacity_a21'
prereg='36019eb04f0d74e5935959a3b6f7a913c38ab94e'
def git(repo,*args):
    return check_output(['git','-C',repo,*args])
data={}
m=json.loads(git(repo,'show',f'{prereg}:{mod}/inputs.json'))
for group in m:
    source=base if group=='base' else hq
    rev=prereg if group=='a20' else m[group]['rev']
    for k,item in m[group]['files'].items():
        raw=git(source,'show',f"{rev}:{item['path']}")
        assert sha256(raw).hexdigest()==item['sha256']
        assert sha1(f'blob {len(raw)}'.encode()+b'\0'+raw).hexdigest()==item['git_blob']
        data[k]=raw
assert data['hq_inputs']==git(hq,'show','78e5de4f44c82cf5c8ff9593cb0a8e5240b2eaf0:research/hq_reviews/r15/inputs.json')

datapins=json.loads(data['hq_inputs'])
for pin in datapins['inputs'].values():
    for k,item in m['base']['files'].items():
        if pin['path']==item['path']: assert pin['sha256']==sha256(data[k]).hexdigest()
for pin in datapins['a20_tables'].values():
    for k,item in m['a20']['files'].items():
        if pin['path']==item['path']: assert pin['sha256']==sha256(data[k]).hexdigest()
assert datapins['limits_sha256']==sha256(data['limits']).hexdigest()
for k in ('limits','hq_capacity','hq_sales','hq_inputs'):
    assert data[k]==git(hq,'show',f"bbe7019b8b85d0a5bf98dbbb35c58b1c4f1957de:{m['hq']['files'][k]['path']}")
def c(k): return list(csv.DictReader(io.StringIO(data[k].decode('utf-8-sig'))))
def j(k): return json.loads(data[k],parse_float=D)
cal={r['session_date']:r for r in c('sessions') if "2019-12-01"<=r['session_date']<="2021-12-31"}
days=sorted(cal)
daymap={d:(days[i-1],days[i+1]) for i,d in enumerate(days[1:-1],1)}
a20_list=c('a20_2020')+c('a20_2021')
a20={(r['signal'],r['security_id']):r for r in a20_list}
dates={r['lag']:r for r in c('a20_dates')}
limits={(r['signal'],r['security_id']):r for r in c('limits')}
assert len(dates)==24 and len(a20)==len(a20_list)==len(limits)==369 and a20.keys()==limits.keys()
def instant(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
def early(key,row):
    sig,sid=key
    lag,exe=daymap[sig]
    date=dates[lag]
    assert (row['lag'],row['planned_session'],row['source_sha256'])==(lag,exe,date['sha256'])
    assert (row['signal_at_utc'],date['signal_at_utc'],date['signal'],date['planned_session'],date['file_date'])==(cal[sig]['monthly_signal_at_utc'],cal[sig]['monthly_signal_at_utc'],sig,exe,lag)
    assert row['ftp_mdtm_utc']==date['ftp_mdtm_utc']
    assert not row['first_publication_utc'] and not date['first_publication_utc']
    if row['volume_status']!='Q_positive':
        return row['volume_status'],None
    assert row['reported_listing_market']=='Q'
    assert row['earlier_symbol'] and row['earlier_symbol']==row['signal_symbol']==row['execution_symbol']
    assert D(row['basis_factor_on_lag'])==1 and row['share_basis_status']=='s04_factor_one_no_recorded_change'
    if instant(date['ftp_mdtm_utc'])>instant(row['signal_at_utc']):
        assert row['next_session_assumption']=='blocked_current_version_after_signal'
        return 'Q_late',None
    assert row['next_session_assumption']=='assumed_next_session_not_proven'
    return 'Q_conditional',int(row['nasdaq_q_closing_shares'])
v_early={}
for k,x in a20.items():
    status,qty=early(k,x)
    h=limits[k]
    assert (h['status'],h['lag'],h['execution'],h['prior_symbol'],h['scope'],h['report_sha256'])==(status,x['lag'],x['planned_session'],x['earlier_symbol'],x['scope'],x['source_sha256'])
    for b,col in [(1,'cap_1bp'),(10,'cap_10bp')]:
        assert h[col]==(str(qty*b//10000) if qty is not None else '')
    v_early[k]=qty
books={k:j('nominal')['branches'][k] for k in ('historical_standard','boosted_standard','markowitz_standard')}
books['boosted_risk_10bp']=j('alternative')['branch']
exe_map=j('execution')['closing_cross_shares']
def qty_for(q,vol,b): return None if vol is None else (1 if q>=0 else -1)*min(abs(q),vol*b//10000)
def support(l,e):
    return { (False,False):'none',(True,False):'lag_only',(False,True):'exec_only',(True,True):'both'}[l is not None,e is not None]
orders20={}
for series,book in books.items():
    fills={(day,sid):int(q) for day,sid,q,_,_ in book['fills']}
    orders={}
    for s,_,batch in book['submitted']:
        lag,exe=daymap[s]
        for sid,qty,px_lim in batch:
            k=(s,sid)
            assert k not in orders and exe < '2021-01-01'
            q=int(qty)
            assert q and k in v_early
            fill=fills.pop((exe,sid),0)
            assert abs(fill)<=abs(q) and (not fill or q*fill>0)
            arch='unfilled' if fill==0 else 'partial' if fill!=q else 'full'
            l,e=(v_early[k],exe_map.get(exe,{}).get(sid))
            assert e is None or type(e) is int and e>=0
            orders[k]=(q,fill,arch,l,e,exe)
    assert not fills and len(orders)==book['summary']['submitted_lines']
    orders20[series]=orders
assert sum(map(len,orders20.values()))==597
assert set().union(*(set(x) for x in orders20.values()))==set(k for k in a20 if limits[k]['year']=='2020')
orders21=j('order2021')['arms']['equity_then_volume_1bp']['volume_decisions']
q21={}
for s,batch in orders21.items():
    for row in batch['orders']:
        sid=row['security_id']; key=s,sid; q0,q5,qvol=(row[f] for f in ('quantity_before_limits','quantity_after_equity','quantity_after_volume_limit'))
        assert limits[key]['year']=='2021' and key not in q21
        assert (q0<0 and q5==q0) or (q0>0 and 0<=q5<=q0)
        observed=v_early[key]
        assert row['lag_volume']==observed and row['ceiling_share_count']==(None if observed is None else observed//10000)
        assert qvol==(q5 if observed is None else qty_for(q5,observed,1))
        tag='known' if observed is not None else 'unknown_active' if q5 else 'unknown_zero'
        assert (limits[key]['scope'],tag) in (('check_Q','known'),('unresolved_active','unknown_active'),('already_zero','unknown_zero'))
        periods={str(b):[(abs(q)*10000 + b-1)//b for q in (q0,q5)] for b in (1,10)}
        for b in (1,10):
            for q,v in zip((q0,q5),periods[str(b)]):
                if q: assert qty_for(q,v,b)==q and abs(qty_for(q,v-1,b))<abs(q)
        q21[key]=(q0,q5,qvol,tag,observed,periods)
assert len(q21)==155 and Counter(r[3] for r in q21.values())=={'known':34,'unknown_active':103,'unknown_zero':18}
expected_caps={}
for series,batch in orders20.items():
    for b in (1,10):
        qs=[(abs(q),abs(qty_for(q,l,b))) for q,_,_,l,_,_ in batch.values() if l is not None]
        expected_caps[('2020',series,b)]=(len(batch),len(qs),len(qs),sum(q for q,r in qs),sum(q>r for q,r in qs),sum(q-r for q,r in qs))
for i,name in enumerate(('quantity_before_limits','quantity_after_equity')):
    for b in (1,10):
        qs=[(abs(r[i]),abs(qty_for(r[i],r[4],b))) for r in q21.values() if r[4] is not None]
        expected_caps[('2021',name,b)]=(len(q21),len(qs),sum(q>0 for q,r in qs),sum(q for q,r in qs),sum(q>r for q,r in qs),sum(q-r for q,r in qs))
assert expected_caps=={(r['year'],r['series'],int(r['bp'])):tuple(map(int,[r[f] for f in ('rows','covered','active_covered','shares','clipped_rows','cut_shares')])) for r in c('hq_capacity')}
cases={(r['series'],r['signal'],r['security_id']):r for r in c('hq_sales')}
assert set(cases)=={(series,s,sid) for series,batch in orders20.items() for (s,sid),(q,_,_,l,e,_) in batch.items() if l is not None and abs(q)>l//1000}
summ={}
for n,batch in [*orders20.items(),('all',dict(((bk,*key),item) for bk,orders in orders20.items() for key,item in orders.items()))]:
    coverage=Counter(support(l,e) for _,_,_,l,e,_ in batch.values())
    arch=Counter((support(l,e),status) for _,_,status,l,e,_ in batch.values())
    stats={}
    for b in (1,10):
        bits=[(k,q,abs(qty_for(q,l,b)),abs(qty_for(q,e,b))) for k,(q,_,_,l,e,et) in batch.items() if l is not None and e is not None]
        denom=sum(abs(q) for _,q,_,_ in bits)
        per=[]
        for i in (2,3):
            cuts=[abs(r[1])-r[i] for r in bits]
            per.append((sum(x>0 for x in cuts),sum(r[i]==0 for r in bits),sum(cuts)))
        pos=[r for r in bits if r[3]>r[2]]; neg=[r for r in bits if r[3]<r[2]]
        stats[b]={'denom':denom,'stats':per,'diff':[len(pos),sum(r[3]-r[2] for r in pos),len(neg),sum(r[3]-r[2] for r in neg)],'first':min((r for r in bits if r[3]!=r[2]),key=lambda r:r[0][-2],default=None)}
    summ[n]=(dict(coverage),{str(k):v for k,v in arch.items()},stats)
rels={r['trade_date']:r for r in c('settlement') if r['trade_date']<='2020-12-31'}
local=[]
for (series,s,sid),r in cases.items():
    q,filled,_,l,e,exe=orders20[series][s,sid]
    assert q==filled<0 and sid=='CUSIP.302130109'
    assert (int(r['signed_order']),int(r['lag_cap']),int(r['ex_cap']),r['execution'])==(q,l//1000,e//1000,exe)
    qa,qb=qty_for(q,l,10),qty_for(q,e,10)
    assert (int(r['lag_cut']),int(r['ex_cut']))==(abs(q)-abs(qa),abs(q)-abs(qb))
    book=books[series]; state=book['signals'][s]
    fill,=[row for row in book['fills'] if row[:2]==[exe,sid]]
    qty,px,fee=map(D,fill[2:])
    charges=abs(qty)*px*D('0.0003')
    assert qty==q and fee==charges and D(state['positions'][sid])==abs(q)
    before,=[g for g in book['daily'] if g['date']==s]
    assert daymap[exe][0]==s
    for field in ('nav_usd','settled_cash_usd','unsettled_sales_usd','dividend_receivables_usd'):
        assert D(state[field])==D(before[field])
    fees=[abs(x)*px*D('0.0003') for x in (q,qa,qb)]
    net=[abs(x)*px-f for x,f in zip((q,qa,qb),fees)]
    rr=rels[exe]; sd=rr['candidate_settlement_date']; rd=rr['candidate_first_open_with_proceeds']
    assert rr['standard_lag']=='2' and sd==days[days.index(exe)+2] and rd==days[days.index(sd)+1]
    local.append((series,s,exe,sd,cal[rd]['open_at_utc'],[q,qa,qb],str(px),list(map(str,fees)),list(map(str,net))))
r20=orders20['boosted_risk_10bp'].get(('2020-03-31','CUSIP.302130109'))
purchase=[(n,p) for n,b in orders20.items() if (p:=b.get(('2020-03-31','CUSIP.302130109'))) is not None]
print(json.dumps({'summary20':summ,'sales':local,'purchase':purchase},ensure_ascii=False,indent=2))
print('thresholds', {b:[[min(x[5][str(b)][i] for x in q21.values() if x[3]=='unknown_active'),max(x[5][str(b)][i] for x in q21.values() if x[3]=='unknown_active')] for i in (0,1)] for b in (1,10)})
print('inadmissible late/missing keys',[(x['signal'],x['security_id'],limits[k]['status'],sum(k in o for o in orders20.values())) for k,x in a20.items() if limits[k]['status'] in ('Q_late','unknown_missing_prior_symbol')])
assert qty_for(-4,3999,10)==-3 and qty_for(-4,4000,10)==-4
assert qty_for(1,999,10)==0 and qty_for(1,1000,10)==1 and qty_for(1,None,10) is None
assert len([x for k,x in a20.items() if limits[k]['status']=='Q_late' and v_early[k] is None])==4
assert len([x for k,x in a20.items() if limits[k]['status']=='unknown_missing_prior_symbol' and v_early[k] is None])==2
ex='CUSIP.302130109'
assert v_early['2020-12-31',ex]==77238
assert exe_map['2020-04-01'][ex]==135619 and v_early['2020-03-31',ex]==245066
print('PASS independent boundary, no-volume, late report and calendar-source checks')
from pathlib import Path
from unittest.mock import patch
from copy import deepcopy
from fractions import Fraction
sys.path.insert(0,str(Path(sys.argv[4]).resolve()))
import inputs_a21 as inp
import capacity_a21 as cap
import sales
raw, revisions=inp.read_inputs(Path(base),Path(hq))
assert raw==data
_,signals=inp.calendar(raw['sessions'])
ea=inp.a20_lookup(raw,signals)
assert {k:v['volume'] for k,v in ea.items()}==v_early
library=cap.books_2020(j('nominal'),j('alternative'))
assert library==books
rows=cap.orders_2020(library,ea,j('execution'))
assert len(rows)==597
mapping={'paired':'both','lag_only':'lag_only','execution_only':'exec_only','neither':'none'}
for row in rows:
    series = row['book']; key=(row['signal'],row['security_id'])
    q,filled,arch,l,e,exe=orders20[series][key]
    assert (row['signed_order'],row['archive_fill_signed'] or 0,row['lag_volume'],row['execution_volume'],row['execution'])==(q,filled,l,e,exe)
    assert row['archive_fill_status']==('no_archived_fill' if arch=='unfilled' else arch)
    assert mapping[row['coverage']]==support(l,e)
    for bp in (1,10):
        for side,volume in (('lag',l),('execution',e)):
            qlim=qty_for(q,volume,bp)
            assert row[f'{side}_quantity_{bp}bp']==qlim
            assert row[f'{side}_cap_{bp}bp']==(None if volume is None else volume*bp//10000)
            assert row[f'{side}_cut_{bp}bp']==(None if qlim is None else abs(q)-abs(qlim))
coverage=cap.coverage_2020(rows,tuple(books))
for r in coverage:
    lbl='all' if r['book']=='all_books' else r['book']
    sup=summ[lbl][0]
    assert r['rows']==(sum(sup.values()) if r['coverage']=='all' else sup.get(mapping[r['coverage']],0))
totals=cap.paired_stats(rows,tuple(books))
for r in totals:
    name='all' if r['book']=='all_books' else r['book']; bp=r['bp']
    expected=summ[name][2][bp]
    assert r['rows']==summ[name][0]['both']
    assert expected['denom']==r['submitted_abs_shares']
    for i,side in enumerate(('lag','execution')):
        fields=('cut_rows','size_refusals','cut_shares')
        assert tuple(r[f'{side}_{x}'] for x in fields)==expected['stats'][i]
        assert Fraction(r[f'{side}_cut_row_fraction'])==Fraction(r[f'{side}_cut_rows'],r['rows'])
        assert Fraction(r[f'{side}_cut_share_fraction'])==Fraction(r[f'{side}_cut_shares'],r['submitted_abs_shares'])
    keys=['execution_larger_rows','execution_larger_shares','execution_smaller_rows','execution_smaller_shares']
    expected_diff=[*expected['diff'][:3],-expected['diff'][3]]
    assert [r[x] for x in keys]==expected_diff
    first=expected['first']
    if first is None:
        assert r['first_signal'] is None
    else:
        key,q,vl,ve=first
        assert (r['first_signal'],r['first_issue'],r['first_signed_order'],abs(r['first_lag_quantity']),abs(r['first_execution_quantity']))==(*key[-2:],q,vl,ve)
rows21,summary=cap.orders_2021(j('order2021'),ea)
assert len(rows21)==155
for r in rows21:
    k=(r['signal'],r['security_id'])
    q0,q5,qvol,tag,v,lim=q21[k]
    assert (r['quantity_before_5pct'],r['quantity_after_5pct'],r['archive_after_1bp'],r['lag_volume'])==(q0,q5,qvol,v)
    assert r['scope']=={'known':'check_Q','unknown_zero':'already_zero','unknown_active':'unresolved_active'}[tag]
    for b in (1,10):
        for i,(stage,q) in enumerate((('before',q0),('after',q5))):
            want=lim[str(b)][i] if tag=='unknown_active' else None
            assert r[f'{stage}_min_volume_{b}bp']==want
            assert r[f'{stage}_quantity_at_{b}bp']==qty_for(q,v,b)
outs=sales.build_sales(library,c('hq_sales'),c('settlement'))
for row,(book,signal,exe,sd,opening,qs,price,fees,nets) in zip(outs,local):
    assert (row['series'],row['signal'],row['execution'],row['settlement_date'],row['first_spendable_open'],D(row['archive_fill_price_usd']))==(book,signal,exe,sd,opening[:10],D(price))
    for label,q,f,n in zip(('archive','lag','execution'),qs,fees,nets):
        assert D(row[f'{label}_signed_fill'])==q
        assert D(row[f'{label}_fee_usd'])==D(f)
        assert D(row[f'{label}_net_usd'])==D(n)
        assert D(row[f'{label}_available_on_settlement_usd'])==0 and D(row[f'{label}_available_from_first_open_usd'])==D(n)
    before_dd=library[book]['signals'][signal]
    executed_today=[x for x in library[book]['fills'] if x[0]==exe]
    expd_index=next(i for i,x in enumerate(executed_today) if x[1]=='CUSIP.302130109')
    prior_fills=executed_today[:expd_index]
    pending=sum((abs(D(x[2]))*D(x[3])-D(x[4]) for x in prior_fills),D(0))
    assert D(row['archive_pending_before_expd_usd'])==pending and D(row['archive_settled_before_expd_usd'])==D(before_dd['settled_cash_usd'])
    assert row['actual_spendable_status']==row['actual_execution_status']=='UNKNOWN'
print('PASS author code matches 597 + 155 rows, coverage and paired tables incl earliest divergence, 4 separate settlements')

def rejects(name, body):
    try:
        body()
    except ValueError as ex:
        print('REJECT',name, str(ex))
    else:
        raise AssertionError(f'accepted mutation: {name}')

assert cap.apply_cap(-5,4999,10)==(4,-4,1) and cap.apply_cap(-5,5000,10)==(5,-5,0)
assert cap.apply_cap(-5,None,10)==(None,None,None) and cap.apply_cap(-5,0,10)==(0,0,5)
assert cap.min_volume(-1,1)==10000 and cap.min_volume(-1,10)==1000
row=a20['2020-03-31','CUSIP.302130109']
rejects('future report date',lambda:inp.auction_status(dict(row,lag=row['planned_session']),dates[row['lag']],signals[row['signal']]))
late=a20['2020-11-30','CUSIP.025537101']
assert inp.auction_status(late,dates[late['lag']],signals[late['signal']])==('Q_late',None)
rejects('late version promoted',lambda:inp.auction_status(dict(late,next_session_assumption='assumed_next_session_not_proven'),dates[late['lag']],signals[late['signal']]))
bad=c('hq_sales'); bad[0]['signed_order']=str(-int(bad[0]['signed_order']))
rejects('buy instead of sale',lambda:sales.build_sales(library,bad,c('settlement')))
rel=c('settlement')
row=next(r for r in rel if r['trade_date']=='2020-05-01')
row['candidate_first_open_with_proceeds']=row['candidate_settlement_date']
rejects('use cash on T+2',lambda:sales.build_sales(library,c('hq_sales'),rel))
def fake_git(*args):
    out=real_git(*args)
    if args[1]=='show' and args[2].endswith('lag_2020.csv'): return out+b' '
    return out
real_git=inp.git
with patch.object(inp,'git',side_effect=fake_git):
    rejects('changed source bytes',lambda:inp.read_inputs(Path(base),Path(hq)))
print('PASS exact signed thresholds, UNKNOWN distinct from measured 0, and five fail-closed mutations')
