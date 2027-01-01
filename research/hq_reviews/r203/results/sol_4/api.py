"""Цена исполнения и цена неполученных акций в сохраненных решениях R203"""

from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
import sys

reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r203 import feed


def _bounds(constant, coeff):
    lo = None if any(q < 0 for q in coeff.values()) else constant
    hi = None if any(q > 0 for q in coeff.values()) else constant
    return lo, hi


def _form(constant, coeff):
    lo, hi = _bounds(constant, coeff)
    if lo is not None and lo > 0:
        sign = "POS"
    elif hi is not None and hi < 0:
        sign = "NEG"
    elif lo == hi == 0:
        sign = "ZERO"
    else:
        sign = "UNKNOWN"
    return {"constant": constant, "coeff": coeff, "exact": constant if not coeff else None, "sign": sign}


def _reversal(execution_cost, submission):
    lo, hi = _bounds(submission["constant"], submission["coeff"])
    if execution_cost < 0:
        lo, hi = -hi if hi is not None else None, -lo if lo is not None else None
    if execution_cost == 0 or lo is not None and lo >= 0:
        return "NO"
    return "YES" if hi is not None and hi < 0 else "UNKNOWN"


def _bp(amount, basis):
    return str(feed.bp(amount, basis)) if amount is not None and basis else None


def _line_parts(row, end):
    n, s, q, m, limit, p, f, v = (row[k] for k in ("n", "sent", "q", "m", "limit", "price", "fee", "v"))
    feed.require(
        all(type(x) is int for x in (n, s, q, m, f)) and m > 0 and f >= 0
        and abs(q) <= abs(s) <= abs(n) and s * n >= 0 and q * s >= 0
        and ((s == 0 and limit is None) or (s != 0 and type(limit) is int and limit > 0))
        and (v is None or type(v) is int and v > 0),
        "количество или отметка",
    )
    if q:
        feed.require(
            type(p) is int and p > 0 and q * (p - limit) <= 0
            and 10_000 * f == 3 * abs(q) * p,
            "цена или комиссия исполнения",
        )
    else:
        feed.require(p is None and f == 0, "нулевой ответ")

    gap = q * (p - m) if q else 0
    unfilled = s - q
    term = None
    if unfilled:
        if v is None:
            term = _form(-unfilled * m, {f"{end}/{row['security']}": unfilled})
        else:
            term = _form(unfilled * (v - m), {})
    return gap, term


def execution(c):
    """Разобрать один закрытый архивный пакет без подстановки следующих цен"""
    try:
        cap, phase, end = c["start"], c["phase"], c["end"]
        signal, execution_date, book = c["signal"], c["execution"], c["book"]
        feed.require(c["fills"].keys() <= c["positions"].keys(), "ответ без заявки")
        rows = list(feed.lines(c))
    except KeyError:
        raise ValueError("UNKNOWN нет этапа или поля архива") from None
    feed.require(
        type(cap) is int and cap >= 0 and signal < execution_date <= end
        and book in feed.BOOKS and phase in ("MODEL", "PLAN_CLOSE_3")
        and (phase == "PLAN_CLOSE_3") == (end >= feed.FIRST_SCENARIO),
        "капитал или календарь",
    )

    orders, rejected_lines, unsubmitted, coeff = {}, {}, {}, {}
    price_gap = fees = sent_notional = filled_notional = constant = 0
    for row in rows:
        name, s, q, m = (row[k] for k in ("security", "sent", "q", "m"))
        gap, term = _line_parts(row, end)
        if row["n"] != s:
            unsubmitted[name] = row["n"] - s
        if not s:
            continue

        fee = row["fee"]
        sent_value, filled_value = abs(s) * m, abs(q) * m
        sent_notional += sent_value
        filled_notional += filled_value
        price_gap += gap
        fees += fee
        orders[name] = {
            "signal": {"sent": s, "mark": m, "limit": row["limit"]},
            "reply": {
                "qty": q,
                "price": row["price"],
                "fee": fee,
                "status": "REFUSED" if q == 0 else "PARTIAL" if q != s else "FILLED",
            },
            "sent_notional": sent_value,
            "filled_notional": filled_value,
            "price_gap": gap,
            "execution": gap + fee,
        }
        if term is not None:
            constant += term["constant"]
            coeff.update(term["coeff"])
            rejected_lines[name] = {
                "qty": s - q,
                "mark": m,
                "review_mark": row["v"],
                "rejected": term,
            }

    cost = price_gap + fees
    rejected = _form(constant, coeff)
    submission = _form(constant + cost, coeff)
    return {
        "status": feed.PASS,
        "book": book,
        "signal": signal,
        "execution_date": execution_date,
        "end": end,
        "phase": phase,
        "start": cap,
        "position_count": len(rows),
        "price_gap": price_gap,
        "fees": fees,
        "execution": cost,
        "rejected": rejected,
        "submission": submission,
        "reversal": _reversal(cost, submission),
        "sent_notional": sent_notional,
        "filled_notional": filled_notional,
        "bp_filled": {k: _bp(v, filled_notional) for k, v in (("price_gap", price_gap), ("fees", fees), ("execution", cost))},
        "bp_nav": {
            k: _bp(v, cap)
            for k, v in (
                ("price_gap", price_gap), ("fees", fees), ("execution", cost),
                ("rejected", rejected["exact"]), ("submission", submission["exact"]),
            )
        },
        "orders": orders,
        "rejected_lines": rejected_lines,
        "unsubmitted_qty": unsubmitted,
    }


def _counts(cases):
    orders = Counter(r["reply"]["status"] for c in cases for r in c["orders"].values())
    flips = Counter(c["reversal"] for c in cases)
    return {
        "decisions": len(cases),
        "position_rows": sum(c["position_count"] for c in cases),
        "orders": orders.total(),
        "filled": orders["FILLED"] + orders["PARTIAL"],
        "partial": orders["PARTIAL"],
        "refused": orders["REFUSED"],
        "unsubmitted_rows": sum(len(c["unsubmitted_qty"]) for c in cases),
        "target_gap_rows": sum(len(c["unsubmitted_qty"].keys() | c["rejected_lines"].keys()) for c in cases),
        "both_cut_and_rejection": sum(
            len(c["unsubmitted_qty"].keys() & c["rejected_lines"].keys()) for c in cases
        ),
        "rejected_missing_marks": sum(len(c["rejected"]["coeff"]) for c in cases),
        "rejected_exact": sum(c["rejected"]["exact"] is not None for c in cases),
        "reversal": {k: flips[k] for k in ("YES", "NO", "UNKNOWN")},
    }


def _compare_bases(cases):
    by_signal = defaultdict(dict)
    for key, c in cases.items():
        by_signal[c["signal"]][c["book"]] = key, c

    counts = Counter()
    reversed_keys = []
    example = None
    for signal, books in sorted(by_signal.items()):
        for a, b in feed.PAIRS:
            key_a, x = books[a]
            key_b, y = books[b]
            feed.require(x["phase"] == y["phase"], "фаза сравнения")
            filled_a, filled_b = (r["bp_filled"]["execution"] for r in (x, y))
            nav_a, nav_b = (r["bp_nav"]["execution"] for r in (x, y))
            if None in (filled_a, filled_b, nav_a, nav_b):
                counts["unknown"] += 1
                continue
            filled_a, filled_b, nav_a, nav_b = map(Fraction, (filled_a, filled_b, nav_a, nav_b))
            delta_filled, delta_nav = filled_a - filled_b, nav_a - nav_b
            if delta_filled * delta_nav < 0:
                counts["reversed"] += 1
                reversed_keys.append([key_a, key_b])
                if example is None:
                    example = {
                        "signal": signal,
                        "phase": x["phase"],
                        "books": {
                            row["book"]: {
                                "execution": row["execution"], "filled_notional": row["filled_notional"],
                                "start": row["start"], "bp_filled": row["bp_filled"]["execution"],
                                "bp_nav": row["bp_nav"]["execution"],
                            }
                            for row in (x, y)
                        },
                    }
            else:
                counts["tie" if not delta_filled or not delta_nav else "same_order"] += 1
    return {
        "pairs": counts.total(),
        "counts": {k: counts[k] for k in ("reversed", "same_order", "tie", "unknown")},
        "reversed_keys": reversed_keys,
        "example": example,
    }


def study():
    """Опубликовать регистр и сравнить знаменатели на совпадающих сигналах"""
    cases = {c["id"]: execution(c) for c in feed.cases()}
    rows = list(cases.values())
    return {
        "cases": cases,
        "summary": {
            "overall": _counts(rows),
            "by_book": {b: _counts([r for r in rows if r["book"] == b]) for b in feed.BOOKS},
            "by_phase": {p: _counts([r for r in rows if r["phase"] == p]) for p in ("MODEL", "PLAN_CLOSE_3")},
            "strict_reversals": [key for key, record in cases.items() if record["reversal"] == "YES"],
            "denominator_comparison": _compare_bases(cases),
        },
    }
