"""Отставание от лидера окна и сравнение фиксированного выбора."""

from datetime import date
from decimal import Decimal as D, localcontext
from fractions import Fraction as F

from r194 import feed


FULL_YEARS = 22
JUNE = FULL_YEARS + 1
START_USD = F(100_000)


def _calendar(books):
    if not isinstance(books, dict) or set(books) != set(feed.BOOKS):
        raise ValueError("STOP books")
    for path in books.values():
        if not isinstance(path, tuple) or len(path) != JUNE + 1:
            raise ValueError("STOP calendar")
    calendar = []
    origin = previous = None
    for i, marks in enumerate(zip(*(books[book] for book in feed.BOOKS))):
        if any(not isinstance(mark, feed.Mark) for mark in marks):
            raise ValueError("STOP mark")
        stamp = marks[0].date
        months = min(12 * i, 270)
        try:
            day = date.fromisoformat(stamp)
        except (TypeError, ValueError):
            raise ValueError("STOP calendar") from None
        if origin is None:
            origin = day
        elapsed_months = (day.year - origin.year) * 12 + day.month - origin.month
        if (
            stamp != day.isoformat() or elapsed_months != months
            or (previous is not None and day <= previous)
            or any(mark.date != stamp or mark.months != months for mark in marks)
        ):
            raise ValueError("STOP calendar")
        if any(not isinstance(mark.nav, F) or mark.nav <= 0 for mark in marks):
            raise ValueError("STOP NAV")
        previous = day
        calendar.append(stamp)
    return calendar


def _window_leaders(growth, names):
    best = max(growth[name] for name in names)
    return best, [name for name in names if growth[name] == best]


def _minimax(by_book, count):
    worst = min(row["worst"] for row in by_book.values())
    return {
        "n": count,
        "winners": [name for name, row in by_book.items() if row["worst"] == worst],
        "worst": worst,
        "by_book": by_book,
    }


def _summarize(windows, names):
    by_book = {name: {"solo": 0, "tied_first": 0, "worst": F(-1)} for name in names}
    for (i, j), growth in windows.items():
        best, leaders = _window_leaders(growth, names)
        for name in names:
            row = by_book[name]
            if name in leaders:
                row["solo" if len(leaders) == 1 else "tied_first"] += 1
            gap = 1 - growth[name] / best
            if gap > row["worst"]:
                row.update(worst=gap, i=i, j=j)
    return _minimax(by_book, len(windows))


def _merge(shorter, longer):
    by_book = {}
    for book, a in shorter["by_book"].items():
        b = longer["by_book"][book]
        witness = max((a, b), key=lambda r: (r["worst"], -r["i"], -r["j"]))
        by_book[book] = {
            "solo": a["solo"] + b["solo"],
            "tied_first": a["tied_first"] + b["tied_first"],
            **{key: witness[key] for key in ("worst", "i", "j")},
        }
    return _minimax(by_book, shorter["n"] + longer["n"])


def _window(i, j, growth, names, calendar):
    best, leaders = _window_leaders(growth, names)
    return {
        "i": i, "j": j, "start": calendar[i], "end": calendar[j],
        "leaders": leaders,
        "growth": {name: growth[name] for name in names},
        "regret": {name: 1 - growth[name] / best for name in names},
    }


def _witnesses(summary, names, growths, calendar):
    result = {}
    for book, row in summary["by_book"].items():
        i, j = row["i"], row["j"]
        growth = growths[i, j]
        best, leaders = _window_leaders(growth, names)
        best_usd, selected_usd = START_USD * best, START_USD * growth[book]
        result[book] = {
            "i": i, "j": j, "start": calendar[i], "end": calendar[j],
            "leaders": leaders,
            "regret": row["worst"],
            "best_usd": best_usd, "selected_usd": selected_usd, "gap_usd": best_usd - selected_usd,
        }
    return result


def _universe(growths, by_length, june, names, calendar):
    years = {str(length): _summarize(windows, names) for length, windows in by_length.items()}
    tail = {}
    suffix = None
    for length, row in reversed(tuple(years.items())):
        suffix = row if suffix is None else _merge(row, suffix)
        tail[length] = suffix
    june_summary = _summarize(june, names)
    return {
        "years": years,
        "tail": {length: tail[length] for length in years},
        "june": june_summary,
        "full_period": {
            "full_years": _window(0, FULL_YEARS, growths[0, FULL_YEARS], names, calendar),
            "through_june": _window(0, JUNE, growths[0, JUNE], names, calendar),
        },
        "worst_examples": {
            "full_year_grid": _witnesses(tail["1"], names, growths, calendar),
            "june_grid": _witnesses(june_summary, names, growths, calendar),
        },
    }


def _e_effect(growths, four, three, study_books):
    strict = {"full_year_grid": 0, "june_grid": 0}
    shared = dict.fromkeys(strict, 0)
    for (_, j), growth in growths.items():
        grid = "june_grid" if j == JUNE else "full_year_grid"
        best_three = max(growth[name] for name in study_books)
        strict[grid] += growth["E"] > best_three
        shared[grid] += growth["E"] == best_three
    return {
        "e_strictly_beats_hbm": strict,
        "e_ties_hbm_best": shared,
        **{
            f"{grid}_changed_{key}": [
                int(k) for k, row in four[grid].items() if row[key] != three[grid][k][key]
            ]
            for grid in ("years", "tail") for key in ("winners", "worst")
        },
        "all_years_change_worst": four["tail"]["1"]["worst"] - three["tail"]["1"]["worst"],
        "june_change_worst": four["june"]["worst"] - three["june"]["worst"],
    }


def _render(item):
    if isinstance(item, F):
        return format(D(item.numerator) / D(item.denominator), ".24f")
    if isinstance(item, dict):
        return {key: _render(value) for key, value in item.items()}
    if isinstance(item, list):
        return [_render(value) for value in item]
    return item


def regret(books):
    """Сравнить опубликованные множители на полных годах и отдельно до июня."""
    calendar = _calendar(books)
    names = feed.BOOKS
    # При равном отставании первой встретится самая ранняя дата начала
    growths = {
        (i, j): {name: feed.growth(books[name], i, j) for name in names}
        for i, j in sorted(feed.windows())
    }
    by_length = {length: {} for length in range(1, FULL_YEARS + 1)}
    june = {}
    for (i, j), growth in growths.items():
        if j == JUNE:
            june[i, j] = growth
        else:
            by_length[j - i][i, j] = growth

    study_books = tuple(name for name in names if name != "E")
    four = _universe(growths, by_length, june, names, calendar)
    three = _universe(growths, by_length, june, study_books, calendar)
    with localcontext() as ctx:
        ctx.prec = 70
        return _render({
            "status": "PASS",
            "calendar": calendar,
            **four,
            "without_e": three,
            "effect_of_e": _e_effect(growths, four, three, study_books),
        })


def study():
    return regret(feed.books())
