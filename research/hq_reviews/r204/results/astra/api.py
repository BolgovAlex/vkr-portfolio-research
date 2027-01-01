"""R204. Границы потери для закрытого шага TEST при фиксированных продажах"""

from bisect import bisect_left, bisect_right
from fractions import Fraction
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r204 import feed


def _check(r):
    if r.get("a") is None:
        raise ValueError("UNKNOWN очередь")
    n, s, g, a, q = (r[k] for k in ("n", "s", "g", "a", "q"))
    feed.require(
        all(type(x) is int for x in (n, s, g, a, q))
        and n == r["t"] - r["h"] and min(0, n) <= s <= max(0, n),
        "количество",
    )
    if s < 0:
        feed.require(g == a == s <= q <= 0, "продажа")
    else:
        feed.require(0 <= q <= a <= g <= s, "покупка")
    if s:
        feed.require(type(r["limit"]) is int and r["limit"] > 0, "лимит")
    if q:
        feed.require(
            r["price"] == r["limit"]
            and r["fee"] == feed.FEE_BP * abs(q) * r["price"]
            and r["net"] == -q * feed.CENT * r["price"] - r["fee"],
            "расчет исполнения",
        )
    else:
        feed.require(r["price"] is None and r["net"] == r["fee"] == 0, "нулевой ответ")


def envelope(c):
    """Фиксируем ответы продаж и меняем только целые количества покупок"""
    feed.require(c["next_step"] == c["step"] + 1, "порядок")
    feed.require(c["orders"].keys() == c["approved"].keys() == c["fills"].keys(), "состав")
    feed.require(
        c["sales"] == {k: c["fills"][k] for k, o in c["orders"].items() if o["s"] < 0},
        "ответы продаж",
    )
    base = actual = reserve = 0
    combinations = 1
    min_at, max_at, increment = {}, {}, {}
    for r in feed.lines(c):
        _check(r)
        k, n, a, q = r["security"], r["n"], r["a"], r["q"]
        m, v = r["m"], r["v"]
        if v is None and (a > 0 or n != q):
            raise ValueError("UNKNOWN следующая оценка")
        feed.require(type(m) is int and m > 0 and (v is None or type(v) is int and v > 0), "цена")
        execution = q * (r["price"] - m) * feed.CENT + r["fee"] if q else 0
        part = execution + ((n - q) * (v - m) * feed.CENT if n != q else 0)
        actual += part
        if a <= 0:
            # Ответ продажи уже известен, покупок после запрета нет
            base += part
            continue
        base += n * (v - m) * feed.CENT
        debit = (feed.CENT + feed.FEE_BP) * r["limit"]
        reserve += a * debit
        delta = debit - feed.CENT * v
        increment[k] = delta
        min_at[k] = a if delta < 0 else 0
        max_at[k] = a if delta > 0 else 0
        combinations *= a + 1
    feed.require(reserve <= c["cash"], "покупки сверх кассы")
    feed.require(c["gate"] != "BREACH" or not increment, "покупки после запрета")

    def value(answer):
        return base + sum(delta * answer[k] for k, delta in increment.items())

    lo, hi = value(min_at), value(max_at)
    received = {k: c["fills"][k]["q"] for k in increment}
    feed.require(lo <= actual <= hi and actual == value(received), "границы")
    return {
        "lo": lo, "hi": hi, "min_at": min_at, "max_at": max_at, "actual": actual,
        "combinations": combinations, "no_buys": base, "increment": increment,
        "lo_bp": str(feed.bp(lo, c["start"])), "hi_bp": str(feed.bp(hi, c["start"])),
        "actual_bp": str(feed.bp(actual, c["start"])),
    }


def _sums(terms):
    sums = [0]
    for cap, delta in terms:
        sums = [x + q * delta for x in sums for q in range(cap + 1)]
    return sums


def _signs(approved, bounds):
    """Считаем векторы по знакам, сохраняя кратность равных сумм"""
    terms = [(approved[k]["a"], d) for k, d in bounds["increment"].items()]
    mid = len(terms) // 2
    right = sorted(_sums(terms[mid:]))
    neg = zero = pos = 0
    for x in _sums(terms[:mid]):
        threshold = -bounds["no_buys"] - x
        below, above = bisect_left(right, threshold), bisect_right(right, threshold)
        neg += below
        zero += above - below
        pos += len(right) - above
    feed.require(neg + zero + pos == bounds["combinations"], "число ответов")
    return {"NEG": neg, "ZERO": zero, "POS": pos}


def _comparison(group, results):
    full, half, none = (group[k] for k in ("guard", "guard_half", "guard_none"))
    fixed = ("step", "start", "cash", "claims", "orders", "queue", "sales", "approved",
             "marks", "dividends", "next_step")
    feed.require(
        all(c["protected"] for c in (full, half, none))
        and all(full[k] == half[k] == none[k] for k in fixed),
        "разные очереди или основания",
    )
    for k, row in full["approved"].items():
        a = row["a"]
        if a > 0:
            actual = tuple(c["fills"][k]["q"] for c in (full, half, none))
            feed.require(actual == (a, a // 2, 0), "режим ответа")
    bounds = results[full["id"]]
    x, y, z = (results[c["id"]]["actual"] for c in (full, half, none))
    lo, hi = bounds["lo"], bounds["hi"]
    small, large = min(x, y, z), max(x, y, z)
    missed = (hi - lo) - (large - small)
    gate_shares = sum(max(0, v["g"]) for v in full["approved"].values())
    approved_shares = sum(max(0, v["a"]) for v in full["approved"].values())
    return {
        "gate_shares": gate_shares, "approved_shares": approved_shares,
        "cut_by_guard": gate_shares > approved_shares,
        "one_share_short_reversals": {
            k: x - delta for k, delta in bounds["increment"].items() if x * (x - delta) < 0
        },
        "guard": x, "guard_half": y, "guard_none": z,
        "half_minus_full": y - x, "none_minus_full": z - x,
        "half_reversal": x * y < 0, "none_reversal": x * z < 0,
        "primary_reversal": x * y < 0 or x * z < 0,
        "any_reversal_vs_full": x * lo < 0 or x * hi < 0,
        "lo": lo, "hi": hi, "width": hi - lo, "standard_width": large - small,
        "missed_below": small - lo, "missed_above": hi - large,
        "missed_width": missed,
        "missed_fraction": str(Fraction(missed, hi - lo)) if hi != lo else None,
        "combinations": bounds["combinations"],
        "sign_counts": _signs(full["approved"], bounds),
    }


def study():
    results = {}
    groups = {model: {} for model in feed.MODELS}
    for c in feed.cases():
        results[c["id"]] = envelope(c)
        model, mode = c["id"].split("/")
        feed.require(model == c["model"] and mode not in groups[model], "ключ")
        groups[model][mode] = c
    by_model = {}
    for model, group in groups.items():
        feed.require(set(group) == set(feed.MODES), "режимы")
        by_model[model] = _comparison(group, results)
    reduced = [r for r in by_model.values() if r["cut_by_guard"]]
    return {
        "cases": results,
        "summary": {
            "overall": {
                "cases": len(results), "protected_queues": len(by_model),
                "primary_reversals": sum(r["primary_reversal"] for r in by_model.values()),
                "possible_reversals": sum(r["any_reversal_vs_full"] for r in by_model.values()),
                "reduced_queues": len(reduced),
                "primary_reversals_if_reduced": sum(r["primary_reversal"] for r in reduced),
            },
            "by_model": by_model,
        },
    }
