"""Расстояния до границ роста на симплексе трех режимов R19."""

from decimal import Decimal as D, localcontext
from fractions import Fraction
from math import lcm, prod

from r191 import feed


CRITERIA = ("marginal", "full_log", "full_optimum")
UNIT = D("0.000000000000000000000001")


def _inputs(rows):
    if not isinstance(rows, (list, tuple)) or len(rows) != 3:
        raise ValueError("STOP rows")
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("STOP rows")
    book = rows[0].get("book")
    if book not in feed.BOOKS:
        raise ValueError("STOP book")
    weights, factors = [], []
    for regime, row in enumerate(rows):
        if (
            row.get("version") != "R19" or row.get("book") != book
            or type(row.get("regime")) is not int or row["regime"] != regime
        ):
            raise ValueError("STOP scenario")
        weight = row.get("weight")
        if not isinstance(weight, Fraction) or not 0 <= weight <= 1:
            raise ValueError("STOP weight")
        weights.append(weight)
        status, nav = row.get("status"), row.get("nav_usd")
        if status == "PASS" and isinstance(nav, D) and nav.is_finite() and nav > 0:
            factors.append(Fraction(nav) / Fraction(feed.CASH))
        elif status == "UNKNOWN" and nav is None:
            factors.append(None)
        else:
            raise ValueError("STOP NAV")
    if sum(weights) != 1:
        raise ValueError("STOP weight")
    return book, tuple(weights), tuple(factors)


def _decimal(value):
    return D(value.numerator) / D(value.denominator)


def _number(value):
    number = _decimal(value)
    if abs(number) <= UNIT / 2:
        number = D(0)
    return format(number, ".24f")


def _weights_json(weights):
    rounded = [_decimal(weight).quantize(UNIT) for weight in weights]
    largest = max(range(3), key=weights.__getitem__)
    rounded[largest] += 1 - sum(rounded)
    return [format(weight, ".24f") for weight in rounded]


def _ln(value):
    if value == 1:
        return D(0)
    denominator = D(value.denominator)
    gap = D(abs(value.numerator - value.denominator))
    with localcontext() as ctx:
        # Сохраняем точность логарифма при множителе, близком к единице
        ctx.prec += max(0, denominator.adjusted() - gap.adjusted() + 1)
        return _decimal(value).ln()


def _log_at_vertex(factors, weights):
    denominator = lcm(*(weight.denominator for weight in weights))
    # Рациональное произведение различает точное равенство и знак логарифма
    factor = prod(base ** int(weight * denominator) for base, weight in zip(factors, weights))
    return Fraction(_ln(factor) / denominator)


def _dot(weights, coefficients):
    return sum(weight * coefficient for weight, coefficient in zip(weights, coefficients))


def _vertices(weights, order):
    worst, middle, best = order
    after_worst = list(weights)
    after_worst[best] += after_worst[worst]
    after_worst[worst] = Fraction(0)
    after_middle = list(after_worst)
    after_middle[best] += after_middle[middle]
    after_middle[middle] = Fraction(0)
    return weights, tuple(after_worst), tuple(after_middle)


def _target(value, strict):
    return value > 0 if strict else value >= 0


def _boundary(vertices, scores, coefficients, strict):
    feasible = _target(scores[-1], strict)
    common = {
        "status": "PASS",
        "feasible": feasible,
        "initial_score": _number(scores[0]),
        "after_worst_score": _number(scores[1]),
        "worst_only_sufficient": _target(scores[1], strict),
    }
    if not feasible:
        return {**common, "tv": None, "weights": None, "attained": False, "residual": None}
    if scores[0] >= 0:
        witness = vertices[0]
        value = scores[0]
    else:
        index = 1 if scores[1] >= 0 else 2
        before, after = scores[index - 1:index + 1]
        share = -before / (after - before)
        witness = tuple(
            q + share * (r - q) for q, r in zip(vertices[index - 1], vertices[index])
        )
        value = Fraction(0)

    tv = sum(abs(p - q) for p, q in zip(vertices[0], witness)) / 2
    return {
        **common,
        "tv": _number(tv),
        "weights": _weights_json(witness),
        "attained": _target(value, strict),
        "residual": _number(_dot(witness, coefficients)),
    }


def distance(rows):
    """Вернуть минимумы или инфимумы TV до трех заданных условий."""
    book, weights, factors = _inputs(rows)
    known = sum(factor is not None for factor in factors)
    if known != 3:
        return {
            "book": book, "status": "UNKNOWN", "known_regimes": known,
            "regime_order": None, "worst_capacity": None,
            **{
                key: {
                    "status": "UNKNOWN", "tv": None, "weights": None, "attained": None,
                    "residual": None, "initial_score": None, "after_worst_score": None,
                    "feasible": None, "worst_only_sufficient": None,
                }
                for key in CRITERIA
            },
        }

    order = sorted(range(3), key=lambda i: (factors[i], i))
    vertices = _vertices(weights, order)
    with localcontext() as ctx:
        ctx.prec = 80
        marginal = tuple(factor - 1 for factor in factors)
        full_log = tuple(Fraction(_ln(factor)) for factor in factors)
        full_optimum = tuple(1 - 1 / factor for factor in factors)
        return {
            "book": book,
            "status": "PASS",
            "known_regimes": known,
            "regime_order": order,
            "worst_capacity": _number(weights[order[0]]),
            "marginal": _boundary(vertices, [_dot(q, marginal) for q in vertices], marginal, True),
            "full_log": _boundary(
                vertices, [_log_at_vertex(factors, q) for q in vertices], full_log, True,
            ),
            "full_optimum": _boundary(
                vertices, [_dot(q, full_optimum) for q in vertices], full_optimum, False,
            ),
        }


def study():
    books = feed.books("R19")
    return {book: distance(books[book]) for book in feed.BOOKS}
