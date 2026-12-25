"""Точные условные границы для одной заявки без ввода-вывода

Цены измеряются в долларах и задаются целым числом или Fraction
Потеря - доля от Q * S, а не число базисных пунктов
Формула не подтверждает наличие глубины и фактическое исполнение
"""

from fractions import Fraction


NET_FACTOR = Fraction(9997, 10000)
MAX_LOSS = Fraction(1, 1000)
NOT_APPLICABLE = "NOT_APPLICABLE"
IMPOSSIBLE = "IMPOSSIBLE"


def _quantity(name, value, *, minimum):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer")
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return value


def _price(name, value, *, positive):
    if isinstance(value, bool) or not isinstance(value, (int, Fraction)):
        raise TypeError(f"{name} must be an int or Fraction")
    value = Fraction(value)
    if positive and value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def _inputs(Q, S, L):
    return (
        _quantity("Q", Q, minimum=1),
        _price("S", S, positive=True),
        _price("L", L, positive=True),
    )


def _ceil(value):
    return -(-value.numerator // value.denominator)


def _loss(Q, S, L, k, P):
    return 1 - NET_FACTOR * (k * P + (Q - k) * L) / (Q * S)


def loss(Q, S, L, k, P):
    """Условная потеря без проверки наличия глубины или исполнения"""
    Q, S, L = _inputs(Q, S, L)
    k = _quantity("k", k, minimum=0)
    if k > Q:
        raise ValueError("k must not exceed Q")
    P = _price("P", P, positive=True)
    if P < L:
        raise ValueError("P must not be below L")
    return _loss(Q, S, L, k, P)


def boundary(Q, S, L, k):
    """Граница первой цены при условной полной глубине и заданном k"""
    Q, S, L = _inputs(Q, S, L)
    k = _quantity("k", k, minimum=0)
    if k > Q:
        raise ValueError("k must not exceed Q")

    deficit = Fraction(9990, 9997) * Q * S - Q * L
    if k == 0 and deficit > 0:
        return {
            "status": IMPOSSIBLE,
            "min_price": IMPOSSIBLE,
            "loss_at_min_price": NOT_APPLICABLE,
            "min_cents": IMPOSSIBLE,
            "loss_at_min_cent": NOT_APPLICABLE,
            "previous_cent": NOT_APPLICABLE,
            "previous_cent_status": NOT_APPLICABLE,
            "loss_at_previous_cent": NOT_APPLICABLE,
        }

    min_price = L if k == 0 else max(L, L + deficit / k)
    min_cents = _ceil(100 * min_price)
    min_cent_price = Fraction(min_cents, 100)
    previous_cent = min_cents - 1
    previous_price = Fraction(previous_cent, 100)
    if previous_price < L:
        previous_status = "BELOW_LIMIT"
        previous_loss = NOT_APPLICABLE
    else:
        previous_status = "ABOVE_CAP"
        previous_loss = _loss(Q, S, L, k, previous_price)

    return {
        "status": "PASS",
        "min_price": min_price,
        "loss_at_min_price": _loss(Q, S, L, k, min_price),
        "min_cents": min_cents,
        "loss_at_min_cent": _loss(Q, S, L, k, min_cent_price),
        "previous_cent": previous_cent,
        "previous_cent_status": previous_status,
        "loss_at_previous_cent": previous_loss,
    }


def at_price(Q, S, L, P):
    """Минимальное k для заданной цены при условной полной глубине"""
    Q, S, L = _inputs(Q, S, L)
    P = _price("P", P, positive=False)
    if P < L:
        return {
            "status": "BELOW_LIMIT",
            "reason": "NON_POSITIVE_PRICE" if P <= 0 else "PRICE_BELOW_LIMIT",
            "min_k": NOT_APPLICABLE,
            "loss_at_min_k": NOT_APPLICABLE,
            "previous_k": NOT_APPLICABLE,
            "loss_at_previous_k": NOT_APPLICABLE,
            "best_k": NOT_APPLICABLE,
            "loss_at_best_k": NOT_APPLICABLE,
        }

    deficit = Fraction(9990, 9997) * Q * S - Q * L
    if deficit <= 0:
        min_k = 0
    elif P == L:
        min_k = Q + 1
    else:
        min_k = _ceil(deficit / (P - L))

    best_loss = _loss(Q, S, L, Q, P)
    if min_k > Q:
        return {
            "status": IMPOSSIBLE,
            "reason": "INSUFFICIENT_AT_FULL_Q",
            "min_k": IMPOSSIBLE,
            "loss_at_min_k": NOT_APPLICABLE,
            "previous_k": NOT_APPLICABLE,
            "loss_at_previous_k": NOT_APPLICABLE,
            "best_k": Q,
            "loss_at_best_k": best_loss,
        }

    previous_k = min_k - 1 if min_k else NOT_APPLICABLE
    previous_loss = (
        _loss(Q, S, L, previous_k, P) if min_k else NOT_APPLICABLE
    )
    return {
        "status": "PASS",
        "reason": NOT_APPLICABLE,
        "min_k": min_k,
        "loss_at_min_k": _loss(Q, S, L, min_k, P),
        "previous_k": previous_k,
        "loss_at_previous_k": previous_loss,
        "best_k": Q,
        "loss_at_best_k": best_loss,
    }


def coverage(Q, available):
    """Оценка заданной глубины без утверждения о реальном исполнении"""
    Q = _quantity("Q", Q, minimum=1)
    if available is None:
        status = "UNKNOWN"
        total_depth = "UNKNOWN"
    else:
        total_depth = _quantity("available", available, minimum=0)
        status = "NOT_PROVEN" if total_depth < Q else "CONDITIONAL"
    return {
        "status": status,
        "total_depth": total_depth,
        "required_depth": Q,
        "execution_status": "UNKNOWN",
    }
