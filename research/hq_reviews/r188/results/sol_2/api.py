"""Дневные просадки и состав счета на раздельных панелях R67 и M03"""

from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction

from r188 import feed


_BALANCE = ("cash_usd", "pending_usd", "rights_usd", "equity_usd")
_FLOWS = ("price_change_usd", "earned_usd", "paid_net_usd", "settled_sales_net_usd", "gross_usd", "fee_usd")
_WINDOWS = {
    "R67": (253, "2019-12-31", "2020-12-30", 3),
    "M03": (503, "2017-03-31", "2019-04-01", 10),
}


@dataclass(frozen=True)
class Episode:
    peak: int
    trough: int
    recovery: int | None

    def stop(self, observations):
        return observations if self.recovery is None else self.recovery

    def underwater(self, observations):
        return self.stop(observations) - self.peak - 1


def _require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def _amount(r, field):
    value = r.get(field)
    if value is None:
        return None
    _require(type(value) in (Decimal, int) and Decimal(value).is_finite(), f"сумма {field}")
    return Decimal(value)


def _usd(value):
    if value is None:
        return None
    integer, _, decimals = format(value, "f").partition(".")
    return f"{integer}.{decimals.ljust(8, '0')}"


def _pct(ratio):
    if ratio is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        return f"{Decimal(100 * ratio.numerator) / Decimal(ratio.denominator):.12f}"


def _validate(rows):
    _require(all(type(r) is dict for r in rows), "формат пути")
    first = rows[0]
    book = first.get("book")
    _require(isinstance(book, str) and book, "дневная книга")
    _require("months" not in first, "опорные точки вместо дневного пути")
    _require(first.get("phase") == "START", "нет начальной строки")
    days, values = [], []
    for r in rows:
        _require(r.get("book") == book, "смешаны книги")
        phase = r.get("phase")
        _require(isinstance(phase, str) and phase, "фаза закрытия")
        try:
            day = date.fromisoformat(r.get("date"))
        except (TypeError, ValueError):
            raise ValueError("STOP дата закрытия") from None
        _require(day.isoformat() == r["date"] and (not days or day > days[-1]), "порядок дат")
        _require(not days or phase != "START", "повтор начальной строки")
        nav = _amount(r, "nav_usd")
        if nav is None:
            raise ValueError("UNKNOWN нет оценки NAV")
        amounts = [_amount(r, field) for field in _BALANCE]
        if all(v is not None for v in amounts):
            _require(sum(amounts) == nav, "состав NAV")
        if values:
            price, earned, fee = (_amount(r, field) for field in ("price_change_usd", "earned_usd", "fee_usd"))
            if None not in (price, earned, fee):
                _require(nav - values[-1] == price + earned - fee, "движение NAV R67")
        days.append(day)
        values.append(nav)
    _require(values[0] > 0, "исходный NAV")
    return book, days, values


def _episodes(values):
    episodes = []
    peak = 0
    trough = None
    for i, nav in enumerate(values[1:], 1):
        if nav >= values[peak]:
            if trough is not None:
                episodes.append(Episode(peak, trough, i))
            peak, trough = i, None
        elif trough is None or nav < values[trough]:
            trough = i
    if trough is not None:
        episodes.append(Episode(peak, trough, None))
    return episodes


def _depth(values, ep):
    return 1 - Fraction(values[ep.trough]) / Fraction(values[ep.peak])


def _episode(ep, days, values):
    peak, trough, recovery = ep.peak, ep.trough, ep.recovery
    last_observed = ep.stop(len(days)) - 1
    return {
        "peak": days[peak].isoformat(),
        "trough": days[trough].isoformat(),
        "recovery": days[recovery].isoformat() if recovery is not None else None,
        "recovery_status": "RECOVERED" if recovery is not None else "UNKNOWN",
        "unrecovered": recovery is None,
        "peak_nav_usd": _usd(values[peak]),
        "trough_nav_usd": _usd(values[trough]),
        "drawdown_pct": _pct(_depth(values, ep)),
        "underwater_steps": ep.underwater(len(days)),
        "last_observed_below": days[last_observed].isoformat(),
        "peak_to_recovery_steps": recovery - peak if recovery is not None else None,
        "peak_to_recovery_days": (days[recovery] - days[peak]).days if recovery is not None else None,
        "trough_to_recovery_days": (days[recovery] - days[trough]).days if recovery is not None else None,
    }


def _total(rows, field):
    vals = [_amount(r, field) for r in rows]
    return None if None in vals else sum(vals, Decimal(0))


def _composition(r):
    amounts = {k: _amount(r, k) for k in (*_BALANCE, "nav_usd")}
    equity, nav = amounts["equity_usd"], amounts["nav_usd"]
    share = Fraction(equity) / Fraction(nav) if equity is not None and nav else None
    return amounts, share


def _bridge(rows, ep):
    before, weight0 = _composition(rows[ep.peak])
    after, weight1 = _composition(rows[ep.trough])
    delta = {
        k: _usd(after[k] - before[k]) if after[k] is not None and before[k] is not None else None
        for k in before
    }
    during = rows[ep.peak + 1:ep.trough + 1]
    flows = {k: _total(during, k) for k in _FLOWS}
    flow_status = "COUNTED" if all(v is not None for v in flows.values()) else "UNKNOWN"
    return {
        "peak": {**{k: _usd(v) for k, v in before.items()}, "equity_pct": _pct(weight0)},
        "trough": {**{k: _usd(v) for k, v in after.items()}, "equity_pct": _pct(weight1)},
        "delta": {
            **delta,
            "equity_share_pp": _pct(weight1 - weight0) if weight0 is not None and weight1 is not None else None,
        },
        "flows": {**{k: _usd(v) for k, v in flows.items()}, "status": flow_status},
    }


def _empty():
    return {
        **dict.fromkeys((
            "book", "start", "end", "end_nav_usd", "return_pct", "fees_usd", "gross_usd",
            "drawdown_pct", "peak", "trough", "recovery", "underwater_steps",
            "longest_underwater_steps", "underwater_total_steps", "deepest", "longest_underwater",
            "unrecovered_end", "ending_episode", "peak_to_trough_account",
        )),
        "status": "UNKNOWN",
        "recovery_status": "UNKNOWN",
        "observations": 0,
    }


def profile(rows):
    """Вернуть максимальную просадку и длительность без сброса накопленного пика"""
    rows = tuple(rows)
    if not rows:
        return _empty()
    with localcontext() as ctx:
        ctx.prec = 60
        book, days, values = _validate(rows)
        episodes = _episodes(values)
        n = len(rows)
        max_depth = max(episodes, key=lambda e: _depth(values, e), default=None)
        longest = max(episodes, key=lambda e: e.underwater(n), default=None)
        deep = _episode(max_depth, days, values) if max_depth else None
        open_at_end = episodes[-1] if episodes and episodes[-1].recovery is None else None
        by_phase = Counter(
            r["phase"] for ep in episodes for r in rows[ep.peak + 1:ep.stop(n)]
        )
        return {
            "book": book, "start": days[0].isoformat(), "end": days[-1].isoformat(), "observations": n,
            "end_nav_usd": _usd(values[-1]),
            "return_pct": _pct(Fraction(values[-1]) / Fraction(values[0]) - 1),
            "fees_usd": _usd(_total(rows[1:], "fee_usd")),
            "gross_usd": _usd(_total(rows[1:], "gross_usd")),
            "drawdown_pct": deep["drawdown_pct"] if deep else _pct(Fraction(0)),
            "peak": deep["peak"] if deep else None,
            "trough": deep["trough"] if deep else None,
            "recovery": deep["recovery"] if deep else None,
            "underwater_steps": deep["underwater_steps"] if deep else 0,
            "recovery_status": deep["recovery_status"] if deep else "NO_DRAWDOWN",
            "underwater_total_steps": sum(e.underwater(n) for e in episodes),
            "underwater_by_phase": dict(sorted(by_phase.items())),
            "episodes": len(episodes),
            "longest_underwater_steps": longest.underwater(n) if longest else 0,
            "longest_underwater": _episode(longest, days, values) if longest else None,
            "unrecovered_end": open_at_end is not None,
            "ending_episode": _episode(open_at_end, days, values) if open_at_end else None,
            "deepest": deep,
            "peak_to_trough_account": _bridge(rows, max_depth) if max_depth else None,
            "status": "COUNTED",
        }


def _exact_depth(r):
    ep = r["deepest"]
    if ep is None:
        return Fraction(0)
    return 1 - Fraction(ep["trough_nav_usd"]) / Fraction(ep["peak_nav_usd"])


def _leaders(books):
    specs = {
        "end_nav": (max, lambda r: Fraction(r["end_nav_usd"])),
        "smallest_drawdown": (min, _exact_depth),
        "shortest_longest_underwater": (min, lambda r: r["longest_underwater_steps"]),
        "fewest_underwater_steps": (min, lambda r: r["underwater_total_steps"]),
    }
    out = {}
    for name, (pick, value) in specs.items():
        scores = {key: value(r) for key, r in books.items()}
        chosen = pick(scores.values())
        out[name] = [key for key, score in scores.items() if score == chosen]
    return out


def _phase_boundary(rows):
    index = next((i for i, r in enumerate(rows) if r["phase"] == "PLAN_CLOSE_3"), None)
    _require(index is not None and index > 0, "граница PLAN_CLOSE_3")
    first = rows[index]
    _require(first["date"] == "2020-06-12" and rows[index - 1]["date"] == "2020-06-11",
             "календарь PLAN_CLOSE_3")
    peak = max(range(index + 1), key=lambda i: (rows[i]["nav_usd"], i))
    previous_peak = rows[peak]
    return {
        "previous": rows[index - 1]["date"],
        "date": first["date"],
        "peak": previous_peak["date"],
        "drawdown_pct": _pct(1 - Fraction(first["nav_usd"]) / Fraction(previous_peak["nav_usd"])),
    }


def _m03_controls(books):
    controls = {}
    for c in feed.controls():
        left, right = c["pair"].split("-")
        _require(left == "H" and right in books and right != "H", "пара контроля M03")
        diff = _exact_depth(books[left]) - _exact_depth(books[right])
        _require(abs(100 * diff - Fraction(c["drawdown_diff_pp"])) <= Fraction(1, 100_000_000),
                 "исходная разность просадок M03")
        _require(c["pair"] not in controls, "повтор контроля M03")
        controls[c["pair"]] = {
            "calculated_drawdown_diff_pp": _pct(diff),
            "published_drawdown_diff_pp": _usd(c["drawdown_diff_pp"]),
            "adaptive_var": c["adaptive_var"],
        }
    _require(len(controls) == len(books) - 1, "число контролей M03")
    return controls


def study():
    panels = {}
    for panel, (n, start, end, rate) in _WINDOWS.items():
        paths = feed.paths(panel)
        _require(set(paths) == set(feed.BOOKS[panel]), "состав панели")
        calendar = [r["date"] for r in paths[feed.BOOKS[panel][0]]]
        _require(len(calendar) == n and calendar[0] == start and calendar[-1] == end, "окно панели")
        books = {}
        for b in feed.BOOKS[panel]:
            rows = paths[b]
            _require([r["date"] for r in rows] == calendar and rows[0]["book"] == b, "общий календарь")
            books[b] = profile(rows)
        panels[panel] = {"fee_bp": rate, "books": books, "leaders": _leaders(books)}
        if panel == "R67":
            panels[panel]["plan_close_3"] = {b: _phase_boundary(rows) for b, rows in paths.items()}
        else:
            panels[panel]["drawdown_controls"] = _m03_controls(books)
    return {"panels": panels}
