"""Data-only preparation. No calls to the optimization or portfolio engines."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import argparse
from dataclasses import replace
import gzip
import json
from zipfile import ZipFile
import common as c
from common import BASE, WORK, HERE, need, read, file_sha, sha, enc, MOP, B, H, BRANCH, CUT, END
from tape import nominal as n, annual as a, pack, unpack, pd, np
from threadpoolctl import threadpool_limits

RAW_PIN='fc7f65a7011d5187785ac60affe60972edda00bceffa1cf3a20f3d6abf788b3d'
SOURCE='f434111fe22c259a61ba0f2f3e01042a452af96c'
HQ='78e5de4f44c82cf5c8ff9593cb0a8e5240b2eaf0'
CTRL='bbe7019b8b85d0a5bf98dbbb35c58b1c4f1957de'
M1='2b21a4c1bc3914da30624a8113583ad9ae208a6f'
REFS=[
    dict(revision=HQ,path='research/hq_reviews/r15/HQ_REVIEW_R15.md',
         blob='74640c5356d564ce794cbc1a6cd0092469d4bd27',
         sha256='9b17bf8dd93c0b43d3fee6de6e1834412d217a28b170e38c083d093299b9fc84'),
    dict(revision=HQ,path='research/hq_reviews/r15/inputs.json',
         blob='bf9930c3f98ec1057d936bca3181e4b58f71710a',
         sha256='725441219037b0193874d3c422363d31d53e12bdffb7e53af3b6531ebc8a2c73'),
    dict(revision=HQ,path='research/hq_reviews/r15/verify.py',
         blob='fed636d834486c9d6308c3d4687c7936d146b9ef',
         sha256='960d2923469fafc63d4114701f6eba3a17f01b6866d5e528ebd9a831789dc3a4'),
    dict(revision=HQ,path='research/hq_reviews/r15/CHECKS.md',
         blob='518d8bbe5ea418eadd00e3bd5d47684fd335708c',
         sha256='599926c920a86ff8f11166d07f6a1a982d45285bd66fada38fd5df3363d4a690'),
    dict(revision=CTRL,path='research/hq_reviews/r15/results.json',
         blob='a304a7f03c80c69216cf059f837303c93c0603d9',
         sha256='b92b4b781238947ba0c4cf36fbae0b898483fa58602061a930ee56f7ffb2ffed'),
    dict(revision=M1,path='S09_M1/decision.json',
         blob='10c938a3eeeebe3948f9f222308fcbb0953f2d91',
         sha256='5019932bed35a5ffd1f600d8158b61eacf47d72b83178bd6fb6321ad4201323a'),
    dict(revision=M1,path='S09_M1/witness.json',
         blob='4aa867da78c228831b522a2223ea4033231432c5',
         sha256='1e4a26e87bb4fc9c1c460820dbf05f2d9964776e56501ad103db10f2e1d98cd5'),
    dict(revision=SOURCE,path='ROADMAP.md',
         blob='6360e95118cb9f506fd2dbdbe258e5dad0c4bc0d',
         sha256='61f601c0f2eff43eca23d6a09cae838ea18ed8a99375cdcd65e3ca54377ddfa5'),
]


def deny(*args,**kw):
    raise RuntimeError('No trading or optimization in preparation')


def verify_inputs(raw,refs):
    seen=set()
    for ref in REFS:
        path=ref['path']
        group={M1:'m1',CTRL:'ctrl',HQ:'hq',SOURCE:'base'}[ref['revision']]
        need(file_sha(refs/group/path)==ref['sha256'],path)
    need(file_sha(raw)==RAW_PIN,'raw v1')
    controls=read(refs/'hq/research/hq_reviews/r15/inputs.json')
    need(controls['base']==SOURCE,'HQ base')
    external={}
    def check(folder,count):
        result=MOP+folder+'/result.json'
        ctrl=controls['inputs']['annual' if folder=='annual_replay' else 'na20']
        need(ctrl['path']==result and file_sha(BASE/result)==ctrl['sha256'],result)
        seen.add(result)
        obj=read(BASE/result)
        need(len(obj['inputs'])==count,'input count')
        for pin in [*obj['inputs'],obj['code'],obj['protocol']]:
            p=pin['path']
            need(file_sha(BASE/p)==pin['sha256'] and (BASE/p).stat().st_size==pin['bytes'],p)
            seen.add(p)
            if p.startswith('data/release_v1/dividends/raw/'):
                external[p]=pin['sha256']
        need(obj['runtime']=={'python':'3.13.16',**{k:v for k,v in c.VERSIONS.items() if k!='lxml'}},'archive runtime')
        return obj
    saved=check('annual_replay',53)
    nominal=check('nominal_backtest',32)
    need(len(external)==11,'dividends')
    with ZipFile(raw) as z:
        for path,h in external.items():
            need(sha(z.read(path))==h,path)
    expected=read(refs/'m1/S09_M1/witness.json')['truncated_hashes']
    hq=read(refs/'ctrl/research/hq_reviews/r15/results.json')['conditional_risk']
    need(hq['M04_M'] is None and hq['identity_M_reference_only']==expected[BRANCH],'HQ')
    for k in (B,H,BRANCH):
        actual=c.receipt(c.cut(nominal['branches'][k],END))
        need(actual==expected[k],k)
        if k!=BRANCH:
            need(actual==saved['nominal_prefix'][k]['ledger_sha256']==
                 saved['zero_price_replacement'][k]['ledger_sha256'],'common control '+k)
    return nominal['branches'][BRANCH],saved,expected,seen


def prepare_source():
    plan=a.load_json(a.m04.STUDY/'protocol.json')
    cal=a.load_json(a.m04.MARKET/'calibration.json')
    need([z['weight'] for z in cal['regimes']]==c.WEIGHTS,'law')
    a.m04.locked(Path(a.price_model.__file__),plan['price_model_sha256'])
    a.m04.locked(a.m04.MARKET/'calibration.json',plan['calibration_sha256'])
    _,_,settings,rule,_,_,source,windows,rights,_,bench,_,days,_=a.m04.load_study(plan)
    f,r=read(n.FORECAST),read(n.RANKS)
    need(file_sha(n.RANKS)==f['input_sha256']['result.json'],'rank hash')
    study={}
    for t in source[2]:
        obs,rank=f['signals'][str(t)],r['signals'][str(t)]
        need(obs['ids']==rank['ids'] and len(set(obs['ids']))==16 and
             set(obs['ids'])<=set(source[2][t].security_id),'support')
        need(obs['last_train_exit']<str(t) and max(x[-1] for x in rank['complete_intervals'])<str(t),'maturity')
        need(len(rank['ranks'])==rank['matched']==60 and rank['probability_per_row']==1/60,'rank rows')
        hist=n.build_scenarios(np.asarray(rank['ranks']),np.asarray(obs['forecasts']['history']),left_scale=1)
        need(hist.shape==(60,16) and np.isfinite(hist).all(),'history')
        study[t]=(tuple(obs['ids']),np.full(60,rank['probability_per_row']),{'history':hist})
    need(len(study)==12 and list(study)==list(windows),'signal dates')
    need(settings['initial_capital_usd']=='100000' and settings['cash_interest_rate']=='0'
         and settings['commission_bps_per_side']=='3' and settings['limit_band']=='0.05','settings')
    return source,settings,windows,bench,rule,cal,rights,study,days


def clip(inputs,end):
    source,settings,windows,bench,rule,cal,rights,study,days=inputs
    tape,setup=a.trim(source,settings,end)
    marks,ev,signals,clocks,release,cta,halts,trade,universe,_=tape
    use=set(clocks)
    def dated(xs):
        return {k:v for k,v in xs.items() if k[0] in use}
    rights=replace(rights,spin_offs=dated(rights.spin_offs),
                   valuation_only=frozenset(k for k in rights.valuation_only if k[0] in use),
                   split_fractions=dated(rights.split_fractions))
    ids={k for f in signals.values() for k in f.security_id}|rights.locked_ids
    marks=marks.copy()
    marks.index=marks.index.remove_unused_levels()
    marks.attrs.clear()
    clipped=(marks,{t:obj.copy() for t,obj in ev.items() if t in use},signals,clocks,
             {t:v for t,v in release.items() if t in use},dated(cta),{k for k in halts if k[0] in use},
             {k for k in trade if k[0] in use},[x for x in universe if x.instrument_id in ids],())
    windows={t:(tuple(names),values.copy()) for t,(names,values) in windows.items() if t in signals}
    return (clipped,setup,windows,bench.loc[:pd.Timestamp(end)].copy(),
            {'historical_sessions':rule['historical_sessions']},
            {'access_return_threshold':cal['access_return_threshold']},rights,
            {t:study[t] for t in signals},[t for t in days if t in use])


def market(case,label,levels,saved):
    tape,settings,windows,bench,rule,cal,rights,study,days=case
    need(len(levels)==len(days) and max(windows)<=days[-1] and bench.index[-1].date()==days[-1],'market dates')
    t,s,applied=a.transformed(tape,settings,windows,bench,rule,{'levels':levels},cal,days[-1])
    if label=='identity':
        need(applied['scale_range']==[1,1] and t[0].equals(tape[0]),'identity factor')
    elif label.startswith('full'):
        need(applied==saved['market_transform'][label[-1]],'M04 market transform')
    d=pack(label,t,s,rights,study)
    # The next process receives only prices, references, a historical law
    # and dated ledger inputs, never a path forecast or future tape.
    binary=enc(d)
    checked=json.loads(binary)
    c.check_data(checked,[str(t) for t in days],label)
    tt,ss,rr,ff=unpack(checked)
    for k in ff:
        need(all(np.array_equal(ff[k][j],study[k][j]) for j in (0,1))
             and np.array_equal(ff[k][2]['history'],study[k][2]['history']),'forecast roundtrip')
        col='close_nominal_candidate_usd'
        need(tt[2][k][col].equals(t[2][k][col].reset_index(drop=True)),'references roundtrip')
    need(tt[0][a.price_model.MARK].equals(t[0][a.price_model.MARK]),'marks roundtrip')
    need(tt[9]==() and rr.locked_ids==rights.locked_ids,'rights')
    (WORK/(label+'.json.gz')).write_bytes(gzip.compress(binary,compresslevel=2,mtime=0))
    return dict(sha256=sha(binary),marks=len(d['marks']),days=len(days),signals=len(study),
                access=len(d['access']),event_dates=len(d['events']),rights=len(rights.locked_ids),
                transform=applied,weight=c.WEIGHTS[int(label[-1])] if label.startswith('full') else '0')


def tests(book,calendar):
    import copy
    passed=[]
    def reject(k,op):
        try:
            op()
        except ValueError:
            passed.append(k)
        else:
            raise RuntimeError('mutation accepted: '+k)
    data=json.loads(gzip.decompress((WORK/'prefix0.json.gz').read_bytes()))
    ref=c.cut(book,CUT)
    short=[x for x in calendar if x<=CUT]
    sample=dict(ref,status='complete',accounting={'maximum_nav_error_usd':'0','independent_daily_nav_marks':23,
        'terminal_nav_usd':ref['daily'][-1]['nav_usd'],'independent_fills':len(ref['fills'])},
        execution_refusals={'unfilled':sum(len(z[2]) for z in ref['submitted'])-len(ref['fills'])})
    c.check_book(sample,short,c.EARLY,c.EXEC)
    c.compare_fields(ref,c.cut(book,CUT))
    for k in c.FIELDS:
        obj=copy.deepcopy(ref)
        obj[k].popitem() if k=='signals' else obj[k].pop()
        reject('remove-last-'+k,lambda:c.compare_fields(obj,c.cut(book,CUT)))
    reject('empty',lambda:c.compare_fields({k:[] for k in c.FIELDS},ref))
    data['events']['2020-02-04']={'synthetic':{}}
    reject('future-event',lambda:c.check_data(data,calendar,'prefix0'))
    return passed


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--raw',required=True,type=Path)
    parser.add_argument('--refs',required=True,type=Path)
    parser.add_argument('--lock',action='store_true')
    args=parser.parse_args()
    need(not c.RUN.exists(),'run already sealed')
    WORK.mkdir(exist_ok=True,parents=True)
    n.solve_allocation=n.run_branch=a.replay=n.s09.ENGINE.replay=n.s09.VERIFIER.reconcile=deny
    opened=set()
    def observe(event,params):
        if event=='open' and isinstance(params[0],str):
            path=Path(params[0]).resolve()
            if path.is_relative_to(BASE) and path.is_file() and path.suffix not in ('.pyc','.pyo'):
                opened.add(path.relative_to(BASE).as_posix())
    sys.addaudithook(observe)
    env=c.runtime()
    book,saved,expected,seen=verify_inputs(args.raw,args.refs)
    with threadpool_limits(limits=1):
        inputs=prepare_source()
        cal=inputs[5]
        full=clip(inputs,a.END)
        early=clip(inputs,n.PREFIX)
        dates=[str(x) for x in full[-1]]
        need(dates==[x['date'] for x in c.cut(book,END)['daily']],'calendar')
        need(len(early[-1])==23 and not early[6].locked_ids,'physical prefix')
        native,_,_=n.s09.joint.study_inputs(read(BASE/'research/s04_joint_2020_r5/protocol.json'))
        pre=early[0]
        need(pre[7]=={k for k in native[7] if k[0] in pre[3]},'early published access')
        for k in pre[2]:
            need(pre[2][k].equals(native[2][k]),'early signals')
        close=full[3].loc[pd.DatetimeIndex(full[-1])]
        cases={'identity':market(full,'identity',(close/close.iloc[0]).tolist(),saved)}
        for regime in cal['regimes']:
            i=str(regime['id'])
            for name,part in [('prefix',early),('full',full)]:
                cases[name+i]=market(part,name+i,regime['levels'][:len(part[-1])],saved)
        negative=tests(book,dates)
    modules=c.imported()
    paths=seen|opened|set(modules.values())|{MOP+'causal_prefix_suite/run.py',MOP+'causal_prefix_suite/PROTOCOL.md'}
    # Native parquet readers can bypass Python's open audit event.
    paths.add(n.s09.joint.stock.r2.paths.BARS.relative_to(BASE).as_posix())
    lock=dict(implementation=c.ID,revision=SOURCE,refs=REFS,raw=RAW_PIN,
              base={p:file_sha(BASE/p) for p in sorted(paths)},modules=modules,environment=env,
              controls={k:expected[k] for k in (B,H,BRANCH)},calendar=dates,cases=cases,mutations=negative,
              code={f:file_sha(HERE/f) for f in ('common.py','tape.py','prepare.py','run.py',
                                                  'worker.py','report.py','PROTOCOL.md')})
    if args.lock:
        need(not c.LOCK.exists(),'refusing to replace input pins')
        c.LOCK.write_bytes((json.dumps(lock,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode())
    else:
        need(lock==read(c.LOCK),'frozen preparation changed')
    print('PASS inputs 53+32, two codes, two protocols, 11 raw, M1/HQ and H/B')
    print('PASS',len(paths),'files',len(modules),'modules',len(negative),'negative tests, optimization calls 0')
    print('SHA256',file_sha(c.LOCK))


if __name__=='__main__':
    main()
