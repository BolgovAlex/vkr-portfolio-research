#!/usr/bin/env python3
"""R19 Terra A: сверка фиксированных входов, без движка и исходов исполнения."""
import argparse
import csv
import hashlib
import io
from collections import Counter, defaultdict
from datetime import date
import json
import re
import sys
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
    errors, aggregate_errors = [], []
    indices = []
    for name, rows in (("orders", orders), ("volume", volumes)):
        grouped = defaultdict(list)
        for row in rows:
            grouped[key(row)].append(row)
        for k, entries in sorted(grouped.items()):
            if len(entries) != 1:
                errors.append((k, f"duplicate {name}: {k} count={len(entries)}"))
        indices.append(grouped)
    oi, vi = indices
    # Проверяем все строки очереди до исключения несопоставленных ключей
    common = defaultdict(set)
    for r in volumes:
        pair = (r['security_id'], r['lag'])
        common[pair].add(tuple(r[f] for f in ('signal', 'execution', 'lag_status', 'lag_volume')))
    conflicts = {pair for pair, values in common.items() if len(values) > 1}
    for pair in sorted(conflicts):
        related = sorted(key(r) for r in volumes if (r['security_id'], r['lag']) == pair)
        errors.append((related[0], f"common volume conflict {pair}: {sorted(common[pair])}"))
    matched = []
    for k in sorted(oi.keys() | vi.keys()):
        a, b = oi.get(k, []), vi.get(k, [])
        if len(a) > 1 or len(b) > 1:
            continue
        if not a or not b:
            errors.append((k, f"missing key: {k} orders={bool(a)} volume={bool(b)}"))
            continue
        a, b = a[0], b[0]
        if (b['security_id'], b['lag']) in conflicts:
            continue
        bad = [f for f in ('execution', 'signed_order') if a[f] != b[f]]
        if bad:
            errors.append((k, f"mismatch {k}: " + ', '.join(f"{f} orders={a[f]} volume={b[f]}" for f in bad)))
            continue
        try:
            lag, signal, execution = (date.fromisoformat(a[f]) for f in ('lag','signal','execution'))
            if any(x.isoformat() != a[f] for x, f in zip((lag,signal,execution), ('lag','signal','execution'))):
                raise ValueError('non-canonical date')
            if not (lag < signal < execution and execution.year == 2020):
                raise ValueError('expected lag < signal < execution and execution year 2020')
            int(a['signed_order'])
        except (ValueError, TypeError) as exc:
            errors.append((k, f"invalid dates or signed order {k}: {exc}"))
            continue
        q = b['lag_volume']
        if (b['lag_status'] == 'Q_conditional' and not q) or (q and not re.fullmatch(r'[0-9]+', q)):
            errors.append((k, f"invalid Q {k}: {q!r}"))
            continue
        matched.append({**{f:a[f] for f in KEY}, 'execution':a['execution'], 'signed_order':a['signed_order'], 'lag_status':b['lag_status'], 'lag_volume':q if b['lag_status']=='Q_conditional' else '', 'strict_status':'UNKNOWN', 'strict_reason':'first_publication_unverified', 'orders_source':ORDER_PATH, 'volume_source':VOLUME_PATH})
    if enforce:
        for name, rows in [('orders',orders),('volume',volumes)]:
            counts = Counter(r['series'] for r in rows)
            if counts != Counter({'B':142,'C':161,'D':162}): aggregate_errors.append((('',)*4, f"{name} counts {dict(sorted(counts.items()))}"))
            if set(r['signal'] for r in rows) != set(SIGNALS): aggregate_errors.append((('',)*4, f"{name} calendar {sorted(set(r['signal'] for r in rows))}"))
    return matched, sorted(errors) + sorted(aggregate_errors)


def summarize(rows, signals=SIGNALS):
    packages, dates = [], []
    for signal in signals:
        subset = [r for r in rows if r['signal'] == signal]
        d = {'signal': signal, 'strict_status':'UNKNOWN', 'strict_reason':'first_publication_unverified', 'orders_source':ORDER_PATH, 'volume_source':VOLUME_PATH}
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


class Stop(Exception):
    pass


def verified_inputs(root, hashes=HASHES):
    # Проверяем байты всех файлов до разбора и используем именно эти байты
    data = {}
    for path in (SOURCES, ORDER_PATH, VOLUME_PATH):
        try:
            content = (root/path).read_bytes()
        except OSError as exc:
            raise Stop(f"input unavailable: {path}: {exc.__class__.__name__}") from exc
        actual = hashlib.sha256(content).hexdigest()
        if actual != hashes[path]:
            raise Stop(f"sha256 mismatch: {path}: expected={hashes[path]} actual={actual}")
        data[path] = content
    try:
        source_rows = [r for r in csv.DictReader(io.StringIO(data[SOURCES].decode('utf-8'), newline='')) if r['chat']=='Terra A']
        expected = {(p,hashes[p]) for p in (ORDER_PATH,VOLUME_PATH)}
        if len(source_rows)!=2 or any(r['revision']!='727361fafa4d591a7cccd5f6d6c50b38ee9994e1' for r in source_rows) or {(r['path'],r['sha256']) for r in source_rows} != expected:
            raise Stop('source inventory mismatch: Terra A')
        def read(path, volume=False):
            return [{k:r[k] for k in (*KEY,'execution','signed_order',*(('lag_volume','lag_status') if volume else ()))} for r in csv.DictReader(io.StringIO(data[path].decode('utf-8'), newline='')) if (not volume or r['year']=='2020') and r['series'] in SERIES]
        return read(ORDER_PATH), read(VOLUME_PATH,True)
    except (UnicodeError, csv.Error, KeyError) as exc:
        raise Stop(f'invalid input format: {exc}') from exc


def stop(out, reason, logs=(), partial=None):
    # Предыдущие результаты сохраняем, но явно помечаем их как устаревшие
    partial_path = out/'partial_inputs.csv'
    state = {'status':'STOP', 'first_difference':reason, 'prior_results':'STALE', 'partial_rows':None, 'partial_status':'STALE' if partial_path.exists() else 'ABSENT'}
    state_path = out/'stop.json'
    def write_state():
        state_path.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2)+'\n', encoding='utf-8')
    write_state()
    message = 'STOP first_difference='+reason
    (out/'stop.log').write_text('\n'.join([message,*logs])+'\n', encoding='utf-8')
    if partial is not None:
        fields = [*KEY,'execution','signed_order','lag_status','lag_volume','strict_status','strict_reason','orders_source','volume_source']
        partial_path.write_text(render_csv(partial,fields),encoding='utf-8')
        state['partial_status'] = 'CURRENT'
        state['partial_rows'] = len(partial)
        write_state()
    print(message)
    return 1


def run(mode, root=ROOT, out=OUT):
    if not __debug__:
        return stop(out, 'optimized Python is prohibited')
    if mode=='check' and (out/'stop.json').exists():
        print('STOP existing stop.json; run --write after resolving the cause')
        return 1
    try:
        orders, volumes = verified_inputs(root)
    except Stop as exc:
        return stop(out, str(exc))
    logs = [f'sha256 {p} {HASHES[p]}' for p in (ORDER_PATH,VOLUME_PATH,SOURCES)]
    for label, rows in [('orders',orders),('volume',volumes)]: logs.append(f'{label} counts='+str(dict(sorted(Counter(r['series'] for r in rows).items()))) + f' total={len(rows)}')
    rows, errors = compare(orders, volumes)
    logs.append(f'matched={len(rows)} errors={len(errors)}')
    if errors:
        return stop(out, errors[0][1], logs, rows)
    fields = [*KEY,'execution','signed_order','lag_status','lag_volume','strict_status','strict_reason','orders_source','volume_source']
    files = {'inputs.csv':render_csv(rows,fields)}
    packages, dates = summarize(rows)
    files['packages.csv'] = render_csv(packages,list(packages[0]))
    files['dates.csv'] = render_csv(dates,list(dates[0]))
    example = next(((d['signal'],s,d[s+'_fraction'],d['union_fraction']) for d in dates for s in SERIES if d[s+'_denominator'] and d['union_denominator'] and d[s+'_numerator']*d['union_denominator'] != d['union_numerator']*d[s+'_denominator']),None)
    logs += [f'packages={len(packages)} dates={len(dates)}', 'first_coverage_difference='+str(example), 'strict=UNKNOWN first_publication_unverified; Q_late=saved_version_late']
    files['coverage.log'] = '\n'.join(logs)+'\n'
    if mode=='write':
        # Состояние STOP снимается только после успешной записи всех таблиц
        (out/'stop.json').write_text(json.dumps({'status':'STOP','first_difference':'write in progress','prior_results':'STALE','partial_status':'STALE' if (out/'partial_inputs.csv').exists() else 'ABSENT'}, sort_keys=True)+'\n', encoding='utf-8')
        for name, content in files.items(): (out/name).write_text(content,encoding='utf-8')
        for name in ('stop.log','partial_inputs.csv','stop.json'): (out/name).unlink(missing_ok=True)
    else:
        for name, content in files.items():
            try:
                actual = (out/name).read_bytes()
            except OSError as exc:
                return stop(out, f'output unavailable: {name}: {exc.__class__.__name__}')
            if actual != content.encode('utf-8'):
                return stop(out, f'output mismatch: {name}')
    print('\n'.join(logs))
    return 0


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--write',action='store_true')
    modes.add_argument('--check',action='store_true')
    args = parser.parse_args()
    return run('write' if args.write else 'check')

if __name__ == '__main__':
    raise SystemExit(main())
