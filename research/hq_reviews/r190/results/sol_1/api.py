"""Ориентиры оборота и просадки для опубликованных счетов R190."""

from datetime import date
from decimal import Decimal as D, localcontext

from r190 import feed


HORIZONS = {"STRICT": 270, "FLAT": 300}
CANDIDATES = ("H", "B", "E")
TURNOVER_LIMIT_PP = 25
DRAWDOWN_LIMIT_PP = 5


def _number(value):
    return format(value, ".12f")


def _account(rows, books):
    if not isinstance(rows, dict) or set(rows) != set(feed.SCOPES):
        raise ValueError("STOP scope")
    strict, flat = (rows[scope] for scope in feed.SCOPES)
    if not isinstance(strict, dict) or not isinstance(flat, dict):
        raise ValueError("STOP scope")
    book = strict.get("book")
    if book not in books or flat.get("book") != book:
        raise ValueError("STOP book")
    ends = []
    for scope, row in zip(feed.SCOPES, (strict, flat)):
        months = row.get("months")
        if row.get("scope") != scope or type(months) is not int or months != HORIZONS[scope]:
            raise ValueError("STOP horizon")
        try:
            end = date.fromisoformat(row["end"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("STOP calendar") from None
        if row["end"] != end.isoformat():
            raise ValueError("STOP calendar")
        ends.append(end)
        turnover, drawdown = row.get("turnover"), row.get("max_drawdown")
        if any(not isinstance(value, D) or not value.is_finite()
               for value in (turnover, drawdown)):
            raise ValueError("STOP values")
        if turnover < 0 or not 0 <= drawdown <= 1:
            raise ValueError("STOP values")
    if ends[0] >= ends[1]:
        raise ValueError("STOP calendar")
    for field in ("turnover", "max_drawdown"):
        if flat[field] < strict[field]:
            raise ValueError(f"STOP {field}")
    return book


def _row(candidate, reference):
    months = candidate["months"]
    turnover_gap = (candidate["turnover"] - reference["turnover"]) * 1200 / months
    drawdown_gap = (candidate["max_drawdown"] - reference["max_drawdown"]) * 100
    return {
        "scope": candidate["scope"],
        "months": months,
        "end": candidate["end"],
        "turnover_pct": candidate["turnover"] * 1200 / months,
        "turnover_gap_pp": turnover_gap,
        "turnover_buffer_pp": TURNOVER_LIMIT_PP - turnover_gap,
        "drawdown_pct": candidate["max_drawdown"] * 100,
        "drawdown_gap_pp": drawdown_gap,
        "drawdown_buffer_pp": DRAWDOWN_LIMIT_PP - drawdown_gap,
        "turnover_pass": turnover_gap <= TURNOVER_LIMIT_PP,
        "drawdown_pass": drawdown_gap <= DRAWDOWN_LIMIT_PP,
    }


def limits(candidate, reference):
    """Сравнить кандидата с M и вывести границы продолжения строгого участка."""
    book = _account(candidate, CANDIDATES)
    _account(reference, ("M",))
    if any(candidate[scope]["end"] != reference[scope]["end"] for scope in feed.SCOPES):
        raise ValueError("STOP calendar")

    with localcontext() as ctx:
        ctx.prec = 70
        rows = [_row(candidate[scope], reference[scope]) for scope in feed.SCOPES]
        strict, flat = rows
        strict_sum_gap = candidate["STRICT"]["turnover"] - reference["STRICT"]["turnover"]
        flat_sum_gap = candidate["FLAT"]["turnover"] - reference["FLAT"]["turnover"]
        remaining = D(TURNOVER_LIMIT_PP * flat["months"]) / 1200 - strict_sum_gap
        actual = flat_sum_gap - strict_sum_gap

        m_strict_drawdown = reference["STRICT"]["max_drawdown"] * 100
        minimum_m = max(m_strict_drawdown, strict["drawdown_pct"] - DRAWDOWN_LIMIT_PP)
        return {
            "book": book,
            "rows": [{key: _number(value) if isinstance(value, D) else value
                      for key, value in row.items()} for row in rows],
            "remaining_turnover_gap": _number(remaining),
            "actual_turnover_gap": _number(actual),
            "minimum_m_drawdown_pct": _number(minimum_m),
            "minimum_m_drawdown_increase_pp": _number(minimum_m - m_strict_drawdown),
            "change_turnover_buffer_pp": _number(flat["turnover_buffer_pp"] - strict["turnover_buffer_pp"]),
            "change_drawdown_buffer_pp": _number(flat["drawdown_buffer_pp"] - strict["drawdown_buffer_pp"]),
        }


def study():
    accounts = feed.accounts()
    risks = feed.risks()
    known_windows = HORIZONS["STRICT"] - 11
    total_windows = HORIZONS["FLAT"] - 11
    annual = {}
    for book in feed.BOOKS:
        risk = risks[book]
        if (
            risk["book"] != book or risk["windows"] != known_windows
            or not 0 <= risk["above_25"] <= risk["drawdowns"] <= known_windows
        ):
            raise ValueError("STOP annual risk")
        annual[book] = {key: risk[key] for key in ("above_25", "drawdowns", "var_vs_25")}

    reference = accounts["M"]
    with localcontext() as ctx:
        ctx.prec = 70
        return {
            "comparisons": {f"{book}-M": limits(accounts[book], reference) for book in CANDIDATES},
            "reference_turnover_pct": {
                scope: _number(reference[scope]["turnover"] * 1200 / reference[scope]["months"])
                for scope in feed.SCOPES
            },
            "reference_drawdown_pct": {
                scope: _number(reference[scope]["max_drawdown"] * 100)
                for scope in feed.SCOPES
            },
            "annual_risk": {
                "strict_windows": known_windows,
                "calendar_windows": total_windows,
                "unknown_windows": total_windows - known_windows,
                "books": annual,
                "adaptive_var": "UNKNOWN",
            },
            "s01_status": "UNKNOWN",
        }
