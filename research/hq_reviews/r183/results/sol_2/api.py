"""Годовые границы истории US-1997-2021 по двум общим таблицам"""

from collections import Counter
from datetime import date
from fractions import Fraction
from itertools import groupby

from r183 import feed


_YEARS = range(1997, 2022)
_MIN_HISTORY = 36
_MAX_HISTORY = 60
_PERCENT_SCALE = 1_000_000


def _iso_day(value):
    if not isinstance(value, str):
        raise ValueError("Нужна дата ISO")
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("Нужна дата ISO")
    return day


def _closing_year(rows):
    if len(rows) != 12:
        raise ValueError("Нужны двенадцать закрытий")
    starts = [_iso_day(r["signal"]["day"]) for r in rows]
    ends = [_iso_day(r["after"]["end"]) for r in rows]
    y = ends[0].year
    if [(d.year, d.month) for d in ends] != [(y, m) for m in range(1, 13)]:
        raise ValueError("Неполный, смешанный или неупорядоченный год")
    if (starts[0].year, starts[0].month) != (y - 1, 12) or starts[1:] != ends[:-1]:
        raise ValueError("Нарушена связь сигналов и закрытий")
    if any(r["after"].get("day", r["signal"]["day"]) != r["signal"]["day"] for r in rows):
        raise ValueError("Сигнал и исход относятся к разным датам")
    return y


def _share(count, total):
    if not total:
        return {"count": count, "denominator": 0, "pct": None, "status": "NO_DENOMINATOR"}
    scaled = round(Fraction(100 * _PERCENT_SCALE * count, total))
    integer, decimal = divmod(scaled, _PERCENT_SCALE)
    return {"count": count, "denominator": total, "pct": f"{integer}.{decimal:06}", "status": "COUNTED"}


def _history(months):
    return {
        "min": min(months),
        "max": max(months),
        "signals_at_least_36": sum(n >= _MIN_HISTORY for n in months),
        "signals_at_60": months.count(_MAX_HISTORY),
    }


def _snapshot(r):
    s, a = r["signal"], r["after"]
    return {
        "signal": {
            k: s[k] for k in ("day", "common", "good", "hm", "ready", "reason", "strict_in")
        },
        "after": {
            **{k: a[k] for k in ("end", "exits", "strict_out", "covered", "priced", "transfer", "clear")},
            "entry_status": "IN_SCOPE" if a["covered"] else "OUTSIDE_SCOPE",
        },
    }


def _index_outcomes(signals, after):
    members = sum(s["members"] for s in signals)
    exits = sum(a["exits"] for a in after)
    missing_exit = sum(a["missing_exit"] for a in after)
    return {
        "members": members,
        "exits": exits,
        "missing": sum(a["missing"] for a in after),
        "missing_exit": missing_exit,
        "exit_missing": _share(missing_exit, exits),
    }


def _entry_counts(after):
    covered = [a for a in after if a["covered"]]
    priced = [a for a in covered if a["priced"]]
    transferred = [a for a in priced if a["transfer"]]
    clear = [a for a in transferred if a["clear"]]
    n_covered, n_priced, n_transferred, n_clear = map(len, (covered, priced, transferred, clear))
    return {
        "uncovered": len(after) - n_covered,
        "priced": n_priced,
        "no_full_price": n_covered - n_priced,
        "no_transfer_after_price": n_priced - n_transferred,
        "not_clear_after_price_transfer": n_transferred - n_clear,
        "priced_transfer_share": _share(n_transferred, n_covered),
        "clear_entries_share": _share(n_clear, n_covered),
    }


def year(rows) -> dict:
    """Посчитать один полный год по дате закрытия каждого перехода"""
    rows = tuple(rows)
    y = _closing_year(rows)
    signals = [r["signal"] for r in rows]
    after = [r["after"] for r in rows]
    strict_in = [s["strict_in"] for s in signals]
    strict_out = [a["strict_out"] for a in after]
    if strict_in[1:] != strict_out[:-1] or any(
        not before and close for before, close in zip(strict_in, strict_out, strict=True)
    ):
        raise ValueError("Нарушен перенос строгой фазы")
    ready = [s["ready"] for s in signals]
    entries = _entry_counts(after)
    broad = sum(s["broad"] for s in signals)
    p60 = sum(s["p60"] for s in signals)
    boundary = next((
        {"day": s["day"], "end": a["end"]}
        for s, a in zip(signals, after, strict=True) if s["strict_in"] and not a["strict_out"]
    ), None)
    return {
        "year": y,
        "months": len(rows),
        "ready": sum(ready),
        "cash_decisions": len(rows) - sum(ready),
        "strict_in": sum(strict_in),
        "strict_out": sum(strict_out),
        "dependent_closes": len(rows) - sum(strict_out),
        "strict_active": sum(admitted and strict for admitted, strict in zip(ready, strict_out, strict=True)),
        "covered": len(rows) - entries["uncovered"],
        "priced_transfer": entries["priced_transfer_share"]["count"],
        "clear_entries": entries["clear_entries_share"]["count"],
        "whole_account": "STOP",
        "broad_history": {"full": broad, "p60": p60, "p60_share": _share(p60, broad)},
        "index_history": {
            "common": _history([s["common"] for s in signals]),
            "good": _history([s["good"] for s in signals]),
            "hm": sum(s["hm"] for s in signals),
            "cash_reasons": dict(sorted(Counter(s["reason"] for s in signals if not s["ready"]).items())),
        },
        "index_outcomes": _index_outcomes(signals, after),
        "entries": entries,
        "phase_boundary": {
            "status": "FIRST_DEPENDENT" if boundary else "NO_CHANGE",
            "first_dependent": boundary,
        },
        "first": _snapshot(rows[0]),
        "last": _snapshot(rows[-1]),
    }


def _full_years(years, field):
    full = []
    start = None
    best = None
    for r in years:
        if r[field] != r["months"]:
            start = None
            continue
        y = r["year"]
        full.append(y)
        if start is None:
            start = y
        length = y - start + 1
        if best is None or length > best["years"]:
            best = {"start": start, "finish": y, "years": length}
    return {"years": full, "longest": best, "status": "COUNTED" if full else "NO_FULL_YEARS"}


def study() -> dict:
    years = [
        year(block)
        for _, block in groupby(feed.cases(), key=lambda r: r["after"]["end"][:4])
    ]
    if [r["year"] for r in years] != list(_YEARS):
        raise ValueError("Неполный календарь публикации")
    totals = {
        field: sum(r[field] for r in years)
        for field in (
            "months", "ready", "cash_decisions", "strict_in", "strict_out", "strict_active",
            "dependent_closes", "covered", "priced_transfer", "clear_entries",
        )
    }
    return {
        "version": feed.VERSION,
        "totals": totals,
        "years": years,
        "full_choice": _full_years(years, "ready"),
        "full_strict_choice": _full_years(years, "strict_active"),
        "training_eligible_signals": sum(r["index_history"]["good"]["signals_at_least_36"] for r in years),
        "entry_years": {
            "outside_scope": [r["year"] for r in years if r["covered"] == 0],
            "partial_scope": [r["year"] for r in years if 0 < r["covered"] < r["months"]],
            "in_scope_no_clear_entries": [
                r["year"] for r in years if r["covered"] > 0 and r["clear_entries"] == 0
            ],
        },
        "whole_account": "STOP",
    }
