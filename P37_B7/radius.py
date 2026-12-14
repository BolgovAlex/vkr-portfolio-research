"""Запас решения J2 при независимых ошибках готовых баллов.

Порядок строк фиксирован, лучший ключ идет первым. Изменением считается
и смена индекса, и переход к штатному возврату (None) либо из него.
Все величины имеют одну шкалу. Предполагаются полный список и точные
баллы после фильтра. Достижимость при общих ошибках входов не следует
из существования свидетеля в кубе.
"""

from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable


Number = int | Fraction


@dataclass(frozen=True)
class Radius:
    limit: Fraction | None
    attained: bool
    witness: tuple[Fraction, ...] | None
    delta: Fraction | None


def _exact(value: Number) -> Fraction:
    if type(value) not in (int, Fraction):
        raise TypeError("expected int or Fraction")
    return Fraction(value)


def _threshold(e: Number) -> Fraction:
    e = _exact(e)
    if e <= 0:
        raise ValueError("e must be positive")
    return e


def radius_from_stats(
    D: Number | None,
    G: Number | None,
    B: Number | None,
    A: Number | None,
    e: Number,
) -> tuple[Fraction | None, bool]:
    """Вернуть инфимум и достижение по четырем числам, без списка.

    D - балл выбранной строки, G - общий максимум, B - максимум без
    выбранной строки, A - максимум среди лучших по ключу. Пустые
    максимумы равны None. При возврате заданы только G и e, причем
    G равен None только для полного пустого списка.
    """
    e = _threshold(e)
    D, G, B, A = (None if x is None else _exact(x) for x in (D, G, B, A))
    if D is None:
        if B is not None or A is not None or (G is not None and G > e):
            raise ValueError("inconsistent fallback")
        return (None if G is None else e - G), False

    if G != (D if B is None else max(D, B)) or D <= e or G - D > e:
        raise ValueError("inconsistent selected score or maximum")
    if A is not None and (B is None or A > B or (A > e and G - A <= e)):
        raise ValueError("inconsistent better key")

    # Строгий допуск теряется уже при равенстве. Из полосы можно
    # выпасть только при строгом превышении ее ширины.
    events = [(D - e, True)]
    if B is not None:
        events.append(((D + e - B) / 2, False))
    if A is not None:
        # Лучший ключ должен строго пройти порог и попасть в полосу.
        strict = e - A
        inclusive = (G - A - e) / 2
        events.append((max(strict, inclusive), inclusive > strict))
    limit = min(r for r, _ in events)
    return limit, any(closed and r == limit for r, closed in events)


def _select(scores, e):
    top = max(scores, default=None)
    if top is None or top <= e:
        return None
    return next(i for i, d in enumerate(scores) if d > e and top - d <= e)


def _witness(scores, e, delta, w):
    if w is None:
        high = tuple(x + delta for x in scores)
        return high if _select(high, e) is not None else None

    # Три достаточные вершины. Проверка повторным выбором учитывает
    # и совпадение событий, и смену максимума после возмущения.
    low = tuple(x - delta for x in scores)
    if _select(low, e) != w:
        return low
    others = (i for i in range(len(scores)) if i != w)
    for indices in (others, range(w)):
        i = max(indices, key=scores.__getitem__, default=None)
        if i is not None:
            candidate = low[:i] + (scores[i] + delta,) + low[i + 1:]
            if _select(candidate, e) != w:
                return candidate
    return None


def witness_at(values: Iterable[Number], e: Number, delta: Number) -> tuple[Fraction, ...] | None:
    """Измененные баллы на вершине данного куба или None при устойчивости."""
    e, delta = _threshold(e), _exact(delta)
    if delta < 0:
        raise ValueError("delta must be nonnegative")
    scores = tuple(map(_exact, values))
    return _witness(scores, e, delta, _select(scores, e))


def radius(values: Iterable[Number], e: Number) -> Radius:
    """Вернуть инфимум, его достижение и явный пример смены решения.

    Для открытой границы пример берется при delta = limit + e/2.
    Для любой другой величины ошибки есть witness_at. Пустой список
    имеет бесконечный запас и не имеет свидетеля.
    """
    scores = tuple(map(_exact, values))
    e = _threshold(e)
    w = _select(scores, e)
    D = B = A = None
    if w is not None:
        D = scores[w]
        B = max((x for i, x in enumerate(scores) if i != w), default=None)
        A = max(scores[:w], default=None)
    limit, attained = radius_from_stats(D, max(scores, default=None), B, A, e)
    if limit is None:
        return Radius(None, False, None, None)
    delta = limit if attained else limit + e / 2
    witness = _witness(scores, e, delta, w)
    if witness is None:
        raise ArithmeticError("no witness at the predicted radius")
    return Radius(limit, attained, witness, delta)
