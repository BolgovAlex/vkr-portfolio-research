"""Два куба B5. Независимая точная сверка пересечений по правилу Крамера."""
from fractions import Fraction as F
from itertools import combinations, product

if not __debug__:
    raise RuntimeError("Нужны проверки assert")


def determinants(count):
    # Строка задает a*x+b*y+c*z+d*t=h. Все плоскости с t имеют d=-2,
    # в частности t=1 совпадает с t=Dw-1.
    planes = {(0, 0, 0, -2, -2)}
    for i in range(3):
        vec = tuple(int(i == j) for j in range(3))
        for b in range(2):
            planes.add(vec + (0, b))

    def add(u, v):
        # Удвоенные вклады пары, без отмены и с одной отменой.
        for line in (u, v, tuple(a+b for a, b in zip(u, v))):
            a, b, c, h = line
            for shift in (0, 2):
                planes.add((a, b, c, -2, shift-h))

    for k in (3, 4):
        add((0, 0, 0, k), (0, 0, 0, k))
    for i in range(3):
        vec = tuple(2*int(i == j) for j in range(3))
        add(vec + (5,), tuple(-u for u in vec) + (7,))
    bans = list(product((0, 1), repeat=3))[:count]
    for bits in bans:
        line = tuple(2*j-1 for j in bits) + (6-sum(bits),)
        add(line, line)

    def det(v, w, i, j, k, l):
        # Разложение по двум первым строкам. v и w хранят миноры 2 x 2.
        return (v[i, j]*w[k, l] - v[i, k]*w[j, l] + v[i, l]*w[j, k]
                + v[j, k]*w[i, l] - v[j, l]*w[i, k] + v[k, l]*w[i, j])

    planes = sorted(planes)
    idx = range(len(planes))
    sub = {(i, j): {(s, t): planes[i][s]*planes[j][t] - planes[j][s]*planes[i][t]
                   for s in range(5) for t in range(5)} for i, j in combinations(idx, 2)}
    visited = bases = 0
    points = set()
    for i, j, k, l in combinations(idx, 4):
        visited += 1
        L, R = sub[i, j], sub[k, l]
        den = det(L, R, 0, 1, 2, 3)
        if not den:
            continue
        bases += 1
        x = det(L, R, 4, 1, 2, 3)
        if x*(den-x) < 0:
            continue
        y = det(L, R, 0, 4, 2, 3)
        if y*(den-y) < 0:
            continue
        z = det(L, R, 0, 1, 4, 3)
        if z*(den-z) < 0:
            continue
        points.add((F(x, den), F(y, den), F(z, den)))
    allowed = [x for x in points if all(k in (0, 1) for k in x) and x not in bans]
    stats = (len(planes), visited, bases, len(points))
    assert stats == ((58, 424270, 241232, 383) if count == 8 else (54, 316251, 174912, 351))
    assert allowed == ([] if count == 8 else [(1, 1, 1)])
    print("determinants", count, stats, "allowed", len(allowed))


if __name__ == "__main__":
    determinants(8)
    determinants(7)
