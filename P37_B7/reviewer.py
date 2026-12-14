"""Независимый повтор B7. Только синтетика, только стандартная библиотека."""

import json
import subprocess
import sys
from collections import Counter
from fractions import Fraction as Q
from hashlib import sha1, sha256
from itertools import combinations, product
from math import comb, fsum, inf, ldexp, nextafter
from pathlib import Path


ROOT = Path(__file__).resolve().parent
MANIFEST = "edfdd77308675da63ad063ec9bff8a5ef3d4dd0040f2233ab1761a8438a7e195"
BINARY = Q(1e-9)
MONEY = Q(1, 10**9)
THRESHOLDS = (1e-9, BINARY, MONEY)
FEE_FACTOR = Q(10003, 10000)


def provenance():
    data = (ROOT / "inputs.json").read_bytes()
    assert sha256(data).hexdigest() == MANIFEST
    records = json.loads(data)
    for field in ("path", "local"):
        assert len(records) == len({row[field] for row in records}) == 12
    for row in records:
        try:
            raw = (ROOT.parent / row["local"]).read_bytes()
        except FileNotFoundError:
            spec = row["revision"] + ":" + row["path"]
            raw = subprocess.check_output(["git", "show", spec], cwd=ROOT.parent)
        assert sha256(raw).hexdigest() == row["sha256"], row["path"]
        assert sha1(b"blob %d\0" % len(raw) + raw).hexdigest() == row["blob"], row["path"]
    print("python", sys.version.split()[0], "inputs", len(records), MANIFEST)
    print("epsilon", float(BINARY).hex(), BINARY, MONEY, "difference", BINARY - MONEY)


def scores(lots, control, net):
    """Маска 0 ничего не удаляет. Остальные маски пронумерованы с 1."""
    delta = [a - b for a, b in zip(lots, control, strict=True)]
    q = [n * Q(x) for n, x in zip(delta, net, strict=True)]
    # Все денежные суммы считаем заново после физического удаления слагаемого.
    masks = [sum(q)] + [sum(q[:i] + q[i + 1:]) for i in range(len(q))]
    worst = min(masks)
    exact = tuple(i for i, val in enumerate(masks) if val == worst)
    r = [n * x for n, x in zip(delta, net, strict=True)]
    top = max([0.] + r)
    machine = tuple(i for i, v in enumerate([0.] + r) if v == top)
    # Машинная диагностика повторяет порядок операций. Повторное суммирование
    # с удалением могло бы изменить сам балл у строгого порога.
    return (fsum(r) - top, worst, worst), (machine, exact, exact)


def choose(values, e):
    """Строки отсортированы по возрастанию ключа, None значит возврат."""
    peak = max(values, default=e)
    return next((i for i, d in enumerate(values) if d > e and peak - d <= e), None)


def small():
    ref = (0, 0, 1, 1)
    cases = (
        (1., nextafter(1e-9, 0), 1, (0, 1, 1)),
        (32., nextafter(1e-9, 1), 1, (1, 0, 0)),
        (1., 1e-9, 1, (0, 1, 0)),
        (1., nextafter(1/3, 1), 3, (0, 0, 0)),
    )
    for x, y, b, flags in cases:
        marks = (100, 100, 100 * (b + 1), 100)
        limits = [p * Q(105, 10000) for p in marks]
        target = sum(marks[2:])
        tol = target // 50
        buckets = {}
        for q in product(range(2), range(b + 1), range(2), range(2)):
            value = [p * n for p, n in zip(marks, q)]
            total = sum(value)
            if not target - tol <= total <= target:
                continue
            if abs(sum(value[:3]) - marks[2]) > tol or abs(value[3] - marks[3]) > tol:
                continue
            reserve = sum(n * p for n, p in zip(q, limits)) * FEE_FACTOR
            if reserve <= 100:
                buckets.setdefault((total, reserve), []).append(q)
        assert len(buckets) == 1
        ((total, reserve), vecs), = buckets.items()
        assert vecs == [ref, (1, b, 0, 1)]
        m = min(vecs, key=lambda q: (sum(abs(n - s) * p for n, s, p in zip(q, ref, marks)), q))

        def risk(q):
            return (q[2] * marks[2] / total) ** 2

        eligible = [q for q in vecs if q != m and risk(q) < risk(m) - 1e-15]
        assert m == ref and eligible == [vecs[1]]
        values, ties = scores(eligible[0], m, (x, y, 0., 0.))
        assert ties == (((1, 2), (2,), (2,)) if b == 3 else ((1,),) * 3)
        decisions = tuple((ref, 1) if choose([v], e) is None else (eligible[0], 0)
                          for v, e in zip(values, THRESHOLDS))
        assert tuple(a for _, a in decisions) == flags
        print("small", x, y.hex(), "cents", total, "reserve", reserve, "M", m,
              "scores", *values, "ties", ties, "answers", decisions)
    for v, expected in (((-1., 0., 0., -1.), (0, 2, 3)),
                        ((-1., -1., -1., -1.), (0,)),
                        ((0., 0., 0., 0.), (0, 1, 2, 3, 4))):
        assert scores((1,) * 4, (0,) * 4, v)[1] == (expected,) * 3


def large():
    names = tuple(f"i{i:02}" for i in range(24))
    half = (1,) * 6 + (0,) * 6
    s = half + half
    total = sum(s) * 100
    tolerance = total // 50
    # ±24 цента при шаге 100 оставляют ровно шесть лотов в каждой группе.
    assert tolerance == 24 and sum(half) * 100 == 600
    reserve = sum(s) * Q(101, 100) * FEE_FACTOR
    assert reserve == Q("12.123636")
    groups = []
    for zeros in combinations(range(12), 6):
        group = tuple(int(i not in zeros) for i in range(12))
        encoded = ",".join(map(str, group)).encode()
        bits = sum(bit << i for i, bit in enumerate(group[6:]))
        groups.append((group, encoded, bits))
    assert len(groups) == comb(12, 6) == 924 and groups == sorted(groups)
    assert groups[-1][0] == half
    # Номинал и резерв постоянны. Только S имеет нулевое расстояние до S.
    # Число старых имен r дает дисперсию r / 144 по diag(S).
    stages = []
    for k in range(13):
        r = 12 - k
        passes = sum([(1/12)**2] * r) < sum([(1/12)**2] * 12) - 1e-15
        assert passes == (Q(r, 144) < Q(12, 144) - Q(1, 10**15)) == bool(k)
        stages.append(b"variance_pass" if passes else b"matched_control")

    def compact(row):
        return json.dumps(row, separators=(",", ":")).encode()

    prefix = b'[' + str(total).encode() + b',"12.123636",['
    suffix = b'],true,' + compact(s) + b',"'
    line = compact(["j2-candidates-v1", names]) + b'\n'
    digest, size = sha256(line), len(line)
    counts, first = Counter(), {}
    for q1, row1, left in groups:
        for q2, row2, right in groups:
            key = left + (right << 6)
            stage = stages[key.bit_count()]
            line = prefix + row1 + b',' + row2 + suffix + stage + b'"]\n'
            digest.update(line)
            size += len(line)
            counts[key] += 1
            if key not in first:
                first[key] = q1 + q2
    assert len(counts) == 4096 and first[0] == s
    # При заданных новых именах варианты различаются только тем, какие
    # из шести прежних имен выбыли. Их вклады равны нулю во всех трех ролях.
    for key in range(4096):
        assert counts[key] == comb(6, (key % 64).bit_count()) * comb(6, (key >> 6).bit_count())
    assert counts.total() == comb(12, 6)**2 == 853776 and counts[0] == 1
    assert size == 119528809
    assert digest.hexdigest() == "ba19d93ce16ab774764707983beb07f4092c9f264081e770d691916196dc9799"
    print("large", "rows", counts.total(), "cash_rejected", 0, "matched_control", counts[0],
          "variance_rejected", 0, "variance_pass", counts.total() - counts[0],
          "cents", total, "reserve", reserve, "M", s, "bytes", size, "sha256", digest.hexdigest())

    # Все элементы одной группы с одинаковым key имеют те же 25 сумм.
    # Сохранен первый в лексикографическом порядке, так как остальные
    # при любом из трех сравнений не могут выиграть у него.
    choices = [(q, counts[key]) for key, q in first.items() if key != 0]
    assert choices == sorted(choices) and len(choices) == 4095
    new_ids = tuple(i+1 for i, v in enumerate(s) if not v)
    hybrid = (51/101) * (1/8) / (102/101)
    assert hybrid == 1/16
    for role, step in (("F", 1/8), ("H", hybrid), ("J", 3/32)):
        net = tuple(step if not old else 0. for old in s)
        tables = [[], [], []]
        for q, _ in choices:
            vals, tied = scores(q, s, net)
            active = tuple(i for i in new_ids if q[i-1])
            assert tied == (active,) * 3 and vals[0] == vals[1] == vals[2]
            for column, value in zip(tables, vals):
                column.append(value)
        for label, e, column in zip(("machine", "binary", "money"), THRESHOLDS, tables):
            w = choose(column, e)
            assert w == 0
            positive = sum(n for (_, n), d in zip(choices, column) if d > e)
            in_band = sum(n for (_, n), d in zip(choices, column) if d > e and column[w] - d <= e)
            assert positive == 853775 - 2 * 6 * 6 == 853703
            assert in_band == 1 and choices[w][0] == tuple(1-v for v in s)
            assert column[w] == 11 * Q(step) and max(column[1:]) == 10 * Q(step)
            print(role, label, "positive", positive, "in_band", in_band, "winner", choices[w][0],
                  "fallback", int(w is None), "score", column[w], "ties", new_ids,
                  "cancel", names[new_ids[0]-1])


def subtraction():
    # Начиная с наименьших положительных поднормальных, включая
    # обе стороны границы нормальных чисел и наибольшее конечное число.
    xs = {sys.float_info.max, 1e-9, 1., 1.5, 3.}
    for power in (-1074, -1073, -1072, -1052, -1023, -1022, -1021, -64, -1, 0, 1, 512, 1023):
        z = ldexp(1., power)
        xs.update((nextafter(z, 0.), z, nextafter(z, inf)))
    xs.discard(0.)
    exact = {x: Q(x) for x in xs}
    counts = [0, 0]
    for g in xs:
        for d in xs:
            if d > g:
                continue
            diff = exact[g] - exact[d]
            near = diff <= exact[d]
            if near:
                assert g - d == diff
            else:
                assert g - d >= d
            for e in xs:
                if d > e:
                    assert (g - d <= e) == (diff <= exact[e])
                    counts[near] += 1
    e = nextafter(1.5, 0.)
    assert 3. - 1.5 > e and 3. <= 1.5 + e
    print("band", "far", counts[0], "near", counts[1])


def cube():
    # Все координаты кратны 4. На лучах с приращениями -1, 0, 1
    # пороги допуска и границы полосы достигаются на четных радиусах.
    # В каждом открытом промежутке между ними есть целочисленная точка.
    e = 8
    counts = Counter()
    for n in range(5):
        grid = (-8, 4, 8, 12, 16, 20, 28) if n < 4 else (4, 8, 12, 16)
        for v in product(grid, repeat=n):
            w = choose(v, e)
            counts["lists"] += 1
            g = max(v, default=0)

            def hypothesis(t):
                if w is None:
                    return bool(v) and g + t > e
                if v[w] - t <= e:
                    return True
                if n > 1 and max(v[:w] + v[w+1:]) + t > v[w] - t + e:
                    return True
                return bool(w) and e < max(v[:w]) + t and g - t <= max(v[:w]) + t + e

            # Эталон на лучах не использует ни одно из трех событий.
            candidates = {0, 2}
            for x in v:
                candidates.add(abs(x - e))
                for y in v:
                    candidates.add(abs(x - y - e))
                    candidates.add(abs(x - y - e) // 2)
            tests = sorted(candidates | {t+1 for t in candidates})
            hits = set()
            for u in product((-1, 0, 1), repeat=n):
                for t in tests:
                    row = [x + t * y for x, y in zip(v, u)]
                    if choose(row, e) != w:
                        hits.add(t)
                    counts["checks"] += 1
            assert hits == {t for t in tests if hypothesis(t)}
            if hits:
                r = min(hits)
                counts["open" if r % 2 else "closed"] += 1
                assert all(t in hits for t in tests if t >= r)
            else:
                assert not v
    print("cube", dict(counts))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Нужен запуск без -O")
    provenance()
    small()
    subtraction()
    cube()
    large()
