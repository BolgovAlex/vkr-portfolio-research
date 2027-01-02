"""Денежное покрытие до прихода и границы количества после него"""

from collections import Counter
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r207 import feed


USD = 1_000_000
CENT = 10_000
NO_VOLUME = "NO_VOLUME"


def _order_status(n, lo, hi):
    return feed.order_status(n, lo, hi) if n else NO_VOLUME


def _unknown_funding(reason):
    return {
        "status": feed.UNKNOWN,
        "reason": reason,
        "reserve": None,
        "affordable": None,
        "cash_cut": None,
    }


def funding(p):
    """Считает резерв или условное требование при неизменном сигнальном лимите"""
    feed.require(type(p) is dict, "формат плана")
    try:
        n, mid2, nominal2, safe, d = (p[k] for k in ("shares", "mid2", "nominal2", "safe", "d"))
        dollars = p["dollars"]
    except KeyError:
        return _unknown_funding("не хватает поля плана")
    if any(v is None for v in (n, mid2, nominal2, safe, d)):
        return _unknown_funding("неполные условия плана")
    feed.require(
        all(type(v) is int for v in (n, mid2, nominal2, safe, d))
        and 0 <= n <= feed.LIMIT and mid2 > 0 and safe > 0 and d in (-1, 1)
        and nominal2 == n * mid2 and p.get("side") in (None, "BUY" if d == 1 else "SELL"),
        "размер, цена или сторона",
    )
    if dollars is not None:
        feed.require(
            type(dollars) is int and dollars >= 0 and n == 200 * dollars // mid2,
            "денежный размер",
        )

    mid_micros = mid2 * (CENT // 2)
    unit_gross = safe * CENT
    unit_fee = safe * feed.FEE
    unit_cost = d * (unit_gross - mid_micros) + unit_fee
    feed.require(
        unit_cost * 10_000 <= feed.BUDGET * mid_micros,
        "сигнальный предел с комиссией",
    )
    buying = d == 1
    limit_micros = dollars * USD if buying and dollars is not None else None
    target_gross = n * unit_gross
    reserve = n * (unit_gross + unit_fee) if buying else 0
    affordable = n if limit_micros is None else min(n, limit_micros // (unit_gross + unit_fee))
    funded_reserve = affordable * (unit_gross + unit_fee) if buying else 0
    breach = None
    if limit_micros is not None and reserve > limit_micros:
        breach = "PRICE" if target_gross > limit_micros else "FEE"
    return {
        "status": feed.PASS if n else NO_VOLUME,
        "shares": n,
        "safe": safe,
        "nominal2": nominal2,
        "nominal_micros": n * mid_micros,
        "target_gross": target_gross,
        "target_fee": n * unit_fee,
        "signed_cost_at_limit": n * unit_cost,
        "reserve": reserve,
        "affordable": affordable,
        "cash_cut": n - affordable,
        "cash_limit": limit_micros,
        "funded_reserve": funded_reserve,
        "cash_left": None if limit_micros is None else limit_micros - funded_reserve,
        "reserve_excess": None if limit_micros is None else max(0, reserve - limit_micros),
        "reserve_breach": breach,
        "sale_receivable": None if buying else target_gross - n * unit_fee,
        "cash_from_sale_before_settlement": None if buying else 0,
    }


def _missing_arrivals(result):
    n, affordable = result["shares"], result["affordable"]
    status = NO_VOLUME if n == 0 else feed.FAIL if affordable < n else feed.UNKNOWN
    return dict(
        result,
        status=status,
        reason="не хватает снимков прихода",
        book_status=NO_VOLUME if n == 0 else feed.UNKNOWN,
        affordable_status=NO_VOLUME if affordable == 0 else feed.UNKNOWN,
        book_lo=None,
        book_hi=None,
        lo=0,
        hi=affordable,
        depth_short_lo=0,
        depth_short_hi=affordable,
        short_lo=n - affordable,
        short_hi=n,
        delays=[],
    )


def _covered(p, rows, result):
    if result["status"] == feed.UNKNOWN:
        return dict(result, lo=None, hi=None, delays=[])
    if rows is None:
        return _missing_arrivals(result)
    n, affordable = result["shares"], result["affordable"]
    delays = []
    try:
        checked = feed.combine(p, rows)["arrivals"]
        for row in checked:
            amount = feed.quantity(n, row) if n else {"lo": 0, "visible_hi": 0, "hi": 0}
            delays.append({
                "delay_ms": row["delay_ms"],
                "book_lo": amount["lo"],
                "book_hi": amount["hi"],
                "lo": min(affordable, amount["lo"]),
                "visible_hi": min(affordable, amount["visible_hi"]),
                "hi": min(affordable, amount["hi"]),
            })
    except KeyError:
        return _missing_arrivals(result)

    book_lo = min(row["book_lo"] for row in delays)
    book_hi = min(row["book_hi"] for row in delays)
    lo = min(row["lo"] for row in delays)
    hi = min(row["hi"] for row in delays)
    return dict(
        result,
        status=_order_status(n, lo, hi),
        book_status=_order_status(n, book_lo, book_hi),
        affordable_status=_order_status(affordable, lo, hi),
        book_lo=book_lo,
        book_hi=book_hi,
        lo=lo,
        hi=hi,
        depth_short_lo=affordable - hi,
        depth_short_hi=affordable - lo,
        short_lo=n - hi,
        short_hi=n - lo,
        delays=delays,
    )


def covered(p, rows):
    """Ограничивает префикс каждого снимка заранее обеспеченным числом акций"""
    return _covered(p, rows, funding(p))


def _counts(rows):
    known = [row for row in rows if row.get("book_lo") is not None]
    cut = [row for row in known if row["cash_cut"] > 0]
    return {
        "tasks": len(rows),
        "unknown_inputs": len(rows) - len(known),
        "purchases_with_cash_limit": sum(row["cash_limit"] is not None for row in known),
        "cash_cut_cases": len(cut),
        "cash_cuts_to_zero": sum(row["affordable"] == 0 for row in cut),
        "price_breach": sum(row["reserve_breach"] == "PRICE" for row in cut),
        "commission_decisive": sum(row["reserve_breach"] == "FEE" for row in cut),
        "cash_only_shortage": sum(row["affordable_status"] == feed.PASS for row in cut),
        "cash_and_proven_depth_shortage": sum(row["affordable_status"] == feed.FAIL for row in cut),
        "cash_and_uncertain_depth": sum(row["affordable_status"] == feed.UNKNOWN for row in cut),
        "uncertain_quantity_after_cut": sum(row["lo"] < row["hi"] for row in known),
        "book_status": dict(Counter(row["book_status"] for row in known)),
        "status": dict(Counter(row["status"] for row in known)),
        "affordable_status": dict(Counter(row["affordable_status"] for row in known)),
        "book_status_to_status": dict(Counter(
            row["book_status"] + "/" + row["status"] for row in known
        )),
    }


def study():
    plans = feed.plans()
    funds = {key: funding(p) for key, p in plans.items()}
    arrivals = feed.arrivals()
    feed.require(
        len(plans) == 360 and len(arrivals) == 72
        and set(arrivals) == {p["signal_id"] for p in plans.values()},
        "покрытие сигналов",
    )
    cases = {
        key: _covered(p, arrivals[p["signal_id"]], funds[key])
        for key, p in plans.items()
    }

    def side_counts(field, values):
        return {
            value: {
                side: _counts([
                    cases[key] for key, p in plans.items() if p[field] == value and p["side"] == side
                ])
                for side in ("BUY", "SELL")
            }
            for value in values
        }

    example = max(
        (key for key, row in cases.items() if row.get("cash_cut", 0) > 0),
        key=lambda key: (cases[key]["cash_cut"], cases[key]["reserve_excess"], key),
        default=None,
    )
    summary = {
        "overall": _counts(list(cases.values())),
        "by_mode": side_counts("mode", feed.MODES),
        "by_symbol": side_counts("symbol", feed.SYMBOLS),
        "largest_cash_cut_example": example,
    }
    return {"cases": cases, "summary": summary}
