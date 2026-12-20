"""Independent M2 review. Standard library only, no project imports or solver calls."""
import argparse
import csv
import gzip
import json
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal as D, getcontext
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

getcontext().prec = 58
BASE = 'f434111fe22c259a61ba0f2f3e01042a452af96c'
RAW = 'fc7f65a7011d5187785ac60affe60972edda00bceffa1cf3a20f3d6abf788b3d'
HQ = 'b92b4b781238947ba0c4cf36fbae0b898483fa58602061a930ee56f7ffb2ffed'
M1 = '1e4a26e87bb4fc9c1c460820dbf05f2d9964776e56501ad103db10f2e1d98cd5'
ANNUAL = '43e129dd158b6434f1796f1a1a195393579c6545c92d8cd4245d86061782a948'
NOMINAL = '99873c97ceb3b88ba49b83c26ba9443a7ad805855af1d8bc84bc813a41ec0e9d'
M, H, B = 'markowitz_standard', 'historical_standard', 'boosted_standard'
WEIGHTS = {'0':'1/9', '1':'4/9', '2':'4/9'}
LABELS = ['identity', 'prefix0', 'prefix1', 'prefix2', 'full0', 'full1', 'full2']
FIRST, CUT, LAST = '2019-12-31', '2020-02-03', '2020-12-30'
FIELDS = ['signals','submitted','fills','daily']
VERSIONS = dict(numpy='2.3.5', pandas='2.3.3', pyarrow='21.0.0', python='3.13.16',
                scipy='1.17.0', threadpoolctl='3.6.0')
FEE = Q(3,10000)
INITIAL = Q(100000)


def require(ok, label):
    if not ok:
        raise ValueError(label)


def equal(x, y, label):
    if x != y:
        raise ValueError(label + ' ' + str(x)[:125] + ' != ' + str(y)[:125])


def decimal(q):
    return D(q.numerator) / D(q.denominator)


def unique(items):
    result = dict(items)
    equal(len(result), len(items), 'duplicate JSON key')
    return result


def read(path, pin=None):
    raw = path.read_bytes()
    if pin:
        equal(sha256(raw).hexdigest(), pin, str(path))
    return json.loads(raw, object_pairs_hook=unique)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def hashes(book):
    return {f:sha256(encoded(book[f])).hexdigest() for f in FIELDS}


def through(book, day):
    return dict(signals={k:v for k,v in book['signals'].items() if k<=day},
                submitted=[r for r in book['submitted'] if r[0]<=day],
                fills=[r for r in book['fills'] if r[0]<=day],
                daily=[r for r in book['daily'] if r['date']<=day])


def compare(prefix, full):
    rows = through(full,CUT)
    equal(list(prefix['signals']), list(rows['signals']), 'prefix signal dates')
    equal([d['date'] for d in prefix['daily']], [d['date'] for d in rows['daily']], 'prefix days')
    for f in FIELDS:
        equal(len(prefix[f]), len(rows[f]), 'prefix count '+f)
        equal(encoded(prefix[f]), encoded(rows[f]), 'prefix content '+f)


def metrics(nav):
    # Allocate the five percent tail explicitly, splitting the last atom.
    equal(set(nav), set(WEIGHTS), 'three masses')
    ordered = sorted((INITIAL - Q(nav[k]), Q(w)) for k,w in WEIGHTS.items())
    equal(sum(q for _,q in ordered), Q(1), 'total mass')
    remaining, tail, prob, lognav = Q(1,20), Q(0), Q(0), D(0)
    for loss,w in reversed(ordered):
        if remaining:
            used = min(remaining,w)
            tail += loss * used
            remaining -= used
        if loss > 25000:
            prob += w
        lognav += decimal(w)*decimal(INITIAL-loss).ln()
    left = Q(0)
    for loss,w in ordered:
        left += w
        if left >= Q(19,20):
            return dict(var95=decimal(loss), es95=decimal(tail*20), probability_gt25000=prob,
                        expected_log_nav=lognav, expected_log_growth=lognav-D(100000).ln())
    raise ValueError('incomplete distribution')


def paired(metrics_by_name):
    out = {}
    for pair,left,right in [('H-M',H,M),('B-H',B,H),('B-M',B,M)]:
        out[pair] = None
        if left in metrics_by_name and right in metrics_by_name:
            out[pair] = {k:v-metrics_by_name[right][k] for k,v in metrics_by_name[left].items()}
    if out['B-M']:
        for k,r in out['B-M'].items():
            require(abs(r-out['B-H'][k]-out['H-M'][k]) <= D('1e-49'), 'paired decomposition')
    return out


def csv_rows(path, key):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return unique([(row[key],row) for row in csv.DictReader(f) if FIRST<=row[key]<=LAST])


def pin_inputs(args):
    base = args.base
    raw_sha = sha256(args.raw.read_bytes()).hexdigest()
    equal(raw_sha, RAW, 'raw archive')
    m1 = read(args.witness,M1)
    hq = read(args.hq,HQ)['conditional_risk']
    mop = base/'research/mop_dynamic_policy'
    annual = read(mop/'annual_replay/result.json', ANNUAL)
    nominal = read(mop/'nominal_backtest/result.json', NOMINAL)
    counts, ext = [],set()
    with ZipFile(args.raw) as raw:
        for obj,n in [(annual,53),(nominal,32)]:
            equal(len(set(x['path'] for x in obj['inputs'])), n, 'input count')
            equal(len(obj['inputs']), n, 'duplicate rows')
            equal(obj['runtime'], VERSIONS, 'versions')
            for item in [*obj['inputs'], obj['code'], obj['protocol']]:
                p = item['path']
                data = (base/p).read_bytes()
                equal(len(data), item['bytes'], p)
                equal(sha256(data).hexdigest(), item['sha256'], p)
                if p.startswith('data/release_v1/dividends/raw/'):
                    ext.add(p)
                    equal(raw.read(p), data, p+' archive')
            counts.append(n)
    equal(len(ext), 11, 'raw dividend inputs')
    equal(annual['market_weights'], WEIGHTS, 'annual law')
    equal(annual['calendar'], dict(marks=253,transitions=252,origin=FIRST,terminal=LAST), 'calendar')
    market = base/'data/release_v1/market_inputs'
    sessions = csv_rows(market/'sessions.csv','session_date')
    dates = list(sessions)
    signals = [k for k in dates if sessions[k]['is_month_end']=='True']
    equal((len(dates),len(signals),dates[0],dates[22],dates[-1]), (253,12,FIRST,CUT,LAST), 'sessions')
    equal(signals[:2], [FIRST,'2020-01-31'], 'first signals')
    equal([dates[dates.index(k)+1] for k in signals[:2]], ['2020-01-02',CUT], 'first executions')
    controls = {}
    archived = {}
    for branch in [M,H,B]:
        ref = through(nominal['branches'][branch],LAST)
        equal([r['date'] for r in ref['daily']],dates, branch+' dates')
        equal(list(ref['signals']), signals, branch+' signals')
        controls[branch] = hashes(ref)
        equal(controls[branch], m1['truncated_hashes'][branch], 'M1 '+branch)
        if branch==M:
            equal(hq['identity_M_reference_only'], controls[branch], 'HQ M')
            equal(hq['M04_M'],None,'no prior M')
            continue
        for key in ['nominal_prefix','zero_price_replacement']:
            equal(annual[key][branch]['ledger_sha256'],controls[branch],key)
        nav = {}
        for regime in WEIGHTS:
            book = annual['books'][regime][branch]
            equal(book['status'], 'complete', 'archive status')
            equal((book['sessions'],book['decisions'],book['last_reconciled_date']), (253,12,LAST),'archive scope')
            equal(Q(book['accounting']['maximum_nav_error_usd']),0,'archival error')
            nav[regime] = Q(book['accounting']['terminal_nav_usd'])
            equal(nav[regime], Q(book['summary']['terminal_nav_usd']), 'archival NAV')
            equal(INITIAL-nav[regime], Q(book['terminal_loss_usd']), 'archival loss')
        archived[branch] = metrics(nav)
    benchmark = csv_rows(market/'benchmark_daily.csv','date')
    equal(list(benchmark),dates,'benchmark calendar')
    spy = [float(benchmark[d]['adjusted_close']) for d in dates]
    regimes = read(base/'research/algorithm_growth/annual_joint_caps/calibration.json')['regimes']
    equal({str(row['id']):row['weight'] for row in regimes}, WEIGHTS, 'calibration')
    scales = {}
    for row in regimes:
        key = str(row['id'])
        levels = row['levels']
        ratios = [level/(p/spy[0]) for level,p in zip(levels,spy,strict=True)]
        scales[key] = dict(zip(dates,ratios))
        meta = annual['market_transform'][key]
        equal(meta['access'], 'published', 'trading access')
        for v,w in zip([spy[-1]/spy[0],levels[-1],ratios[-1],min(ratios),max(ratios)],
                       [meta['native_terminal_gross'],meta['modeled_terminal_gross'],meta['scale_terminal'],
                        *meta['scale_range']],strict=True):
            require(abs(v-w)<1e-13, 'archive price factor')
    forecast = read(mop/'nominal_forecast_tape/result.json')['signals']
    ranks = read(mop/'monthly_rank_tape/result.json')['signals']
    study = {}
    for day in signals:
        f,r = forecast[day], ranks[day]
        equal(f['ids'],r['ids'], 'forecast IDs')
        equal((len(set(f['ids'])),len(f['ids']),r['matched'],len(r['ranks']),r['probability_per_row']),
              (16,16,60,60,1/60), 'scenario support')
        require(f['last_train_exit']<day and max(x[-1] for x in r['complete_intervals'])<day, 'maturity')
        matrix = []
        knots = [0,.05,.5,.95,1]
        for rank in r['ranks']:
            values = []
            for t,(a,b,c) in zip(rank,f['forecasts']['history'],strict=True):
                require(0<=t<=1 and a<=b<=c,'quantile order')
                y = [max(-1,a-(b-a)/6),a,b,c,c+(c-b)/6]
                j = next(index for index in range(1,5) if t<=knots[index])
                slope = (y[j]-y[j-1])/(knots[j]-knots[j-1])
                values.append(y[j] if t==knots[j] else y[j-1]+slope*(t-knots[j-1]))
            matrix.append(values)
        study[day] = [f['ids'],[1/60]*60,matrix]
    schedules = csv_rows(base/'research/s04_next/trade_dates.csv','trade_date')
    settlement = {d:schedules[d]['candidate_first_open_with_proceeds'] for d in dates}
    controls_result = dict(source=BASE, sha256=dict(raw=RAW,hq=HQ,witness=M1,annual=ANNUAL,nominal=NOMINAL),
                           inputs=counts, code_and_protocol=4, dividend_sources=len(ext), controls=controls,
                           archival_metrics=archived, archival_pairs=paired(archived), solver_calls=0)
    return controls_result, nominal['branches'][M], dates, signals, scales, study, settlement


def weight(label):
    return WEIGHTS[label[-1]] if label.startswith('full') else '0'


def read_payload(work,label):
    raw = gzip.decompress((work/(label+'.json.gz')).read_bytes())
    return json.loads(raw, object_pairs_hook=unique), sha256(raw).hexdigest()


def check_scope(data, days, sigdays, study, settlement):
    equal(set(data), set('label settings clocks marks events signals releases cta halted_source halts access '
                         'universe spin fractions valuation study'.split()), 'payload keys')
    equal(data['settings'],dict(initial_capital_usd='100000',cash_interest_rate='0',
          first_session=days[0],last_session=days[-1],last_signal=sigdays[-1],
          commission_bps_per_side='3',limit_band='0.05'),'settings')
    equal(list(data['clocks']),days,'clock scope')
    equal(list(data['signals']),sigdays,'scheduled signals')
    equal(data['study'],{k:study[k] for k in sigdays},'history interpolation and support')
    equal(data['releases'], {d:settlement[d] for d in days}, 'settlement')
    equal(data['halted_source'],'published','access')
    dayset = set(days)
    for k in ['marks','halts','cta','access','spin','fractions','valuation']:
        require(all(row[0] in dayset for row in data[k]), 'scope '+k)
    require(set(data['events'])<=dayset, 'future event')
    ids = set()
    for day,frame in data['signals'].items():
        keys = set()
        for d,k,nxt,at,p in frame:
            equal((d,at[:10],nxt),(day,day,days[days.index(day)+1]),'signal timestamp')
            keys.add(k)
        equal(len(keys),len(frame),'signal rows')
        require(set(study[day][0])<=keys, 'eligible IDs')
        ids |= keys
    for day,table in data['events'].items():
        for key,row in table.items():
            equal((row['date'],row['security_id']),(day,key),'event bounds')
            if row['cash_usd']:
                require(row['payable_on']>=day,'payment schedule')
    rights = {r[2] for r in data['spin']+data['fractions']}
    equal(data['universe'], sorted(ids|rights),'no extra instruments')
    if days[-1]==CUT:
        require(not rights and not data['valuation'],'future rights')
    else:
        # M04 year-end extensions, including conditional rights with no realized payment.
        equal(data['spin'],[['2020-11-17','CUSIP.717081103','CUSIP.92556V106',124079,1000000]],'PFE')
        equal(data['fractions'],[['2020-12-11','CUSIP.775711104','ROL-CIL-2020']],'ROL')
        equal(data['events']['2020-12-11']['CUSIP.775711104']['split_ratio'],1.5,'ROL ratio')
        require('CUSIP.40412C101' not in data['events']['2020-12-24'],'HCA suspension')
        for ex,key,usd,due in [('2020-11-27','CUSIP.26614N102',.3,'2020-12-15'),
                               ('2020-12-24','CUSIP.98956P102',.24,'2021-01-29')]:
            ev=data['events'][ex][key]
            equal((ev['cash_usd'],ev['payable_on'],ev['cash_failure']),(usd,due,False),key+' entitlement')


def scaled(p, factor):
    return p if p is None or factor==1 else round(p*factor*100)/100


def archived_cash(book, data, close, days):
    # For this saved reference only, held names have no stock event.
    # Revalue actual units from archived fills. No target or new fill is generated.
    held = {}
    paid = 0
    cash,fees,turnover = INITIAL,Q(0),Q(0)
    claims, sales = [],[]
    daily = through(book,LAST)['daily']
    for d,entry in zip(days,daily,strict=True):
        equal(d,entry['date'],'archive date')
        sales=[row for row in sales if row[0]>d]
        for k,n in held.items():
            require(not any(row[:2]==[d,k] for row in data['spin']),d+' unexpected stock grant')
            event = data['events'].get(d,{}).get(k)
            if event:
                require(event['split_ratio']==1 and not (event['cash_failure'] or event['basis_failure']),
                        d+' unexpected stock event')
                if event['cash_usd']:
                    claims.append((event['payable_on'],n*Q(str(event['cash_usd']))))
        for t,k,n,p,c in book['fills']:
            if t!=d:
                continue
            n,p,c=Q(n),Q(p),Q(c)
            held[k]=held.get(k,0)+n
            if not held[k]:
                del held[k]
            cash-=n*p+c
            fees+=c
            turnover+=abs(n*p)
            if n<0:
                sales.append((data['releases'][d],-n*p-c))
        for due,value in claims:
            if due<=d:
                cash+=value
                paid+=1
        claims=[row for row in claims if row[0]>d]
        pending=sum(v for _,v in sales)
        dividends=sum(v for _,v in claims)
        positions=sum(n*close[d,k] for k,n in held.items())
        nav=cash+dividends+positions
        equal((cash-pending,pending,dividends,positions,nav),
              tuple(Q(entry[k+'_usd']) for k in ['settled_cash','unsettled_sales','dividend_receivables',
                                                'marked_positions','nav']),d+' archive cash and NAV')
    return dict(paid_claims=paid,days=len(days),terminal=decimal(nav),fees=decimal(fees),
                notional=decimal(turnover),max_error=0)


def payloads(work,dates,signals,scales,study,settlement,archive):
    ref,_ = read_payload(work,'identity')
    receipts = {}
    for label in LABELS:
        short = label.startswith('prefix')
        days, sig = (dates[:23],signals[:2]) if short else (dates,signals)
        data,h = read_payload(work,label)
        equal(data['label'],label,'payload ID')
        check_scope(data,days,sig,study,settlement)
        if label!='identity':
            for field in ['events','clocks']:
                equal(data[field],{k:v for k,v in ref[field].items() if k<=days[-1]},field)
            for field in ['cta','halts','access','spin','fractions','valuation']:
                equal(data[field],[r for r in ref[field] if r[0]<=days[-1]],field)
            factors = scales[label[-1]]
            native = (r for r in ref['marks'] if r[0]<=days[-1])
            for (day,k,p,tag),actual in zip(native,data['marks'],strict=True):
                equal(actual,[day,k,scaled(p,factors[day]),tag], label+' price '+day)
            for day in sig:
                for before,after in zip(ref['signals'][day],data['signals'][day],strict=True):
                    equal(after, [*before[:-1], scaled(before[-1],factors[day])], label+' reference '+day)
        else:
            close = {(t,k):Q(str(p)) for t,k,p,_ in data['marks'] if p is not None}
            for day,count,submitted in archive['submitted']:
                state=archive['signals'][day]
                units=as_money(state['positions'])
                refs={k:Q(str(p)) for _,k,_,_,p in data['signals'][day] if k in study[day][0]}
                refs.update({k:close[day,k] for k in units})
                orders=order_check(as_money(state['targets']), refs, units, set(), Q(state['nav_usd']),
                                   Q(state['settled_cash_usd']))
                equal(lines(submitted),orders,day+' saved archive order rule')
            for day,key,qty,px,fee in archive['fills']:
                equal(Q(px),close[day,key], 'archive fill mark')
                equal(Q(fee),abs(Q(qty)*Q(px))*FEE,'archive fees')
        if label=='prefix0':
            bad={**data,'events':{**data['events'],dates[23]:{}}}
            reject(lambda:check_scope(bad,days,sig,study,settlement), 'future event')
        receipts[label] = dict(sha256=h,days=len(days),signals=len(sig),marks=len(data['marks']),
                               access=len(data['access']),events=sum(map(len,data['events'].values())),
                               weight=weight(label),reference_rows=sum(map(len,data['signals'].values())))
        if label=='identity':
            receipts[label]['archive_only']=archived_cash(archive, data, close, days)
    return receipts


def check_lock(lock,base,checks):
    manifest = read(lock)
    equal(manifest['revision'], BASE,'base revision')
    equal(manifest['controls'],checks['controls'],'reference digests')
    equal(manifest['raw'],RAW,'archive')
    env = manifest['environment']
    equal(env['versions'], {**{k:v for k,v in VERSIONS.items() if k!='python'}, 'lxml':'6.0.2'},'versions')
    require(env['python'].startswith('3.13.16 ') and env['threads']==1 and env['blas'] and
            all(pool['num_threads']==1 for pool in env['blas']),'runtime and thread count')
    for key,root in [('base',base),('code',lock.parent)]:
        for path,h in manifest[key].items():
            equal(sha256((root/path).read_bytes()).hexdigest(), h, path)
    require(set(manifest['modules'].values())<=set(manifest['base']), 'module coverage')
    for label in LABELS:
        for field in ['sha256','days','signals','marks','weight','access']:
            equal(manifest['cases'][label][field],checks['payloads'][label][field],label+' '+field)
    return dict(sha256=sha256(lock.read_bytes()).hexdigest(), runtime=env, inputs=len(manifest['base']),
                code=len(manifest['code']), modules=len(manifest['modules']))


def reject(op, label):
    try:
        op()
    except ValueError:
        return 'rejected'
    raise ValueError('mutation accepted '+label)


def as_money(values):
    return {k:Q(str(v)) for k,v in values.items()}


def lines(items):
    return [(k,Q(q),Q(limit)) for k,q,limit in items]


def order_check(target, refs, held, unavailable, nav, free):
    # Derive the entire ordered batch with rational arithmetic from saved weights.
    delta = {k:int(nav*w/refs[k])-held.get(k,0) for k,w in target.items() if k not in unavailable}
    sells, buys = [],[]
    for key,n in sorted(delta.items()):
        if n<0:
            limit = -((-refs[key]*95)//1)/Q(100)
            sells.append((key,n,limit))
        if n>0:
            limit = (refs[key]*105//1)/Q(100)
            buys.append((key,n,limit))
    reserve = sum(q*p for _,q,p in buys)*(1+FEE)
    fraction = min(Q(1),free/reserve) if reserve else Q(1)
    final = [(k,int(n*fraction),p) for k,n,p in buys if int(n*fraction)]
    require(sum(q*p for _,q,p in final)*(1+FEE)<=free, 'reserve')
    return sells+final


def metadata(label,book):
    equal(book['label'], label,'regime')
    equal(book['weight'], weight(label),'weight')


def fee_check(row):
    d,k,n,p,fee=row
    equal(Q(fee),abs(Q(n)*Q(p))*FEE,d+' fee '+k)


def challenge(book):
    through_cut = through(book,CUT)
    compare(through_cut,book)
    checks = {}
    for f in FIELDS:
        short = deepcopy(through_cut)
        short[f].popitem() if f=='signals' else short[f].pop()
        checks['truncated_'+f] = reject(lambda:compare(short,book),f)
    checks['empty'] = reject(lambda:compare(dict(signals={},daily=[],submitted=[],fills=[]), book),'empty prefix')
    bad = deepcopy(through_cut)
    bad['daily'][-1]['date']='2020-02-04'
    checks['date'] = reject(lambda:compare(bad,book),'date')
    bad = deepcopy(through_cut)
    bad['fills'][:2]=bad['fills'][1::-1]
    checks['order'] = reject(lambda:compare(bad,book),'order')
    row = list(book['fills'][0])
    fee_check(row)
    row[-1] = str(D(row[-1])+D('0.01'))
    checks['commission'] = reject(lambda:fee_check(row),'commission')
    # Regimes 1 and 2 have equal mass. A pure label swap must still fail.
    checks['regime'] = reject(lambda:metadata('full1',dict(label='full2',weight='4/9')),'regime')
    checks['weight'] = reject(lambda:metadata('full0',dict(label='full0',weight='4/9')),'weight')
    return checks


def daily_check(book, data, dates, signals, schedules):
    """Match saved orders to the next close. Use a settled-only cash account and exact fractions."""
    equal([r['date'] for r in book['daily']],dates,'all dates')
    equal([r['date'] for r in book['audit']],dates,'audit dates')
    equal(list(book['signals']),signals,'signal count and order')
    equal([x[0] for x in book['submitted']],signals,'batch dates')
    batches = {d:(n,lines(items)) for d,n,items in book['submitted']}
    expected_days = [dates[dates.index(t)+1] for t in signals]
    equal(expected_days[:2],['2020-01-02',CUT],'first two execution sessions')
    close = defaultdict(dict)
    for d,k,p,tag in data['marks']:
        if p is not None:
            close[d][k]=Q(str(p))
    holds = {}
    free = peak = minimum = INITIAL
    max_dd = paid = fees = turnover = Q(0)
    peak_day = dates[0]
    episode = (peak_day,peak_day)
    locked = {r[2] for r in data['spin']+data['fractions']}
    receivables, pending = {}, defaultdict(Q)
    paid_count = 0
    filled, refused, sessions = [],[],[]
    tradable, halted = set(map(tuple,data['access'])),set(map(tuple,data['halts']))
    for idx, (row,context) in enumerate(zip(book['daily'],book['audit'],strict=True)):
        day = row['date']
        free += pending.pop(day,0)
        prices = close[day]
        equal(context['settlement'], schedules[day], day+' settlement')
        equal(set(context['tradable']), {k for d,k in tradable if d==day}, day+' access')
        equal(set(context['halted']), {k for d,k in halted if d==day}, day+' halts')
        for k,p in as_money(context['marks']).items():
            equal(p,prices.get(k),day+' mark')
        actions = data['events'].get(day,{})
        expected = {k:dict(cash=str(r['cash_usd']), ratio=str(r['split_ratio']), payable=r['payable_on'],
                         blocked=r['basis_failure'] or r['cash_failure']) for k,r in actions.items()}
        equal(context['events'],expected,day+' events')
        spin = {k:[alias,num,den] for d,k,alias,num,den in data['spin'] if d==day}
        fraction = {k:alias for d,k,alias in data['fractions'] if d==day}
        equal(context['spin'],spin,day+' stock rights')
        equal(context['fractions'],fraction,day+' fractions')
        previous = dict(holds)
        for k,n in previous.items():
            if k in spin:
                child,num,den=spin[k]
                holds[child]=holds.get(child,0)+n*Q(num,den)
            if k in expected:
                ev=expected[k]
                require(not ev['blocked'] and k not in locked, day+' blocked action')
                q = n*Q(ev['ratio'])
                if k in fraction:
                    child=fraction[k]
                    if q%1:
                        holds[child]=holds.get(child,0)+q%1
                    q=Q(int(q))
                if q:
                    holds[k]=q
                else:
                    holds.pop(k,None)
                if Q(ev['cash']):
                    require(Q(ev['ratio'])==1 and ev['payable']>=day, day+' distribution terms')
                    receivables[k,day]=(ev['payable'],n*Q(ev['cash']))
        require(set(holds)<=set(prices),day+' missing held mark')
        if idx and dates[idx-1] in batches:
            sessions.append(day)
            for k,n,limit in batches[dates[idx-1]][1]:
                require(k not in locked and n and n.denominator==1, day+' active lots')
                if (day,k) in halted:
                    reason='source_halt_at_close'
                elif (day,k) not in tradable:
                    reason='no_independent_positive_volume_on_session'
                elif k not in prices or (k in expected and (expected[k]['blocked'] or Q(expected[k]['ratio'])!=1)):
                    reason='unknown_price_or_event'
                elif n*(prices[k]-limit)>0:
                    reason='outside_presubmitted_limit'
                elif n>0 and n*prices[k]*(1+FEE)>free:
                    reason='insufficient_settled_cash'
                else:
                    usd = n*prices[k]
                    cost = abs(usd)*FEE
                    if n>0:
                        free -= usd+cost
                    else:
                        pending[schedules[day]] += -usd-cost
                    minimum=min(minimum,free)
                    holds[k]=holds.get(k,0)+n
                    require(holds[k]>=0 and free>=0, day+' cash or short sale')
                    if not holds[k]:
                        del holds[k]
                    fees += cost
                    turnover += abs(usd)
                    filled.append((day,k,n,prices[k],cost))
                    continue
                refused.append(dict(date=day,key=k,reason=reason))
        for claim,(due,amount) in list(receivables.items()):
            if due<=day:
                free+=amount
                paid+=amount
                paid_count+=1
                del receivables[claim]
        equal(as_money(context['held']), holds, day+' shares')
        require(set(holds)<=set(context['marks']),day+' marks')
        sale = sum(pending.values(),Q(0))
        rights = sum((x[1] for x in receivables.values()),Q(0))
        value = sum((n*prices[k] for k,n in holds.items()),Q(0))
        nav = free+sale+rights+value
        if nav>peak:
            peak,peak_day=nav,day
        dd = (peak-nav)/peak
        if dd>max_dd:
            max_dd,episode = dd,(peak_day,day)
        require(abs(decimal(dd)-D(row['drawdown']))<D('1e-38'),day+' drawdown')
        for field,v in dict(settled_cash=free,unsettled_sales=sale,dividend_receivables=rights,
                            marked_positions=value,nav=nav).items():
            equal(Q(row[field+'_usd']),v,day+' '+field)
        equal((row['position_count'],row['receivable_count']),(len(holds),len(receivables)),day+' counts')
        fixed={k:q for k,q in holds.items() if k in locked}
        equal(as_money(row.get('locked_economic_units',{})),fixed,day+' locked units')
        equal(Q(row.get('locked_economic_value_usd',0)),sum(prices[k]*q for k,q in fixed.items()),day+' locked value')
        equal(as_money(row.get('locked_whole_units',{})),{k:int(q) for k,q in fixed.items()},day+' whole')
        equal(as_money(row.get('locked_fractional_units',{})),{k:q%1 for k,q in fixed.items()},day+' remainder')
        if day in signals:
            state = book['signals'][day]
            equal(as_money(state['positions']),holds,day+' signal positions')
            for k in ['settled_cash_usd','unsettled_sales_usd','dividend_receivables_usd','nav_usd']:
                equal(Q(state[k]),Q(row[k]),day+' '+k)
            eligible=set(data['study'][day][0])
            target=as_money(state['targets'])
            equal(set(target),eligible|set(holds),day+' support')
            refs={k:Q(str(p)) for _,k,_,_,p in data['signals'][day] if k in eligible}
            equal(as_money(context['references']),refs,day+' signal prices')
            refs.update({k:prices[k] for k in holds})
            require(min(target.values())>=0,day+' negative target')
            postfee=1-FEE*sum(abs(w-holds.get(k,0)*refs[k]/nav) for k,w in target.items())
            tol=Q(1,10**9)
            require(sum(target.values())<=Q(4,5)*postfee+tol,day+' equity cap')
            require(all(w<=(postfee/10 if k in eligible else 0)+tol for k,w in target.items()),day+' issue cap')
            orders=order_check(target,refs,holds,locked,nav,free)
            equal(lines(state['full_local_orders']),orders,day+' local orders')
            equal(batches[day],(len(data['signals'][day]),orders),day+' submitted')
    equal(sessions,expected_days,'execution dates')
    for row in book['fills']:
        fee_check(row)
    equal([(t,k,Q(q),Q(p),Q(f)) for t,k,q,p,f in book['fills']],filled,'saved fills')
    equal(book['refusals'],refused,'saved refusals')
    equal(book['execution_refusals'],dict(Counter(r['reason'] for r in refused)),'refusal counts')
    audit=book['accounting']
    equal((audit['drawdown_peak_date'],audit['drawdown_trough_date']),episode,'drawdown episode')
    require(abs(decimal(max_dd)-D(audit['maximum_drawdown']))<D('1e-38'),'maximum drawdown')
    for key,v in dict(independent_daily_nav_marks=len(dates),independent_signal_batches=len(signals),
                      independent_fills=len(filled),maximum_nav_error_usd=0,terminal_nav_usd=nav,
                      traded_notional_usd=turnover,fees_usd=fees,released_dividend_claims=paid_count,
                      gross_distributions_usd=paid,ending_receivables_usd=rights,
                      ending_unsettled_sales_usd=sale).items():
        equal(Q(audit[key]),v,'accounting '+key)
    return dict(days=len(dates),signals=len(signals),executions=len(sessions),
                orders=len(filled)+len(refused),fills=len(filled),refusals=len(refused),
                terminal=decimal(nav),fees=decimal(fees),notional=decimal(turnover),
                max_drawdown=decimal(max_dd),minimum_settled=decimal(minimum),paid_claims=paid_count,
                residual=0)


def inspect(args,checks,archive,dates,signals,schedules):
    root=args.run
    status=read(root/'status.json')
    equal(status['inputs_sha256'], checks['frozen']['sha256'], 'frozen input digest')
    log=[json.loads(line,object_pairs_hook=unique) for line in (root/'steps.jsonl').read_text().splitlines()]
    attempts=[e['label'] for e in log if e['step']=='before']
    equal(attempts,LABELS[:len(attempts)],'serial attempt order')
    equal(attempts,status['attempts'],'attempts')
    equal([e['label'] for e in log if e['step']=='after'],attempts,'attempt closures')
    solves=[e['number'] for e in log if e['step']=='solve_before']
    equal(solves,list(range(1,1+status['solves'])),'decision count')
    require(len(solves)<=54 and status['seconds']<3600,'budget')
    equal([e['number'] for e in log if e['step']=='solve_after'],solves,'returned decisions')
    accepted = []
    budgets = {}
    prefixes = {}
    marked = {}
    detail = {}
    errors = None
    signal_drift = {}
    tests = {}
    for label in attempts:
        short=label.startswith('prefix')
        days,sig = (dates[:23],signals[:2]) if short else (dates,signals)
        raw,digest=read_payload(args.work,label)
        equal(digest,checks['payloads'][label]['sha256'],'unchanged payload')
        book=read(root/(label+'.json'))
        equal(book['input_sha256'],digest,'worker receipt')
        metadata(label,book)
        equal(book['status'],'complete','daily book')
        equal(book.get('missing_input'),None,'missing input')
        equal([book['forecast'],book['method'],book['order_policy']],['history','markowitz','standard'],'method')
        equal(book['ledger_sha256'],hashes(book), 'observed digests')
        entries=[r for r in log if r['label']==label]
        equal([r['step'] for r in entries], ['before']+['solve_before','solve_after']*len(sig)+['after'],label+' journal')
        equal([e['day'] for e in entries if e['step']=='solve_before'],sig,'decision dates')
        require(all(e['success'] for e in entries if e['step']=='solve_after'),'solver status')
        equal((book['optimization_calls'],book['verification_reads']),(len(sig),len(sig)),'cache')
        equal(entries[0]['input_sha256'],digest,'journal digest')
        equal(entries[0]['weight'],weight(label),'journal mass')
        if entries[-1]['status']=='pass':
            equal(entries[-1]['ledger_sha256'],hashes(book),'journal ledger '+label)
        else:
            equal(label,attempts[-1],'stop must be terminal')
            equal(entries[-1]['reason'],status['reason'],'stop reason')
        budgets[label]=len(sig)
        if label=='identity':
            reference=through(archive,LAST)
            errors=[f for f in FIELDS if encoded(book[f])!=encoded(reference[f])]
            equal(errors,status['identity_mismatches'],'identity comparison')
            tests=challenge(book)
            if 'signals' in errors:
                diff = []
                fields = set()
                for day, expected in reference['signals'].items():
                    observed=book['signals'][day]
                    fields.update(k for k in expected if expected[k]!=observed.get(k))
                    a,b=expected['targets'],observed['targets']
                    for key in a.keys() & b.keys():
                        if a[key]!=b[key]:
                            diff.append((day,abs(D(a[key])-D(b[key]))))
                signal_drift=dict(fields=sorted(fields), changed_weights=len(diff), days=len({t for t,_ in diff}),
                                  first_changed_day=diff[0][0] if diff else None,
                                  largest_abs_change=max((v for _,v in diff),default=None))
            if errors:
                equal(attempts,['identity'],'stop at identity')
            else:
                equal(hashes(book),checks['controls'][M],'identity')
        detail[label]=daily_check(book,raw,days,sig,schedules)
        detail[label]['sha256']=hashes(book)
        if short:
            prefixes[label[-1]]=book
        if label.startswith('full'):
            equal(set(prefixes),set(WEIGHTS),'short before full')
            compare(prefixes[label[-1]],book)
            if entries[-1]['status']=='pass':
                accepted.append(label)
                marked[label[-1]]=detail[label]['terminal']
    equal(status['accepted'],accepted,'accepted books')
    unknown=1-sum(Q(WEIGHTS[k]) for k in marked)
    equal(Q(status['unknown_mass']),unknown,'unknown mass')
    equal(status['status'],'complete' if not unknown else 'UNKNOWN','completion')
    summary=dict(books=detail,identity_differences=errors,signal_drift=signal_drift,unknown_mass=str(unknown),weighted_books=len(marked),
                 status=status['status'],solves=budgets,mutations=tests,primary_H_minus_M_USD=None)
    if not unknown:
        equal(len(solves),54,'all decisions')
        standalone={**checks['archival_metrics'],M:metrics(marked)}
        comparisons=paired(standalone)
        summary.update(primary_H_minus_M_USD=comparisons['H-M']['var95'],standalone=standalone,pairs=comparisons)
    return summary


def published_evidence(path, checks, directory):
    report=read(path)
    actual=checks['actual']
    status=read(directory/'status.json')
    equal(report['status'],status,'reported stop or pass')
    equal(report['files'],{p.name:sha256(p.read_bytes()).hexdigest() for p in directory.iterdir() if p.is_file()},
          'published checksums')
    for name in actual['books']:
        if name=='identity':
            book=report['identity']
        elif name.startswith('prefix'):
            book=report['prefixes'][name]
        elif name in status['accepted']:
            book=report['books']['M'][int(name[-1])]
        else:
            continue
        detail=actual['books'][name]
        equal(book['ledger_sha256'],detail['sha256'],'public digest '+name)
        equal(book['weight'],weight(name),'public weight '+name)
        for key,field in [('terminal_nav_usd','terminal'),('fees_usd','fees'),('traded_notional_usd','notional')]:
            equal(D(book['accounting'][key]),detail[field],'public '+key)
    risk=report['risk']
    primary=risk['primary_H_minus_M_USD']
    equal(None if primary is None else D(primary),actual['primary_H_minus_M_USD'],'primary')
    def check_metrics(observed, expected):
        if expected is None:
            equal(observed,None,'unknown outcome')
            return
        equal(Q(observed['P_gt_25000']),expected['probability_gt25000'],'strict threshold')
        for k,name in [('VaR95_USD','var95'),('ES95_USD','es95')]:
            equal(D(observed[k]),expected[name],k)
        require(abs(D(observed['expected_log_NAV'])-expected['expected_log_nav'])<D('1e-49'),'log NAV')
        require(abs(D(observed['log_growth_bp'])-expected['expected_log_growth']*10000)<D('1e-45'),'log growth')
    all_metrics=actual.get('standalone',checks['archival_metrics'])
    all_pairs=actual.get('pairs',checks['archival_pairs'])
    for k,name in [('M',M),('B',B),('H',H)]:
        check_metrics(risk['standalone'][k],all_metrics.get(name))
    for k in ['H-M','B-H','B-M']:
        check_metrics(risk['pairs'][k],all_pairs[k])
    return dict(result_sha256=sha256(path.read_bytes()).hexdigest(),all_metrics=True,all_run_files=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['base','raw','hq','witness','work','lock','run','result','out']:
        parser.add_argument('--'+name, type=Path, required=name in ['base','raw','hq','witness'])
    args = parser.parse_args()
    checks,archive,dates,signals,scales,study,settlement = pin_inputs(args)
    checks['mutations'] = challenge(archive)
    if args.work:
        checks['payloads']=payloads(args.work,dates,signals,scales,study,settlement,archive)
        checks['mutations']['future_event']='rejected'
    if args.lock:
        require(args.work,'--lock requires --work')
        checks['frozen']=check_lock(args.lock,args.base,checks)
    if args.run:
        require(args.lock,'--run requires --lock')
        checks['actual']=inspect(args,checks,archive,dates,signals,settlement)
    if args.result:
        require(args.run,'--result requires --run')
        checks['verified']=published_evidence(args.result,checks,args.run)
    blob=(json.dumps(checks,indent=2,ensure_ascii=False,sort_keys=True,default=str)+'\n').encode()
    if args.out:
        args.out.write_bytes(blob)
        print('PASS',sha256(blob).hexdigest())
    else:
        print(blob.decode(),end='')


if __name__=='__main__':
    main()
