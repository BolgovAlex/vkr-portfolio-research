"""Непрерывность опубликованных траекторий R133 на календаре R181"""

from datetime import date

from r181 import feed


_WINDOWS = (12, 24, 60)
_PHASES = ("STRICT", "FLAT")


def _check_group(g):
    if g not in feed.GROUPS:
        raise ValueError("Неизвестная группа")


def transition(r: dict, g: str) -> dict[str, bool]:
    """Вернуть фазы группы на входе и выходе и отметить новую подстановку"""
    _check_group(g)
    states = []
    for book in g:
        prior = r["signal"]["books"][book]["prior"]
        outcome = r["after"][book]
        phase = outcome["phase"]
        used = outcome["substitution"]
        if prior not in _PHASES or type(used) is not bool:
            raise ValueError("Некорректная запись перехода")
        expected = "FLAT" if prior == "FLAT" or used else "STRICT"
        if phase != expected:
            raise ValueError("Несовместимые фазы перехода")
        states.append((prior, phase, used))
    strict_in = all(prior == "STRICT" for prior, _, _ in states)
    strict_out = all(phase == "STRICT" for _, phase, _ in states)
    return {
        "strict_in": strict_in,
        "strict_out": strict_out,
        "first_dependent": strict_in and not strict_out,
        "substitution": any(used for _, _, used in states),
    }


def signal_view(s, g):
    """Показать только то, что известно на сигнале"""
    _check_group(g)
    books = {
        b: {key: s["books"][b][key] for key in ("prior", "method", "positive")}
        for b in g
    }
    return {
        "day": s["day"],
        "ready": s["ready"],
        "reason": s["reason"],
        "strict_in": all(book["prior"] == "STRICT" for book in books.values()),
        "books": books,
    }


def _after_view(r, g):
    return {
        "end": r["end"],
        "nominal": r["nominal"],
        "books": {
            b: {key: r["after"][b][key] for key in ("phase", "substitution", "continuous_shares")}
            for b in g
        },
    }


def _calendar_row(r):
    return {
        "signal": signal_view(r["signal"], feed.BOOKS),
        "after": {
            **_after_view(r, feed.BOOKS),
            "groups": {g: transition(r, g) for g in feed.GROUPS},
        },
    }


def month_view(r, g):
    return {
        "group": g,
        "signal": signal_view(r["signal"], g),
        "after": {**_after_view(r, g), **transition(r, g)},
    }


def _segments(rows, days):
    segments = []
    previous = None
    for r in rows:
        if r["day"] not in days:
            previous = None
            continue
        end = date.fromisoformat(r["end"])
        month = 12 * end.year + end.month
        if previous != month - 1:
            segments.append({"start": r["day"], "finish": r["end"], "months": 1})
        else:
            segments[-1]["finish"] = r["end"]
            segments[-1]["months"] += 1
        previous = month
    return segments


def _window_counts(segments):
    return {
        length: sum(max(0, run["months"] - length + 1) for run in segments)
        for length in _WINDOWS
    }


def _profile(rows, days, denominators):
    segments = _segments(rows, days)
    counts = _window_counts(segments)
    return {
        **feed.profile(rows, days),
        "status": "COUNTED" if days else "EMPTY",
        "segments": segments,
        "windows": {
            str(length): {"count": counts[length], "denominator": denominators[length]}
            for length in _WINDOWS
        },
    }


def _flags(item, g):
    active = item["signal"]["ready"]
    phase = item["after"]["groups"][g]
    return {
        "all": True,
        "active": active,
        **phase,
        "strict_active": active and phase["strict_out"],
        "inherited": not phase["strict_in"],
        "no_new_substitution": not phase["substitution"],
        "retained_dependent": not phase["strict_out"] and not phase["substitution"],
    }


def _scope(rows, calendar, g):
    chosen = {name: set() for name in _flags(calendar[0], g)}
    years = {}
    for item in calendar:
        year = item["after"]["end"][:4]
        by_year = years.setdefault(year, dict.fromkeys(chosen, 0))
        for name, included in _flags(item, g).items():
            if included:
                chosen[name].add(item["signal"]["day"])
                by_year[name] += 1
    denominators = _window_counts(_segments(rows, chosen["all"]))
    periods = {name: _profile(rows, days, denominators) for name, days in chosen.items()}
    strict = periods["strict_out"]
    naive = periods["no_new_substitution"]
    return {
        "denominator": len(calendar),
        "periods": periods,
        "years": years,
        "delete_only_error": {
            "extra_dates": naive["count"] - strict["count"],
            "extra_full_years": sorted(set(naive["years"]) - set(strict["years"])),
            "extra_windows": {
                length: window["count"] - strict["windows"][length]["count"]
                for length, window in naive["windows"].items()
            },
            "extra_longest_months": naive["longest"] - strict["longest"],
        },
    }


def _nominal_slices(calendar):
    books = {}
    n = len(calendar)
    for b in feed.BOOKS:
        strict_in = sum(item["signal"]["books"][b]["prior"] == "STRICT" for item in calendar)
        strict_out = sum(item["after"]["books"][b]["phase"] == "STRICT" for item in calendar)
        books[b] = {
            "slices": n,
            "strict_in": strict_in,
            "flat_in": n - strict_in,
            "strict_out": strict_out,
            "flat_out": n - strict_out,
        }
    return {
        "books": books,
        "total": {name: sum(book[name] for book in books.values()) for name in books["H"]},
    }


def study():
    rows = feed.cases()
    calendar = [_calendar_row(r) for r in rows]
    nominal = [item for item in calendar if item["after"]["nominal"]]
    return {
        "calendar": calendar,
        "groups": {
            g: {
                "full": _scope(rows, calendar, g),
                "nominal": _scope(rows, nominal, g),
            }
            for g in feed.GROUPS
        },
        "nominal_slices": _nominal_slices(nominal),
        "continuous_shares": "STOP",
    }
