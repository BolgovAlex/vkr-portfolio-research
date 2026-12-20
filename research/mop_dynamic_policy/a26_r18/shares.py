#!/usr/bin/env python3
"""Exact share bounds and withdrawal witnesses for A26, 2020 only."""
import argparse
import csv
import hashlib
import itertools
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
INPUTS = {
    'research/hq_reviews/r17/volume_2019_2020.csv': '5be0ca584a0cbff31e8b4d327580b7685a65ca5194502155cba59bd4d5a5f7f0',
    'research/mop_dynamic_policy/a24_r17/output_2019_2020_bounds.csv': '8d1e0124be72e8434fb0be967f883b1be80374f77f328b5a5af18217ffb05645',
    'research/hq_reviews/r18/signs.csv': '7f1db38108c2c6c3c9c5fa740f0d03f5ce7b2b6bdf75b75a6881b1ac76844cb9',
}

def rows(path):
    with (ROOT / path).open(newline='', encoding='utf-8') as f:
        return list(csv.DictReader(f))

def value(qx, qy, side, t):
    def r(q):
        if side == 'buy' and q <= 0 or side == 'sell' and q >= 0:
            return 0
        return max(0, abs(q) - t)
    return r(qx) - r(qy)

def extrema(qx, qy, side):
    # The only slope changes are at zero and the two saturation points
    points = {0}
    for q in (qx, qy):
        if q:
            points.update(max(0, abs(q) + d) for d in (-1, 0, 1))
    vals = [(value(qx, qy, side, t), t) for t in sorted(points)]
    return min(vals), min(vals, key=lambda x: (-x[0], x[1]))

def ranked(groups):
    return sorted(groups, key=lambda g: (-groups[g], g))

def thresholds(base, improvements, direction):
    s = base
    loss = opposite = None
    for k in range(len(improvements) + 1):
        if loss is None and direction * s <= 0:
            loss = k
        if opposite is None and direction * s < 0:
            opposite = k
        if k < len(improvements):
            s -= direction * improvements[k]
    return loss if loss is not None else 'NEVER', opposite if opposite is not None else 'NEVER'

def self_test():
    # Exhaustive t and subsets, including ties, fixed zero, unknown and multi-key groups
    for qx in range(-3, 4):
        for qy in range(-3, 4):
            for side in ('buy', 'sell', 'both'):
                lo, hi = extrema(qx, qy, side)
                allvals = [value(qx, qy, side, t) for t in range(6)]
                assert lo[0] == min(allvals) and hi[0] == max(allvals)
    for weights in itertools.product(range(3), repeat=4):
        for group_ids in ((0, 1, 2, 3), (0, 0, 1, 2), (0, 0, 0, 0)):
            grouped = defaultdict(int)
            for group, w in zip(group_ids, weights):
                grouped[str(group)] += w
            order = ranked(grouped)
            for k in range(len(order) + 1):
                top = sum(grouped[g] for g in order[:k])
                exhaustive = max(sum(grouped[g] for g in subset) for n in range(k + 1) for subset in itertools.combinations(grouped, n))
                assert top == exhaustive
    assert thresholds(2, [1, 1, 0], 1) == (2, 'NEVER')
    assert thresholds(-2, [1, 1, 1], -1) == (2, 3)
    assert thresholds(1, [], 1) == ('NEVER', 'NEVER')
    assert value(3, 0, 'buy', 0) == 3 and extrema(3, 0, 'buy')[0][0] == 0
    # Joint exhaustive assignments: two known keys share a group, one fixed V=0,
    # one initially unknown key; t=0..4 covers their saturation points
    sample = [(3, 1, 0, 'g1'), (2, 0, 1, 'g1'), (1, 3, 0, 'g2'), (2, 1, None, None)]
    for direction in (1, -1):
        base_parts, gains = [], defaultdict(int)
        for qx, qy, fixed_t, group in sample:
            lo, hi = extrema(qx, qy, 'both')
            adverse = lo[0] if direction == 1 else hi[0]
            base_part = adverse if fixed_t is None else value(qx, qy, 'both', fixed_t)
            base_parts.append(base_part)
            if group is not None:
                gains[group] += direction * (base_part - adverse)
        base = sum(base_parts)
        order = ranked(gains)
        for k in range(len(order)+1):
            predicted = base - direction * sum(gains[g] for g in order[:k])
            actual = []
            for n in range(k+1):
                for subset in itertools.combinations(gains, n):
                    choices = [range(5) if t is None or group in subset else [t] for _, _, t, group in sample]
                    actual.extend(sum(value(qx, qy, 'both', t) for (qx, qy, _, _), t in zip(sample, ts)) for ts in itertools.product(*choices))
            assert predicted == (min(actual) if direction == 1 else max(actual))

def main(check):
    self_test()
    for name, digest in INPUTS.items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
    data = rows(next(iter(INPUTS)))
    bykey = defaultdict(dict)
    metadata = {}
    for row in data:
        if row['year'] != '2020':
            continue
        key = (row['security_id'], row['lag'])
        series = row['series']
        assert series not in bykey[key], (key, series)
        q = int(row['signed_order'])
        assert q != 0
        meta = tuple(row[x] for x in ('signal', 'execution', 'lag_status', 'lag_volume'))
        if key in metadata:
            assert metadata[key] == meta, (key, metadata[key], meta)
        metadata[key] = meta
        status, volume = meta[2:]
        assert (status == 'Q_conditional') == bool(volume), (key, status, volume)
        if volume:
            assert int(volume) >= 0
        bykey[key][series] = q
    signs = rows('research/hq_reviews/r18/signs.csv')
    a24 = rows('research/mop_dynamic_policy/a24_r17/output_2019_2020_bounds.csv')
    assert len(signs) == 12
    signature = ('year','series_x','series_y','support','b','regime','side','metric')
    out = defaultdict(list)
    for index, row in enumerate(signs, 1):
        ident = f'S{index:02d}'
        assert row['year'] == '2020' and row['metric'] == 'volume' and row['regime'] == 'conditional_Q'
        matching = [a for a in a24 if all(a[k] == row[k] for k in signature)]
        assert len(matching) == 1 and matching[0] == row, ident
        x, y = row['series_x'], row['series_y']
        side, support, b = row['side'], row['support'], int(row['b'])
        keys = sorted(key for key, book in bykey.items() if ((x in book or y in book) if support == 'full' else (x in book and y in book)))
        assert len(keys) == int(row['keys'])
        direction = {'positive': 1, 'negative': -1}[row['shared_sign']]
        records = []
        for key in keys:
            book = bykey[key]
            qx, qy = book.get(x, 0), book.get(y, 0)
            signal, execution, status, volume = metadata[key]
            lo, hi = extrema(qx, qy, side)
            fval, ft = lo if direction == 1 else hi
            fv = ft * (10000 // b)
            if volume:
                basev = int(volume)
                base = value(qx, qy, side, b * basev // 10000)
                kind = 'fixed'
            else:
                basev, base, kind = fv, fval, 'free'
            gain = direction * (base - fval)
            assert gain >= 0 and value(qx, qy, side, b * fv // 10000) == fval
            records.append(dict(key=key, qx=qx, qy=qy, signal=signal, execution=execution, status=status, volume=volume, kind=kind, basev=basev, base=base, freev=fv, free=fval, gain=gain, lo=lo[0], hi=hi[0]))
        # Reconstruct both conditional boundaries, not only the adverse one
        lower = upper = 0
        for r in records:
            if r['kind'] == 'fixed':
                lower += r['base']; upper += r['base']
            else:
                lower += r['lo']; upper += r['hi']
        assert (lower, upper) == (int(row['shared_min']), int(row['shared_max'])), (ident, lower, upper)
        base = lower if direction == 1 else upper
        out['shares_signs.csv'].append(dict(id=ident,series_x=x,series_y=y,support=support,b=b,side=side,sign=row['shared_sign'],keys=len(keys),lower=lower,upper=upper))
        for r in records:
            out['shares_witness.csv'].append(dict(id=ident,cusip=r['key'][0],lag=r['key'][1],signal=r['signal'],execution=r['execution'],status=r['status'],observed_Q=r['volume'],qx=r['qx'],qy=r['qy'],base_kind=r['kind'],base_V=r['basev'],base_contribution=r['base'],free_V=r['freev'],free_contribution=r['free'],improvement=r['gain'],key_group='|'.join(r['key']),cusip_group=r['key'][0],lag_group=r['key'][1]))
        for kind in ('key', 'cusip', 'lag'):
            groups = defaultdict(int)
            for r in records:
                if r['kind'] == 'fixed':
                    group = '|'.join(r['key']) if kind == 'key' else r['key'][0 if kind == 'cusip' else 1]
                    groups[group] += r['gain']
            order = ranked(groups)
            gains = [groups[g] for g in order]
            loss, opposite = thresholds(base, gains, direction)
            out['shares_thresholds.csv'].append(dict(id=ident,grouping=kind,groups=len(order),base=base,loss=loss,opposite=opposite))
            edge = base
            for k in range(len(order)+1):
                if k:
                    edge -= direction * groups[order[k-1]]
                out['shares_budgets.csv'].append(dict(id=ident,grouping=kind,budget=k,edge=edge,selected_groups=';'.join(order[:k])))
            for rank, group in enumerate(order, 1):
                out['shares_groups.csv'].append(dict(id=ident,grouping=kind,rank=rank,group=group,improvement=groups[group]))
            if kind == 'key':
                for g in order:
                    edge1 = base - direction * groups[g]
                    out['shares_singles.csv'].append(dict(id=ident,group=g,improvement=groups[g],edge=edge1,loss=int(direction*edge1 <= 0),opposite=int(direction*edge1 < 0)))
    assert len(out['shares_witness.csv']) == sum(int(r['keys']) for r in signs)
    # Ticker-to-CUSIP mapping is absent from the allowed inputs
    out['shares_expd_unknown.csv'].append(dict(ticker='EXPD',lag='2020-03-30',cusip='',mapping='UNKNOWN',reason='Permitted inputs contain no ticker-to-CUSIP mapping'))
    date_rows = [r for r in out['shares_witness.csv'] if r['id'] == 'S01' and r['lag'] == '2020-03-30' and r['base_kind'] == 'fixed']
    assert len(date_rows) == 5
    singles = {r['group']: r for r in out['shares_singles.csv'] if r['id'] == 'S01'}
    base_edge = out['shares_signs.csv'][0]['upper']
    for r in date_rows:
        single = singles[r['key_group']]
        out['shares_date_2020_03_30.csv'].append(dict(id='S01',cusip=r['cusip'],lag=r['lag'],observed_Q=r['observed_Q'],qx=r['qx'],qy=r['qy'],base_V=r['base_V'],base_contribution=r['base_contribution'],free_V=r['free_V'],free_contribution=r['free_contribution'],improvement=r['improvement'],base_edge=base_edge,withdrawn_edge=single['edge'],loss=single['loss'],opposite=single['opposite']))
    for name, rs in out.items():
        import io
        f = io.StringIO(newline='')
        w = csv.DictWriter(f, fieldnames=list(rs[0]), lineterminator='\n')
        w.writeheader(); w.writerows(rs)
        content = f.getvalue()
        p = OUT / name
        if check:
            assert p.read_text(encoding='utf-8') == content, name
        else:
            p.write_bytes(content.encode('utf-8'))
        print(name, len(rs), hashlib.sha256(content.encode()).hexdigest())
    print('self-tests PASS; input SHA-256 PASS; 12 A24 bounds PASS')

if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('--check', action='store_true')
    main(p.parse_args().check)
