"""Длинные ряды R133 на исходных горизонтах и их видимые опорные точки"""

from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, localcontext

from r188 import feed


ZERO = Decimal(0)
BOOKS = ("H", "B", "M", "E")
START = "1996-12-31"
STRICT_END = "2019-06-28"
FLAT_END = "2021-12-31"
FLOWS = ("fees_usd", "buy_usd", "sell_usd", "exit_usd")
PAIRS = (("H", "M"), ("B", "H"))


def _text(number):
    if number is None:
        return None
    return format(number, "f") if number.as_tuple().exponent <= -8 else f"{number:.8f}"


def _ratio(numerator, denominator, scale=100):
    return scale * numerator / denominator if denominator else None


def _number(value):
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("STOP")
    return value


def _trading(flows):
    fees, buy, sell, exit_sell = flows
    if min(flows) < 0 or exit_sell > sell:
        raise ValueError("STOP")
    gross = buy + sell
    return dict(
        fees_usd=_text(fees),
        buy_usd=_text(buy),
        sell_usd=_text(sell),
        gross_usd=_text(gross),
        exit_usd=_text(exit_sell),
        exit_share_pct=_text(_ratio(exit_sell, sell)),
        fee_per_gross_bp=_text(_ratio(fees, gross, 10_000)),
    )


def _date(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("STOP")
    return value


def _checkpoints(rows, horizon):
    start, end = horizon["start"], horizon["end"]
    prefix = []
    previous_date, previous_month = "", -1
    for row in rows:
        day = _date(row["date"])
        if day > end:
            break
        month = row["months"]
        nav = row["nav_usd"]
        if (
            row["book"] != horizon["book"]
            or day < start
            or day <= previous_date
            or type(month) is not int
            or not previous_month < month <= horizon["months"]
            or (day == start and (month != 0 or row["phase"] != "START"))
            or (horizon["scope"] == "STRICT" and row["phase"] == "FLAT")
            or (nav is not None and _number(nav) < 0)
        ):
            raise ValueError("STOP")
        prefix.append(row)
        if day == end:
            fees = row["cumulative_fees_usd"]
            if (
                month != horizon["months"]
                or (nav is not None and nav != horizon["nav_usd"])
                or (fees is not None and fees != horizon["fees_usd"])
            ):
                raise ValueError("STOP")
            break
        previous_date, previous_month = day, month
    return prefix


def _checkpoint_drawdown(points):
    high = ZERO
    high_day = peak = trough = None
    worst = None
    for row in points:
        nav, day = row["nav_usd"], row["date"]
        if nav >= high:
            high, high_day = nav, day
            if high > 0 and worst is None:
                worst = ZERO
        else:
            loss = 100 * (high - nav) / high
            if loss > worst:
                worst, peak, trough = loss, high_day, day
    return worst, peak, trough


def _history(rows, horizon):
    book, scope, months = horizon["book"], horizon["scope"], horizon["months"]
    start, end = _date(horizon["start"]), _date(horizon["end"])
    nav = _number(horizon["nav_usd"])
    if (
        not isinstance(book, str) or not book
        or scope not in ("STRICT", "FLAT")
        or type(months) is not int or months <= 0
        or start >= end or nav < 0
    ):
        raise ValueError("STOP")
    flows = tuple(_number(horizon[key]) for key in FLOWS)
    checkpoints = _checkpoints(rows, horizon)
    start_nav = None
    if checkpoints and checkpoints[0]["date"] == start:
        start_nav = checkpoints[0]["nav_usd"]
        if start_nav is not None and start_nav != horizon.get("nav_open_usd", start_nav):
            raise ValueError("STOP")
    sampled = sample_peak = sample_trough = None
    if (
        start_nav is not None
        and checkpoints[-1]["date"] == end
        and all(row["nav_usd"] is not None for row in checkpoints)
    ):
        sampled, sample_peak, sample_trough = _checkpoint_drawdown(checkpoints)
    rate = horizon["max_drawdown"]
    peak, trough = horizon["drawdown_peak"], horizon["drawdown_trough"]
    monthly = None
    if rate is not None:
        if not 0 <= _number(rate) <= 1:
            raise ValueError("STOP")
        if rate and any(d is not None and not start <= _date(d) <= end for d in (peak, trough)):
            raise ValueError("STOP")
        if rate and peak is not None and trough is not None and peak >= trough:
            raise ValueError("STOP")
        monthly = 100 * rate
    if not rate:
        peak = trough = None
    complete_monthly = monthly is not None and (
        monthly == 0 or (peak is not None and trough is not None)
    )
    return_pct = _ratio(nav - start_nav, start_nav) if start_nav is not None else None
    return {
        "status": "OK" if complete_monthly and sampled is not None and return_pct is not None else "UNKNOWN",
        "book": book,
        "scope": scope,
        "start": start,
        "end": end,
        "months": months,
        "checkpoints": len(checkpoints),
        "start_nav_usd": _text(start_nav),
        "end_nav_usd": _text(nav),
        "return_pct": _text(return_pct),
        **_trading(flows),
        "reported_turnover": _text(horizon.get("turnover")),
        "ready_months": horizon.get("ready_months"),
        "cash_rule_months": horizon.get("cash_rule_months"),
        "substitutions": horizon.get("substitutions"),
        "drawdown_pct": _text(monthly),
        "peak": peak,
        "trough": trough,
        "checkpoint_drawdown_pct": _text(sampled),
        "checkpoint_peak": sample_peak,
        "checkpoint_trough": sample_trough,
        "drawdown_gap_pp": _text(monthly - sampled) if monthly is not None and sampled is not None else None,
    }


def history(rows, horizon):
    """Сравнить опубликованную просадку с просадкой до той же границы по опорным точкам"""
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 50, ROUND_HALF_EVEN
        try:
            return _history(rows, horizon)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError("STOP") from None


def _continuation(strict, flat):
    opening, closing = strict["nav_usd"], flat["nav_usd"]
    flows = tuple(flat[key] - strict[key] for key in FLOWS)
    return {
        "book": flat["book"],
        "start": strict["end"],
        "end": flat["end"],
        "months": flat["months"] - strict["months"],
        "start_nav_usd": _text(opening),
        "end_nav_usd": _text(closing),
        "nav_change_usd": _text(closing - opening),
        "return_pct": _text(_ratio(closing - opening, opening)),
        **_trading(flows),
        "substitutions": flat["substitutions"] - strict["substitutions"],
    }


def _log_spread(left_start, left_end, right_start, right_end):
    if not all(x is not None and x > 0 for x in (left_start, left_end, right_start, right_end)):
        return None
    return 10_000 * ((left_end * right_start) / (left_start * right_end)).ln()


def _pair(left, right, strict, flat, strict_reports):
    left_open = strict_reports[left]["start_nav_usd"]
    right_open = strict_reports[right]["start_nav_usd"]
    l0 = Decimal(left_open) if left_open is not None else None
    r0 = Decimal(right_open) if right_open is not None else None
    l1, r1 = strict[left]["nav_usd"], strict[right]["nav_usd"]
    l2, r2 = flat[left]["nav_usd"], flat[right]["nav_usd"]
    return {
        "pair": f"{left}-{right}",
        "strict_270": {
            "nav_diff_usd": _text(l1 - r1),
            "log_diff_bp": _text(_log_spread(l0, l1, r0, r1)),
        },
        "flat_300": {
            "nav_diff_usd": _text(l2 - r2),
            "log_diff_bp": _text(_log_spread(l0, l2, r0, r2)),
        },
        "continuation_30": {
            "nav_diff_change_usd": _text((l2 - l1) - (r2 - r1)),
            "log_diff_change_bp": _text(_log_spread(l1, l2, r1, r2)),
        },
    }


def study():
    """Связать опубликованные горизонты только внутри тех же четырех книг"""
    paths = feed.paths("R133")
    horizons = feed.horizons()
    indexed = {(h["scope"], h["book"]): h for h in horizons}
    if set(paths) != set(BOOKS) or len(horizons) != len(indexed) or set(indexed) != {
        (scope, book) for scope in ("STRICT", "FLAT") for book in BOOKS
    }:
        raise ValueError("STOP")
    strict_raw = {book: indexed["STRICT", book] for book in BOOKS}
    flat_raw = {book: indexed["FLAT", book] for book in BOOKS}
    for by_book, end, months in ((strict_raw, STRICT_END, 270), (flat_raw, FLAT_END, 300)):
        if any((h["start"], h["end"], h["months"]) != (START, end, months) for h in by_book.values()):
            raise ValueError("STOP")

    strict = {book: history(paths[book], strict_raw[book]) for book in BOOKS}
    flat = {book: history(paths[book], flat_raw[book]) for book in BOOKS}
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 50, ROUND_HALF_EVEN
        continuation = {book: _continuation(strict_raw[book], flat_raw[book]) for book in BOOKS}
        pairs = [_pair(left, right, strict_raw, flat_raw, strict) for left, right in PAIRS]
    complete = all(
        report["status"] == "OK" and report["checkpoints"] == count
        for by_book, count in ((strict, 24), (flat, 27)) for report in by_book.values()
    )
    return {
        "status": "OK" if complete else "UNKNOWN",
        "panel": "R133",
        "strict_270": strict,
        "flat_300": flat,
        "continuation_30": continuation,
        "pair_differences": pairs,
    }
