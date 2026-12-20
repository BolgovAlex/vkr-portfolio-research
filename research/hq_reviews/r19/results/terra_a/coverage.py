#!/usr/bin/env python3
"""R19 Terra A: сверка фиксированных входов, без движка и исходов исполнения."""
import argparse
import calendar
import csv
import hashlib
import io
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
OUT = Path(__file__).resolve().parent
ORDER_PATH = 'research/hq_reviews/r18/orders.csv'
VOLUME_PATH = 'research/hq_reviews/r17/volume_2019_2020.csv'
SOURCES = 'research/hq_reviews/r19/sources.csv'
HASHES = {ORDER_PATH: '7190e11cdfd095533342e19fd1773d8730f71b99472a0925e315fc247fae3134', VOLUME_PATH: '5be0ca584a0cbff31e8b4d327580b7685a65ca5194502155cba59bd4d5a5f7f0', SOURCES: '087cc0b96467efd3980941ad20ef2b473d25e5bd4147e19d4b1cf2ce150d1d84'}
SERIES = ('B', 'C', 'D')
SIGNALS = ('2019-12-31','2020-01-31','2020-02-28','2020-03-31','2020-04-30','2020-05-29','2020-06-30','2020-07-31','2020-08-31','2020-09-30','2020-10-30','2020-11-30')
KEY = ('series', 'security_id', 'signal', 'lag')
GROUPS = ('Q_conditional', 'Q_late', 'other')


def key(r):
    return tuple(r[k] for k in KEY)


def group(status):
    return status if status in GROUPS[:2] else 'other'


def compare(orders, volumes, enforce=True):
    errors = []
    oi, vi = {}, {}
    for name, rows, index in [('orders', orders, oi), ('volume', volumes, vi)]:
        for r in sorted(rows, key=key):
            k = key(r)
            if k in index:
                errors.append((k, f'duplicate {name}: {k}'))
            else:
                index[k] = r
    matched = []
    for k in sorted(oi.keys() | vi.keys()):
        a, b = oi.get(k), vi.get(k)
        if a is None or b is None:
            errors.append((k, f'missing key: {k} orders={a is not None} volume={b is not None}'))
            continue
        bad = [f for f in ('execution', 'signed_order') if a[f] != b[f]]
        if bad:
            errors.append((k, f'mismatch {k}: ' + ', '.join(f'{f} orders={a[f]} volume={b[f]}' for f in bad)))
            continue
        if b['lag_status'] == 'Q_conditional' and b['lag_volume'] == '':
            errors.append((k, f'missing conditional Q: {k}'))
            continue
        if b['lag_status'] == 'Q_conditional':
            try:
                if Decimal(b['lag_volume']) < 0: raise ValueError('negative Q')
            except Exception:
                errors.append((k, f'invalid conditional Q: {k}'))
                continue
        matched.append({**{f:a[f] for f in KEY}, 'execution':a['execution'], 'signed_order':a['signed_order'], 'lag_status':b['lag_status'], 'lag_volume':b['lag_volume'] if b['lag_status']=='Q_conditional' else '', 'strict_status':'UNKNOWN', 'strict_reason':'first_publication_unverified', 'orders_source':ORDER_PATH, 'volume_source':VOLUME_PATH, '_raw_volume':b['lag_volume']})
    common = {}
    for r in sorted(matched, key=key):
        k = (r['security_id'], r['lag'])
        val = tuple(r[f] for f in ('signal','execution','lag_status','_raw_volume'))
        if k in common and common[k] != val:
            errors.append((key(r), f'common volume conflict {k}: {common[k]} != {val}'))
        else:
            common[k] = val
    if enforce:
        for name, rows in [('orders',orders),('volume',volumes)]:
            counts = Counter(r['series'] for r in rows)
            if counts != Counter({'B':142,'C':161,'D':162}): errors.append((('',)*4, f'{name} counts {dict(sorted(counts.items()))}'))
            if set(r['signal'] for r in rows) != set(SIGNALS): errors.append((('',)*4, f'{name} calendar {sorted(set(r["signal"] for r in rows))}'))
    for r in matched: r.pop('_raw_volume')
    return matched, sorted(errors)


def summarize(rows, signals=SIGNALS):
    packages, dates = [], []
    for signal in signals:
        subset = [r for r in rows if r['signal'] == signal]
        d = {'signal': signal, 'strict_status':'UNKNOWN', 'strict_reason':'first_publication_unverified', 'source':VOLUME_PATH}
        for series in SERIES:
            items = [r for r in subset if r['series']==series]
            p = {'series':series, 'policy':{'B':'B','C':'H','D':'M'}[series], 'signal':signal, 'denom_count':len(items), 'denom_abs_shares':sum(abs(int(r['signed_order'])) for r in items), 'orders_source':ORDER_PATH,'volume_source':VOLUME_PATH,'strict_status':'UNKNOWN','strict_reason':'first_publication_unverified'}
            for g in (*GROUPS,'without_usable_Q'):
                selected = [r for r in items if (group(r['lag_status'])==g if g!='without_usable_Q' else group(r['lag_status'])!='Q_conditional')]
                p[g+'_count'] = len(selected)
                p[g+'_abs_shares'] = sum(abs(int(r['signed_order'])) for r in selected)
                p[g+'_reasons'] = '|'.join(f'{s}:{n}' for s,n in sorted(Counter(r['lag_status'] for r in selected).items()))
            packages.append(p)
        for series in ('union',*SERIES):
            items = subset if series=='union' else [r for r in subset if r['series']==series]
            unique = {(r['security_id'],r['lag']):r for r in items}
            numerator = sum(r['lag_status']=='Q_conditional' for r in unique.values())
            denominator = len(unique)
            d[series+'_numerator'] = numerator
            d[series+'_denominator'] = denominator
            d[series+'_fraction'] = f'{numerator}/{denominator}' if denominator else ''
            d[series+'_coverage'] = ('FULL' if numerator==denominator else 'INCOMPLETE') if denominator else 'UNKNOWN'
        dates.append(d)
    return packages, dates


def render_csv(rows, fields):
    f = io.StringIO(newline='')
    w = csv.DictWriter(f, fieldnames=fields, lineterminator='\n')
    w.writeheader(); w.writerows(rows)
    return f.getvalue()


def selftest():
    base = dict(series='B',security_id='CUSIP.x',signal='2020-01-31',lag='2020-01-30',execution='2020-02-03',signed_order='-10')
    def vol(**kw): return {**base, 'lag_status':'Q_conditional','lag_volume':'0', **kw}
    a, e = compare([base],[vol()],False); assert not e and a[0]['lag_volume']=='0'
    _, e = compare([base],[vol(lag_volume='')],False); assert e
    for changes in ({'signed_order':'10'},{'execution':'2020-02-04'},{'lag':'2020-01-29'},{'signal':'2020-01-30'}):
        assert compare([base],[vol(**changes)],False)[1]
    assert compare([base,base],[vol()],False)[1]
    second = {**base,'series':'C'}
    assert compare([base,second],[vol(),vol(series='C',lag_volume='1')],False)[1]
    for status in ('Q_late','outside_Q_zero','outside_Q_positive','no_nasdaq_row'):
        x,e = compare([base],[vol(lag_status=status,lag_volume='')],False); assert not e and not x[0]['lag_volume']
        p,d = summarize(x,('2020-01-31',)); assert d[0]['union_numerator']==0 and p[0]['without_usable_Q_count']==1
    x,e = compare([base,second],[vol(),vol(series='C')],False); assert not e
    _,d = summarize(x,('2020-01-31',)); assert d[0]['union_denominator']==d[0]['B_denominator']==1
    third = {**second,'security_id':'CUSIP.y'}
    x,e = compare([base,third],[vol(),vol(series='C',security_id='CUSIP.y',lag_status='Q_late',lag_volume='')],False); assert not e
    _,d = summarize(x,('2020-01-31','2020-02-28')); assert d[0]['union_denominator']==2 and d[0]['B_denominator']==1 and d[1]['union_coverage']=='UNKNOWN'


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--write',action='store_true'); parser.add_argument('--check',action='store_true'); args = parser.parse_args()
    if args.write == args.check: parser.error('choose exactly one of --write or --check')
    selftest()
    logs = ['selftest=PASS']
    for path, expected in HASHES.items():
        actual = hashlib.sha256((ROOT/path).read_bytes()).hexdigest()
        logs.append(f'sha256 {path} {actual}'); assert actual==expected, 'source hash mismatch: '+path
    with (ROOT/SOURCES).open(newline='') as f: source_rows = [r for r in csv.DictReader(f) if r['chat']=='Terra A']
    assert len(source_rows)==2 and all(r['revision']=='727361fafa4d591a7cccd5f6d6c50b38ee9994e1' for r in source_rows)
    assert {(r['path'],r['sha256']) for r in source_rows} == {(p,HASHES[p]) for p in (ORDER_PATH,VOLUME_PATH)}
    def read(path, volume=False):
        with (ROOT/path).open(newline='') as f:
            return [{k:r[k] for k in (*KEY,'execution','signed_order',*(('lag_volume','lag_status') if volume else ()))} for r in csv.DictReader(f) if (not volume or r['year']=='2020') and r['series'] in SERIES]
    orders, volumes = read(ORDER_PATH),read(VOLUME_PATH,True)
    for label, rows in [('orders',orders),('volume',volumes)]: logs.append(f'{label} counts='+str(dict(sorted(Counter(r['series'] for r in rows).items()))) + f' total={len(rows)}')
    rows, errors = compare(orders, volumes)
    logs.append(f'matched={len(rows)} errors={len(errors)}')
    if errors: logs.append('STOP first_difference='+errors[0][1])
    row_fields = [*KEY,'execution','signed_order','lag_status','lag_volume','strict_status','strict_reason','orders_source','volume_source']
    files = {'inputs.csv':render_csv(rows,row_fields)}
    if not errors:
        packages, dates = summarize(rows)
        files['packages.csv'] = render_csv(packages,list(packages[0]))
        files['dates.csv'] = render_csv(dates,list(dates[0]))
        example = next(((d['signal'],s,d[s+'_fraction'],d['union_fraction']) for d in dates for s in SERIES if d[s+'_denominator'] and d['union_denominator'] and d[s+'_numerator']*d['union_denominator'] != d['union_numerator']*d[s+'_denominator']),None)
        logs.append(f'packages={len(packages)} dates={len(dates)}')
        logs.append('first_coverage_difference='+str(example))
        logs.append('strict=UNKNOWN first_publication_unverified; Q_late=saved_version_late')
    files['coverage.log'] = '\n'.join(logs)+'\n'
    if args.write:
        if errors:
            for name in ('packages.csv','dates.csv'):
                (OUT/name).unlink(missing_ok=True)
        for name, content in files.items(): (OUT/name).write_text(content,encoding='utf-8')
    else:
        for name,content in files.items(): assert (OUT/name).read_text(encoding='utf-8')==content, 'diff: '+name
    print('\n'.join(logs))
    if errors: raise SystemExit(1)

if __name__ == '__main__': main()
