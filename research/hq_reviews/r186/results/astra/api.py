"""Аудит бюджета 10 б.п. на фиксированных исполнениях R23"""

from collections import Counter
from fractions import Fraction as Q

from r186 import feed


LIMIT = 10
COMPONENTS = ("movement", "spread", "depth", "fee")
MONEY = ("gross", *COMPONENTS, "pre_fee", "total")
RATES = ("a_bp", "p_bp", "t_bp", "base_change_bp", *(k + "_bp" for k in COMPONENTS))
FLAGS = ("a_over", "p_over", "t_over", "missed", "reverse")


def _require(ok):
    if not ok:
        raise ValueError("STOP несовместимые данные исполнения")


def _rate_fields(r):
    q, high, size = r["q_lo"], r["q_hi"], r["shares"]
    status, side = r["status"], r["side"]
    _require(r["arrival_ns"] - r["signal_ns"] == r["delay_ms"] * 1000000)
    _require(side in ("BUY", "SELL") and type(r["case_id"]) is str and r["case_id"])
    _require(all(type(v) is int for v in (q, high, size)) and 0 <= q <= high <= size and size > 0)
    if status == "UNKNOWN":
        _require(r["scope"] == "VISIBLE_ONLY" and r["reason"] == "DEPTH" and q < high)
    else:
        expected = "REJECT" if not q else "FULL" if q == size else "PARTIAL"
        _require(r["scope"] == "COMPLETE" and q == high and status == expected)

    m0, ma, v = r["signal_mid_usd"], r["arrival_mid_usd"], r["vwap_usd"]
    money = {k: r[k + "_usd"] for k in MONEY}
    _require(all(type(x) in (int, Q) for x in (m0, ma, *money.values())))
    _require(m0 > 0 and ma > 0)
    reported = (r["slippage_bps_arrival"], r["total_bps_signal"])
    if not q:
        _require(v is None and reported == (None, None) and not any(money.values()))
        return dict.fromkeys((*RATES, *FLAGS))

    _require(all(type(x) in (int, Q) for x in (v, *reported)) and v > 0)
    direction = 1 if side == "BUY" else -1
    _require(money["gross"] == q * v and 10000 * money["fee"] == 3 * money["gross"])
    _require(money["movement"] == direction * q * (ma - m0))
    _require(money["spread"] + money["depth"] == direction * q * (v - ma))
    _require(money["pre_fee"] == direction * q * (v - m0))
    _require(money["total"] == money["pre_fee"] + money["fee"])

    scale = Q(10000, q * m0)
    parts = {k + "_bp": scale * money[k] for k in COMPONENTS}
    a = Q(10000 * direction * (v - ma), ma)
    p, t = scale * money["pre_fee"], scale * money["total"]
    base = a * (Q(ma, m0) - 1)
    _require((a, t) == reported and t == sum(parts.values()))
    _require(p == a + base + parts["movement_bp"])
    return {
        "a_bp": a, "p_bp": p, "t_bp": t, "base_change_bp": base, **parts,
        "a_over": a > LIMIT, "p_over": p > LIMIT, "t_over": t > LIMIT,
        "missed": a <= LIMIT < t, "reverse": t <= LIMIT < a,
    }


def _classify(r):
    try:
        fields = _rate_fields(r)
        return {k: r[k] for k in ("case_id", "status", "scope")} | fields
    except (KeyError, TypeError, ZeroDivisionError):
        raise ValueError("STOP неполная строка исполнения") from None


def _public(data):
    return {k: str(v) if isinstance(v, Q) else v for k, v in data.items()}


def classification(r):
    """На UNKNOWN оценивается только q_lo, на отказе все зависимые поля пусты"""
    return _public(_classify(r))


def _share(count, total):
    return str(Q(count, total)) if total else None


def _summary(items):
    n = len(items)
    counts = Counter((c["a_over"], c["t_over"]) for c in items)
    within, missed = counts[False, False], counts[False, True]
    reverse, both = counts[True, False], counts[True, True]
    a_ok = within + missed
    price = sum(c["missed"] and c["p_over"] for c in items)
    products = [c["a_bp"] * c["t_bp"] for c in items]
    same = sum(z > 0 for z in products)
    opposite = sum(z < 0 for z in products)
    return {
        "n": n,
        "both_within": within,
        "missed": missed,
        "reverse": reverse,
        "both_over": both,
        "a_within": a_ok,
        "missed_share": _share(missed, n),
        "missed_given_a_within": _share(missed, a_ok),
        "missed_given_t_over": _share(missed, missed + both),
        "missed_pre_fee": price,
        "missed_due_to_fee": missed - price,
        "reverse_share": _share(reverse, n),
        "reverse_given_a_over": _share(reverse, reverse + both),
        "reverse_given_t_within": _share(reverse, within + reverse),
        "at_limit": {k: sum(c[k] == LIMIT for c in items) for k in ("a_bp", "p_bp", "t_bp")},
        "base_crossings": sum((c["a_bp"] + c["base_change_bp"] > LIMIT) != c["a_over"]
                              for c in items),
        "a_equals_p": sum(c["a_bp"] == c["p_bp"] for c in items),
        "a_equals_t": sum(c["a_bp"] == c["t_bp"] for c in items),
        "t_above_a": sum(c["t_bp"] > c["a_bp"] for c in items),
        "t_below_a": sum(c["t_bp"] < c["a_bp"] for c in items),
        "same_nonzero_sign": same,
        "same_nonzero_share": _share(same, n),
        "opposite_sign": opposite,
        "opposite_share": _share(opposite, n),
        "positive_to_negative": sum(c["a_bp"] > 0 > c["t_bp"] for c in items),
        "with_zero": n - same - opposite,
        "with_zero_share": _share(n - same - opposite, n),
        "a_zero": sum(c["a_bp"] == 0 for c in items),
        "t_zero": sum(c["t_bp"] == 0 for c in items),
        "p_negative": sum(c["p_bp"] < 0 for c in items),
        "p_negative_t_positive": sum(c["p_bp"] < 0 < c["t_bp"] for c in items),
    }


def _example(items, metric):
    if not items:
        return None
    peak = max(map(metric, items))
    ties = [c for c in items if metric(c) == peak]
    case = min(ties, key=lambda c: c["case_id"])
    return _public({**case, "ties": len(ties), "t_minus_a_bp": case["t_bp"] - case["a_bp"]})


def study():
    rows = feed.cases()
    exact = []
    statuses = Counter()
    _require(len({r["case_id"] for r in rows}) == len(rows))
    for r in rows:
        _require(r["case_id"] == f'{r["order_id"]}-{r["delay_ms"]}')
        _require(r["delay_ms"] != 0 or r["signal_mid_usd"] == r["arrival_mid_usd"])
        c = _classify(r)
        statuses[c["status"]] += 1
        if c["scope"] == "COMPLETE" and r["q_lo"] > 0:
            exact.append({
                **c,
                **{k: r[k] for k in (
                    "delay_ms", "side", "q_lo", "signal_mid_usd", "arrival_mid_usd",
                    "vwap_usd", "movement_usd", "spread_usd", "depth_usd", "fee_usd", "total_usd",
                )},
            })

    def group(delay=None, side=None):
        return _summary([c for c in exact if (delay is None or c["delay_ms"] == delay)
                         and (side is None or c["side"] == side)])

    delays = sorted({r["delay_ms"] for r in rows})
    sides = ("BUY", "SELL")
    return {
        "cases": len(rows),
        "orders": len({r["order_id"] for r in rows}),
        "statuses": dict(statuses),
        "scope": "COMPLETE, q_lo > 0",
        "limit_bp": str(Q(LIMIT)),
        "all": group(),
        "by_delay_ms": {str(d): group(d) for d in delays},
        "by_side": {k: group(side=k) for k in sides},
        "by_delay_side": {str(d): {k: group(d, k) for k in sides} for d in delays},
        "by_status": {k: _summary([c for c in exact if c["status"] == k])
                      for k in ("FULL", "PARTIAL")},
        "examples": {
            "largest_gap": _example(exact, lambda c: abs(c["t_bp"] - c["a_bp"])),
            "largest_base_change": _example(exact, lambda c: abs(c["base_change_bp"])),
            "gain": _example([c for c in exact if c["a_bp"] > 0 > c["t_bp"]],
                             lambda c: -c["t_bp"]),
            "fee_at_zero_delay": _example([c for c in exact if c["delay_ms"] == 0
                                           and c["missed"] and not c["p_over"]],
                                          lambda c: c["t_bp"]),
        },
        "limits": [
            "Одна сессия Nasdaq, альтернативы задержки одного поручения зависимы",
            "REJECT без относительной оценки, UNKNOWN только по видимой части вне сводки",
            "Модельные исполнения, без переноса на рынок или подтверждения брокером",
        ],
    }
