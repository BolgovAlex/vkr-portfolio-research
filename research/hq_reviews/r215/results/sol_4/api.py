"""Общий и раздельный сдвиг на опубликованной сетке затрат R132"""

from dataclasses import dataclass
from decimal import Decimal as D, DecimalException, ROUND_CEILING, ROUND_FLOOR, localcontext
from fractions import Fraction
from itertools import product
from math import gcd
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r215 import feed


CENT = D("0.01")
OUTPUT_UNIT = D("0.000000000000000001")
RECONCILE = D("0.00001")
ANNUAL_FACTOR = Fraction(201, 200)
FIELDS = ("nav", "commission_usd", "slippage_usd", "cost_usd", "carried_cost_usd", "carrying_effect_usd")
CHANGE_FIELDS = ("commission_usd", "slippage_usd", "cost_usd", "carrying_effect_usd")
CRITERIA = ("sign", "utility")
MAIN_PAIRS = ("B-M", "H-M")


@dataclass(frozen=True)
class _Point:
    left: int
    right: int
    usd: D
    year_pct: D
    sign: str
    utility: str

    @property
    def cap(self):
        return max(self.left, self.right)

    @property
    def gap(self):
        return abs(self.left - self.right)


def _decimal(value):
    return format(value.copy_abs() if not value else value, "f")


def _number(raw):
    if raw is None or raw == "":
        raise KeyError("MISSING_NUMBER")
    value = D(raw)
    feed.require(value.is_finite(), "NONFINITE_NUMBER")
    return value


def _interval(low, high):
    return {
        "low": _decimal(low.quantize(OUTPUT_UNIT, rounding=ROUND_FLOOR)),
        "high": _decimal(high.quantize(OUTPUT_UNIT, rounding=ROUND_CEILING)),
    }


def _witness(point):
    return {"left_slip_bp": point.left, "right_slip_bp": point.right}


def _same(left, right, reason):
    feed.require(abs(left - right) <= RECONCILE, reason)


def _cost_row(raw, slip):
    f, s = (_number(raw[key]) for key in ("fee_bp", "slip_bp"))
    expect_fee, expect_slip = (0, 0) if slip == "FREE" else (3, slip)
    feed.require((f, s) == (expect_fee, expect_slip), "COST_UNITS")
    row = {field: _number(raw[field]) for field in FIELDS}
    feed.require(row["nav"] > 0, "NONPOSITIVE_NAV")
    feed.require(min(row[k] for k in ("commission_usd", "slippage_usd", "cost_usd")) >= 0, "NEGATIVE_COST")
    _same(row["cost_usd"], row["commission_usd"] + row["slippage_usd"], "DIRECT_COST")
    _same(row["carrying_effect_usd"], row["carried_cost_usd"] - row["cost_usd"], "CARRY_EFFECT")
    return row


def _read_book(book):
    archive = book["costs"]
    free = _cost_row(archive["FREE"], "FREE")
    _same(free["cost_usd"], D(0), "FREE_COST")
    levels = {s: _cost_row(archive[str(s)], s) for s in feed.SLIPS}
    base = levels[0]
    _same(base["nav"], _number(book["nav_usd"]), "REFERENCE_NAV")
    _same(base["commission_usd"], _number(book["fees_usd"]), "REFERENCE_FEE")
    _same(base["slippage_usd"], D(0), "REFERENCE_SLIPPAGE")
    for row in (free, *levels.values()):
        _same(row["carried_cost_usd"], free["nav"] - row["nav"], "CARRIED_COST")
    return free["nav"], levels


def _cost_change(after, before):
    return {
        "nav_change_usd": after["nav"] - before["nav"],
        **{
            field.removesuffix("_usd") + "_change_usd": after[field] - before[field]
            for field in CHANGE_FIELDS
        },
    }


def _book_report(free_nav, levels):
    return {
        "status": "OK",
        "free_nav_usd": _decimal(free_nav),
        "levels": {
            str(s): {
                "nav_usd": _decimal(row["nav"]),
                **{field: _decimal(row[field]) for field in FIELDS if field != "nav"},
                "vs_zero": {key: _decimal(x) for key, x in _cost_change(row, levels[0]).items()},
            }
            for s, row in levels.items()
        },
    }


def _point(left, right, l, r, months, exponent, cutoff):
    rel = feed.relative(left[l]["nav"], right[r]["nav"], months)
    ratio = (Fraction(left[l]["nav"]) / Fraction(right[r]["nav"])) ** exponent
    annual_side = "ABOVE" if ratio > cutoff else "BELOW" if ratio < cutoff else "AT"
    delta = rel["delta_usd"]
    sign = "POSITIVE" if delta > 0 else "NEGATIVE" if delta < 0 else "ZERO"
    year_pct = D("0.5") if annual_side == "AT" else rel["year_pct"]
    return _Point(l, r, delta, year_pct, sign, annual_side)


def _pair_cost(left, right, l, r):
    lc, rc = _cost_change(left[l], left[0]), _cost_change(right[r], right[0])
    diff = {key: lc[key] - rc[key] for key in lc}
    return {
        "left": {key: _decimal(x) for key, x in lc.items()},
        "right": {key: _decimal(x) for key, x in rc.items()},
        "left_minus_right": {key: _decimal(x) for key, x in diff.items()},
    }


def _event(baseline, candidates, criterion, ordering):
    start = getattr(baseline, criterion)
    if criterion == "sign" and start == "ZERO":
        return {"status": "UNKNOWN", "reason": "NO_STRICT_SIGN_AT_BASE", "from": start}
    covering = (point for point in candidates if getattr(point, criterion) != start)
    first = min(covering, key=ordering, default=None)
    if first is None:
        return {"status": "NONE", "reason": "NO_CROSSING_ON_GRID", "from": start}
    return {
        "status": "OK", "from": start, "to": getattr(first, criterion),
        "cap_bp": first.cap, "gap_bp": first.gap, "witness": _witness(first),
        "difference_usd": _decimal(first.usd), "year_pct": _decimal(first.year_pct),
    }


def _cap_order(p):
    return p.cap, p.gap, p.left, p.right


def _gap_order(p):
    return p.gap, p.cap, p.left, p.right


def _thresholds(baseline, points):
    common = [p for p in points if p.gap == 0]
    unequal = [p for p in points if p.gap != 0]
    return {
        "common": {key: _event(baseline, common, key, _cap_order) for key in CRITERIA},
        "independent": {key: _event(baseline, points, key, _cap_order) for key in CRITERIA},
        "min_unequal_gap_vs_zero": {key: _event(baseline, unequal, key, _gap_order) for key in CRITERIA},
    }


def _pair(left, right, months):
    g = gcd(months, 12)
    exponent, cutoff = 12 // g, ANNUAL_FACTOR ** (months // g)
    evaluated = {
        (l, r): _point(left, right, l, r, months, exponent, cutoff)
        for l, r in product(feed.SLIPS, repeat=2)
    }
    points = list(evaluated.values())
    levels, differential = {}, {}
    for slip in feed.SLIPS:
        common = evaluated[slip, slip]
        allowed = [p for p in points if p.cap <= slip]
        low = min(allowed, key=lambda p: (p.usd, p.left, p.right))
        high = min(allowed, key=lambda p: (-p.usd, p.left, p.right))
        levels[str(slip)] = {
            "status": "OK",
            "common_usd": _decimal(common.usd),
            "common_year_pct": _decimal(common.year_pct),
            "common_sign": common.sign,
            "common_utility": common.utility,
            "common_cost_change_vs_zero": _pair_cost(left, right, slip, slip)["left_minus_right"],
            "independent_usd": _interval(low.usd, high.usd),
            "independent_year_pct": _interval(low.year_pct, high.year_pct),
            "independent_witnesses": {"low": _witness(low), "high": _witness(high)},
        }
        worse_side = [p for p in points if min(p.left, p.right) == slip and p.gap > 0]
        differential[str(slip)] = {key: _event(common, worse_side, key, _gap_order) for key in CRITERIA}

    thresholds = _thresholds(evaluated[0, 0], points)
    for mode in ("common", "independent"):
        for event in thresholds[mode].values():
            if event["status"] == "OK":
                w = event["witness"]
                event["cost_change_vs_zero"] = _pair_cost(left, right, w["left_slip_bp"], w["right_slip_bp"])
    return {
        "status": "OK",
        "levels": levels,
        "thresholds": thresholds,
        "one_sided_by_base": differential,
    }


def _failure(exc):
    if isinstance(exc, (KeyError, TypeError)):
        return {"status": "UNKNOWN", "reason": "MISSING_ARCHIVE_INPUT"}
    message = str(exc)
    return {
        "status": "STOP",
        "reason": message[5:] if message.startswith("STOP ") else "INCONSISTENT_ARCHIVE_INPUT",
    }


def _status(values):
    values = set(values)
    return "STOP" if "STOP" in values else "UNKNOWN" if "UNKNOWN" in values else "OK"


def execution(c):
    """Сравнить сохраненные траектории при одинаковом и разных сдвигах"""
    book_states, archives, pairs = {}, {}, {}
    with localcontext(prec=65):
        for m in feed.BOOKS:
            try:
                free_nav, levels = _read_book(c["books"][m])
                archives[m] = levels
                book_states[m] = _book_report(free_nav, levels)
            except (KeyError, TypeError, ValueError, DecimalException) as exc:
                book_states[m] = _failure(exc)

        for pair in feed.PAIRS:
            l, r = pair.split("-")
            blocked = _status(book_states[m]["status"] for m in (l, r))
            if blocked != "OK":
                pairs[pair] = {"status": blocked, "reason": "UNAVAILABLE_BOOK"}
                continue
            try:
                n = c["months"]
                feed.require(type(n) is int and n > 0, "MONTHS")
                pairs[pair] = _pair(archives[l], archives[r], n)
            except (KeyError, TypeError, ValueError, DecimalException) as exc:
                pairs[pair] = _failure(exc)
    return {"status": _status(row["status"] for row in pairs.values()), "pairs": pairs, "books": book_states}


def _failed_case(status, reason):
    return {
        "status": status,
        "pairs": {p: {"status": status, "reason": reason} for p in feed.PAIRS},
        "books": {m: {"status": status, "reason": reason} for m in feed.BOOKS},
    }


def _summary_pair(case, pair):
    r = case["pairs"][pair]
    if r["status"] != "OK":
        return r
    return {
        "status": "OK",
        "zero_usd": r["levels"]["0"]["common_usd"],
        "zero_year_pct": r["levels"]["0"]["common_year_pct"],
        "thresholds": r["thresholds"],
        "common_100_usd": r["levels"]["100"]["common_usd"],
        "independent_100_usd": r["levels"]["100"]["independent_usd"],
    }


def _display(value, rounding=None):
    if rounding is not None:
        value = D(value).quantize(CENT, rounding=rounding)
    return f"{D(value):,.2f}".replace(",", " ").replace(".", ",")


def _short(event, field):
    if event["status"] == "OK":
        return str(event[field])
    return "нет" if event["status"] == "NONE" else "UNKNOWN"


def _panel(cases):
    rows = []
    for period in feed.PERIODS:
        for pair in feed.PAIRS:
            r = cases[period]["pairs"][pair]
            label = f"{period} / {pair}"
            if r["status"] != "OK":
                rows.append([label, *([r["status"]] * 5)])
                continue
            t = r["thresholds"]
            sign, utility = (
                " / ".join(_short(t[mode][key], "cap_bp") for mode in ("common", "independent"))
                for key in CRITERIA
            )
            gaps = " / ".join(_short(t["min_unequal_gap_vs_zero"][k], "gap_bp") for k in CRITERIA)
            span = r["levels"]["100"]["independent_usd"]
            lower, upper = _display(span["low"], ROUND_FLOOR), _display(span["high"], ROUND_CEILING)
            rows.append([label, _display(r["levels"]["0"]["common_usd"]), sign, utility, gaps, f"{lower} до {upper}"])
    main = cases["STRICT"]["pairs"]["H-M"]
    answer = "Граница знака H-M на STRICT неизвестна"
    if main["status"] == "OK":
        common = _short(main["thresholds"]["common"]["sign"], "cap_bp")
        independent = _short(main["thresholds"]["independent"]["sign"], "cap_bp")
        answer = f"В STRICT первый переход знака H-M на общей сетке при {common} б.п., на раздельной при {independent} б.п."
    return {
        "title": "Устойчивость сравнения к цене исполнения на всем пути",
        "answer": answer,
        "columns": [
            "Окно и пара", "Разность при нулевом сдвиге, USD", "Знак общий / разд., б.п.",
            "Порог общий / разд., б.п.", "Разрыв знак / порог, б.п.", "Раздельно до 100 б.п., USD",
        ],
        "rows": rows,
        "note": "Сдвиг цены каждой сделки при комиссии 3 б.п. Порог равен 0,5% годового относительного роста. "
                "Разрыв ищем для разных сдвигов относительно вывода при 0/0. Нет означает отсутствие перехода "
                "на сетке. FLAT содержит условное продолжение",
    }


def study():
    try:
        cases_in = feed.cases()
    except FileNotFoundError:
        cases_in = []
    source = {c["id"]: c for c in cases_in}
    feed.require(len(source) == len(cases_in) and source.keys() <= set(feed.PERIODS), "CASES")
    cases = {}
    for period, expected in feed.PERIODS.items():
        c = source.get(period)
        if c is None:
            cases[period] = _failed_case("UNKNOWN", "MISSING_CASE")
        elif ((c["months"], c["ready"], c["end"]) != expected or c["start"] != feed.START
              or _number(c["open_usd"]) != D(100000)):
            cases[period] = _failed_case("STOP", "INCOMPATIBLE_PERIOD_OR_START")
        else:
            cases[period] = execution(c)
    strict = {pair: _summary_pair(cases["STRICT"], pair) for pair in MAIN_PAIRS}
    flat = {pair: _summary_pair(cases["FLAT"], pair) for pair in MAIN_PAIRS}
    changes = {
        pair: _decimal(D(flat[pair]["zero_usd"]) - D(strict[pair]["zero_usd"]))
        if strict[pair]["status"] == flat[pair]["status"] == "OK" else None
        for pair in MAIN_PAIRS
    }
    return {
        "cases": cases,
        "summary": {
            "status": _status(c["status"] for c in cases.values()),
            "strict": strict,
            "flat": flat,
            "flat_minus_strict_zero_usd": changes,
        },
        "panel": _panel(cases),
    }
