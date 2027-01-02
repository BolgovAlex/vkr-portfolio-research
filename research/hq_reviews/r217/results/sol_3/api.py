"""Прямые комиссии и вклад лет с месяцами по правилу денег"""

from operator import itemgetter
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r217 import feed


SIGN_NAMES = {-1: "negative", 0: "zero", 1: "positive"}
SIGN_FIELDS = ("net", "gross", "drag", "full_ready", "cash_rule")
COUNT_FIELDS = (
    "strict_flips",
    "threshold_flips",
    "near_zero_transitions",
    "near_threshold_transitions",
    "net_threshold_equal",
    "gross_threshold_equal",
    "full_ready_opposite",
)


def _pair_counts():
    return {
        **{field: dict.fromkeys(SIGN_NAMES.values(), 0) for field in SIGN_FIELDS},
        **dict.fromkeys(COUNT_FIELDS, 0),
    }


def _count_pair(counts, left, right, years):
    left_net, left_drag, left_full = left
    right_net, right_drag, right_full = right
    net = left_net - right_net
    drag = left_drag - right_drag
    gross = net + drag
    full = left_full - right_full
    cash_rule = net - full

    s_net = feed.sign(net, years)
    s_gross = feed.sign(gross, years)
    s_full = feed.sign(full, years)
    counts["net"][SIGN_NAMES[s_net]] += 1
    counts["gross"][SIGN_NAMES[s_gross]] += 1
    counts["drag"][SIGN_NAMES[feed.sign(drag, years)]] += 1
    counts["full_ready"][SIGN_NAMES[s_full]] += 1
    counts["cash_rule"][SIGN_NAMES[feed.sign(cash_rule, years)]] += 1

    threshold = years * feed.DELTA
    net_vs_threshold = feed.sign(net - threshold, years)
    gross_vs_threshold = feed.sign(gross - threshold, years)
    counts["strict_flips"] += s_net * s_gross < 0
    counts["threshold_flips"] += net_vs_threshold * gross_vs_threshold < 0
    counts["near_zero_transitions"] += (s_net == 0) != (s_gross == 0)
    counts["near_threshold_transitions"] += (net_vs_threshold == 0) != (gross_vs_threshold == 0)
    counts["net_threshold_equal"] += net == threshold
    counts["gross_threshold_equal"] += gross == threshold
    counts["full_ready_opposite"] += s_net * s_full < 0


def _tally(books, full_ready, selections):
    pairs = {pair: _pair_counts() for pair in feed.PAIRS}
    comparisons = [(pairs[pair], *pair.split("-")) for pair in feed.PAIRS]
    columns = {
        name: (
            net,
            drag,
            tuple(value if full else 0 for value, full in zip(net, full_ready, strict=True)),
        )
        for name, (net, drag) in books.items()
    }
    full_ready_counts = {}
    n = 0
    for starts in selections:
        years = len(starts)
        # Суммируем сохраненные окна в том же порядке и с одним знаменателем
        pick = itemgetter(*starts) if years > 1 else lambda values: (values[starts[0]],)
        full_count = sum(pick(full_ready))
        full_ready_counts[full_count] = full_ready_counts.get(full_count, 0) + 1
        totals = {name: tuple(sum(pick(column)) for column in series)
                  for name, series in columns.items()}
        for counts, left, right in comparisons:
            _count_pair(counts, totals[left], totals[right], years)
        n += 1
    return {
        "status": "OK",
        "n": n,
        "pairs": pairs,
        "full_ready_counts": {str(count): full_ready_counts[count] for count in sorted(full_ready_counts)},
    }


def costs(c):
    """Возвращает только счетчики по всем календарным наборам STRICT"""
    ready = c.get("ready")
    source = c.get("books") or {}
    books = {name: tuple((source.get(name) or {}).get(key) for key in ("log", "drag"))
             for name in feed.BOOKS}
    vectors = (ready, *(vector for series in books.values() for vector in series))
    for vector in vectors:
        if vector is not None:
            feed.require(isinstance(vector, (list, tuple)) and len(vector) == feed.WINDOWS, "размер ряда")
            feed.require(all(value is None or type(value) is int for value in vector), "целая шкала")
    if any(vector is None or None in vector for vector in vectors):
        return {"status": "UNKNOWN", "reason": "не хватает годовых вкладов или месяцев допуска",
                "n": 0, "pairs": {}, "full_ready_counts": {}}

    feed.require(all(0 <= value <= feed.WIDTH for value in ready), "число месяцев допуска")
    feed.require(all(value >= 0 for _, drag in books.values() for value in drag), "прямая комиссия")
    full_ready = tuple(value == feed.WIDTH for value in ready)
    result = _tally(books, full_ready, feed.selections())
    feed.require(result["n"] == feed.N, "число календарных наборов")
    return result


def _signs(counts):
    return " / ".join(str(counts[key]) for key in SIGN_NAMES.values())


def _panel(result):
    pairs = result["pairs"]
    rows = [
        [pair, _signs(counts["net"]), _signs(counts["gross"]), str(counts["strict_flips"]),
         str(counts["threshold_flips"]), str(counts["full_ready_opposite"])]
        for pair, counts in pairs.items()
    ]
    n = result["n"]
    if pairs:
        answer = (f"Строгая смена знака у нуля при снятии комиссии на {n} наборах "
                  f"для B-M - {pairs['B-M']['strict_flips']}, для H-M - {pairs['H-M']['strict_flips']}")
        note = (f"Общий знаменатель {n} наборов по {feed.SIZE} лет. В столбцах со знаками 0 означает "
                "полосу близости. Порог роста ln(1,005). Доли портфеля сохранены, "
                "наборы относятся к одной истории разработки")
    else:
        answer = "UNKNOWN, не хватает годовых вкладов или месяцев допуска"
        note = "Для расчета нужны годовые вклады и число месяцев допуска по каждому окну"
        rows = [[pair, "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN"] for pair in ("B-M", "H-M")]
    return {
        "title": "Меняет ли прямая комиссия знак годового сравнения",
        "answer": answer,
        "columns": [
            "Пара",
            "После затрат - / 0 / +, наборов",
            "До комиссии - / 0 / +, наборов",
            "Строгая смена у нуля, наборов",
            "Строгая смена у порога, наборов",
            "Годы полного выбора против итога, наборов",
        ],
        "rows": rows,
        "note": note,
    }


def study():
    """Готовит открытый результат и таблицу для отчета"""
    cases = feed.cases()
    feed.require(len(cases) == 1, "число наборов входных рядов")
    result = costs(cases[0])
    pairs = result["pairs"]
    return {
        "cases": {"STRICT": result},
        "summary": {
            "status": result["status"],
            "n": result["n"],
            "strict_flips": {pair: pairs[pair]["strict_flips"] for pair in ("B-M", "H-M")} if pairs else None,
            "full_ready_opposite": {pair: pairs[pair]["full_ready_opposite"] for pair in ("B-M", "H-M")}
            if pairs else None,
            "scope": "Календарные наборы разработки при сохраненных решениях и ставке 3 б.п. на сторону",
        },
        "panel": _panel(result),
    }
