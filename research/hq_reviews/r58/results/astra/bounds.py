"""Точные границы для фиксированных матриц, без поиска портфеля Келли"""
from fractions import Fraction as Q


FEE = Q(3, 10000)
CAP = Q(4, 5)
NAME = Q(1, 10)
ROUNDED = 1 + Q(1, 2**52)


def floor18(q):
    units = q.numerator * 10**18 // q.denominator
    integer, fraction = divmod(abs(units), 10**18)
    return ("-" if units < 0 else "") + f"{integer}.{fraction:018}"


def lower(m, current):
    """Консервативная граница при C не выше current, включая выходы"""
    return m * (1 - FEE*current) / (1 + FEE*CAP)


def worst(rows):
    """Номер строки с единицы, точный минимум без комиссии и индексы с нуля"""
    def one(r):
        order = sorted((i for i, v in enumerate(r) if v < 0), key=r.__getitem__)
        selected = order[:int(CAP / NAME)]
        return 1 + NAME * sum((Q(r[i]) for i in selected), Q(0)), selected

    m, scenario, indices = min((m, n, idx) for n, (m, idx) in enumerate(map(one, rows), 1))
    return scenario, m, indices


def affine(rows):
    """Минор разностей по отношению к первой строке в порядке выбора опор"""
    base = list(map(Q, rows[0]))
    basis, selected, columns = [], [], []
    determinant = Q(1)
    for i, row in enumerate(rows[1:], 2):
        v = [Q(x)-b for x, b in zip(row, base, strict=True)]
        for j, u in zip(columns, basis):
            scale = v[j]
            if scale:
                v = [a-scale*b for a, b in zip(v, u)]
        col = next((j for j, value in enumerate(v) if value), None)
        if col is None:
            continue
        pivot = v[col]
        determinant *= pivot
        basis.append([x/pivot for x in v])
        columns.append(col)
        selected.append(i)
        if len(basis) == len(base):
            break
    return dict(rank=len(basis), base=1, rows=selected, columns=[j+1 for j in columns],
                determinant=str(determinant))


def certificate(rows, ids):
    scenario, m, support = worst(rows)
    minor = affine(rows)
    vector = [str(NAME if i in support else Q(0)) for i in range(len(ids))]
    return dict(minor=minor, scenario=scenario, vector_no_fee=vector,
                support=[ids[i] for i in support], gross_no_fee=str(m),
                lower_exact_current=str(lower(m, 1)), lower_binary64_current=str(lower(m, ROUNDED)))


def sensitivity(matrices, certs):
    """Все знаки разностей здесь и далее задает once минус separate"""
    differences = [abs(Q(x)-Q(y)) for r, s in zip(matrices["once"], matrices["separate"], strict=True)
                   for x, y in zip(r, s, strict=True)]
    left, right = certs["separate"], certs["once"]
    d = Q(right["gross_no_fee"]) - Q(left["gross_no_fee"])
    largest = max(differences)
    if abs(d) > CAP * largest:
        raise ArithmeticError("INTERPOLATION_BOUND")
    return dict(cells_changed=sum(1 for v in differences if v), max_abs_entry=str(largest),
                uniform_bound=str(CAP*largest), delta_no_fee=str(d),
                delta_exact_current=str(lower(d, 1)), delta_binary64_current=str(lower(d, ROUNDED)),
                same_scenario=int(left["scenario"] == right["scenario"]),
                same_vector=int(left["vector_no_fee"] == right["vector_no_fee"]))
