"""Знаки разностей роста, комиссии и вклада окон с полным допуском"""

from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r218 import feed


SIGNS = {-1: "negative", 0: "zero", 1: "positive"}
TERMS = ("net", "gross", "drag", "full_ready", "cash_rule")
FLIPS = ("strict_flips", "threshold_flips", "ready_flips")


def _differences(left, right):
    left_log, left_drag = left
    right_log, right_drag = right
    net = tuple(a - b for a, b in zip(left_log, right_log, strict=True))
    drag = tuple(a - b for a, b in zip(left_drag, right_drag, strict=True))
    return net, drag


def _pair_counts(net, drag, full_ready, sets, copies):
    counts = {name: dict.fromkeys(SIGNS.values(), 0) for name in TERMS}
    counts.update(dict.fromkeys(FLIPS, 0))

    full = tuple(value if ready else 0 for value, ready in zip(net, full_ready, strict=True))
    columns = (net, drag, full)
    expected_sums = [copies * sum(column) for column in columns]
    sums = [0, 0, 0]
    years = feed.SIZE
    threshold = years * feed.DELTA

    for starts in sets:
        selected = tuple(sum(column[i] for i in starts) for column in columns)
        for pos, value in enumerate(selected):
            sums[pos] += value
        net_sum, drag_sum, full_sum = selected
        gross_sum = net_sum + drag_sum
        cash_sum = net_sum - full_sum

        net_sign = feed.sign(net_sum, years)
        gross_sign = feed.sign(gross_sum, years)
        full_sign = feed.sign(full_sum, years)
        counts["net"][SIGNS[net_sign]] += 1
        counts["gross"][SIGNS[gross_sign]] += 1
        counts["drag"][SIGNS[feed.sign(drag_sum, years)]] += 1
        counts["full_ready"][SIGNS[full_sign]] += 1
        counts["cash_rule"][SIGNS[feed.sign(cash_sum, years)]] += 1

        counts["strict_flips"] += net_sign * gross_sign < 0
        counts["threshold_flips"] += (
            feed.sign(net_sum - threshold, years) * feed.sign(gross_sum - threshold, years) < 0
        )
        counts["ready_flips"] += net_sign * full_sign < 0

    feed.require(sums == expected_sums, "тождество средних")
    return counts


def _unknown(reason, n=0, full_ready_counts=None):
    return {"status": "UNKNOWN", "reason": reason, "n": n, "pairs": {},
            "full_ready_counts": {} if full_ready_counts is None else full_ready_counts}


def costs(c):
    """Возвращает только агрегированные счетчики в одной схеме"""
    name, n, copies, sets = (c.get(key) for key in ("id", "n", "copies", "sets"))
    if None in (name, n, copies, sets):
        return _unknown("не хватает календаря")
    feed.require(name in feed.SCHEMES and (n, copies) == feed.SCHEMES[name], "схема и кратность")
    feed.validate(name, sets)

    ready = c.get("ready")
    source = c.get("books") or {}
    books = {name: tuple((source.get(name) or {}).get(key) for key in ("log", "drag"))
             for name in feed.BOOKS}
    vectors = (ready, *(vector for series in books.values() for vector in series))
    for vector in vectors:
        if vector is not None:
            feed.require(isinstance(vector, (list, tuple)) and len(vector) == feed.WINDOWS, "размер ряда")
            feed.require(all(value is None or type(value) is int for value in vector), "целая шкала")

    if ready is None or None in ready:
        return _unknown("не хватает числа месяцев допуска", n)
    feed.require(all(0 <= value <= feed.WIDTH for value in ready), "число месяцев допуска")
    full_ready = tuple(value == feed.WIDTH for value in ready)
    distribution = dict.fromkeys(map(str, range(feed.SIZE + 1)), 0)
    for starts in sets:
        distribution[str(sum(full_ready[i] for i in starts))] += 1

    if any(vector is None or None in vector for vector in vectors[1:]):
        return _unknown("не хватает годовых вкладов или комиссий", n, distribution)
    feed.require(all(value >= 0 for _, drag in books.values() for value in drag), "прямая комиссия")

    pairs = {}
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        net, drag = _differences(books[left], books[right])
        pairs[pair] = _pair_counts(net, drag, full_ready, sets, copies)
    return {"status": "OK", "n": n, "pairs": pairs, "full_ready_counts": distribution}


def _signs(terms):
    return " / ".join(str(terms[label]) for label in SIGNS.values())


def _panel(cases):
    rows = []
    for scheme, case in cases.items():
        for pair in feed.PAIRS:
            stats = case["pairs"].get(pair)
            label = f"{scheme} / {pair}"
            if stats is None:
                rows.append([label, *["UNKNOWN"] * 5])
            else:
                rows.append([
                    label, _signs(stats["net"]), _signs(stats["gross"]),
                    str(stats["strict_flips"]), str(stats["threshold_flips"]), str(stats["ready_flips"]),
                ])
    if all(case["status"] == "OK" for case in cases.values()):
        even, run = (cases[scheme] for scheme in feed.SCHEMES)
        answer = (f"B-M ниже нуля в {even['pairs']['B-M']['net']['negative']} из {even['n']} наборов EVEN "
                  f"и {run['pairs']['B-M']['net']['negative']} из {run['n']} наборов RUN, "
                  f"снятие комиссии меняет знак H-M в {even['pairs']['H-M']['strict_flips']} и "
                  f"{run['pairs']['H-M']['strict_flips']} наборах соответственно")
    else:
        answer = "UNKNOWN для схем с неполным входом"
    return {
        "title": "Комиссия и вклад лет с полным допуском",
        "answer": answer,
        "columns": [
            "Схема / пара",
            "После затрат - / 0 / +, наборов",
            "До комиссии - / 0 / +, наборов",
            "Строгая смена у нуля, наборов",
            "Строгая смена у порога, наборов",
            "Полный допуск против итога, наборов",
        ],
        "rows": rows,
        "note": ("EVEN содержит 37 наборов, RUN содержит 259, по 21 окну в каждом. Ноль означает полосу "
                 "близости. Порог роста ln(1,005). Одна история США и сохраненные решения"),
    }


def study():
    records = feed.cases()
    feed.require(tuple(c["id"] for c in records) == tuple(feed.SCHEMES), "состав схем")
    cases = {c["id"]: costs(c) for c in records}
    primary = {}
    for name, result in cases.items():
        primary[name] = {
            "n": result["n"],
            "status": result["status"],
            **{
                pair: {key: result["pairs"][pair][key] for key in ("strict_flips", "ready_flips")}
                for pair in ("B-M", "H-M")
                if pair in result["pairs"]
            },
        }
    return {
        "cases": cases,
        "summary": {
            "schemes": primary,
            "scope": "Одна история разработки США, сохраненные доли и комиссия 3 б.п. на сторону",
        },
        "panel": _panel(cases),
    }
