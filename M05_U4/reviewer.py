"""Independent exact check of M05-U4. Run python -B M05_U4/reviewer.py.

Only passive inputs are read. The candidate is reconstructed before result.json
is parsed. No solver, previous reviewer, trading code or HQ control is imported.
"""
import csv
import gzip
import json
import subprocess
from copy import deepcopy
from fractions import Fraction as F
from hashlib import sha1, sha256
from itertools import combinations, product
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MANIFEST = 'fa0528e64eb262e07bd3e87d66882642425f5762fed1ce53881041d734d36313'
PROTOCOL = '68294b5ef458f28997905085e7edcf2a19819a94bcf4d7510a8e81e36c56b84b'
MIRRORS = {'f434111': 'base', '71870ae': 't1', '77dbd56': 'ctrl', 'f0a92a1': 'hq',
           'd15aa13': 'ctrl12', 'bbfc72b': 'hq12'}
BASE = 'research/algorithm_growth/annual_joint_caps/'
T1 = 'research/algorithm_growth/m05_t1_r10/evidence/'
A, B, C = '2017-03-31', '2018-04-30', '2020-12-31'
K, M = 'kelly', 'markowitz'
MASKS = {'series': ('base', 'pair_12', 'pair_34'),
         'separated': ('base', 'pair_13', 'pair_24')}
TAIL, ERR = F(1, 100), F(1, 100)
D = F('2303.957476')


def verified():
    manifest = (HERE / 'inputs.json').read_bytes()
    assert sha256(manifest).hexdigest() == MANIFEST
    assert sha256((HERE / 'PROTOCOL.md').read_bytes()).hexdigest() == PROTOCOL
    checked = {}
    for item in json.loads(manifest):
        rev, name = item['revision'], item['path']
        folder = MIRRORS.get(rev[:7])
        file = ROOT.parent / folder / name if folder else ROOT / name
        if not file.exists():
            file = ROOT / name
        if file.exists() and (not folder or file != ROOT / name or
                              sha256(file.read_bytes()).hexdigest() == item['sha256']):
            raw = file.read_bytes()
        else:
            raw = subprocess.check_output(['git', 'show', rev + ':' + name], cwd=ROOT)
        assert sha256(raw).hexdigest() == item['sha256'], (rev, name)
        assert sha1(f'blob {len(raw)}\0'.encode() + raw).hexdigest() == item['blob']
        assert (rev, name) not in checked
        checked[rev, name] = raw
    assert len(checked) == 42
    print('PASS protocol + manifest + 42 (revision, path, SHA256, blob)')

    def read(name):
        data, = [v for (_, n), v in checked.items() if n == name]
        return data
    return read


class Atom(NamedTuple):
    h: str
    x: F
    slope: F
    w0: F
    w1: F

    def mass(self, q):
        return self.w0 * (1-q) + self.w1 * q

    def loss(self, delta, rights):
        return self.x + delta * self.slope + rights.get(self.h, 0)


def source():
    read = verified()
    rows = list(csv.DictReader(read('M05_U2/classification.csv').decode().splitlines()))
    cross = {r['key']: r for r in rows}
    assert len(rows) == len(cross) == 90
    windows = json.loads(gzip.decompress(read(BASE + 'transfer/paths.json.gz')))
    windows[C] = json.loads(gzip.decompress(read(BASE + 'paths.json.gz')))
    assert set(windows) == {A, B, C}
    data, identity = {}, {}
    for day, modes in windows.items():
        for mode in modes:
            i = mode['mode']
            w = F(mode['market']['weight'])
            assert w == F((1, 4, 4)[i], 9) and min(mode['scheduled_exec']) == day
            for method in (K, M):
                books = mode['results'][f'conservative/{method}/20']
                for mask, book in books.items():
                    r = cross[f'{day}/{i}/{method}/{mask}']
                    assert book['complete'] and book['marks'] == 253
                    h = book['trace_sha256']
                    L, E = F(book['loss_usd']), F(book['retained_equity_usd'])
                    assert L == 100000-F(book['nav_usd']) == F(r['L']) == 100000-F(r['nav'])
                    assert E == F(r['E']) and h == r['trace_sha256']
                    assert identity.setdefault(h, (method, L, E)) == (method, L, E)
                    p0, p1 = (w, 0) if mask == 'base' else (0, w/2)
                    data[day, i, method, mask] = Atom(h, L+E/5, 4*E/5, p0, p1)
    assert len(data) == 90 and len(identity) == 85
    evidence = json.loads(read(T1 + 'results.json'))
    receipt = read(T1 + 'independent-review.json')
    assert evidence['independent_review_sha256'] == sha256(receipt).hexdigest()
    audit = json.loads(receipt)
    assert evidence['status'] == audit['status'] == 'VERIFIED'
    fixed = set()
    for entry in evidence['results']:
        method, mask = entry['book'].split('-')
        check = audit['books'][entry['book']]
        row = data[evidence['period'][0], evidence['mode'], method, mask]
        assert row.h == entry['trace_sha256'] == check['trace_sha256']
        assert entry['witness_sha256'] == check['witness_sha256']
        assert F(entry['dividend_receivables_usd']) == F(check['rights']) == 0
        assert entry['open_claims'] == check['claims_open'] == 0
        fixed.add(row.h)
    assert len(fixed) == 3
    assert min(10000-r.loss(ERR, {}) for r in data.values() if r.h not in fixed) == D
    free = {h for h, (m, _, _) in identity.items() if m == M} - fixed
    assert len(free) == 39 and len({h for h, (m, _, _) in identity.items() if m == K}) == 45
    laws = {(day, family): tuple(tuple(data[day, i, m, mask]
                                      for i in range(3) for mask in masks)
                                for m in (K, M))
            for day in (A, B, C) for family, masks in MASKS.items()}
    print('PASS paths + U2 + T1: 90 keys, 85 hashes, 3 fixed, 39 free Markowitz')
    return data, laws, free, fixed


def samples(cuts):
    points = sorted(cuts)
    return points + [(a+b)/2 for a, b in zip(points, points[1:])]


def q_grid(laws):
    # Every possible tail is a subset. Its mass is affine on [0,1].
    cuts = {F(0), F(1)}
    for law in laws.values():
        for rows in law:
            totals = {(F(0), F(0))}
            for r in rows:
                totals |= {(x+r.w0, y+r.w1) for x, y in totals}
            assert sum(r.w0 for r in rows) == sum(r.w1 for r in rows) == 1
            for x, y in totals:
                if x != y:
                    root = (TAIL-x)/(y-x)
                    if 0 < root < 1:
                        cuts.add(root)
    assert len(cuts) == 21
    print('q endpoints and roots:', *sorted(cuts))
    return samples(cuts)


def delta_grid(law, *vectors):
    # Include within-method and cross-method ties. Coincident lines stay tied.
    lines = {(r.x+v.get(r.h, 0), r.slope) for v in vectors for rows in law for r in rows}
    cuts = {-ERR, F(0), ERR}
    for (x, a), (y, b) in combinations(sorted(lines), 2):
        if a != b:
            root = (y-x)/(a-b)
            if -ERR < root < ERR:
                cuts.add(root)
    return samples(cuts)


def quantile(rows, q, d, v):
    # Direct lower CDF with all nine keys and a common delta, including ties.
    weights = {}
    for r in rows:
        x = r.loss(d, v)
        weights[x] = weights.get(x, 0) + r.mass(q)
    cdf = 0
    for x in sorted(weights):
        cdf += weights[x]
        if cdf >= 1-TAIL:
            return x
    raise AssertionError('mass')


def direct(law, q, d, v):
    k, m = (quantile(rows, q, d, v) for rows in law)
    ge = sum(r.mass(q) for r in law[1] if r.loss(d, v) >= k)
    gt = sum(r.mass(q) for r in law[1] if r.loss(d, v) > k)
    assert (m >= k) == (ge > TAIL) and (m > k) == (gt > TAIL)
    return k, m, ge, gt


def reaches(vector, corner):
    return all(vector.get(h, 0) >= value for h, value in corner.items())


def derive(laws, qs, free):
    # For one test point the tail is a staircase in each digest. Search its
    # Cartesian grid, including vectors activating several otherwise light rows.
    # This first stage supplies necessary exclusions only. Coverage is proved
    # separately below. It does not rely on sampling delta being sufficient.
    frontier = []
    for case, law in laws.items():
        count = 0
        for q, d in product(qs, delta_grid(law, {}, dict.fromkeys(free, D))):
            count += 1
            k = quantile(law[0], q, d, {})
            steps, contributions = {}, []
            for r in law[1]:
                gap, weight = k-r.loss(d, {}), r.mass(q)
                if weight and gap <= (D if r.h in free else 0):
                    contributions.append((r.h, gap, weight))
                    if gap > 0:
                        steps.setdefault(r.h, {F(0)}).add(gap)
            for values in product(*(sorted(s) for s in steps.values())):
                v = {h: x for h, x in zip(steps, values) if x}
                if sum(w for h, gap, w in contributions if v.get(h, 0) >= gap) <= TAIL:
                    continue
                if any(reaches(v, a) for a, *_ in frontier):
                    continue
                frontier = [entry for entry in frontier if not reaches(entry[0], v)]
                frontier.append((v, case, q, d))
        print(*case, 'candidate tests', count)
    for v, case, q, d in frontier:
        assert v and all(0 < x <= D for x in v.values())
        k, m, ge, gt = direct(laws[case], q, d, v)
        assert k == m and gt <= TAIL < ge
        assert sum(reaches(v, a) for a, *_ in frontier) == 1
        for h in v:
            # One coordinate just below its threshold must repair this corner.
            lower = {**v, h: v[h]-min(v[h], F(1, 10**6))}
            assert not any(reaches(lower, a) for a, *_ in frontier)
            assert direct(laws[case], q, d, lower)[1] < k
    return [v for v, *_ in frontier]


def branches(corners, free):
    # Complement of a union of closed upper orthants. Choose one strict
    # inequality per clause. Repeated choices use the tighter bound.
    for selected in product(*(v.items() for v in corners)):
        caps, opened = dict.fromkeys(free, D), set()
        for h, value in selected:
            caps[h] = min(caps[h], value)
            opened.add(h)
        yield caps, opened


def bound(law, q, d, caps, opened):
    # R_h < cap_h can reach K only if the limiting loss is strictly above K.
    # With finite rows we can approach every open end simultaneously.
    k = quantile(law[0], q, d, {})
    total = 0
    for r in law[1]:
        x = r.loss(d, caps)
        if x > k or (x == k and r.h not in opened):
            total += r.mass(q)
    return total


def certify(laws, qs, free, corners):
    # At every node and between nodes K is an identified affine line. On each
    # open cell all comparisons to K are constant and every subset mass stays
    # on one side of 1%. Test equality separately on all boundaries.
    boxes = list(branches(corners, free))
    for j, (caps, opened) in enumerate(boxes, 1):
        count, tight, equality = 0, 0, 0
        for case, law in laws.items():
            ds = delta_grid(law, caps)
            for q, d in product(qs, ds):
                p = bound(law, q, d, caps, opened)
                assert p <= TAIL, (case, q, d, j, p)
                k, m, ge, _ = direct(law, q, d, caps)
                assert p <= ge and m <= k
                count += 1
                tight += p == TAIL
                equality += k == m
        assert equality and tight
        print('PASS open branch', j, 'tests', count, '1% tails', tight, 'closure ties', equality)
    # Each literal is individually needed. Closing all ends of one forbidden
    # vector gives equality, opening any single positive end restores safety.
    for v in corners:
        for h in v:
            for law in laws.values():
                if not any(r.h == h for r in law[1]):
                    continue
                for q, d in product(qs, delta_grid(law, v)):
                    assert bound(law, q, d, v, {h}) <= TAIL
    print('PASS direct equality, irredundancy and open ends:', len(corners), 'clauses')


def minimum_zeros(corners, free):
    # Every omitted digest is at D. Digests outside the supports cannot help.
    active = sorted(set().union(*corners))
    for n in range(len(active)+1):
        feasible = []
        for zeros in combinations(active, n):
            remaining = dict.fromkeys(free-set(zeros), D)
            if not any(reaches(remaining, v) for v in corners):
                feasible.append(set(zeros))
        if feasible:
            print('PASS minimum new zero confirmations', n, 'optimal sets', len(feasible))
            return feasible
    raise AssertionError('no hitting set')


def fixtures(data, laws, qs):
    law = laws[B, 'series']
    m12, m34 = (data[B, 0, M, 'pair_'+m] for m in ('12', '34'))
    q = F(27, 200)
    assert m12.mass(q) == m34.mass(q) == F(3, 400) < TAIL < m12.mass(q)+m34.mass(q)
    joint = {m12.h: D, m34.h: F('1247.653980')}
    tie = {m12.h: F('2256.036189'), m34.h: F('543.278966')}
    for v, expected in (({m12.h: D}, '543.278966'),
                        ({m34.h: joint[m34.h]}, '1577.785732'),
                        (joint, '-47.921287'), (tie, '0')):
        k, m, ge, gt = direct(law, q, -ERR, v)
        assert k-m == F(expected)
        print('B series q=27/200', 'difference', k-m, 'P(>=K)', ge, 'P(>K)', gt)
    k, m, ge, gt = direct(law, F(9, 100), -ERR, tie)
    assert ge == TAIL and gt == 0 and k > m
    assert m12.mass(0) == data[B, 0, M, 'base'].mass(1) == 0

    # Synthetic fixed rights above D. For q=1 an active K/K crossing at 0
    # creates a strictly negative interior value despite positive endpoints.
    law = laws[A, 'separated']
    v = {}
    for mode, method, level in [(1, K, 7000), (2, K, 7000), (1, M, 7000+F(1, 20))]:
        r = data[A, mode, method, 'pair_24']
        v[r.h] = level-r.x
    assert min(v.values()) > D
    differences = {}
    for d in delta_grid(law, v):
        k, m, _, _ = direct(law, F(1), d, v)
        differences[d] = k-m
    assert [differences[t] for t in (-ERR, 0, ERR)] == [F(88, 3125), -F(1, 20), F(28279, 12500)]
    roots = sorted(d for d, z in differences.items() if not z)
    assert len(roots) == 2 and roots[0] < 0 < roots[1]
    print('PASS A fixed K and M > D, both roots', *roots, 'minimum', min(differences.values()))

    # Coupled example. Translating all Kelly atoms by t translates K by t.
    # M moves by at most t. Test the endpoint, the origin and a midpoint.
    for family in MASKS:
        law = laws[C, family]
        h = data[C, 0, M, 'base'].h
        assert h == data[C, 0, M, MASKS[family][2]].h
        # The same large fixed payment moves two keys, each with its own mass.
        for q in (F(91, 100), F(1)):
            k, m, ge, gt = direct(law, q, F(0), {h: F(5000)})
            assert m > k and ge == gt == (1-q)/9 + q/18
        for t in [F(0), F('446.996913')/2, F('446.996913')]:
            v = dict.fromkeys((r.h for r in law[0]), t)
            v[data[C, 0, M, 'pair_12'].h] = t
            for q, d in product(qs, delta_grid(law, {}, v)):
                k0, m0, _, _ = direct(law, q, d, {})
                k, m, _, _ = direct(law, q, d, v)
                assert k0-m0 > 0 and k == k0+t and m0 <= m <= m0+t
    print('PASS C dependent rights, both families, repeated hashes')


def systems(weights):
    # Count by total weight and lightest member, retaining multiplicities.
    # A heavy subset is inclusion-minimal iff deleting its lightest key
    # already leaves weight <= TAIL. Zero-mass keys cannot participate.
    counts = {(F(0), F(1)): 1}
    for w in weights:
        if w:
            for (p, least), n in list(counts.items()):
                key = (p+w, min(least, w))
                counts[key] = counts.get(key, 0) + n
    return sum(n for (p, least), n in counts.items() if p-least <= TAIL < p)


def coverage(laws, qs, free):
    answer = []
    caps = dict.fromkeys(free, D)
    for (day, family), law in laws.items():
        # On these inputs even the full K order is stable. Also all M rows
        # ever able to reach K at D can do so at once (checked, not assumed).
        for r, s in combinations(law[0], 2):
            assert (r.loss(-ERR, {})-s.loss(-ERR, {})) * (r.loss(ERR, {})-s.loss(ERR, {})) >= 0
        ds = delta_grid(law, caps)
        total = possible = 0
        for q in qs:
            groups = []
            for d in ds:
                k = quantile(law[0], q, d, {})
                groups.append({i for i, r in enumerate(law[1]) if r.loss(d, caps) >= k})
            active = set().union(*groups)
            assert active in groups
            slope = (quantile(law[0], q, ERR, {})-quantile(law[0], q, -ERR, {}))/(2*ERR)
            assert all(law[1][i].slope < slope for i in active if law[1][i].mass(q))
            total += systems(r.mass(q) for r in law[1])
            possible += systems(law[1][i].mass(q) for i in sorted(active))
        answer.append(dict(day=day, family=family, feasible=possible, systems=total,
                           mixed=0, segments=len(qs), q=len(qs)))
    return answer


def check_report(report, data, laws, free, fixed, corners, zeros, stats):
    def amounts(mapping):
        return {key: F(value) for key, value in mapping.items()}

    assert F(report['D']) == D and report['mixed'] == []
    assert amounts(report['fixed']) == dict.fromkeys(fixed, 0)
    keys = {h: [] for h in free}
    for (day, mode, method, mask), r in data.items():
        if r.h in free:
            keys[r.h].append(f'{day}/{mode}/{method}/{mask}')
    assert report['keys'] == {h: sorted(names) for h, names in keys.items()}
    assert report['coverage'] == stats
    assert report['minimum'] == dict(relevant=len(set().union(*corners)), size=len(zeros[0]),
                                     sets=sorted(sorted(s) for s in zeros))
    unmatched = list(corners)
    for entry in report['clauses']:
        v = amounts(entry['limits'])
        assert v in unmatched
        unmatched.remove(v)
        w = entry['witness']
        assert amounts(w['rights']) == v
        day, family = w['day'], w['family']
        q, d = F(w['q']), F(w['delta'])
        assert 0 <= q <= 1 and -ERR <= d <= ERR
        k, m, ge, gt = direct(laws[day, family], q, d, v)
        assert k == m and gt <= TAIL < ge
        assert (k, m, ge, gt, k-m) == tuple(F(w[name]) for name in
                                           ('K', 'M', 'p_ge', 'p_gt', 'difference'))
        names = []
        for i, mask in product(range(3), MASKS[family]):
            r = data[day, i, M, mask]
            if r.mass(q) and r.loss(d, v) >= k:
                names.append(f'{day}/{i}/{M}/{mask}')
        assert sorted(w['at_or_above']) == sorted(names)
    assert not unmatched


def review(data, laws, free, fixed, corners, zeros, qs):
    stats = coverage(laws, qs, free)
    raw = (HERE / 'result.json').read_bytes()
    print('result.json SHA256', sha256(raw).hexdigest())
    report = json.loads(raw)

    def verify(doc):
        check_report(doc, data, laws, free, fixed, corners, zeros, stats)

    verify(report)
    print('PASS all thresholds, coverage, minimum, keys, witnesses, CDF and both tail masses')
    # Change independent copies in RAM only. Do not rely on a file checksum
    # to reject these changes.
    for field in ('limit', 'or', 'tail', 'cdf', 'hash', 'fixed', 'minimum', 'count'):
        doc = deepcopy(report)
        clause, = [e for e in doc['clauses'] if len(e['limits']) > 1]
        if field == 'limit':
            h = next(iter(clause['limits']))
            clause['limits'][h] = str(F(clause['limits'][h]) + F(1, 10**6))
        elif field == 'or':
            doc['clauses'].remove(clause)
        elif field == 'tail':
            clause['witness']['p_ge'] = '1/100'
        elif field == 'cdf':
            clause['witness']['K'] = clause['witness']['M'] = '0'
        elif field == 'hash':
            next(names for names in doc['keys'].values() if len(names) > 1).pop()
        elif field == 'fixed':
            doc['fixed'][next(iter(doc['fixed']))] = '1'
        elif field == 'minimum':
            doc['minimum']['size'] -= 1
        else:
            doc['coverage'][0]['feasible'] += 1
        try:
            verify(doc)
        except AssertionError:
            continue
        raise AssertionError('mutation accepted: ' + field)
    print('PASS 8 rejected in-memory mutations')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run without -O')
    data, laws, free, fixed = source()
    qs = q_grid(laws)
    corners = derive(laws, qs, free)
    for v in corners:
        print(' | '.join(f'{h[:8]} < {x}' for h, x in v.items()))
    certify(laws, qs, free, corners)
    zeros = minimum_zeros(corners, free)
    fixtures(data, laws, qs)
    review(data, laws, free, fixed, corners, zeros, qs)
