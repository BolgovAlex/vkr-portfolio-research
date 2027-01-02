"""Таблица четырех счетов и три численных критерия S01"""

from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r215 import feed


HURDLE = D("1.005")
GROWTH_PCT = (HURDLE - 1) * 100
TURN_LIMIT = D(25)
DD_LIMIT = D(5)
QUANTUM = D("1e-18")
CRITERIA = ("growth", "turn", "dd")
STRATEGIES = {
    "H": "Исторический Келли",
    "B": "Келли с бустингом",
    "M": "Календарный Марковиц R131, штраф 1,5 дисперсии",
    "E": "Равные веса",
}


def _decimal(value):
    if value is None or value == "":
        return None
    number = D(value)
    feed.require(number.is_finite(), "конечное число")
    return number


def _serial(row):
    return {k: format(v, "f") if isinstance(v, D) else v for k, v in row.items()}


def _interval(bounds):
    low = bounds[0].quantize(QUANTUM, rounding=ROUND_FLOOR)
    high = bounds[1].quantize(QUANTUM, rounding=ROUND_CEILING)
    return dict(low=format(low, "f"), high=format(high, "f"))


def _difference(left, right):
    if left is None or right is None:
        return None
    return left - right


def _band(book):
    source = book.get("fee10_usd") or {}
    lo, hi = (_decimal(source.get(k)) for k in ("low", "high"))
    if lo is None or hi is None:
        return None
    feed.require(0 < lo <= hi, "границы капитала при 10 б.п.")
    return lo, hi


def _book(source, book, months, opened):
    nav = _decimal(source.get("nav_usd"))
    cagr = _decimal(source.get("cagr"))
    dd = _decimal(source.get("max_drawdown"))
    turn = _decimal(source.get("turnover"))
    fees = _decimal(source.get("fees_usd"))
    substitutions = source.get("substitutions")
    feed.require(nav is None or nav > 0, "капитал")
    feed.require(dd is None or 0 <= dd <= 1, "просадка")
    feed.require(turn is None or turn >= 0, "оборот")
    feed.require(fees is None or fees >= 0, "комиссия")
    feed.require(
        substitutions is None or (type(substitutions) is int and substitutions >= 0),
        "число подстановок",
    )
    row = dict(
        strategy=STRATEGIES[book], nav_usd=nav, gain_usd=_difference(nav, opened),
        cagr_pct=None if cagr is None else cagr * 100,
        dd_pct=None if dd is None else dd * 100,
        drawdown_peak=source.get("drawdown_peak"), drawdown_trough=source.get("drawdown_trough"),
        turn_pct=None if turn is None or months is None else turn * 1200 / months,
        fees_usd=fees, substitutions=substitutions,
    )
    essential = ("nav_usd", "gain_usd", "cagr_pct", "dd_pct", "turn_pct", "fees_usd", "substitutions")
    row["status"] = "OK" if all(row[k] is not None for k in essential) else "UNKNOWN"
    if row["status"] == "UNKNOWN":
        row["reason"] = "MISSING_BOOK_METRIC"
    return row


def _base(c, pair, left, right, months):
    fields = ("nav_usd", "turn_pct", "dd_pct")
    if all(book[k] is not None for book in (left, right) for k in fields):
        return feed.compare(c, pair)

    a, b = left["nav_usd"], right["nav_usd"]
    result = dict(delta_usd=_difference(a, b), total_log_bp=None, mean_bp=None, year_pct=None)
    if a is not None and b is not None and months is not None:
        result.update(feed.relative(a, b, months))
    return dict(
        result, turn_pp=_difference(left["turn_pct"], right["turn_pct"]),
        dd_pp=_difference(left["dd_pct"], right["dd_pct"]),
    )


def _point_status(margin):
    if margin is None:
        return "UNKNOWN"
    return "PASS" if margin >= 0 else "FAIL"


def _direct_interval(c, pair):
    entry = (c.get("direct") or {}).get(pair) or {}
    row = (entry.get("intervals") or {}).get("6") or {}
    lo, hi = (_decimal(row.get(k)) for k in ("lower_bps", "upper_bps"))
    if lo is None or hi is None:
        return dict(status="UNKNOWN", reason="NO_DIRECT_BLOCK6_INTERVAL")
    feed.require(lo <= hi, "границы прямого интервала")
    return dict(
        status="AVAILABLE", block_months=6, interval_bp=_interval((lo, hi)),
        growth_rule=row.get("growth_rule"),
    )


def _fee10(left, right, months, target):
    if left is None or right is None or target is None:
        return dict(
            fee10_year_pct=None, fee10_delta_usd=None, fee10_shortfall_usd=None,
            fee10_growth_status="UNKNOWN", fee10_reason="MISSING_CAPITAL_BAND",
        )
    a0, a1 = left
    b0, b1 = right
    low, high = feed.relative(a0, b1, months), feed.relative(a1, b0, months)
    need = b0 * target - a1, b1 * target - a0
    if need[1] <= 0:
        growth = "PASS"
    elif need[0] > 0:
        growth = "FAIL"
    else:
        growth = "UNKNOWN"
    return dict(
        fee10_year_pct=_interval((low["year_pct"], high["year_pct"])),
        fee10_delta_usd=_interval((low["delta_usd"], high["delta_usd"])),
        fee10_shortfall_usd=_interval(tuple(max(D(0), v) for v in need)),
        fee10_growth_status=growth,
    )


def _pair(c, pair, books, bands, months, target):
    left, right = pair.split("-")
    x, y = books[left], books[right]
    base = _base(c, pair, x, y, months)
    a, b = x["nav_usd"], y["nav_usd"]
    need = b * target - a if a is not None and b is not None and target is not None else None
    growth = D(0) if need == 0 else _difference(base["year_pct"], GROWTH_PCT)
    margins = dict(
        growth_margin_pp=growth, turn_margin_pp=_difference(TURN_LIMIT, base["turn_pp"]),
        dd_margin_pp=_difference(DD_LIMIT, base["dd_pp"]),
    )
    checks = dict(
        growth_status=_point_status(None if need is None else -need),
        turn_status=_point_status(margins["turn_margin_pp"]),
        dd_status=_point_status(margins["dd_margin_pp"]),
    )
    fee10 = _fee10(bands[left], bands[right], months, target)
    failed = [k for k in CRITERIA if checks[k + "_status"] == "FAIL"]
    missing = any(check == "UNKNOWN" for check in checks.values()) or fee10["fee10_year_pct"] is None
    row = dict(
        _serial(dict(base, **margins, shortfall_usd=None if need is None else max(D(0), need))),
        **checks, **fee10, failed_criteria=failed, direct_interval=_direct_interval(c, pair),
        status="UNKNOWN" if missing else "OK",
    )
    if missing:
        row["reason"] = "MISSING_BASE_OR_FEE10_METRIC"
    return row


def _compare_widths(bands, months):
    left, common, right = (bands[k] for k in ("B", "H", "M"))
    if left is None or common is None or right is None or months is None:
        return dict(status="UNKNOWN", reason="MISSING_CAPITAL_BAND")
    a0, a1 = left
    h0, h1 = common
    b0, b1 = right

    direct_usd = (a0 - b1, a1 - b0)
    h_width = h1 - h0
    via_usd = (direct_usd[0] - h_width, direct_usd[1] + h_width)
    direct_year = (feed.relative(a0, b1, months)["year_pct"],
                   feed.relative(a1, b0, months)["year_pct"])
    via_year = (feed.relative(a0 * h0, b1 * h1, months)["year_pct"],
                feed.relative(a1 * h1, b0 * h0, months)["year_pct"])

    d_usd, v_usd = direct_usd[1] - direct_usd[0], via_usd[1] - via_usd[0]
    d_pp, v_pp = direct_year[1] - direct_year[0], via_year[1] - via_year[0]
    return dict(
        status="OK", naive_delta_usd=_interval(via_usd), naive_year_pct=_interval(via_year),
        **_serial(dict(
            direct_width_usd=d_usd, naive_width_usd=v_usd, excess_width_usd=v_usd - d_usd,
            direct_width_year_pp=d_pp, naive_width_year_pp=v_pp, excess_width_year_pp=v_pp - d_pp,
        )),
    )


def _failures(pairs):
    groups = {str(n): [] for n in range(4)}
    groups["unknown"] = []
    for pair, row in pairs.items():
        unknown = any(row[k + "_status"] == "UNKNOWN" for k in CRITERIA)
        key = "unknown" if unknown else str(len(row["failed_criteria"]))
        groups[key].append(pair)
    return groups


def decision(c):
    """Точечные проверки на 3 б.п. и границы капитала на 10 б.п."""
    with localcontext() as ctx:
        ctx.prec = 55
        months = c.get("months")
        if months is not None:
            feed.require(type(months) is int and months > 0, "число месяцев")
        ready, end = c.get("ready"), c.get("end")
        expected = feed.PERIODS.get(c.get("id"))
        if expected is not None:
            feed.require(all(v is None or v == e for v, e in zip((months, ready, end), expected)),
                         "границы окна")
        opened = _decimal(c.get("open_usd"))
        feed.require(opened is None or opened == 100_000, "начальный капитал")
        if c.get("start") is not None:
            feed.require(c["start"] == feed.START, "начало счета")
        target = HURDLE ** (D(months) / 12) if months is not None else None

        sources = c.get("books") or {}
        books = {k: _book(sources.get(k) or {}, k, months, opened) for k in feed.BOOKS}
        bands = {k: _band(sources.get(k) or {}) for k in feed.BOOKS}
        pairs = {pair: _pair(c, pair, books, bands, months, target) for pair in feed.PAIRS}
        complete = all(row["status"] == "OK" for row in (*books.values(), *pairs.values()))
        result = dict(
            status="OK" if complete else "UNKNOWN",
            months=months, ready=ready, cash=c.get("cash"),
            start=c.get("start"), end=end, open_usd=None if opened is None else format(opened, "f"),
            books={k: _serial(row) for k, row in books.items()}, pairs=pairs,
            failed_criteria_counts=_failures(pairs),
            b_m_fee10_via_h=_compare_widths(bands, months),
            annual_var=dict(status="UNKNOWN", reason="NO_ADAPTIVE_ANNUAL_VAR"),
            fee10_other_criteria=dict(status="UNKNOWN", reason="FEE10_INPUT_HAS_TERMINAL_CAPITAL_ONLY"),
        )
        if not complete:
            result["reason"] = "MISSING_INPUT"
        return result


def _pair_summary(row):
    return {k: row[k] for k in (
        "delta_usd", "year_pct", "failed_criteria", "shortfall_usd",
        "fee10_delta_usd", "fee10_year_pct", "fee10_shortfall_usd", "fee10_growth_status",
        "direct_interval",
    )}


def _window_change(strict, flat):
    changes = {}
    for pair in ("B-M", "H-M"):
        early, late = (case["pairs"][pair] for case in (strict, flat))
        stats = (("delta_usd", "delta_change_usd"), ("mean_bp", "mean_change_bp"),
                 ("year_pct", "year_change_pp"))
        changes[pair] = dict(
            _serial({out: _difference(_decimal(late[k]), _decimal(early[k])) for k, out in stats}),
            failed_criteria_strict=early["failed_criteria"], failed_criteria_flat=late["failed_criteria"],
        )
    changes["changed_point_checks"] = [
        pair for pair in feed.PAIRS
        if any(strict["pairs"][pair][k + "_status"] != flat["pairs"][pair][k + "_status"] for k in CRITERIA)
    ]
    changes["changed_fee10_growth"] = [
        pair for pair in feed.PAIRS
        if strict["pairs"][pair]["fee10_growth_status"] != flat["pairs"][pair]["fee10_growth_status"]
    ]
    return changes


def _display(value):
    if value is None:
        return "UNKNOWN"
    return f"{D(value):,.2f}".replace(",", " ").replace(".", ",")


def _panel(cases):
    strict = cases["STRICT"]["pairs"]
    rows = []
    for period, case in cases.items():
        for book, row in case["books"].items():
            capital = f'{_display(row["nav_usd"])} / {_display(row["gain_usd"])}'
            rows.append([
                f"{period} {book}", capital, _display(row["cagr_pct"]), _display(row["dd_pct"]),
                _display(row["turn_pct"]), _display(row["fees_usd"]),
            ])
    return dict(
        title="Четыре портфеля США от общего старта",
        answer=(
            f'На 270 месяцах STRICT разность B-M равна {_display(strict["B-M"]["delta_usd"])} USD, '
            f'разность H-M равна {_display(strict["H-M"]["delta_usd"])} USD'
        ),
        columns=[
            "Окно и счет", "Капитал / прирост, USD", "Годовой темп, %",
            "Макс. просадка, %", "Годовой оборот, %", "Комиссии, USD",
        ],
        rows=rows,
        note=(
            "Старт каждого счета 100 000 USD, комиссия 3 б.п. на сторону. "
            "Оборот приведен к году по всем месяцам. Просадка по месячным отметкам. "
            "M - календарный Марковиц длинного опыта R131 со штрафом в 1,5 дисперсии. "
            "STRICT содержит 270 месяцев, FLAT - 300 с условным продолжением"
        ),
    )


def study():
    cases = {c["id"]: decision(c) for c in feed.cases()}
    summary = {
        period: {
            **{pair: _pair_summary(case["pairs"][pair]) for pair in ("B-M", "H-M")},
            "failed_criteria_counts": case["failed_criteria_counts"],
            "b_m_fee10_via_h": case["b_m_fee10_via_h"],
        }
        for period, case in cases.items()
    }
    with localcontext() as ctx:
        ctx.prec = 55
        summary["window_change"] = _window_change(cases["STRICT"], cases["FLAT"])
    return dict(cases=cases, summary=summary, panel=_panel(cases))
