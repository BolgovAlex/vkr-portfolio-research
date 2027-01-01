from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction

from r191 import feed


TAIL = Fraction(1, 20)
LIMIT = Fraction(1, 4)
ZERO = Fraction(0)
ONE = Fraction(1)


def _read_book(rows):
    if not isinstance(rows, (list, tuple)) or len(rows) != 3:
        raise ValueError("STOP")
    if not isinstance(rows[0], dict) or rows[0].get("book") not in feed.BOOKS:
        raise ValueError("STOP")
    book = rows[0]["book"]
    weights = []
    losses = []
    for regime, row in enumerate(rows):
        if (
            not isinstance(row, dict)
            or row.get("version") != "R19"
            or row.get("book") != book
            or type(row.get("regime")) is not int
            or row["regime"] != regime
        ):
            raise ValueError("STOP")
        weight = row.get("weight")
        nav = row.get("nav_usd")
        status = row.get("status")
        if not isinstance(weight, Fraction) or not ZERO <= weight <= ONE:
            raise ValueError("STOP")
        if status == "PASS" and isinstance(nav, Decimal) and nav.is_finite() and nav >= 0:
            losses.append(ONE - Fraction(nav) / Fraction(feed.CASH))
        elif status == "UNKNOWN" and "nav_usd" in row and nav is None:
            losses.append(None)
        else:
            raise ValueError("STOP")
        weights.append(weight)
    if sum(weights) != ONE:
        raise ValueError("STOP")
    return losses, weights


def _measures(losses, weights):
    remaining = TAIL
    weighted_loss = ZERO
    atoms = sorted(((loss, weight) for loss, weight in zip(losses, weights) if weight), reverse=True)
    for loss, weight in atoms:
        if weight > remaining:
            return loss, (weighted_loss + remaining * loss) / TAIL
        weighted_loss += weight * loss
        remaining -= weight
    raise ValueError("STOP")


def _transfer(weights, order, tv):
    shifted = list(weights)
    remaining = tv
    for regime in order[:-1]:
        moved = min(remaining, weights[regime])
        shifted[regime] -= moved
        remaining -= moved
        if not remaining:
            break
    shifted[order[-1]] += tv
    return shifted


def _witness(tv, weights, loss):
    return {"status": "PASS", "tv": tv, "weights": weights, "attained": True, "loss": loss}


def _var_distance(losses, weights, order):
    exceeding = sum(weight for loss, weight in zip(losses, weights) if loss > LIMIT)
    tv = exceeding - TAIL
    shifted = _transfer(weights, order, tv)
    return _witness(tv, shifted, _measures(losses, shifted)[0])


def _es_distance(losses, weights, order, initial):
    best_loss = losses[order[-1]]
    max_tv = sum(weight for loss, weight in zip(losses, weights) if loss > best_loss)
    cumulative = ZERO
    cuts = {max_tv}
    for regime in order:
        cumulative += weights[regime]
        # Обе границы хвоста смещаются и могут попасть на стык двух потерь
        cuts.update(cut for cut in (cumulative, cumulative - TAIL) if ZERO < cut < max_tv)

    left = ZERO
    es_left = initial
    for right in sorted(cuts):
        es_right = _measures(losses, _transfer(weights, order, right))[1]
        if es_right <= LIMIT:
            tv = left + (right - left) * (es_left - LIMIT) / (es_left - es_right)
            shifted = _transfer(weights, order, tv)
            return _witness(tv, shifted, _measures(losses, shifted)[1])
        left, es_left = right, es_right
    raise ValueError("STOP")


def _boundary(losses, weights, measure, initial):
    if initial is not None and initial <= LIMIT:
        return _witness(ZERO, list(weights), initial)
    if None in losses:
        return {"status": "UNKNOWN", "tv": None, "weights": None, "attained": None, "loss": None}
    order = sorted(range(len(losses)), key=losses.__getitem__, reverse=True)
    if losses[order[-1]] > LIMIT:
        return {"status": "PASS", "tv": None, "weights": None, "attained": False, "loss": None}
    if measure == "var":
        return _var_distance(losses, weights, order)
    return _es_distance(losses, weights, order, initial)


def risk(rows):
    """Считает риск полной доли и точные границы для одной книги R19"""
    losses, weights = _read_book(rows)
    known = all(loss is not None or not weight for loss, weight in zip(losses, weights))
    var, es = _measures(losses, weights) if known else (None, None)
    var_shift = _boundary(losses, weights, "var", var)
    es_shift = _boundary(losses, weights, "es", es)
    return {
        "status": "PASS" if var_shift["status"] == es_shift["status"] == "PASS" else "UNKNOWN",
        "var95": var,
        "es95": es,
        "max_x_var": (LIMIT / var if var > LIMIT else ONE) if known else None,
        "max_x_es": (LIMIT / es if es > LIMIT else ONE) if known else None,
        "var_shift": var_shift,
        "es_shift": es_shift,
    }


def _json_values(value):
    if isinstance(value, Fraction):
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.rounding = ROUND_HALF_EVEN
            return format(Decimal(value.numerator) / Decimal(value.denominator), ".18f")
    if isinstance(value, dict):
        return {key: _json_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_values(item) for item in value]
    return value


def study():
    books = feed.books("R19")
    return _json_values({book: risk(books[book]) for book in feed.BOOKS})
