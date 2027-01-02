"""Кривые капитала и просадки на опубликованных календарных отметках."""

import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r215 import feed


ONE = Decimal(1)
ZERO = Decimal(0)
PCT = Decimal(100)
DD_LIMIT = Decimal(5)
USD_TOL = Decimal("0.00001")
DD_TOL = Decimal("1e-14")
FOCUS = ("B-M", "H-M")
Ratio = tuple[Decimal, Decimal]


@dataclass(frozen=True)
class _Profile:
    losses: tuple[Ratio, ...]
    peak: int
    trough: int

    @property
    def worst(self):
        return self.losses[self.trough]


@dataclass(frozen=True)
class _Trace:
    dates: tuple[str, ...]
    navs: tuple[Decimal, ...]
    fees: tuple[Decimal, ...]
    profile: _Profile


def _amount(value):
    if value in (None, "", "UNKNOWN"):
        raise KeyError("значение")
    amount = Decimal(value)
    feed.require(amount.is_finite(), "конечное число")
    return amount


def _text(number):
    return format(number if number else number.copy_abs(), "f")


def _less(left, right):
    return left[0] * right[1] < right[0] * left[1]


def _subtract(left, right):
    return left[0] * right[1] - right[0] * left[1], left[1] * right[1]


def _pct(ratio):
    with localcontext() as ctx:
        ctx.prec = 55
        return _text(PCT * ratio[0] / ratio[1])


def _profile(values):
    peak = deepest_peak = trough = 0
    losses = []
    worst = (ZERO, ONE)
    for index, value in enumerate(values):
        if _less(values[peak], value):
            peak = index
        peak_value = values[peak]
        scaled_peak = peak_value[0] * value[1]
        depth = (scaled_peak - value[0] * peak_value[1], scaled_peak)
        losses.append(depth)
        if _less(worst, depth):
            worst = depth
            deepest_peak, trough = peak, index
    return _Profile(tuple(losses), deepest_peak, trough)


def _trace(book, c):
    marks = book["marks"]
    if not marks:
        raise KeyError("отметки")
    dates = tuple(mark["date"] for mark in marks)
    navs = tuple(_amount(mark["nav_usd"]) for mark in marks)
    fees = tuple(_amount(mark["fee_total_usd"]) for mark in marks)
    feed.require(
        len(dates) >= 2
        and all(date.fromisoformat(value).isoformat() == value for value in dates)
        and all(left < right for left, right in zip(dates, dates[1:]))
        and (dates[0], dates[-1]) == (c["start"], c["end"]),
        "календарь отметок",
    )
    feed.require(
        min(navs) > 0
        and abs(navs[0] - _amount(c["open_usd"])) <= USD_TOL
        and abs(navs[-1] - _amount(book["nav_usd"])) <= USD_TOL,
        "денежные оценки",
    )
    feed.require(
        min(fees) >= 0
        and all(left <= right for left, right in zip(fees, fees[1:]))
        and abs(fees[-1] - _amount(book["fees_usd"])) <= USD_TOL,
        "накопленные комиссии",
    )
    return _Trace(dates, navs, fees, _profile(tuple((nav, ONE) for nav in navs)))


def _monthly(book, trace):
    monthly = _amount(book["max_drawdown"])
    feed.require(ZERO <= monthly <= ONE, "месячная просадка")
    gap = _subtract((monthly, ONE), trace.profile.worst)
    feed.require(gap[0] >= -DD_TOL * gap[1], "просадка по отметкам выше месячной")
    return monthly, _pct((max(ZERO, gap[0]), gap[1]))


def _gap(status, reason):
    return {"status": status, "reason": reason}


def _severity(statuses):
    if "STOP" in statuses:
        return "STOP"
    return "UNKNOWN" if "UNKNOWN" in statuses else "OK"


def _alignment(left, right, traces, books):
    if left not in traces or right not in traces:
        return _severity((books[left]["status"], books[right]["status"]))
    if traces[left].dates != traces[right].dates:
        return "STOP"
    return "OK"


def _drawdown(trace, profile):
    return {
        "dd_pct": _pct(profile.worst),
        "peak_date": trace.dates[profile.peak],
        "trough_date": trace.dates[profile.trough],
    }


def _recovery(trace, relative, profile):
    if not profile.worst[0]:
        return _gap("UNKNOWN", "на отметках нет просадки отношения")
    target = relative[profile.peak]
    for index in range(profile.trough + 1, len(relative)):
        if not _less(relative[index], target):
            return {"status": "OK", "date": trace.dates[index]}
    return _gap("UNKNOWN", "после дна нет отметки восстановления до пика")


def _pass(gap):
    return "PASS" if PCT * gap[0] <= DD_LIMIT * gap[1] else "FAIL"


def _pair(left, right, traces, books, monthly):
    result = {
        "status": "OK",
        "sparse_dd_pp": None,
        "monthly_dd_pp": None,
        "sparse_dd_status": "UNKNOWN",
        "monthly_dd_status": "UNKNOWN",
        "decision_changed": None,
        "relative_points": [],
    }
    if left in monthly and right in monthly:
        month_gap = (monthly[left] - monthly[right], ONE)
        result["monthly_dd_pp"] = _pct(month_gap)
        result["monthly_dd_status"] = _pass(month_gap)

    aligned = _alignment(left, right, traces, books)
    if aligned != "OK":
        return result | _gap(aligned, "нет согласованных отметок двух книг")

    a, b = traces[left], traces[right]
    sparse_gap = _subtract(a.profile.worst, b.profile.worst)
    relative = tuple(zip(a.navs, b.navs))
    profile = _profile(relative)
    result["sparse_dd_pp"] = _pct(sparse_gap)
    result["sparse_dd_status"] = _pass(sparse_gap)
    result["relative"] = _drawdown(a, profile) | {"recovery": _recovery(a, relative, profile)}
    result["relative_points"] = [
        {"date": mark, "ratio_pct": _pct(value), "dd_pct": _pct(depth)}
        for mark, value, depth in zip(a.dates, relative, profile.losses)
    ]
    if result["monthly_dd_status"] == "UNKNOWN":
        status = _severity((books[left]["status"], books[right]["status"]))
        return result | _gap(status, "нет согласованных месячных просадок")
    result["decision_changed"] = result["sparse_dd_status"] != result["monthly_dd_status"]
    return result


def _rank(depths, book):
    if len(depths) != len(feed.BOOKS):
        return None
    return 1 + sum(_less(other, depths[book]) for other in depths.values())


def curve(c):
    """Построить кривые на исходном календаре STRICT или FLAT."""
    with localcontext() as ctx:
        ctx.prec = 100
        return _curve(c)


def _curve(c):
    traces, monthly, books = {}, {}, {}
    for name in feed.BOOKS:
        try:
            book = c["books"][name]
            trace = _trace(book, c)
        except KeyError:
            books[name] = _gap("UNKNOWN", "нет входных отметок или итогов книги") | {"points": []}
            continue
        except (ValueError, ArithmeticError, TypeError):
            books[name] = _gap("STOP", "противоречие календаря, капитала или комиссий") | {"points": []}
            continue

        traces[name] = trace
        report = {"status": "OK", "sparse": _drawdown(trace, trace.profile)}
        try:
            monthly[name], report["underestimate_pp"] = _monthly(book, trace)
            report["monthly_dd_pct"] = _pct((monthly[name], ONE))
        except KeyError:
            report.update(_gap("UNKNOWN", "нет месячной просадки"))
        except (ValueError, ArithmeticError, TypeError):
            report.update(_gap("STOP", "противоречие месячной просадки"))
        books[name] = report

    sparse_ranks = {}
    if len(traces) == len(feed.BOOKS) and all(trace.dates == traces["M"].dates for trace in traces.values()):
        sparse_ranks = {name: trace.profile.worst for name, trace in traces.items()}
    monthly_ranks = {name: (depth, ONE) for name, depth in monthly.items()}
    for name, report in books.items():
        report["sparse_risk_rank"] = _rank(sparse_ranks, name)
        report["monthly_risk_rank"] = _rank(monthly_ranks, name)
        if name not in traces:
            continue
        aligned = _alignment(name, "M", traces, books)
        trace = traces[name]
        report["relative_to_m_status"] = aligned
        if aligned != "OK":
            report["relative_to_m_reason"] = "нет согласованных отметок книги M"
        report["points"] = [
            {
                "date": mark,
                "nav_usd": _text(nav),
                "fee_total_usd": _text(fee),
                "dd_pct": _pct(depth),
                "relative_to_m_pct": _pct((nav, traces["M"].navs[i])) if aligned == "OK" else None,
            }
            for i, (mark, nav, fee, depth) in enumerate(
                zip(trace.dates, trace.navs, trace.fees, trace.profile.losses)
            )
        ]

    pairs = {pair: _pair(*pair.split("-"), traces, books, monthly) for pair in feed.PAIRS}
    status = _severity([item["status"] for item in (*books.values(), *pairs.values())])
    risk_changes = [
        name for name, book in books.items()
        if book["sparse_risk_rank"] is not None
        and book["monthly_risk_rank"] is not None
        and book["sparse_risk_rank"] != book["monthly_risk_rank"]
    ]
    result = {
        "status": status,
        "months": c["months"],
        "end": c["end"],
        "books": books,
        "pairs": pairs,
        "risk_rank_changes": risk_changes,
        "decision_errors": [key for key, pair in pairs.items() if pair["decision_changed"]],
    }
    if status != "OK":
        result["reason"] = "см. статусы отдельных книг и пар"
    return result


def _panel(cases):
    strict = cases["STRICT"]
    errors = len(strict["decision_errors"])
    comparable = sum(pair["decision_changed"] is not None for pair in strict["pairs"].values())
    answer = f'На {strict["months"]} месяцах STRICT редкие отметки меняют {errors} из {comparable} решений по лимиту 5 п.п.'
    if not comparable:
        answer = "Решения по лимиту 5 п.п. в STRICT - UNKNOWN"
    rows = []
    for period in feed.PERIODS:
        for name, pair in cases[period]["pairs"].items():
            values = (pair["sparse_dd_pp"], pair["monthly_dd_pp"], pair.get("relative", {}).get("dd_pct"))
            shown = [f"{Decimal(value):.2f}".replace(".", ",") if value is not None else pair["status"]
                     for value in values]
            rows.append([
                f"{period}, {name}", shown[0], shown[1],
                pair["sparse_dd_status"], pair["monthly_dd_status"], shown[2],
            ])
    return {
        "title": "Как редкие отметки меняют оценку просадки",
        "answer": answer,
        "columns": [
            "Окно и пара", "Разница по отметкам, п.п.", "Разница по месяцам, п.п.",
            "Лимит по отметкам", "Лимит по месяцам", "Просадка отношения, %",
        ],
        "rows": rows,
        "note": (
            "Разница означает левый максимум просадки минус правый. PASS при разнице до 5 п.п. "
            "включительно. Просадка отношения считается от его собственного пика по отметкам"
        ),
    }


def _brief(case):
    keys = ("sparse_dd_pp", "monthly_dd_pp", "sparse_dd_status", "monthly_dd_status", "decision_changed", "relative")
    return {
        "months": case["months"],
        "pairs": {name: {key: case["pairs"][name].get(key) for key in keys} for name in FOCUS},
        "risk_rank_changes": case["risk_rank_changes"],
        "decision_errors": case["decision_errors"],
    }


def _status_changes(strict, flat, field):
    return [
        name for name in feed.PAIRS
        if strict["pairs"][name][field] != "UNKNOWN"
        and flat["pairs"][name][field] != "UNKNOWN"
        and strict["pairs"][name][field] != flat["pairs"][name][field]
    ]


def study():
    cases = {}
    for c in feed.cases():
        key = c["id"]
        feed.require(
            key not in cases
            and feed.PERIODS.get(key) == (c["months"], c["ready"], c["end"])
            and c["start"] == feed.START and c["cash"] == c["months"] - c["ready"],
            "несогласованный календарь",
        )
        cases[key] = curve(c)
    feed.require(cases.keys() == feed.PERIODS.keys(), "неполный календарь окон")
    strict, flat = cases["STRICT"], cases["FLAT"]
    return {
        "cases": cases,
        "summary": {
            "strict": _brief(strict),
            "window_effect": {
                "flat": _brief(flat),
                "sparse_status_changes": _status_changes(strict, flat, "sparse_dd_status"),
                "monthly_status_changes": _status_changes(strict, flat, "monthly_dd_status"),
                "note": "FLAT использует декабрьскую отметку 2019 года и условное продолжение",
            },
        },
        "panel": _panel(cases),
    }
