"""Два отдельных разбора опубликованных вариантов Nasdaq"""

from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r210 import feed


DELAYS = ("0", "100", "1000")
SIDES = ("BUY", "SELL")
TRADE_STATES = ("FULL", "PARTIAL", "REJECT", "UNKNOWN")
AVAILABILITY = ("PASS", "FAIL", "UNKNOWN")
LOSS_STATES = (*AVAILABILITY, "NO_NEXT")
MODES = ("Q2000", "USD10000", "USD50000", "USD100000", "USD250000")
PARTS = ("movement", "spread", "depth", "fee", "total")
LIMIT = 10
SESSION = "21.06.2012"


class _InputError(ValueError):
    def __init__(self, status, reason):
        super().__init__(f"{status} {reason}")
        self.status = status
        self.reason = reason


def _check(ok, reason):
    if not ok:
        raise _InputError("STOP", reason)


def _number(row, field, parse):
    raw = row.get(field)
    if raw is None or raw == "":
        raise _InputError("UNKNOWN", "MISSING_VALUE")
    try:
        return parse(raw)
    except (ValueError, TypeError, ZeroDivisionError) as exc:
        raise _InputError("STOP", "BAD_NUMBER") from exc


def _counts(rows, field, states):
    tally = Counter(row[field] for row in rows)
    return {state: tally[state] for state in states}


def _fraction(numerator, denominator, scale=1):
    return str(Fraction(numerator * scale, denominator)) if denominator else None


def _trade(row):
    state, delay = row.get("status"), row.get("delay_ms")
    _check(state in TRADE_STATES and delay in DELAYS, "TRADE_STATE_OR_DELAY")
    n, lo, hi = (_number(row, field, int) for field in ("shares", "q_lo", "q_hi"))
    quantities_ok = {
        "FULL": 0 < lo == hi == n,
        "PARTIAL": 0 < lo == hi < n,
        "REJECT": n > 0 and lo == hi == 0,
        "UNKNOWN": 0 <= lo < hi <= n,
    }
    _check(quantities_ok[state], "TRADE_QUANTITY")
    trade = {"status": state, "delay_ms": delay, "exact": None}
    if state not in ("FULL", "PARTIAL"):
        return trade

    side = row.get("side")
    _check(side in SIDES and row.get("scope") == "COMPLETE", "TRADE_SIDE_OR_SCOPE")
    d = 1 if side == "BUY" else -1
    m, a, v = (_number(row, field, Fraction) for field in ("signal_mid_usd", "arrival_mid_usd", "vwap_usd"))
    _check(min(m, a, v) > 0, "TRADE_PRICE")
    money = {field: _number(row, f"{field}_usd", Fraction) for field in PARTS}
    move, spread, depth, fee, total = (money[field] for field in PARTS)
    nominal = lo * m
    arrival_rate, pre_fee_rate, rate = (_number(row, field, Fraction) for field in ("a_bp", "p_bp", "t_bp"))
    _check(
        min(spread, depth) >= 0
        and move == d * lo * (a - m)
        and spread + depth == d * lo * (v - a)
        and fee == Fraction(3, 10000) * lo * v
        and total == move + spread + depth + fee
        and arrival_rate == 10000 * (spread + depth) / (lo * a)
        and pre_fee_rate == 10000 * (total - fee) / nominal
        and rate == 10000 * total / nominal,
        "TRADE_COST_IDENTITY",
    )
    trade["exact"] = {
        "case_id": row["case_id"], "symbol": row["symbol"], "side": side,
        "delay_ms": int(delay), "offset_bp": _number(row, "offset_bp", int),
        "status": state, "requested_shares": n, "filled_shares": lo,
        "signal_mid_usd": m, "arrival_mid_usd": a, "vwap_usd": v,
        "money": money, "nominal": nominal, "a_bp": arrival_rate, "p_bp": pre_fee_rate, "t_bp": rate,
    }
    return trade


def _miss(row):
    return row["a_bp"] <= LIMIT < row["t_bp"]


def _threshold(rows):
    missed = [row for row in rows if _miss(row)]
    full_over = sum(row["t_bp"] > LIMIT for row in rows)
    before_fee = sum(row["p_bp"] > LIMIT for row in missed)
    return {
        "arrival_over": sum(row["a_bp"] > LIMIT for row in rows),
        "full_over": full_over,
        "missed": len(missed),
        "missed_before_fee": before_fee,
        "missed_only_with_fee": len(missed) - before_fee,
        "missed_fraction_of_exact": _fraction(len(missed), len(rows)),
        "missed_fraction_of_full_over": _fraction(len(missed), full_over),
    }


def _delay(rows):
    exact = [row["exact"] for row in rows if row["exact"] is not None]
    nominal = sum(row["nominal"] for row in exact)
    money = {part: sum(row["money"][part] for row in exact) for part in PARTS}
    return {
        "status": "PASS" if nominal else "UNKNOWN",
        "variants": len(rows),
        "counts": _counts(rows, "status", TRADE_STATES),
        "exact_positive": len(exact),
        "executed_shares": sum(row["filled_shares"] for row in exact),
        "nominal_usd": str(nominal) if nominal else None,
        "cost_usd": {part: str(amount) if nominal else None for part, amount in money.items()},
        "cost_bp": {part: _fraction(amount, nominal, 10000) for part, amount in money.items()},
        "threshold": _threshold(exact),
    }


def _example(rows, side):
    candidates = (row for row in rows if row["side"] == side and _miss(row))
    row = min(candidates, key=lambda x: (-x["t_bp"], x["case_id"]), default=None)
    if row is None:
        return None
    return {
        key: str(value) if isinstance(value, Fraction) else value
        for key, value in row.items()
        if key not in ("money", "nominal")
    } | {
        "nominal_usd": str(row["nominal"]),
        "cost_usd": {key: str(value) for key, value in row["money"].items()},
        "cost_bp": {key: _fraction(value, row["nominal"], 10000) for key, value in row["money"].items()},
    }


def _trades(rows):
    groups = defaultdict(list)
    seen = set()
    for row in rows:
        key = row["case_id"]
        _check(key and key not in seen, "TRADE_KEY")
        seen.add(key)
        trade = _trade(row)
        groups[trade["delay_ms"]].append(trade)
    exact = [t["exact"] for delay in DELAYS for t in groups[delay] if t["exact"] is not None]
    return ({delay: _delay(groups[delay]) for delay in DELAYS},
            {side: _example(exact, side) for side in SIDES})


def _availability(n, lo, hi):
    return "PASS" if lo == n else "FAIL" if hi < n else "UNKNOWN"


def _order(row):
    mode, side, loss = row.get("mode"), row.get("side"), row.get("loss")
    _check(mode in MODES and side in SIDES and loss in LOSS_STATES, "ORDER_KIND")
    fields = (
        "shares", "mid2", "nominal2", "lo", "hi", "short_lo2", "short_hi2",
        "cash_cut", "affordable", "funded_lo", "funded_hi",
    )
    v = {field: _number(row, field, int) for field in fields}
    n, m, l, u, a = (v[field] for field in ("shares", "mid2", "lo", "hi", "affordable"))
    l_cash, u_cash = v["funded_lo"], v["funded_hi"]
    _check(
        n > 0 and m > 0 and 0 <= l <= u <= n and 0 <= a <= n
        and (v["nominal2"], v["short_lo2"], v["short_hi2"]) == (n * m, (n - u) * m, (n - l) * m)
        and (l_cash, u_cash) == (min(l, a), min(u, a))
        and v["cash_cut"] == n - a,
        "ORDER_QUANTITY_OR_NOMINAL",
    )
    state, funded = row.get("status"), row.get("funded_status")
    _check(state == _availability(n, l, u) and funded == _availability(n, l_cash, u_cash), "ORDER_STATUS")
    breach = row.get("reserve_breach", "")
    _check(breach in ("", "PRICE", "FEE") and bool(breach) == bool(n - a), "ORDER_CASH_CUT")
    return {
        **v, "mode": mode, "side": side, "symbol": row["symbol"], "loss": loss,
        "status": state, "funded_status": funded, "reserve_breach": breach,
        "clipped_status": _availability(a, l_cash, u_cash) if a else "NO_ORDER",
    }


def _volume(rows):
    base = sum(row["nominal2"] for row in rows)
    low, high = (sum(row[field] for row in rows) for field in ("short_lo2", "short_hi2"))
    return {
        "tasks": len(rows),
        "status": "PASS" if base else "UNKNOWN",
        "counts": _counts(rows, "status", AVAILABILITY),
        "nominal2": base,
        "shares": sum(row["shares"] for row in rows),
        "available_shares": {bound: sum(row[bound] for row in rows) for bound in ("lo", "hi")},
        "short_lo2": low, "short_hi2": high,
        "short_fraction_lo": _fraction(low, base), "short_fraction_hi": _fraction(high, base),
    }


def _size(rows):
    cash = {field: sum(row[field] for row in rows) for field in ("affordable", "cash_cut", "funded_lo", "funded_hi")}
    loss = _counts(rows, "loss", LOSS_STATES)
    with_mark = len(rows) - loss["NO_NEXT"]
    return {
        "original": _volume(rows),
        "cash": {
            **cash,
            "cut_orders": sum(row["cash_cut"] > 0 for row in rows),
            "cut_reasons": _counts(rows, "reserve_breach", ("PRICE", "FEE")),
            "original_target_counts": _counts(rows, "funded_status", AVAILABILITY),
            "clipped_target_counts": _counts(rows, "clipped_status", (*AVAILABILITY, "NO_ORDER")),
        },
        "loss": {
            "counts": loss, "with_next_mark": with_mark,
            "breach_fraction_lo": _fraction(loss["FAIL"], with_mark),
            "breach_fraction_hi": _fraction(loss["FAIL"] + loss["UNKNOWN"], with_mark),
        },
        "by_symbol": {
            symbol: _volume([row for row in rows if row["symbol"] == symbol])
            for symbol in sorted({row["symbol"] for row in rows})
        },
    }


def _orders(rows):
    groups = defaultdict(list)
    seen = set()
    for row in rows:
        key = row["id"]
        _check(key and key not in seen, "ORDER_KEY")
        seen.add(key)
        order = _order(row)
        groups[order["mode"]].append(order)
    return {mode: _size(groups[mode]) for mode in MODES}


def _attempt(fn, rows, empty):
    try:
        return fn(rows), {"status": "PASS"}
    except _InputError as exc:
        return empty, {"status": exc.status, "reason": exc.reason}
    except KeyError:
        return empty, {"status": "UNKNOWN", "reason": "MISSING_VALUE"}


def market(trades, orders):
    """Сгруппировать точные расходы R186 и отдельно объемы и бюджеты R207"""
    trade_result, trade_status = _attempt(
        _trades, trades, ({delay: _delay([]) for delay in DELAYS}, dict.fromkeys(SIDES)),
    )
    sizes, order_status = _attempt(_orders, orders, {mode: _size([]) for mode in MODES})
    delays, examples = trade_result
    return {
        "delays": delays, "examples": examples, "sizes": sizes,
        "inputs": {"R186": trade_status, "R207": order_status},
    }


def _summary(cases):
    delays = cases["delays"].values()
    sizes = cases["sizes"].values()
    statuses = [p["status"] for p in cases["inputs"].values()]
    status = "STOP" if "STOP" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "PASS"
    threshold = {
        field: sum(row["threshold"][field] for row in delays)
        for field in ("arrival_over", "full_over", "missed", "missed_before_fee", "missed_only_with_fee")
    }
    exact = sum(row["exact_positive"] for row in delays)
    return {
        "status": status, "session": SESSION,
        "R186": {
            "variants": sum(row["variants"] for row in delays),
            "counts": {state: sum(row["counts"][state] for row in delays) for state in TRADE_STATES},
            "exact_positive": exact,
            "threshold": {
                **threshold,
                "missed_fraction_of_exact": _fraction(threshold["missed"], exact),
                "missed_fraction_of_full_over": _fraction(threshold["missed"], threshold["full_over"]),
            },
        },
        "R207": {
            "tasks": sum(row["original"]["tasks"] for row in sizes),
            "cash_cut_orders": sum(row["cash"]["cut_orders"] for row in sizes),
            "loss_counts": {state: sum(row["loss"]["counts"][state] for row in sizes) for state in LOSS_STATES},
        },
    }


def _display(value):
    if value is None:
        return "UNKNOWN"
    f = Fraction(value)
    return f"{Decimal(f.numerator) / Decimal(f.denominator):.2f}".replace(".", ",")


def _panel(cases, summary):
    trade = summary["R186"]
    exact, missed = trade["exact_positive"], trade["threshold"]["missed"]
    if cases["inputs"]["R186"]["status"] != "PASS" or not exact:
        answer = f"Ставки исполнения для сессии {SESSION} неизвестны"
    else:
        n = str(exact) if exact < 1000 else f"{exact:,}".replace(",", " ")
        total_over = trade["threshold"]["full_over"]
        answer = (
            f"{SESSION} ставка от прихода пропустила {missed} из {total_over} "
            f"превышений 10 б.п. на {n} точных вариантах"
        )
    return {
        "title": "Из чего складывается расход исполнения при трех задержках",
        "answer": answer,
        "columns": [
            "Задержка, мс", "Движение цены, б.п.", "Половина спреда, б.п.",
            "Глубина, б.п.", "Комиссия, б.п.", "Итого, б.п.",
        ],
        "rows": [[delay, *(_display(cases["delays"][delay]["cost_bp"][part]) for part in PARTS)] for delay in DELAYS],
        "note": (
            "В каждой строке база - исполненный номинал по середине сигнала, итог рассчитан до округления. "
            "Три бумаги одной сессии Nasdaq, реакция рынка на свои приказы вне расчета"
        ),
    }


def study():
    try:
        trades, orders = feed.market()
    except (FileNotFoundError, KeyError):
        cases = market([], [])
        cases["inputs"] = {
            source: {"status": "UNKNOWN", "reason": "MISSING_SOURCE"} for source in cases["inputs"]
        }
    else:
        cases = market(trades, orders)
    summary = _summary(cases)
    return {"cases": cases, "summary": summary, "panel": _panel(cases, summary)}
