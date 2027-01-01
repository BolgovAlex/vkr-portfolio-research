from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction

from r194 import feed


YEAR_END = 22
JUNE_END = 23


def _check_books(left, right):
    if any(not isinstance(book, (list, tuple)) or len(book) != JUNE_END + 1
           for book in (left, right)):
        raise ValueError("STOP")
    previous_ready = 0
    previous_months = 0
    for i, (a, b) in enumerate(zip(left, right)):
        if not isinstance(a, feed.Mark) or not isinstance(b, feed.Mark):
            raise ValueError("STOP")
        try:
            day = date.fromisoformat(a.date)
        except (ValueError, TypeError):
            raise ValueError("STOP") from None
        expected = 12 * i if i <= YEAR_END else 270
        year_month = (1996 + i, 12) if i <= YEAR_END else (2019, 6)
        if (
            a.date != day.isoformat()
            or (day.year, day.month) != year_month
            or (i == 0 and a.date != "1996-12-31")
            or (i == JUNE_END and a.date != "2019-06-28")
            or (a.date, a.months, a.ready) != (b.date, b.months, b.ready)
            or any(type(mark.months) is not int or type(mark.ready) is not int
                   or not isinstance(mark.nav, Fraction) or mark.nav <= 0 for mark in (a, b))
            or a.months != expected
            or not 0 <= a.ready - previous_ready <= a.months - previous_months
        ):
            raise ValueError("STOP")
        previous_ready, previous_months = a.ready, a.months


def _span(marks, i, j):
    return {"months": marks[j].months - marks[i].months, "ready": marks[j].ready - marks[i].ready}


def _start(marks, i, observed):
    losses = [j for j, p in observed if p < 1]
    win = next((j for j, p in observed if p > 1), None)
    first_loss = losses[0] if losses else None
    returned = next((j for j, p in observed if first_loss is not None and j > first_loss and p >= 1), None)
    end, end_p = observed[-1]
    wait = None
    state = "NO_LOSS"
    if first_loss is not None:
        state = "RECOVERED" if returned is not None else "CENSORED"
        wait = {**_span(marks, first_loss, end if returned is None else returned),
                "censored": returned is None}
    return {
        "i": i,
        "first_win": win,
        "first_loss": first_loss,
        "last_loss": losses[-1] if losses else None,
        "first_recovery": returned,
        "recovery_status": state,
        "first_win_wait": {**_span(marks, i, end if win is None else win), "censored": win is None},
        "recovery_wait": wait,
        "win_sustained": None if win is None else all(p > 1 for j, p in observed if j >= win),
        "end_sign": "WIN" if end_p > 1 else "LOSS" if end_p < 1 else "TIE",
    }


def _episode(marks, ratios, peak, first_below, trough, end, recovered):
    return {
        "peak": peak,
        "first_below": first_below,
        "trough": trough,
        "recovered": recovered,
        "last_observed": end,
        "depth": 1 - ratios[trough] / ratios[peak],
        "censored": recovered is None,
        "peak_to_trough": _span(marks, peak, trough),
        "since_peak": _span(marks, peak, end),
        "since_first_below": _span(marks, first_below, end),
        "below_marks": end - first_below + int(recovered is None),
    }


def _episodes(marks, ratios, end):
    episodes = []
    peak = 0
    first_below = trough = None
    for j in range(1, end + 1):
        if ratios[j] >= ratios[peak]:
            if trough is not None:
                episodes.append(_episode(marks, ratios, peak, first_below, trough, j, j))
                peak = j
                first_below = trough = None
            elif ratios[j] > ratios[peak]:
                peak = j
        elif trough is None:
            first_below = trough = j
        elif ratios[j] < ratios[trough]:
            trough = j
    if trough is not None:
        episodes.append(_episode(marks, ratios, peak, first_below, trough, end, None))
    return episodes


def _range(values):
    return [min(values), max(values)] if values else None


def _summary(starts):
    wins = [row for row in starts if row["first_win"] is not None]
    recoveries = [row for row in starts if row["first_recovery"] is not None]
    return {
        "n": len(starts),
        "first_win_seen": len(wins),
        "first_win_censored": len(starts) - len(wins),
        "win_sustained": sum(row["win_sustained"] is True for row in wins),
        "end_wins": sum(row["end_sign"] == "WIN" for row in starts),
        "end_ties": sum(row["end_sign"] == "TIE" for row in starts),
        "end_losses": sum(row["end_sign"] == "LOSS" for row in starts),
        "no_loss": sum(row["recovery_status"] == "NO_LOSS" for row in starts),
        "recovered": len(recoveries),
        "recovery_censored": sum(row["recovery_status"] == "CENSORED" for row in starts),
        "first_win_months": _range([row["first_win_wait"]["months"] for row in wins]),
        "recovery_months": _range([row["recovery_wait"]["months"] for row in recoveries]),
    }


def _snapshot(marks, ratios, by_start, end):
    starts = [_start(marks, i, [(j, p) for j, p in by_start[i] if j <= end])
              for i in range(end)]
    episodes = _episodes(marks, ratios, end)
    return {
        "starts": starts,
        "summary": _summary(starts),
        "episodes": episodes,
        "deepest": max(episodes, key=lambda row: row["depth"], default=None),
    }


def _pauses(marks, ratios, by_start):
    windows = [(i, j, p) for i, observed in enumerate(by_start) for j, p in observed if j <= YEAR_END]
    without_ready = [p for i, j, p in windows if marks[i].ready == marks[j].ready]
    span = _span(marks, 0, YEAR_END)
    return {
        **span,
        "months_without_ready": span["months"] - span["ready"],
        "tied_windows": sum(p == 1 for _, _, p in windows),
        "windows_without_ready": len(without_ready),
        "tied_without_ready": sum(p == 1 for p in without_ready),
        "annual_pauses": [
            {"i": j - 1, "j": j, "tied": ratios[j] == ratios[j - 1]}
            for j in range(1, YEAR_END + 1) if marks[j - 1].ready == marks[j].ready
        ],
    }


def _june_changes(before, after):
    common = list(zip(before, after))
    return {
        "new_first_wins": [new["i"] for old, new in common
                           if old["first_win"] is None and new["first_win"] == JUNE_END],
        "new_first_recoveries": [new["i"] for old, new in common
                                 if old["first_recovery"] is None and new["first_recovery"] == JUNE_END],
        "new_first_losses": [new["i"] for old, new in common
                             if old["first_loss"] is None and new["first_loss"] == JUNE_END],
        "end_sign_changes": [
            {"i": old["i"], "december": old["end_sign"], "june": new["end_sign"]}
            for old, new in common if old["end_sign"] != new["end_sign"]
        ],
    }


def recovery(left, right):
    """Считает наблюдаемые опережения и эпизоды ниже прошлого пика"""
    _check_books(left, right)
    ratios = [a.nav / b.nav for a, b in zip(left, right)]
    by_start = [[] for _ in range(JUNE_END)]
    for i, j in feed.windows():
        by_start[i].append((j, feed.growth(left, i, j) / feed.growth(right, i, j)))
    base = _snapshot(left, ratios, by_start, YEAR_END)
    june = _snapshot(left, ratios, by_start, JUNE_END)
    june.update({
        "added_span": _span(left, YEAR_END, JUNE_END),
        "changes_on_common_starts": _june_changes(base["starts"], june["starts"]),
    })
    return {
        "status": "PASS",
        "marks": [{"date": mark.date, "months": mark.months, "ready": mark.ready} for mark in left],
        **base,
        "pauses": _pauses(left, ratios, by_start),
        "extended": june,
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
    books = feed.books()
    result = {}
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        result[pair] = recovery(books[left], books[right])
    return _json_values(result)
