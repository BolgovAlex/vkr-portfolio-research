"""R49 Astra. Точные оценки трех альтернатив на одном закрытии"""

from fractions import Fraction as F

MODELS = ("B", "H", "M")
SCOPE = "SYNTHETIC_ONLY"


def require(ok, key):
    if not ok:
        raise ValueError(f"STOP: missing or invalid {key}")


def validate(values, fixed):
    for name, mapping in (("values", values), ("fixed", fixed)):
        require(isinstance(mapping, dict), name)
        for m in MODELS:
            require(m in mapping, f"{name}.{m}")
        require(len(mapping) == 3, f"{name}.models")
    for m in MODELS:
        require(type(fixed[m]) is int, f"fixed.{m}")
        require(isinstance(values[m], dict), f"values.{m}")
        for sid, v in values[m].items():
            require(isinstance(sid, str) and sid.strip() and type(v) is int and v >= 0,
                    f"values.{m}.{sid}")


def sign(x):
    return (x > 0) - (x < 0)


def dot(a, z):
    return sum(a[k] * v for k, v in z.items())


def problem(values, fixed):
    validate(values, fixed)
    ids = sorted(set().union(*(values[m] for m in MODELS)))
    nav = {m: fixed[m] + sum(values[m].values()) for m in MODELS}
    return ids, nav


def contrast(values, ids, m, rival):
    return {j: values[m].get(j, 0) - values[rival].get(j, 0) for j in ids}


def witness(u, v, d, e, weight, radius):
    w = {j: weight * u[j] + (1 - weight) * v[j] for j in u}
    z = {j: radius * sign(w[j]) for j in u if w[j]}
    free = [j for j in u if w[j] == 0]
    if weight in (0, 1):
        other = u if weight == 0 else v
        z.update((j, radius * sign(other[j])) for j in free)
    else:
        residual = d - e - dot(u, z) + dot(v, z)
        span = sum(abs(u[j] - v[j]) for j in free)
        require(abs(residual) <= radius * span, "free coordinates")
        if span:
            z.update((j, F(residual, span) * sign(u[j] - v[j])) for j in free)
    require(dot(u, z) >= d and dot(v, z) >= e, "common witness")
    return {j: str(z[j]) for j in sorted(z) if z[j]}


def solve(u, v, d, e) -> dict:
    """Каждый излом дает необходимое неравенство, активный вес дает сдвиги"""
    cuts = {F(0), F(1)}
    cuts.update(F(v[j], v[j] - u[j]) for j in u if u[j]*v[j] < 0)
    radius = F(0)
    weight, demand, support = F(0), F(e), F(sum(map(abs, v.values())))
    for l in sorted(cuts):
        target = l*d + (1-l)*e
        size = sum((abs(l*u[j] + (1-l)*v[j]) for j in u), F(0))
        if target > size:
            return dict(status="IMPOSSIBLE", radius=None, shifts={},
                        weight_a=str(l), demand_micro=str(target), support_micro=str(size))
        if target > radius * size:
            radius = target / size
            weight, demand, support = l, target, size
    shifts = witness(u, v, d, e, weight, radius) if radius else {}
    return dict(status="ATTAINED", radius=str(radius), shifts=shifts,
                weight_a=str(weight), demand_micro=str(demand), support_micro=str(support))


def lead(values, fixed) -> dict:
    """Минимальный радиус слабого лидерства каждой книги при общих ценах"""
    ids, nav = problem(values, fixed)
    answers = {}
    for m in MODELS:
        a, b = [r for r in MODELS if r != m]
        u = contrast(values, ids, m, a)
        v = contrast(values, ids, m, b)
        answers[m] = dict(rival_a=a, rival_b=b,
                          **solve(u, v, nav[a]-nav[m], nav[b]-nav[m]))
    return dict(scope=SCOPE, by_model=answers)


def protection(values, fixed, frozen=()) -> dict:
    """Гарантия единоличного первого места и первое направление потери"""
    ids, nav = problem(values, fixed)
    winners = [m for m in MODELS if nav[m] == max(nav.values())]
    if len(winners) != 1:
        return dict(model="=".join(winners), radius="0", closed=False, status="INITIAL_TIE",
                    challenger="", shifts={}, pass_at=None)
    m = winners[0]
    available = [j for j in ids if j not in frozen]
    thresholds = {}
    for rival in MODELS:
        if rival == m:
            continue
        risk = sum(map(abs, contrast(values, available, rival, m).values()))
        if risk and risk >= nav[m] - nav[rival]:
            thresholds[rival] = F(nav[m]-nav[rival], risk)
    if not thresholds:
        return dict(model=m, radius="1", closed=True, status="ALWAYS_STRICT",
                    challenger="", shifts={}, pass_at=None)
    first = min(thresholds, key=thresholds.__getitem__)
    t = thresholds[first]
    direction = contrast(values, available, first, m)
    shifts = {sid: str(t * sign(v)) for sid, v in direction.items() if v}
    return dict(model=m, radius=str(t), closed=False, challenger=first,
                status="TIE_ONLY" if t == 1 else "TIE_THEN_PASS", shifts=shifts,
                pass_at=str((1+t)/2) if t < 1 else None)


if __name__ == "__main__":
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from experiment import run
    run(Path(sys.argv[1]), Path(sys.argv[2]))
