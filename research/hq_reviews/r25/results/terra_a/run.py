#!/usr/bin/env python3
"""R25 Terra A: conditional daily closes on HQ's fixed US grid."""
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

BASE = 'research/hq_reviews/r25'
INPUT = BASE + '/inputs/'
DAILY = 'research/data_foundation/s04/development_daily_paths.parquet'
CALENDAR = 'research/s04_next/daily_calendar.csv'
R21 = 'research/hq_reviews/r21/market/'
PILOT = BASE + '/pilot/nominal/'
END = '2020-12-30'
MODELS = ('H', 'B', 'M')
PINS = {
    INPUT+'kit.csv':'50b35dfb993d640bf7ac882202e0572f8a7ae4564fe15c4b1c84052956b4132c',
    INPUT+'sources.csv':'026d88796164030e318ab0dde41a6f5199c7c8775cfe5c85edc205b6fe8a6b07',
    INPUT+'windows.csv':'a5c8444af90bb1e44559f5d6c3e30a7763cd05907ef167ea607e8c8a8a998b28',
    INPUT+'sessions.csv':'9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b',
    INPUT+'universe.csv':'07316f2db0fd99e5665af3087a6ba930dc42e03f62eb1a5936359d5dac99bdf6',
    DAILY:'e997e112023fa8bd402d964c39ed833775eb96c6ddcc4ff3c346d2526169574c',
    CALENDAR:'ac418f9cb54e62f3a564afd55d7103c262cd6fbeb1862c35b2d7304f6420cdf4',
    'research/hq_reviews/r21/market.py':'82f0c160f7746709cf02a8f8fba3a4e8664c4a622a2b3fcce797c8c57f11369a',
    R21+'manifest.csv':'d3a61118326d6349e5ca1240b390e12dab1953bc7e309613fe4b6cb4bc5cbcd3',
    R21+'2019-12-31/closes.csv':'1f5ac788282222eb242bf5db186d0681603c472b4ff810a023096ae3a5c070ed',
    R21+'2020-01-31/closes.csv':'794dbb43c0172ff21061ab397cb2290b68eafdd01ad4b806c7dfed729c73f9fd',
    BASE+'/source_lock.csv':'bd746755d4d7dd7554e56de797181677e45835adf28a23d58caeaa042fc39d40',
    BASE+'/pilot/manifest.csv':'40de3833c5a2096a83333a888b3a2b3cea1480d6b4ff4c9b8027f0ef49694585',
    PILOT+'H/submitted.csv':'1225910761484ee4cbeb8160b333e480ff0e8127f4b00157cfb81f070d4611fa',
    PILOT+'H/fills.csv':'45a9a3e68efb8d8b5345933a066d10bcfdd84289c85bdbc1f44c0c21cb63a981',
    PILOT+'B/submitted.csv':'0e886c6b856750f5bdc5250aa7a690ced99495289e05cbf52754bb373e0d9d70',
    PILOT+'B/fills.csv':'48c9f5be120f6f9082e00e6d48a3aff54048987562c4c2203dfb006f847974f4',
    PILOT+'M/submitted.csv':'37dc113e6ab87518569b414d148a2e42bff97867d6e69b436b7d031687696f45',
    PILOT+'M/fills.csv':'a989afa3343a2883f910ffecddbdd3b18162e571b440ff904a6835afcd17f4bb',
}
CLOSE_FIELDS = ['signal','date','security_id','source_rows','source_status','source_close_usd',
                'share_factor_from_anchor','cash_failure','basis_failure','unit','unit_evidence',
                'admissible','admissible_close_usd','reason']
ISSUE_FIELDS = ['scope','signal','date','security_id','model','source','reason','status']


class Stop(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Stop(reason)


def issue(items, scope, reason, status='UNKNOWN', signal='', day='', security_id='', model='', source=''):
    items.append(dict(scope=scope,signal=signal,date=day,security_id=security_id,model=model,
                      source=source,reason=reason,status=status))


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):
            h.update(chunk)
    return h.hexdigest()


def verify_pins(root, issues):
    result = {}
    for path, expected in PINS.items():
        try:
            observed = sha(root/path)
        except OSError:
            observed = ''
        ok = observed == expected
        result[path] = dict(expected_sha256=expected, observed_sha256=observed, status='OK' if ok else 'STOP')
        if not ok:
            issue(issues,'source','missing file or SHA mismatch','STOP',source=path)
    return result


def read_csv(path, expected=None):
    with path.open(newline='',encoding='utf-8') as f:
        reader=csv.DictReader(f,strict=True)
        if expected is not None:
            require(reader.fieldnames == expected.split(','), 'schema '+str(path))
        result=list(reader)
    require(all(None not in row and all(v is not None for v in row.values()) for row in result),
            'malformed row '+str(path))
    return result


def check_reference_manifests(root, verified, issues):
    """Check only reference files used here, leaving other HQ roles untouched."""
    r21_manifest=R21+'manifest.csv'
    lock=BASE+'/source_lock.csv'
    pilot_manifest=BASE+'/pilot/manifest.csv'
    try:
        if verified[r21_manifest]['status']=='OK':
            rows=read_csv(root/r21_manifest,'file,sha256')
            mapping={r['file']:r['sha256'] for r in rows}
            require(len(mapping)==len(rows),'duplicate R21 manifest key')
            for signal in ('2019-12-31','2020-01-31'):
                rel=signal+'/closes.csv'
                require(mapping.get(rel)==PINS[R21+rel],'R21 manifest '+rel)
        if verified[lock]['status']=='OK':
            rows=read_csv(root/lock,'path,sha256')
            mapping={r['path']:r['sha256'] for r in rows}
            require(len(mapping)==len(rows),'duplicate source lock key')
            for signal in ('2019-12-31','2020-01-31'):
                rel=R21+signal+'/closes.csv'
                require(mapping.get(rel)==PINS[rel],'source lock '+rel)
        if verified[pilot_manifest]['status']=='OK':
            rows=read_csv(root/pilot_manifest,'model,file,rows,nominal_sha256,zero_sha256')
            chosen=[r for r in rows if r['model'] in MODELS and r['file'] in ('fills.csv','submitted.csv')]
            by_key={(r['model'],r['file']):r for r in chosen}
            require(len(by_key)==len(chosen)==6,'pilot manifest keys')
            for model in MODELS:
                for name in ('fills.csv','submitted.csv'):
                    r=by_key[(model,name)]
                    require(r['nominal_sha256']==PINS[PILOT+model+'/'+name] and
                            int(r['rows'])==({'H':22,'B':20,'M':22}[model]),
                            'pilot manifest '+model+'/'+name)
    except (Stop,OSError,ValueError,KeyError,csv.Error) as error:
        issue(issues,'manifest',str(error),'STOP',source='reference manifests')


def day(value):
    s=str(value)
    require(len(s)==10, 'date shape')
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        raise Stop('invalid date '+s) from None


def numeric(value):
    if value is None or isinstance(value,bool):
        return None
    try:
        result=Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation,ValueError):
        return None


def text(value):
    if value is None:
        return ''
    if isinstance(value,bool):
        return 'true' if value else 'false'
    return str(value)


def classify(record):
    """Apply R21 rules without imputing a price on unknown inputs."""
    reasons=[]
    if record.get('quote_status') != 'conditional_nominal_vendor_close':
        reasons.append('UNSUPPORTED_QUOTE_STATUS')
    price=numeric(record.get('nominal_close_candidate_usd'))
    if price is None or price <= 0:
        reasons.append('INVALID_PRICE')
    factor=numeric(record.get('share_factor_from_anchor'))
    if factor is None or factor <= 0:
        reasons.append('INVALID_SHARE_FACTOR')
    elif factor != 1:
        reasons.append('BASIS_CHANGE')
    for field in ('cash_failure','basis_failure'):
        if record.get(field) is not False:
            reasons.append(field.upper() if record.get(field) is True else field.upper()+'_UNKNOWN')
    return ('OK' if not reasons else 'UNKNOWN'), ';'.join(reasons)


def validate_grid(windows,sessions,universe,calendar):
    require(len(windows)==12 and len(sessions)==252 and len(universe)==490, 'grid counts')
    by_window={r['signal']:r for r in windows}
    require(len(by_window)==12 and sorted(by_window)[0]=='2019-12-31' and
            sorted(by_window)[-1]=='2020-11-30', 'window keys')
    dates=defaultdict(list)
    for row in sessions:
        signal,d=day(row['signal']),day(row['date'])
        require(signal in by_window and (signal,d) not in {(signal,x) for x in dates[signal]},'duplicate session')
        dates[signal].append(d)
    ids=defaultdict(list)
    for row in universe:
        signal,sid=day(row['signal']),row['security_id']
        require(signal in by_window and sid and sid not in ids[signal], 'duplicate universe')
        ids[signal].append(sid)
    cal={}
    for row in calendar:
        d=day(row['date'])
        if not ('2019-12-31' <= d <= END):
            continue
        require(d not in cal and row['xnys_trading_session'] in ('0','1'), 'calendar duplicate or flag')
        cal[d]=row['xnys_trading_session'] == '1'
    trading=sorted(d for d,is_open in cal.items() if is_open)
    expected=[]
    for signal,window in sorted(by_window.items()):
        end,execution=day(window['end']),day(window['execution'])
        require(signal < execution <= end <= END, 'window boundaries '+signal)
        days=sorted(dates[signal])
        require(days and days == [d for d in trading if signal < d <= end] and days[0]==execution,
                'session calendar '+signal)
        require(len(days)==int(window['sessions']) and len(ids[signal])==int(window['known']) and
                len(days)*len(ids[signal])==int(window['daily_keys']), 'window count '+signal)
        expected.extend((signal,d,sid) for d in days for sid in sorted(ids[signal]))
    require(len(expected)==10319 and len(set(expected))==10319, 'daily key count')
    return by_window,ids,sorted(expected)


def output_row(key, records):
    signal,d,sid=key
    base=dict(signal=signal,date=d,security_id=sid,source_rows=len(records),source_status='',
              source_close_usd='',share_factor_from_anchor='',cash_failure='',basis_failure='',
              unit='USD',unit_evidence='nominal_close_candidate_usd',admissible='UNKNOWN',
              admissible_close_usd='',reason='')
    if len(records)!=1:
        base['reason']='SOURCE_MISSING' if not records else 'SOURCE_DUPLICATE'
        return base
    source=records[0]
    status,reason=classify(source)
    base.update(source_status=text(source.get('quote_status')),
                source_close_usd=text(source.get('nominal_close_candidate_usd')),
                share_factor_from_anchor=text(source.get('share_factor_from_anchor')),
                cash_failure=text(source.get('cash_failure')),basis_failure=text(source.get('basis_failure')),
                admissible=status,admissible_close_usd=text(source.get('nominal_close_candidate_usd')) if status=='OK' else '',
                reason=reason)
    return base


def parquet_rows(root,windows,ids,expected):
    import pyarrow.parquet as pq
    file=root/DAILY
    schema=pq.ParquetFile(file).schema_arrow
    columns=['signal_date','date','security_id','nominal_close_candidate_usd','quote_status',
             'share_factor_from_anchor','cash_failure','basis_failure']
    require(all(name in schema.names for name in columns), 'daily parquet schema')
    result=defaultdict(list)
    for signal in sorted(windows):
        dates=sorted({datetime.fromisoformat(d) for s,d,_ in expected if s==signal})
        filters=[('signal_date','=',datetime.fromisoformat(signal)),
                 ('date','in',dates),
                 ('security_id','in',sorted(ids[signal]))]
        for row in pq.read_table(file,columns=columns,filters=filters).to_pylist():
            key=(row['signal_date'].date().isoformat(),row['date'].date().isoformat(),row['security_id'])
            result[key].append(row)
    return result


def compare_r21(root, lookup, verified, issues):
    output=[]
    for signal in ('2019-12-31','2020-01-31'):
        rel=R21+signal+'/closes.csv'
        if verified[rel]['status']!='OK':
            continue
        refs=read_csv(root/rel,'date,security_id,close_usd,status')
        seen=set()
        for ref in refs:
            d=day(ref['date'])
            if d > '2020-02-03':
                continue
            key=(signal,d,ref['security_id'])
            if key in seen:
                issue(issues,'r21','DUPLICATE_REFERENCE','STOP',signal,d,key[2],source=rel)
                continue
            seen.add(key)
            row=lookup.get(key)
            reason=''
            if row is None:
                reason='MISSING_GRID_KEY'
            elif row['source_rows']!=1:
                reason='SOURCE_NOT_UNIQUE'
            else:
                try:
                    if (Decimal(ref['close_usd']) != Decimal(row['source_close_usd']) or
                        ref['status'] != row['source_status']):
                        reason='PRICE_OR_STATUS_MISMATCH'
                except InvalidOperation:
                    reason='PRICE_NOT_DECIMAL'
                if not reason and row['admissible']!='OK':
                    reason='R21_ADMISSION_MISMATCH'
            if reason:
                issue(issues,'r21',reason,'STOP',signal,d,key[2],source=rel)
            output.append(dict(signal=signal,date=d,security_id=key[2],status='STOP' if reason else 'OK',reason=reason))
        expected={key for key in lookup if key[0]==signal and key[1]<='2020-02-03'}
        for key in sorted(expected-seen):
            issue(issues,'r21','REFERENCE_MISSING','STOP',signal,key[1],key[2],source=rel)
    return output


def compare_pilot(root,lookup,verified,issues,windows):
    checks=[]
    for model in MODELS:
        a,b=PILOT+model+'/submitted.csv',PILOT+model+'/fills.csv'
        if any(verified[p]['status']!='OK' for p in (a,b)):
            continue
        try:
            submitted=read_csv(root/a,'model,signal,execution,security_id,held_at_signal,signed_order,signal_mark_usd,order_limit_usd')
            fills=read_csv(root/b,'model,signal,execution,security_id,archived_fill,fill_price_usd,commission_usd')
        except (Stop,OSError,ValueError,KeyError,csv.Error) as error:
            issue(issues,'pilot','PILOT_SOURCE_UNREADABLE: '+str(error),'STOP',model=model,source=a+';'+b)
            continue
        expected={'H':22,'B':20,'M':22}[model]
        for name,records in ((a,submitted),(b,fills)):
            if len(records)!=expected:
                issue(issues,'pilot','PILOT_ROW_COUNT_MISMATCH','STOP',model=model,source=name)
        def keyed(records):
            data=defaultdict(list)
            for row in records:
                key=(row['model'],row['signal'],row['execution'],row['security_id'])
                data[key].append(row)
            return data
        subs,fils=keyed(submitted),keyed(fills)
        for key in sorted(set(subs)|set(fils)):
            observed_model,signal,d,sid=key
            if observed_model!=model:
                issue(issues,'pilot','PILOT_MODEL_MISMATCH:'+observed_model,'STOP',signal,d,sid,
                      observed_model,source=a+';'+b)
                continue
            left,right=subs.get(key,[]),fils.get(key,[])
            reason=''
            outcome='STOP'
            model_fill='UNKNOWN'
            if len(left)>1 or len(right)>1:
                reason='PILOT_DUPLICATE_KEY'
            elif not left or not right:
                reason='PILOT_MISSING_SUBMITTED' if not left else 'PILOT_MISSING_FILL'
            else:
                try:
                    submitted_qty=int(left[0]['signed_order'])
                    filled=int(right[0]['archived_fill'])
                except (ValueError,TypeError,KeyError):
                    reason='INVALID_ORDER_OR_FILL_QUANTITY'
                else:
                    model_fill='YES' if filled else 'NO'
                    outcome='NOT_FILLED' if filled==0 else 'OK'
                    if signal not in ('2019-12-31','2020-01-31') or signal not in windows:
                        reason='INVALID_SHORT_SIGNAL'
                    elif d != windows[signal]['execution']:
                        reason='NOT_FIRST_SESSION'
                    elif submitted_qty==0 or (filled!=0 and filled!=submitted_qty):
                        reason='FILL_QUANTITY_MISMATCH'
                    elif filled:
                        source=lookup.get((signal,d,sid))
                        if source is None or source['admissible']!='OK':
                            reason='FIRST_CLOSE_UNKNOWN'
                            outcome='UNKNOWN'
                        else:
                            try:
                                price=Fraction(right[0]['fill_price_usd'])
                                close=Fraction(source['admissible_close_usd'])
                                limit=Fraction(left[0]['order_limit_usd'])
                                sign=1 if submitted_qty>0 else -1
                                if price!=close:
                                    reason='FILL_PRICE_MISMATCH'
                                elif sign*(limit-close)<0:
                                    reason='LIMIT_MISMATCH'
                            except (ValueError,TypeError,KeyError,ZeroDivisionError):
                                reason='INVALID_FILL_PRICE_OR_LIMIT'
            if reason and outcome!='UNKNOWN':
                outcome='STOP'
            if reason:
                issue(issues,'pilot',reason,outcome,signal,d,sid,model,source=a+';'+b)
            checks.append(dict(model=model,signal=signal,date=d,security_id=sid,
                               model_fill=model_fill,status=outcome,reason=reason))
    return checks


def write_csv(path, rows, fields):
    with path.open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def write_json(path, obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8')


def audit(root,out):
    require(not out.exists(), 'output directory must not exist')
    out.mkdir(parents=True)
    issues=[]
    verified=verify_pins(root,issues)
    write_json(out/'input_hashes.json',verified)
    check_reference_manifests(root,verified,issues)
    required_grid=[INPUT+'kit.csv',INPUT+'sources.csv',INPUT+'windows.csv',INPUT+'sessions.csv',INPUT+'universe.csv',CALENDAR]
    try:
        require(all(verified[p]['status']=='OK' for p in required_grid),'grid or calendar hash')
        kit={r['file']:r['sha256'] for r in read_csv(root/(INPUT+'kit.csv'),'file,sha256')}
        require(len(kit)==4 and all(kit.get(p.removeprefix(INPUT))==PINS[p] for p in
                (INPUT+'sources.csv',INPUT+'windows.csv',INPUT+'sessions.csv',INPUT+'universe.csv')), 'kit mapping')
        sources={r['file']:r['sha256'] for r in read_csv(root/(INPUT+'sources.csv'),'file,sha256')}
        require(sources.get(DAILY)==PINS[DAILY] and sources.get(CALENDAR)==PINS[CALENDAR], 'source mapping')
        windows=read_csv(root/(INPUT+'windows.csv'),'signal,execution,end,sessions,active,known,daily_keys')
        sessions=read_csv(root/(INPUT+'sessions.csv'),'signal,date')
        universe=read_csv(root/(INPUT+'universe.csv'),'signal,security_id,active,ordinal')
        calendar=read_csv(root/CALENDAR,'date,xnys_trading_session,candidate_standard_equity_settlement_day,bank_holiday,basis,source_ids')
        windows,ids,expected=validate_grid(windows,sessions,universe,calendar)
    except (Stop,OSError,ValueError,KeyError,csv.Error) as error:
        issue(issues,'grid',str(error),'STOP',source=INPUT)
        write_csv(out/'issues.csv',issues,ISSUE_FIELDS)
        write_json(out/'summary.json',dict(status='STOP',stage='grid',issues=len(issues)))
        print('STOP grid:',str(error),file=sys.stderr)
        return False
    raw={}
    if verified[DAILY]['status']=='OK':
        try:
            raw=parquet_rows(root,windows,ids,expected)
        except (Stop,ImportError,OSError,ValueError,TypeError) as error:
            issue(issues,'source','unreadable parquet: '+str(error),'STOP',source=DAILY)
    expected_set=set(expected)
    for key in sorted(set(raw)-expected_set):
        issue(issues,'source','ROW_OUTSIDE_FIXED_SESSION_GRID','STOP',key[0],key[1],key[2],source=DAILY)
    rows=[output_row(key,raw.get(key,[])) for key in expected]
    for row in rows:
        if row['admissible']!='OK':
            issue(issues,'close',row['reason'],'UNKNOWN',row['signal'],row['date'],row['security_id'],source=DAILY)
    lookup={(r['signal'],r['date'],r['security_id']):r for r in rows}
    execution=[r for r in rows if r['date']==windows[r['signal']]['execution']]
    require(len(execution)==490 and len({(r['signal'],r['security_id']) for r in execution})==490,'execution keys')
    try:
        r21=compare_r21(root,lookup,verified,issues)
    except (Stop,OSError,ValueError,KeyError,csv.Error) as error:
        issue(issues,'r21',str(error),'STOP',source=R21)
        r21=[]
    try:
        pilot=compare_pilot(root,lookup,verified,issues,windows)
    except (Stop,OSError,ValueError,KeyError,csv.Error) as error:
        issue(issues,'pilot',str(error),'STOP',source=PILOT)
        pilot=[]
    write_csv(out/'closes.csv',rows,CLOSE_FIELDS)
    write_csv(out/'execution.csv',execution,CLOSE_FIELDS)
    write_csv(out/'r21_checks.csv',r21,['signal','date','security_id','status','reason'])
    write_csv(out/'pilot_checks.csv',pilot,['model','signal','date','security_id','model_fill','status','reason'])
    issues.sort(key=lambda r:tuple(r[k] for k in ISSUE_FIELDS))
    write_csv(out/'issues.csv',issues,ISSUE_FIELDS)
    bad=Counter(r['admissible'] for r in rows)
    issue_counts=Counter(r['status'] for r in issues)
    status='STOP' if issue_counts['STOP'] else 'UNKNOWN' if issue_counts['UNKNOWN'] else 'PASS'
    try:
        import pyarrow
        pyarrow_version=pyarrow.__version__
    except ImportError:
        pyarrow_version=None
    summary=dict(status=status, windows=len(windows),sessions=252,signal_security_keys=sum(len(v) for v in ids.values()),
        closes=len(rows),execution=len(execution),admissible=bad['OK'],unknown=bad['UNKNOWN'],
        unknown_reasons=dict(Counter(r['reason'] for r in rows if r['admissible']!='OK')),
        r21_rows=len(r21),r21_ok=sum(r['status']=='OK' for r in r21),
        pilot_rows=len(pilot),pilot_filled=sum(r['model_fill']=='YES' for r in pilot),
        pilot_ok=sum(r['status']=='OK' for r in pilot),issues=dict(issue_counts),
        pyarrow_version=pyarrow_version,
        python_version=sys.version.split()[0])
    write_json(out/'summary.json',summary)
    print(status, json.dumps(summary,ensure_ascii=False,sort_keys=True))
    return status!='STOP'


def main():
    if len(sys.argv)!=3:
        print('usage: run.py REPOSITORY_ROOT NEW_OUTPUT_DIRECTORY',file=sys.stderr)
        return 2
    try:
        return 0 if audit(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve()) else 1
    except (Stop,OSError,ValueError,KeyError,csv.Error) as error:
        print('STOP',type(error).__name__,str(error),file=sys.stderr)
        return 1


if __name__=='__main__':
    sys.exit(main())
