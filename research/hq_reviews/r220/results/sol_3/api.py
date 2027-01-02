"""Разложение разницы капиталов и проверка порога на прежних долях"""

from collections import Counter
from decimal import Context, Decimal, localcontext
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r220 import feed


ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)
GROWTH_PCT = Decimal("0.5")
CENT = Decimal("0.01")
PRECISION = Context(prec=75)
UNKNOWN = "UNKNOWN"
TERMS = ("selection_usd", "equity_usd", "fee_usd")
FOCUS = ("B-M", "B-H")


def _number(value):
    if value in (None, "", UNKNOWN):
        return None
    number = Decimal(value)
    feed.require(number.is_finite(), "конечное число")
    return number


def _text(number):
    if number is None:
        return UNKNOWN
    number = ZERO if number == ZERO else number
    raw = format(number, "f")
    whole, _, decimals = raw.partition(".")
    return whole + "." + decimals.ljust(8, "0")


def _serial(value):
    if isinstance(value, Decimal):
        return _text(value)
    if value is None:
        return UNKNOWN
    if isinstance(value, dict):
        return {key: _serial(item) for key, item in value.items()}
    return value


def _close(value, expected, label):
    feed.require(abs(value - expected) < CENT, label)


def _scale(left, right):
    feed.require(left > ZERO and right > ZERO, "положительный капитал")
    if left == right:
        return left
    return (left - right) / (left / right).ln()


def _goal_delta(right, months):
    annual_ratio = ONE + GROWTH_PCT / HUNDRED
    return right * (annual_ratio ** (Decimal(months) / 12) - ONE)


def _bound(raw):
    bound = raw if isinstance(raw, dict) else {}
    low, high = map(_number, (bound.get("low"), bound.get("high")))
    if low is not None and high is not None:
        feed.require(low <= high, "порядок границ тарифа")
        return {"low": low, "high": high}
    return None


def _signs(bound):
    if bound is None:
        return {-1, 0, 1}
    low, high = bound["low"], bound["high"]
    signs = set()
    if low < ZERO:
        signs.add(-1)
    if low <= ZERO <= high:
        signs.add(0)
    if high > ZERO:
        signs.add(1)
    return signs


def _growth_status(guarantees, allows):
    status = "GUARANTEED" if guarantees else UNKNOWN if allows else "EXCLUDED"
    return {"status": status, "guaranteed": guarantees, "allowed_by_bounds": allows}


def _tariff(pair, row, delta):
    dollars = _bound(row.get("fee10_delta_usd"))
    years = _bound(row.get("fee10_year_pct"))
    signs = _signs(dollars) & _signs(years)
    feed.require(bool(signs), "согласованность знаков границ")
    sign = next(iter(signs)) if len(signs) == 1 else None
    same_sign = None
    if delta is not None:
        original = int(delta > ZERO) - int(delta < ZERO)
        if original not in signs:
            same_sign = False
        elif len(signs) == 1:
            same_sign = True

    left, right = pair.split("-")
    reverse = right + "-" + left
    growth = {pair: {"status": UNKNOWN}, reverse: {"status": UNKNOWN}}
    reverse_years = None
    if years is not None:
        low, high = years["low"], years["high"]
        feed.require(low > -HUNDRED, "положительный годовой множитель")
        reverse_years = {
            "low": -high / (ONE + high / HUNDRED),
            "high": -low / (ONE + low / HUNDRED),
        }

        def reverse_hits(endpoint):
            return -endpoint >= GROWTH_PCT * (ONE + endpoint / HUNDRED)

        growth = {
            pair: _growth_status(low >= GROWTH_PCT, high >= GROWTH_PCT),
            reverse: _growth_status(reverse_hits(high), reverse_hits(low)),
        }

    return {
        "fee10_year_pct": years,
        "fee10_delta_usd": dollars,
        "fee10_reverse_year_pct": reverse_years,
        "fee10_sign": sign,
        "fee10_same_sign": same_sign,
        "fee10_growth": growth,
    }


def _route(pair, rows, components, scales, delta):
    route = rows[pair].get("route")
    if not route or scales[pair] is None or delta is None:
        return {"route_status": UNKNOWN}
    vertices = Counter()
    direct = {term: ZERO for term in TERMS}
    for edge, sign in route.items():
        feed.require(edge in rows and type(sign) is int and sign in (-1, 1), "ориентация маршрута")
        left, right = edge.split("-")
        vertices[left] += sign
        vertices[right] -= sign

        if not rows[edge].get("route") or scales[edge] is None or None in components[edge].values():
            return {"route_status": UNKNOWN}
        feed.require(rows[edge]["route"] == {edge: 1}, "прямое звено маршрута")
        for term in TERMS:
            direct[term] += sign * components[edge][term] / scales[edge]
    left, right = pair.split("-")
    feed.require(vertices == Counter({left: 1, right: -1}), "концы маршрута")

    rebuilt = {term: scales[pair] * direct[term] for term in TERMS}
    for term in TERMS:
        if components[pair][term] is not None:
            _close(rebuilt[term], components[pair][term], "вклад по общему масштабу пары")
    total = sum(rebuilt.values(), ZERO)
    _close(total, delta, "сумма по маршруту")
    return {
        "route_status": "OK",
        "route": route.copy(),
        "route_components_usd": rebuilt,
        "route_total_usd": total,
        "route_residual_usd": total - delta,
    }


def _pair(pair, rows, components, scales, capitals, payments, months):
    left, right = pair.split("-")
    values, row = components[pair], rows[pair]
    delta = capitals[left] - capitals[right] if None not in (capitals[left], capitals[right]) else None
    archived = _number(row.get("delta_usd"))
    if delta is not None and archived is not None:
        _close(archived, delta, "разность конечного капитала")

    paid = _number(row.get("paid_delta_usd"))
    if None not in (payments[left], payments[right]):
        actual = payments[left] - payments[right]
        if paid is not None:
            _close(paid, actual, "разность платежей")
        paid = actual
    if delta is not None and None not in values.values():
        _close(sum(values.values(), ZERO), delta, "сумма денежных слагаемых")

    target = _goal_delta(capitals[right], months) if capitals[right] is not None else None
    selection, equity, fee = (values[key] for key in TERMS)
    needed = target - equity - fee if None not in (target, equity, fee) else None
    gap = needed - selection if None not in (needed, selection) else None
    shortfall = max(ZERO, target - delta) if None not in (target, delta) else None
    reference_shortfall = _number(row.get("shortfall_usd"))
    if shortfall is not None and reference_shortfall is not None:
        _close(shortfall, reference_shortfall, "порог роста в долларах")

    audit = _route(pair, rows, components, scales, delta)
    tariff = _tariff(pair, row, delta)
    complete = (None not in (delta, paid, gap, tariff["fee10_year_pct"], tariff["fee10_delta_usd"])
                and audit["route_status"] == "OK")
    return {
        "status": "OK" if complete else UNKNOWN,
        "delta_usd": delta,
        **values,
        "paid_delta_usd": paid,
        "scale_usd": scales[pair],
        "target_delta_usd": target,
        "selection_needed_usd": needed,
        "selection_gap_usd": gap,
        "shortfall_usd": shortfall,
        **audit,
        **tariff,
    }


def money(c):
    """Денежные слагаемые на масштабе каждой пары и границы при 10 б.п."""
    months, case_id = c.get("months"), c.get("id")
    if months is None or case_id is None:
        return {"status": UNKNOWN, "reason": "не хватает срока", "months": UNKNOWN, "pairs": {}}
    feed.require(case_id in feed.SPECS and months == feed.SPECS[case_id][1], "срок счета")
    with localcontext(PRECISION):
        source_books, source_pairs = c.get("books") or {}, c.get("pairs") or {}
        books = {k: (source_books.get(k) or {}) for k in feed.BOOKS}
        rows = {pair: (source_pairs.get(pair) or {}) for pair in feed.PAIRS}
        capitals = {k: _number(book.get("nav_usd")) for k, book in books.items()}
        payments = {k: _number(book.get("fees_usd")) for k, book in books.items()}
        feed.require(all(x is None or x > ZERO for x in capitals.values()), "положительный капитал")
        components = {pair: {term: _number((row.get("components") or {}).get(term)) for term in TERMS}
                      for pair, row in rows.items()}
        scales = {}
        for pair in rows:
            left, right = (capitals[k] for k in pair.split("-"))
            scales[pair] = _scale(left, right) if None not in (left, right) else None

        pairs = {pair: _pair(pair, rows, components, scales, capitals, payments, months) for pair in rows}
        complete = all(row["status"] == "OK" for row in pairs.values())
        result = {"status": "OK" if complete else UNKNOWN, "months": months, "pairs": pairs}
        if not complete:
            result["reason"] = "не хватает денежных слагаемых, маршрута или границ"
        return _serial(result)


def _offset(row):
    selection, equity, fee = (_number(row.get(key)) for key in TERMS)
    delta, shortfall = (_number(row.get(key)) for key in ("delta_usd", "shortfall_usd"))
    comp_pct, after_fee_pct = None, None
    if None in (selection, equity, fee):
        status = UNKNOWN
    elif selection >= ZERO or equity < ZERO:
        status = "NOT_APPLICABLE"
    else:
        status = "OK"
        comp_pct = equity * HUNDRED / -selection
        after_fee_pct = (equity + fee) * HUNDRED / -selection

    shift, shortage_after_shift = None, None
    bounds = _bound(row.get("fee10_delta_usd"))
    if delta is not None and bounds is not None:
        shift = {key: value - delta for key, value in bounds.items()}
        if shortfall is not None and shortfall > ZERO:
            shortage_after_shift = {"low": shortfall - shift["high"], "high": shortfall - shift["low"]}
    return {
        "compensation_status": status,
        "equity_offset_pct": comp_pct,
        "offset_after_fee_pct": after_fee_pct,
        "remaining_loss_usd": max(ZERO, -delta) if delta is not None else None,
        "shortfall_usd": shortfall,
        "fee10_shift_usd": shift,
        "uncovered_on_original_base_usd": shortage_after_shift,
    }


def _show(value):
    if value in (None, UNKNOWN):
        return UNKNOWN
    return format(Decimal(value), ",.2f").translate(str.maketrans(".,", ", "))


def _panel(cases):
    rows = []
    for case_name, case in cases.items():
        for pair in feed.PAIRS:
            row = case["pairs"].get(pair, {})
            rows.append([
                f"{case_name} / {pair}",
                *[_show(row.get(term)) for term in (*TERMS, "delta_usd", "selection_gap_usd")],
            ])
    main = cases["STRICT"]["pairs"].get("B-M", {})
    gap = _show(main.get("selection_gap_usd"))
    return {
        "title": "Состав, доля акций и прямые затраты на одном масштабе",
        "answer": (f"Для порога 0,5% годовых в STRICT паре B-M не хватило {gap} USD вклада состава"
                   if gap != UNKNOWN else "UNKNOWN, не хватает слагаемых B-M в STRICT"),
        "columns": [
            "Срок / пара", "Состав, USD", "Доля акций, USD", "Прямые затраты, USD",
            "Разница капиталов, USD", "До порога по составу, USD",
        ],
        "rows": rows,
        "note": ("Левая книга минус правая, денежный масштаб по конечным капиталам пары. "
                 "В последнем столбце минус означает запас. Порог задан от правой книги, доля акций "
                 "и вклад комиссии фиксированы. FLAT включает условное продолжение"),
    }


def study():
    records = feed.cases()
    feed.require(tuple(c["id"] for c in records) == tuple(feed.SPECS), "сроки STRICT и FLAT")
    cases = {c["id"]: money(c) for c in records}
    with localcontext(PRECISION):
        bridge = {name: {"pairs": {pair: _offset(case["pairs"].get(pair, {})) for pair in FOCUS}}
                  for name, case in cases.items()}
    bm = cases["STRICT"]["pairs"].get("B-M", {})
    return {
        "cases": cases,
        "bridge": _serial(bridge),
        "summary": {
            "status": "OK" if all(case["status"] == "OK" for case in cases.values()) else UNKNOWN,
            "B-M_STRICT_selection_gap_usd": bm.get("selection_gap_usd", UNKNOWN),
            "B-M_STRICT_fee10_sign": bm.get("fee10_sign", UNKNOWN),
            "scope": "Описательная арифметика прежних долей США, при 10 б.п. только внешние границы",
        },
        "panel": _panel(cases),
    }
