"""M2. Version, identity, complete prefix and input checks. No engine calls."""
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
from importlib.metadata import version

HERE = Path(__file__).resolve().parent
BASE = Path(os.environ['M2_BASE']).resolve()
WORK = Path(os.environ['M2_WORK']).resolve()
RUN = WORK/'run'
LOCK = HERE/'inputs.json'
MOP = 'research/mop_dynamic_policy/'
BRANCH = 'markowitz_standard'
B, H = 'boosted_standard', 'historical_standard'
ORIGIN, CUT, END = '2019-12-31','2020-02-03','2020-12-30'
EARLY = ['2019-12-31','2020-01-31']
EXEC = ['2020-01-02','2020-02-03']
FIELDS = ('signals','submitted','fills','daily')
WEIGHTS = ['1/9','4/9','4/9']
LABELS = ['identity','prefix0','prefix1','prefix2','full0','full1','full2']
VERSIONS = dict(numpy='2.3.5',pandas='2.3.3',pyarrow='21.0.0',scipy='1.17.0',
                threadpoolctl='3.6.0',lxml='6.0.2')
ENV = ['OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','BLIS_NUM_THREADS',
       'NUMEXPR_NUM_THREADS','VECLIB_MAXIMUM_THREADS']
ID = 'M2-LINUX-31316-OPENBLAS-01'


def need(value, message):
    if not value:
        raise ValueError(message)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def file_sha(path):
    with open(path,'rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def enc(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,default=str,allow_nan=False).encode()


def dump(path,obj):
    path.write_bytes(enc(obj)+b'\n')


def read(path):
    return json.loads(path.read_bytes())


def receipt(book):
    return {k:sha(enc(book[k])) for k in FIELDS}


def cut(book,end):
    return {'signals':{k:v for k,v in book['signals'].items() if str(k)<=end},
            'submitted':[v for v in book['submitted'] if str(v[0])<=end],
            'fills':[v for v in book['fills'] if str(v[0])<=end],
            'daily':[v for v in book['daily'] if str(v['date'])<=end]}


def compare_fields(left,right):
    for k in FIELDS:
        need(len(left[k])==len(right[k]) and enc(left[k])==enc(right[k]),'content:'+k)
    need(list(left['signals'])==list(right['signals']),'signal order')


def check_book(book,calendar,signals,executions):
    from fractions import Fraction as F
    short = calendar[-1]==CUT
    n = 23 if short else 253
    need(book['status']=='complete' and book.get('missing_input') is None,'status')
    a = book['accounting']
    need(F(a['maximum_nav_error_usd'])==0 and a['independent_daily_nav_marks']==n,'reconciliation')
    need(len(calendar)==len(set(calendar))==n and calendar[0]==ORIGIN,'calendar')
    need([str(x['date']) for x in book['daily']]==calendar,'days')
    need(len(signals)==len(executions)==(2 if short else 12),'counts')
    need(signals[:2]==EARLY and executions[:2]==EXEC,'first two trades')
    need(list(book['signals'])==signals,'signals')
    need([str(x[0]) for x in book['submitted']]==signals,'batches')
    need(executions==[calendar[calendar.index(k)+1] for k in signals],'next Close')
    need(all(str(x[0]) in executions for x in book['fills']),'fill dates')
    need(len(book['fills'])==a['independent_fills'],'fills')
    need(sum(len(row[2]) for row in book['submitted'])==
         len(book['fills'])+sum(book['execution_refusals'].values()),'orders')
    for day in book['daily']:
        values = [F(day[k+'_usd']) for k in
                  ('settled_cash','unsettled_sales','dividend_receivables','marked_positions')]
        need(min(values)>=0 and sum(values)==F(day['nav_usd'])>0,'daily money')
    need(F(book['daily'][-1]['nav_usd'])==F(a['terminal_nav_usd']),'terminal')


def check_data(d,calendar,label):
    short = label.startswith('prefix')
    end = CUT if short else END
    need(d['label']==label and d['settings']['last_session']==end,'case')
    dates = [v for v in calendar if v<=end]
    days = set(dates)
    need(len(days)==len(dates)==(23 if short else 253) and
         list(d['clocks'])==dates and dates[-1]==end,'clock')
    need(all(t[:10]==day for day,t in d['clocks'].items()),'clock timestamps')
    sig = list(d['signals'])
    need(sig==list(d['study']) and len(sig)==(2 if short else 12) and sig[:2]==EARLY,'study')
    need(d['settings']['last_signal']==sig[-1],'last signal')
    ids=set()
    for day,frame in d['signals'].items():
        nxt=dates[dates.index(day)+1]
        need(frame and all(row[0]==day and row[2]==nxt and row[3][:10]==day for row in frame),'future signal')
        names={r[1] for r in frame}
        ids.update(names)
        names16,prob,x=d['study'][day]
        need(len(names16)==len(set(names16))==16 and set(names16)<=names,'targets')
        need(len(x)==len(prob)==60 and all(len(z)==16 for z in x) and
             all(p==1/60 for p in prob),'scenario rows')
    need(set(d['releases'])==days and all(k<v for k,v in d['releases'].items()),'settlement keys')
    need(set(d['events'])<=days,'future event')
    for day,table in d['events'].items():
        for key,row in table.items():
            need(row['date']==day and row['security_id']==key,'nested event')
            need(not row['cash_usd'] or row['payable_on'] is not None,'due date')
    for field in ('marks','cta','halts','access','spin','fractions','valuation'):
        need(all(row[0] in days for row in d[field]),'future '+field)
    need({x[0] for x in d['marks']}<=days and d['marks'][-1][0]==end,'marks')
    locked={x[2] for x in d['spin']+d['fractions']}
    need(set(d['universe'])==ids|locked,'instrument roster')
    if short:
        need(not locked and not d['valuation'],'future rights')
    need(set(d['settings'])=={'first_session','last_session','last_signal','initial_capital_usd',
         'commission_bps_per_side','limit_band','cash_interest_rate'},'settings')


def imported():
    return {name:Path(m.__file__).resolve().relative_to(BASE).as_posix()
            for name,m in list(sys.modules.items()) if getattr(m,'__file__',None)
            and Path(m.__file__).resolve().is_relative_to(BASE)}


def runtime():
    import pyarrow as pa
    import scipy.optimize, lxml.etree
    from threadpoolctl import threadpool_info
    pa.set_cpu_count(1)
    pa.set_io_thread_count(1)
    need(sys.flags.no_user_site and sys.flags.safe_path and __debug__ and sys.flags.dont_write_bytecode,'flags')
    need(platform.python_version()=='3.13.16','Python')
    need(all(os.getenv(k)=='1' for k in ENV) and os.getenv('PYTHONHASHSEED')=='41','threads/seed')
    packages={k:version(k) for k in VERSIONS}
    need(packages==VERSIONS,'library versions')
    pools=[]
    for info in threadpool_info():
        need(info['num_threads']==1,'BLAS pool')
        pools.append({**{k:v for k,v in info.items() if k!='filepath'},
                      'binary':Path(info['filepath']).name,'sha256':file_sha(info['filepath'])})
    need(pools,'no BLAS receipt')
    pools.sort(key=lambda p: (p['binary'],p['sha256']))
    return dict(id=ID,python=sys.version,os=platform.platform(),machine=platform.machine(),
                executable=file_sha(sys.executable),base_executable=file_sha(sys._base_executable),
                versions=packages,blas=pools,hashseed='41',threads=1)


def verify(lock,modules=True):
    for group,root in [('base',BASE),('code',HERE)]:
        for path,h in lock[group].items():
            need(file_sha(root/path)==h,'pin:'+path)
    if modules:
        need(runtime()==lock['environment'],'environment')
        need(all(lock['modules'].get(k)==v for k,v in imported().items()),'module versions')
