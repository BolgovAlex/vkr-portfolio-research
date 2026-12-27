"""R71 Astra. Чистая операция risk для трех годовых сценариев М04"""

from fractions import Fraction as Q

MODELS = ("H", "B", "M")
PAIRS = ("B-M", "B-H", "H-M")
MASS = (Q(1, 9), Q(4, 9), Q(4, 9))
START = 100_000_000_000
TAIL = Q(1, 20)


def tail(losses, weights=MASS):
    """Левый квантиль и средняя потеря на верхней 1/20 полной меры"""
    atoms = {}
    for loss, weight in zip(losses, weights, strict=True):
        if weight <= 0:
            raise ValueError("массы должны быть положительными")
        atoms[loss] = atoms.get(loss, Q(0)) + weight
    if sum(atoms.values()) != 1:
        raise ValueError("нужна полная мера")
    above, amount = Q(0), Q(0)
    for loss in sorted(atoms, reverse=True):
        # При ровно 5% над следующим уровнем квантиль находится на нем
        if above + atoms[loss] > TAIL:
            return loss, (amount + (TAIL - above) * loss) / TAIL
        above += atoms[loss]
        amount += atoms[loss] * loss
    raise ArithmeticError("не найден квантиль")


def _parse(request):
    if not isinstance(request, dict) or request.get("op") != "risk" or "regime" in request:
        raise ValueError("требуется risk без общего regime")
    rows = request.get("outcomes")
    if not isinstance(rows, list) or len(rows) != 9:
        raise ValueError("нужно девять исходов")
    seen = {}
    for row in rows:
        if not isinstance(row, dict) or "terminal_micro" not in row:
            raise ValueError("нужна строка с terminal_micro")
        model, j, capital = row.get("model"), row.get("regime"), row["terminal_micro"]
        if model not in MODELS or type(j) is not int or j not in range(3):
            raise ValueError("неверная модель или режим")
        if capital is not None and type(capital) is not int:
            raise ValueError("капитал в целых микродолларах или null")
        if (model, j) in seen:
            raise ValueError("повтор модели и режима")
        seen[model, j] = capital
    return {m: tuple(seen[m, j] for j in range(3)) for m in MODELS}


def _book(capitals):
    losses = [None if x is None else START - x for x in capitals]
    unknown = sum((w for x, w in zip(losses, MASS) if x is None), Q(0))

    def bounds(threshold):
        known = sum((w for x, w in zip(losses, MASS) if x is not None and x > threshold), Q(0))
        return [str(known), str(known + unknown)]

    var = es = None
    if not unknown:
        var, mean = tail(losses)
        if mean.denominator != 1:
            raise ArithmeticError("нарушена дискретность хвоста М04")
        es = mean.numerator
    return dict(unknown_mass=str(unknown), var95_micro=var, es95_micro=es,
                p10=bounds(START // 10), p25=bounds(START // 4))


def process(request) -> dict:
    """Ответ по CONTRACT.md, без дополнения неизвестных исходов"""
    try:
        by_model = _parse(request)
    except ValueError as exc:
        return {"status": "STOP", "reason": str(exc)}
    books = {m: _book(values) for m, values in by_model.items()}
    pairs = {}
    for pair in PAIRS:
        left, right = pair.split("-")
        pairs[pair] = {}
        for field in ("var95_micro", "es95_micro"):
            a, b = books[left][field], books[right][field]
            pairs[pair]["delta_" + field] = None if a is None or b is None else a - b
    response = {"status": "OK", "books": books, "pairs": pairs}
    if any(b["unknown_mass"] != "0" for b in books.values()):
        response.update(status="UNKNOWN", reason="не все девять годовых исходов известны")
    return response
