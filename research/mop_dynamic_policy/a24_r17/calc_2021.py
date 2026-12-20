#!/usr/bin/env python3
"""R17 A24 2021: целочисленные интервалы для фиксированных заявок.

D_b(V) = r_b(before,V) - r_b(after,V), G(V) = allowed_10(after,V)
- allowed_1(after,V). Никакие пустые объемы не считаются наблюдаемым нулем.
Для a >= c >= 0 D не растет; при a=c первый ноль уже при V=0,
иначе первый ноль достигается при floor(bV/10000) >= a.
Для G максимум c-floor(c/10), первый свидетель V=1000*c,
кроме c>0 кратного 10, когда первый свидетель V=1000*(c-1).
После V=10000*c оба допуска насыщены и G=0.
"""
import argparse
import collections
import csv
import hashlib
import io
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
SOURCE = ROOT / 'research/hq_reviews/r17/volume_2021.csv'
SHA = '05bacfa8f15e132a33797bd64ce7a41f655424e85224d72fb860d5df441aa0f6'


def ceildiv(n, d):
    return (n + d - 1) // d


def reduced(q, b, v):
    return max(0, q - b * v // 10000)


def allowed(q, b, v):
    return min(q, b * v // 10000)


def values(a, c, v):
    return (reduced(a, 1, v) - reduced(c, 1, v),
            reduced(a, 10, v) - reduced(c, 10, v),
            allowed(c, 10, v) - allowed(c, 1, v))


def bounds(a, c, fixed=None):
    if fixed is not None:
        return [(x, fixed, x, fixed) for x in values(a, c, fixed)]
    out = []
    for b in (1, 10):
        vm = 0 if a == c else ceildiv(10000 * a, b)
        out.append((0, vm, a - c, 0))
    vmax = 0 if c == 0 else 1000 * (c - (c % 10 == 0))
    out.append((0, 0, c - c // 10, vmax))
    return out


def test():
    # Полный перебор всех целых V до насыщения для небольших количеств
    for a in range(6):
        for c in range(a + 1):
            expected = bounds(a, c)
            observed = [[None, None, None, None] for _ in range(3)]
            for v in range(10000 * max(a, c) + 1):
                for i, x in enumerate(values(a, c, v)):
                    o = observed[i]
                    if o[0] is None or x < o[0]: o[0], o[1] = x, v
                    if o[2] is None or x > o[2]: o[2], o[3] = x, v
            assert [tuple(x) for x in observed] == expected, (a, c, observed, expected)
    # Полный перебор всех точек изменения и соседей для случая c кратно 10
    for c in range(21):
        for a in range(c, c + 3):
            points = {0, 10000 * a, 10000 * c}
            for b in (1, 10):
                for t in range(a + 1):
                    v = ceildiv(10000 * t, b)
                    points.update(x for x in (v - 1, v, v + 1) if x >= 0)
            vals = [(v, values(a, c, v)) for v in sorted(points)]
            for i, (lo, vl, hi, vh) in enumerate(bounds(a, c)):
                assert min(x[i] for _, x in vals) == lo
                assert max(x[i] for _, x in vals) == hi
                assert values(a, c, vl)[i] == lo and values(a, c, vh)[i] == hi
                assert next(v for v, x in vals if x[i] == lo) == vl
                assert next(v for v, x in vals if x[i] == hi) == vh


def csv_bytes(rows):
    f = io.StringIO(newline='')
    w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
    w.writeheader(); w.writerows(rows)
    return f.getvalue().encode()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    test()
    raw = SOURCE.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SHA, 'STOP: SHA mismatch'
    rows = list(csv.DictReader(io.StringIO(raw.decode())))
    assert len(rows) == 155
    assert collections.Counter(r['scope'] for r in rows) == {'check_Q': 34, 'unresolved_active': 103, 'already_zero': 18}
    assert collections.Counter(r['volume_status'] for r in rows) == {
        'Q_conditional': 34, 'no_nasdaq_row': 20, 'outside_Q_positive': 74,
        'outside_Q_zero': 9, 'not_searched_already_zero': 18}
    assert all(r['volume_status'] in {'no_nasdaq_row', 'outside_Q_positive', 'outside_Q_zero'}
               for r in rows if r['scope'] == 'unresolved_active')
    keys = [(r['security_id'], r['lag']) for r in rows]
    assert len(set(keys)) == len(keys), 'STOP: общий V повторяется, нельзя суммировать независимо'
    output, points, checked, totals = [], [], [], collections.defaultdict(lambda: [0, 0])
    names = ('D_1', 'D_10', 'G_1_to_10')
    for r in rows:
        qb, qa = int(r['quantity_before_5pct']), int(r['quantity_after_5pct'])
        assert qb != 0 and abs(qa) <= abs(qb) and (qa == 0 or qb * qa > 0), 'STOP: знак или величина'
        a, c = abs(qb), abs(qa)
        if r['scope'] == 'check_Q':
            assert r['volume_status'] == 'Q_conditional' and r['lag_volume'] != ''
            conditional = int(r['lag_volume']); assert conditional >= 0
        else:
            assert not r['lag_volume']
            conditional = None
        assert (r['scope'] == 'already_zero') == (r['volume_status'] == 'not_searched_already_zero')
        if r['scope'] == 'already_zero': assert c == 0
        # Обе лестницы проверяются на всем интервале до насыщения a
        # После этого все три показателя постоянны и равны нулю
        changes = {step * k for step in (1000, 10000) for k in range(1, a + 1)}
        probes = {0}
        for v in changes:
            probes.update((v - 1, v, v + 1))
        if conditional is not None:
            probes.update(v for v in (conditional - 1, conditional, conditional + 1) if v >= 0)
        scanned = [(v, values(a, c, v)) for v in sorted(probes)]
        for i, name in enumerate(names):
            lo = min(x[i] for _, x in scanned)
            hi = max(x[i] for _, x in scanned)
            vl = next(v for v, x in scanned if x[i] == lo)
            vh = next(v for v, x in scanned if x[i] == hi)
            assert (lo, vl, hi, vh) == bounds(a, c)[i], (r['security_id'], r['lag'], name)
            if conditional is not None:
                x = values(a, c, conditional)[i]
                assert bounds(a, c, conditional)[i] == (x, conditional, x, conditional)
            checked.append(dict(security_id=r['security_id'], lag=r['lag'], scope=r['scope'],
                                metric=name, floor_events_1000=a, floor_events_10000=a,
                                distinct_changes=len(changes), checked_volumes=len(probes),
                                conditional_V_checked=conditional if conditional is not None else '',
                                minimum=lo, V_min_first=vl, maximum=hi, V_max_first=vh,
                                result='PASS'))
        base = {k: r[k] for k in ('signal', 'security_id', 'prior_symbol', 'lag', 'execution', 'scope', 'volume_status', 'quantity_before_5pct', 'quantity_after_5pct', 'lag_volume')}
        for mode, fixed in (('conditional_Q', conditional), ('all_free', None)):
            for name, (lo, vl, hi, vh) in zip(names, bounds(a, c, fixed)):
                assert values(a, c, vl)[names.index(name)] == lo
                assert values(a, c, vh)[names.index(name)] == hi
                output.append(dict(base, mode=mode, metric=name, minimum=lo, V_min=vl, maximum=hi, V_max=vh, V_kind='conditional_observed' if fixed is not None else 'scenario'))
                for group in (r['scope'], 'ALL'):
                    totals[(mode, group, name)][0] += lo
                    totals[(mode, group, name)][1] += hi
        # Порог насыщения и два соседа для каждой величины и каждого b
        for b in (1, 10):
            for label, q in (('before', a), ('after', c)):
                threshold = ceildiv(10000 * q, b)
                for offset in (-1, 0, 1):
                    v = threshold + offset
                    if v < 0: continue
                    d1, d10, gain = values(a, c, v)
                    points.append(dict(security_id=r['security_id'], lag=r['lag'], scope=r['scope'], b=b, threshold_for=label, threshold=threshold, offset=offset, V=v, D_1=d1, D_10=d10, G_1_to_10=gain))
        peak = bounds(a, c)[2][3]
        for offset in (-1, 0, 1):
            v = peak + offset
            if v < 0: continue
            d1, d10, gain = values(a, c, v)
            points.append(dict(security_id=r['security_id'], lag=r['lag'], scope=r['scope'], b='1_to_10', threshold_for='gain_peak_first', threshold=peak, offset=offset, V=v, D_1=d1, D_10=d10, G_1_to_10=gain))
    summary = [dict(mode=m, scope=s, metric=n, minimum=v[0], maximum=v[1]) for (m, s, n), v in sorted(totals.items())]
    log = ('input_sha256=' + SHA + '\nrows=155\nunique_CUSIP_lag=155\ncheck_Q=34\nunresolved_active=103\nalready_zero=18\n'
           'D_b=reduced_before-reduced_after\nG=allowed_after_b10-allowed_after_b1\n'
           'synthetic_exhaustive=PASS\n'
           'characteristic_points_only=2259\n'
           'real_floor_events_1000=' + str(sum(int(x['floor_events_1000']) for x in checked[::3])) + '\n'
           'real_floor_events_10000=' + str(sum(int(x['floor_events_10000']) for x in checked[::3])) + '\n'
           'real_distinct_change_volumes=' + str(sum(int(x['distinct_changes']) for x in checked[::3])) + '\n'
           'real_checked_volumes_including_neighbors=' + str(sum(int(x['checked_volumes']) for x in checked[::3])) + '\n'
           'real_fixed_volumes_checked=' + str(sum(bool(x['conditional_V_checked'] != '') for x in checked[::3])) + '\n'
           'real_all_changes_neighbors_and_first_witnesses=PASS\nengine_calls=0\n').encode()
    outputs = {'output_2021_rows.csv': csv_bytes(output), 'output_2021_summary.csv': csv_bytes(summary), 'output_2021_thresholds.csv': csv_bytes(points), 'output_2021_validation.csv': csv_bytes(checked), 'log_2021.txt': log}
    for name, data in outputs.items():
        p = HERE / name
        if args.check:
            assert p.read_bytes() == data, f'STOP: отличается {name}'
        else: p.write_bytes(data)
    print('PASS --check' if args.check else 'PASS saved', len(output), 'row bounds,', len(points), 'threshold points')
    for r in summary:
        if r['scope'] == 'ALL': print(r)


if __name__ == '__main__':
    main()
