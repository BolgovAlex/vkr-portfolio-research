"""Среднее по каждому прогнозу и разности оценок в базисных пунктах"""
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q

from inputs import require


def decimal(q):
    return D(q.numerator) / D(q.denominator)


def evaluate(book, ids, matrix):
    require(len(set(ids)) == len(ids), "duplicate forecast id")
    require(len(matrix) == 60 and all(len(row) == len(ids) for row in matrix), "scenario shape")
    columns = {sid: i for i, sid in enumerate(ids)}
    held = {sid for sid, w in book.weights.items() if w}
    missing = held.difference(columns)
    selected = [(columns[sid], book.weights[sid]) for sid in sorted(held - missing)]
    missing.update(ids[j] for j, _ in selected if any(row[j] is None for row in matrix))
    if missing:
        return None, (), sorted(missing)
    ratio = book.after / book.before
    gross = tuple(ratio * (1 + sum((w*row[j] for j, w in selected), Q(0))) for row in matrix)
    require(min(gross) > 0, "log domain")
    # После вычисления ln используем точные дроби до записи всех разностей
    with localcontext() as ctx:
        ctx.prec = 60
        mean = sum(Q(decimal(g).ln()) for g in gross) * Q(10000, len(gross))
    return mean, gross, []


def diff(new, old):
    if new is None or old is None:
        return None
    return new - old


def decompose(mode, scores):
    hh, hb, bh, bb = (scores[f, p] for f, p in ("HH", "HB", "BH", "BB"))
    total = diff(bb, hh)
    orders = [("forecast_first", diff(bh, hh), diff(bb, bh)),
              ("portfolio_first", diff(bb, hb), diff(hb, hh))]
    def average(i):
        x, y = orders[0][i], orders[1][i]
        return None if x is None or y is None else (x+y)/2

    orders.append(("average", average(1), average(2)))
    result = []
    for order, forecast, portfolio in orders:
        residual = None
        if forecast is not None and portfolio is not None and total is not None:
            residual = total - forecast - portfolio
            require(residual == 0, "decomposition")
        result.append(dict(interpolation=mode, order=order, forecast_bp=forecast,
                           portfolio_bp=portfolio, total_bp=total, residual_bp=residual,
                           check="PASS" if residual == 0 else "STOP"))
    return result
