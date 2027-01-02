from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r207 import feed


CENT_MICROS = 10_000
USD_MICROS = 1_000_000
SIGNAL_FIELDS = (
    "id", "signal_id", "symbol", "side", "d", "signal_ns", "mid2", "p0", "safe",
    "mode", "dollars", "shares", "nominal2",
)


def _cost_rate(p, price):
    mid2 = p["mid2"]
    return Fraction(CENT_MICROS * p["d"] * (2 * price - mid2) + 2 * price * feed.FEE, mid2)


def ticket(p):
    """Фиксированный размер, цена и предельная сумма на сигнале"""
    n, mid2, nominal2, dollars = (p[k] for k in ("shares", "mid2", "nominal2", "dollars"))
    feed.require(
        all(type(v) is int for v in (n, mid2, nominal2)) and 0 < n <= feed.LIMIT
        and mid2 > 0 and nominal2 == n * mid2,
        "размер или номинал",
    )
    if dollars is not None:
        feed.require(
            type(dollars) is int and nominal2 <= 200 * dollars < nominal2 + mid2,
            "округление размера на сигнале",
        )
    d, safe, p0 = (p[k] for k in ("d", "safe", "p0"))
    feed.require(
        type(d) is int and {"BUY": 1, "SELL": -1}.get(p["side"]) == d
        and all(type(v) is int and v > 0 for v in (safe, p0))
        and d * (safe - p0) >= 0,
        "сторона или цена сигнала",
    )
    rate = _cost_rate(p, safe)
    feed.require(rate <= feed.BUDGET, "ценовой бюджет")
    gross = n * safe * CENT_MICROS
    fee = n * safe * feed.FEE
    return {
        **{k: p[k] for k in SIGNAL_FIELDS}, "stage": "SIGNAL",
        "budget_bp": feed.BUDGET, "fee_bp": feed.FEE,
        "limit_rate_bp": str(rate), "limit_fee_micros": fee,
        "reserve_micros": gross + fee if d == 1 else 0,
        "sale_net_at_limit_micros": gross - fee if d == -1 else None,
    }


def _shortfall(n, mid2, lo, hi, base):
    return {
        "short_lo2": (n - hi) * mid2,
        "short_hi2": (n - lo) * mid2,
        "base_short2": (n - base) * mid2,
    }


def _arrival(n, mid2, row):
    feed.require(
        all(type(row[k]) is int for k in ("q0", "lo", "visible_hi", "hi")),
        "целые количества",
    )
    quantities = feed.quantity(n, row)
    lo, hi, base = (quantities[k] for k in ("lo", "hi", "q0"))
    return {
        **quantities, "delay_ms": row["delay_ms"], "arrival_ns": row["arrival_ns"],
        "status": feed.order_status(n, lo, hi),
        **_shortfall(n, mid2, lo, hi, base),
    }


def _report(planned, rows):
    c = feed.combine(planned, tuple(rows))
    n, mid2 = c["shares"], c["mid2"]
    delays = [_arrival(n, mid2, r) for r in c["arrivals"]]
    lo = min(r["lo"] for r in delays)
    hi = min(r["hi"] for r in delays)
    base = min(r["q0"] for r in delays)
    return {
        **planned, "stage": "ARRIVAL", "delays": delays,
        "lo": lo, "hi": hi, "base": base,
        "visible_hi": min(r["visible_hi"] for r in delays),
        "status": feed.order_status(n, lo, hi),
        "base_status": feed.order_status(n, base, base),
        **_shortfall(n, mid2, lo, hi, base),
        "guaranteed2": lo * mid2,
        "lo_delays_ms": [r["delay_ms"] for r in delays if r["lo"] == lo],
        "hi_delays_ms": [r["delay_ms"] for r in delays if r["hi"] == hi],
    }


def report(p, rows):
    """Результат по трем альтернативам прихода одной заявки"""
    return _report(ticket(p), rows)


def _amount(amount, divisor, places):
    text = f"{Decimal(amount) / divisor:,.{places}f}".rstrip("0").rstrip(".")
    return text.replace(",", " ").replace(".", ",") + " USD"


def _micros(amount):
    return _amount(amount, USD_MICROS, 6)


def _nominal(amount2):
    return _amount(amount2, 200, 3)


def _clock(ns):
    seconds, ms = divmod(ns // 1_000_000, 1000)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    stamp = f"{hours:02}:{minutes:02}:{seconds:02}"
    return f"{stamp}.{ms:03}" if ms else stamp


def _span(low, high):
    return str(low) if low == high else f"{low}-{high}"


def _span_money(low, high):
    return _nominal(low) if low == high else f"от {_nominal(low)} до {_nominal(high)}"


def render(result):
    """Ведомость на сигнале или после получения трех снимков"""
    r = result
    side = "Покупка" if r["side"] == "BUY" else "Продажа"
    size = (
        f"целевой номинал {_amount(r['dollars'], 1, 2)}"
        if r["dollars"] is not None else "размер задан в акциях"
    )
    lines = [
        f"{side} {r['symbol']}, объем {r['shares']} шт., {size}",
        f"{_clock(r['signal_ns'])} (Нью-Йорк) - середина {_nominal(r['mid2'])}, "
        f"номинал {_nominal(r['nominal2'])}, контроль {_amount(r['p0'], 100, 2)} за акцию",
        f"Защитный предел {_amount(r['safe'], 100, 2)} за акцию, бюджет {r['budget_bp']} б.п. "
        f"с комиссией {r['fee_bp']} б.п.",
    ]
    if r["side"] == "BUY":
        lines.append(
            f"Предельный резерв на всю покупку {_micros(r['reserve_micros'])}, "
            f"в том числе комиссия {_micros(r['limit_fee_micros'])}"
        )
    else:
        lines.append(
            f"Если весь объем исполнится по пределу, выручка к расчету "
            f"{_micros(r['sale_net_at_limit_micros'])} после комиссии {_micros(r['limit_fee_micros'])}"
        )
    if r["stage"] == "ARRIVAL":
        for row in r["delays"]:
            lines.append(
                f"{row['delay_ms']} мс ({_clock(row['arrival_ns'])}) - по пределу "
                f"{_span(row['lo'], row['hi'])} шт., видимый максимум {row['visible_hi']}, "
                f"контроль {row['q0']}, недобор {_span_money(row['short_lo2'], row['short_hi2'])} "
                f"по сигналу, {row['status']}"
            )
        lines.append(
            f"По всем трем задержкам - гарантировано {r['lo']}, возможно до {r['hi']}, контроль {r['base']}. "
            f"Недобор {_span_money(r['short_lo2'], r['short_hi2'])}, {r['status']}"
        )
    return "\n".join(lines)


def _counts(rows):
    counts = Counter(r["status"] for r in rows)
    return {
        "tasks": len(rows),
        "status": {key: counts[key] for key in (feed.PASS, feed.FAIL, feed.UNKNOWN)},
        "base_full": sum(r["base_status"] == feed.PASS for r in rows),
    }


def _compare(baseline, changed):
    return {
        "id": changed["id"], "baseline_id": baseline["id"], "symbol": changed["symbol"],
        "baseline_status": baseline["status"], "status": changed["status"],
        "baseline_shares": baseline["shares"], "shares": changed["shares"],
        "baseline_lo": baseline["lo"], "lo": changed["lo"],
        "baseline_guaranteed2": baseline["guaranteed2"], "guaranteed2": changed["guaranteed2"],
        "delta_guaranteed2": changed["guaranteed2"] - baseline["guaranteed2"],
    }


def _transitions(rows):
    counts = Counter(f"{r['baseline_status']}->{r['status']}" for r in rows)
    return {
        "pairs": len(rows),
        "changed": sum(r["baseline_status"] != r["status"] for r in rows),
        "transitions": dict(sorted(counts.items())),
    }


def study():
    plans = feed.plans()
    tickets = {key: ticket(p) for key, p in sorted(plans.items())}
    arrivals = feed.arrivals()
    feed.require(len(plans) == 360 and {p["signal_id"] for p in tickets.values()} == arrivals.keys(), "набор задач")
    cases = {key: _report(p, arrivals[p["signal_id"]]) for key, p in tickets.items()}
    by_mode = defaultdict(list)
    by_symbol = defaultdict(list)
    by_symbol_mode = defaultdict(lambda: defaultdict(list))
    comparisons = defaultdict(list)
    for r in cases.values():
        mode, symbol = r["mode"], r["symbol"]
        by_mode[mode].append(r)
        by_symbol[symbol].append(r)
        by_symbol_mode[symbol][mode].append(r)
        if mode != "Q2000":
            comparisons[mode].append(_compare(cases[f"{r['signal_id']}/Q2000"], r))
    changes = {}
    for mode, rows in sorted(comparisons.items()):
        changes[mode] = {
            **_transitions(rows),
            "by_symbol": {s: _transitions([r for r in rows if r["symbol"] == s]) for s in feed.SYMBOLS},
            "largest_guaranteed_change": max(rows, key=lambda x: abs(x["delta_guaranteed2"])),
        }
    return {
        "cases": cases,
        "summary": {
            "all": _counts(list(cases.values())),
            "by_symbol": {s: _counts(rows) for s, rows in sorted(by_symbol.items())},
            "by_mode": {m: _counts(rows) for m, rows in sorted(by_mode.items())},
            "by_symbol_mode": {s: {m: _counts(rows) for m, rows in sorted(modes.items())}
                               for s, modes in sorted(by_symbol_mode.items())},
            "against_q2000": changes,
            "largest_guaranteed_change": max(
                (r["largest_guaranteed_change"] for r in changes.values()),
                key=lambda x: abs(x["delta_guaranteed2"]),
            ),
        },
    }
