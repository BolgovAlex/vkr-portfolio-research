"""R207. Потеря по всему заказу на снимках с известным размером цели"""

from fractions import Fraction
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r207 import feed

NO_NEXT = "NO_NEXT"


def _point(c, q, gross, value):
    micros = value * 10_000
    feed.require(micros.denominator == 1, "единицы потери")
    return dict(q=q, gross_cents=gross, loss_micros=int(micros), bp=str(feed.bp(c, value)))


def _price(c, r, next_mid2, lo, hi, base=False):
    """Отдельно проверяем полное исполнение и все допустимые неполные объемы"""
    n = c["shares"]
    full = hi == n
    if lo == n:
        return dict(status=feed.PASS, full_possible=True, partial=None)

    budget = Fraction(n * c["mid2"] * feed.BUDGET, 20_000)
    first_pass = first_fail = forced_pass = forced_fail = None
    minimum = maximum = None
    last = min(hi, n - 1)
    for q in range(lo, last + 1):
        a, b = (r["g0"], r["g0"]) if base else feed.sections(r, q)
        limit = r["p0"] if base else r["safe"]
        worst = b if c["d"] > 0 else a
        feed.require(0 <= a <= b and c["d"] * (worst - q * limit) <= 0, "суммы")
        if c["d"] < 0:
            a, b = b, a
        low = feed.cost(c, q, a, next_mid2)
        high = low if a == b else feed.cost(c, q, b, next_mid2)
        feed.require(low <= high, "границы потери")
        if minimum is None or low < minimum[0]:
            minimum = low, q, a
        if maximum is None or high > maximum[0]:
            maximum = high, q, b
        if low <= budget and first_pass is None:
            first_pass = _point(c, q, a, low)
        if high > budget and first_fail is None:
            first_fail = _point(c, q, b, high)
        if high <= budget and forced_pass is None:
            forced_pass = q
        if low > budget and forced_fail is None:
            forced_fail = q

    if minimum is None or maximum is None:
        raise ValueError("STOP")
    status = feed.PASS if first_fail is None else (
        feed.UNKNOWN if full or first_pass is not None else feed.FAIL
    )
    low, q_low, g_low = minimum
    high, q_high, g_high = maximum
    partial = dict(
        lo=lo, hi=last,
        minimum=_point(c, q_low, g_low, low), maximum=_point(c, q_high, g_high, high),
        first_pass=first_pass, first_fail=first_fail,
        first_all_pass_q=forced_pass, first_all_fail_q=forced_fail,
    )
    return dict(status=status, full_possible=full, partial=partial)


def _all(delays, key):
    states = [row[key]["status"] for row in delays]
    if feed.FAIL in states:
        return feed.FAIL
    return feed.UNKNOWN if feed.UNKNOWN in states else feed.PASS


def loss(c, next_mid2) -> dict:
    """Проверка обеих заданных цен без выбора задержки по исходу"""
    rows = c["arrivals"]
    feed.combine(c, rows)
    n = c["shares"]
    quantities = [feed.quantity(n, r) for r in rows]
    feed.require(c["d"] in (-1, 1) and c["mid2"] > 0, "сторона или цена")
    feed.require(c["d"] * (c["safe"] - c["p0"]) >= 0, "порядок цен")
    for price in (c["safe"], c["p0"]):
        # Оценка сверху по лимиту, без подстановки валовой суммы префикса
        upper = feed.cost(c, n, n * price, None)
        feed.require(feed.bp(c, upper) <= feed.BUDGET, "ценовой предел")
    if next_mid2 is None:
        return dict(safe_status=NO_NEXT, base_status=NO_NEXT, delays=[
            dict(delay_ms=r["delay_ms"], safe=dict(status=NO_NEXT), base=dict(status=NO_NEXT))
            for r in rows
        ])
    feed.require(type(next_mid2) is int and next_mid2 > 0, "следующая отметка")
    delays = [
        dict(
            delay_ms=r["delay_ms"],
            safe=_price(c, r, next_mid2, k["lo"], k["hi"]),
            base=_price(c, r, next_mid2, k["q0"], k["q0"], base=True),
        )
        for r, k in zip(rows, quantities, strict=True)
    ]
    return dict(safe_status=_all(delays, "safe"), base_status=_all(delays, "base"),
                delays=delays)


def _counts(group, field):
    states = [item[field] for item in group]
    counts = {s: states.count(s) for s in (feed.PASS, feed.FAIL, feed.UNKNOWN, NO_NEXT)}
    counts["marked"] = len(states) - counts[NO_NEXT]
    return counts


def _summary(inputs, cases):
    result = {}
    for mode in feed.MODES:
        current = [c for c in inputs if c["mode"] == mode]
        groups = {}
        for symbol in (*feed.SYMBOLS, "ALL"):
            group = [cases[c["id"]] for c in current if symbol in ("ALL", c["symbol"])]
            groups[symbol] = {k: _counts(group, k + "_status") for k in ("safe", "base")}
        for k in ("safe", "base"):
            total = groups["ALL"][k][feed.FAIL]
            amzn = groups["AMZN"][k][feed.FAIL]
            groups["ALL"][k]["amzn_fail_share"] = (
                str(Fraction(amzn, total)) if total else feed.UNKNOWN
            )
        result[mode] = groups
    return result


def _improvement(c, row):
    """Две границы гарантированной экономии относительно встречной цены"""
    base = row["base"]["partial"]
    if base is None:
        # В обоих случаях взяты одни и те же первые N акций
        return 0, 0
    point = base["minimum"]
    loss0 = point["loss_micros"]
    safe = row["safe"]
    partial = safe["partial"]
    cap = c["nominal2"] * feed.BUDGET // 2
    if partial is not None:
        worst = partial["maximum"]["loss_micros"]
        ceiling = max(worst, cap) if safe["full_possible"] else worst
        return loss0 - ceiling, loss0 - worst

    # После q0 все цены не лучше p0. Достаточно нижней оценки полной потери
    n = c["shares"]
    floor_gross = point["gross_cents"] + (n - point["q"]) * c["p0"]
    floor_loss = feed.cost(c, n, floor_gross, None) * 10_000
    feed.require(floor_loss.denominator == 1 and floor_loss <= cap, "полный объем")
    return loss0 - cap, loss0 - int(floor_loss)


def _contrast(inputs, cases):
    """Максимум гарантированной экономии на одном снимке и при любой задержке"""
    snapshots, orders = [], []
    for c in inputs:
        key = c["id"]
        result = cases[key]
        if result["safe_status"] == NO_NEXT:
            continue
        limits = []
        for row in result["delays"]:
            lo, hi = _improvement(c, row)
            limits.append((lo, hi))
            snapshots.append((lo, hi, key, row["delay_ms"]))
        orders.append((min(x for x, _ in limits), min(y for _, y in limits), key, None))

    def best(bounds):
        lo, _, key, delay = max(bounds, key=lambda x: x[0])
        hi = max(x[1] for x in bounds)
        return dict(id=key, delay_ms=delay, lower_micros=lo, upper_micros=hi,
                    exact=lo == hi)

    return dict(one_delay=best(snapshots), all_delays=best(orders))


def study() -> dict:
    inputs = tuple(feed.cases())
    marks = feed.marks()
    cases = {c["id"]: loss(c, marks[c["signal_id"]]) for c in inputs}
    feed.require(len(cases) == 360, "набор задач")
    feed.require(sum(x["safe_status"] != NO_NEXT for x in cases.values()) == 330,
                 "число оценок")
    return dict(cases=cases, summary=_summary(inputs, cases),
                improvement=_contrast(inputs, cases))
