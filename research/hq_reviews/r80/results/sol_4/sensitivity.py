"""Точные границы доли новых ценовых отказов при частичных ценах."""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction


BP = 10_000
INITIAL_REFUSAL = "INITIAL_REFUSAL"
PASS = "PASS"
NEW_REFUSAL = "NEW_REFUSAL"


def _check_shift(side: str, t: int) -> None:
    if side not in ("buy", "sell"):
        raise ValueError(f"Неизвестная сторона {side}")
    if type(t) is not int or not 0 <= t < BP:
        raise ValueError("Сдвиг должен быть целым числом б.п. от 0 до 9999")


def _limit(mark: int, side: str) -> int:
    if side == "buy":
        return 21 * mark // 20
    return (19 * mark + 19) // 20


def _shifted_close(close: int, side: str, t: int) -> int:
    if side == "buy":
        return ((BP + t) * close + BP - 1) // BP
    return (BP - t) * close // BP


def _passes(price: int, limit: int, side: str) -> bool:
    if price <= 0:
        return False
    return price <= limit if side == "buy" else price >= limit


def possible_outcomes(mark_cents: int | None, close_cents: int | None, side: str, t: int) -> frozenset[str]:
    """Исходы при любых положительных целых значениях недостающих цен."""
    _check_shift(side, t)
    for value in (mark_cents, close_cents):
        if value is not None and (type(value) is not int or value <= 0):
            raise ValueError("Известная цена должна быть положительным целым числом центов")

    if mark_cents is not None and close_cents is not None:
        limit = _limit(mark_cents, side)
        if not _passes(close_cents, limit, side):
            return frozenset((INITIAL_REFUSAL,))
        after = _shifted_close(close_cents, side, t)
        return frozenset((PASS if _passes(after, limit, side) else NEW_REFUSAL,))

    if mark_cents is not None:
        limit = _limit(mark_cents, side)
        # При C=L первое условие выполняется, любой t>0 выталкивает цену за L
        return _outcomes(side == "buy" or limit > 1, side == "sell" or _shifted_close(1, side, t) <= limit, t > 0)

    if close_cents is not None:
        after = _shifted_close(close_cents, side, t)
        if side == "sell":
            # Нижний лимит принимает все положительные целые значения
            return _outcomes(True, after > 0, after < close_cents)
        # Для BUY значения floor(21P/20) пропускают некоторые целые цены
        first_mark = (20 * close_cents + 20) // 21
        first_limit = _limit(first_mark, side)
        return _outcomes(close_cents > 1, True, first_limit < after)

    return _outcomes(True, True, t > 0)


def _outcomes(refuse: bool, survive: bool, flip: bool) -> frozenset[str]:
    return frozenset(status for status, possible in ((INITIAL_REFUSAL, refuse), (PASS, survive),
                                                     (NEW_REFUSAL, flip)) if possible)


def _fraction(numerator: int, denominator: int) -> Fraction | None:
    return Fraction(numerator, denominator) if denominator else None


def _pass_counts(missing: Sequence[frozenset[str]], initial_passes: int, new_refusals: int,
                 preference: tuple[str, str, str]) -> tuple[int, int]:
    for choices in missing:
        status = next(status for status in preference if status in choices)
        initial_passes += status != INITIAL_REFUSAL
        new_refusals += status == NEW_REFUSAL
    if initial_passes:
        return new_refusals, initial_passes

    # Пустую базу не подменяем нулем, но ищем достижимую непустую базу
    for status in preference:
        if status != INITIAL_REFUSAL and any(status in choices for choices in missing):
            return int(status == NEW_REFUSAL), 1
    return 0, 0


def bounds_for_group(records: Iterable[Mapping[str, int | None]], side: str, t: int) -> dict[str, int | bool | Fraction | None]:
    """Достижимые крайние доли и счетчики при независимых пропусках по ключам."""
    _check_shift(side, t)
    observed: Counter[str] = Counter()
    missing = []
    for row in records:
        mark, close = row.get("mark_cents"), row.get("close_cents")
        choices = possible_outcomes(mark, close, side, t)
        if mark is None or close is None:
            missing.append(choices)
        else:
            observed[next(iter(choices))] += 1

    known, unknown = sum(observed.values()), len(missing)
    total = known + unknown
    new_refusals = observed[NEW_REFUSAL]
    initial_passes = observed[PASS] + new_refusals
    all_lower = new_refusals + sum(options == {NEW_REFUSAL} for options in missing)
    all_upper = new_refusals + sum(NEW_REFUSAL in options for options in missing)
    lower_n, lower_d = _pass_counts(missing, initial_passes, new_refusals, (PASS, INITIAL_REFUSAL, NEW_REFUSAL))
    upper_n, upper_d = _pass_counts(missing, initial_passes, new_refusals, (NEW_REFUSAL, INITIAL_REFUSAL, PASS))

    return {
        "total": total,
        "known": known,
        "unknown": unknown,
        "initial_pass_known": initial_passes,
        "initial_refusal_known": observed[INITIAL_REFUSAL],
        "new_refusal_known": new_refusals,
        "fraction_among_all_lower": _fraction(all_lower, total),
        "fraction_among_all_upper": _fraction(all_upper, total),
        "fraction_among_initial_pass_known": _fraction(new_refusals, initial_passes),
        "fraction_among_initial_pass_lower": _fraction(lower_n, lower_d),
        "fraction_among_initial_pass_upper": _fraction(upper_n, upper_d),
        "all_lower_new_refusals": all_lower,
        "all_upper_new_refusals": all_upper,
        "initial_pass_lower_new_refusals": lower_n,
        "initial_pass_lower_initial_passes": lower_d,
        "initial_pass_upper_new_refusals": upper_n,
        "initial_pass_upper_initial_passes": upper_d,
        "empty_initial_pass_possible": initial_passes == 0 and all(INITIAL_REFUSAL in choices for choices in missing),
    }
