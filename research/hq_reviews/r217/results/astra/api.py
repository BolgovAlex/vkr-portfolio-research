"""Сравнение собственных и общих хвостов ES95 на 22 непересекающихся годах"""

from pathlib import Path
import sys
from typing import NamedTuple

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r217 import feed


class _Tail(NamedTuple):
    score: int                    # Собственный ES в единицах 1/11 исходной шкалы
    ties: int                     # Число потерь на уровне второй по величине
    weights: list[tuple[int, int]]  # Ненулевые веса со знаменателем 11 * ties


def _tail(values, starts):
    order = sorted(starts, key=values.__getitem__, reverse=True)
    top, cut = values[order[0]], values[order[1]]
    first = int(top > cut)
    stop = 2
    while stop < len(order) and values[order[stop]] == cut:
        stop += 1
    ties = stop - first
    # Если максимум разделен, распределяем всю массу между равными максимумами
    weights = [(i, 1 if first else 11) for i in order[first:stop]]
    if first:
        weights.append((order[0], 10 * ties))
    return _Tail(10 * top + cut, ties, weights)


def _compare(left, right, x, y):
    """Точные сравнения числителей до применения общей полосы"""
    own = left.score - right.score
    low = sum(w * (x[i] - y[i]) for i, w in right.weights)
    high = sum(w * (x[i] - y[i]) for i, w in left.weights)
    feed.require(low <= own * right.ties and own * left.ties <= high, "границы ES")
    equal = low == own * right.ties and own * left.ties == high
    return (feed.sign(own, 11), feed.sign(low, 11 * right.ties),
            feed.sign(high, 11 * left.ties), equal)


_SIGNS = ("negative", "zero", "positive")


def _counters():
    return {
        "own": dict.fromkeys(_SIGNS, 0),
        "on_right": dict.fromkeys(_SIGNS, 0),
        "on_left": dict.fromkeys(_SIGNS, 0),
        "sign_changes": dict.fromkeys(("on_right", "on_left", "either"), 0),
        "strict_inversions": dict.fromkeys(("on_right", "on_left", "either"), 0),
        "equal_bounds": 0,
    }


def _record(counts, own, low, high, equal):
    counts["own"][_SIGNS[own + 1]] += 1
    counts["on_right"][_SIGNS[low + 1]] += 1
    counts["on_left"][_SIGNS[high + 1]] += 1
    counts["equal_bounds"] += equal
    if low != high:
        changes = counts["sign_changes"]
        changes["either"] += 1
        changes["on_right"] += low != own
        changes["on_left"] += high != own
        if own and low * high < 0:
            inv = counts["strict_inversions"]
            inv["either"] += 1
            inv["on_right" if own > 0 else "on_left"] += 1


def tails(c):
    """Один проход по календарям, наружу только счетчики"""
    loss = {k: c["books"][k]["loss"] for k in feed.BOOKS}
    feed.require(feed.SIZE == 22 and all(len(v) == feed.WINDOWS and
                 all(type(x) is int for x in v) for v in loss.values()), "шкала и окна")
    pairs = {key: _counters() for key in feed.PAIRS}
    routes = [(k, *k.split("-")) for k in feed.PAIRS]
    n = hmb = 0
    for starts in feed.selections():
        feed.require(len(starts) == feed.SIZE and 0 <= starts[0] and starts[-1] < feed.WINDOWS
                     and all(j - i >= feed.WIDTH for i, j in zip(starts, starts[1:])),
                     "непересекающиеся годы")
        selected = {k: _tail(v, starts) for k, v in loss.items()}
        for key, left, right in routes:
            comparison = _compare(selected[left], selected[right], loss[left], loss[right])
            _record(pairs[key], *comparison)
        hmb += (feed.sign(selected["H"].score - selected["M"].score, 11) < 0 and
                feed.sign(selected["B"].score - selected["M"].score, 11) > 0)
        n += 1
    feed.require(n == feed.N, "число наборов")
    return {"status": "OK", "n": n, "pairs": pairs, "hmb_strict": hmb}


def _count(value):
    return format(value, ",").replace(",", " ")


def _panel(result):
    rows = []
    for key, row in result["pairs"].items():
        own = row["own"]
        rows.append([key, *[_count(own[k]) for k in _SIGNS],
                     _count(row["sign_changes"]["either"]),
                     _count(row["strict_inversions"]["either"])])
    return {
        "title": "Сохраняется ли порядок средних потерь в худших 5% годовых исходов?",
        "answer": ("Строгий порядок ES95 от меньшей потери к большей H, M, B получен в "
                   f"{_count(result['hmb_strict'])} из {_count(result['n'])} наборов"),
        "columns": ["Пара", "Слева ниже", "В полосе", "Слева выше",
                    "Смена знака", "Строгая инверсия"],
        "rows": rows,
        "note": ("Единица счета - набор из 22 лет. Первые три счетчика сравнивают собственные "
                 "ES95. Последние два учитывают хотя бы один из двух общих хвостов. "
                 "Наборы перекрываются, их частоты не прогнозируют риск"),
    }


def study():
    c, = feed.cases()
    result = tails(c)
    summary = {
        "n": result["n"], "hmb_strict": result["hmb_strict"],
        "limit": "Непересекающиеся годы внутри набора, общий путь между наборами. "
                 "Будущий годовой риск S08 неизвестен",
    }
    return {"cases": {"STRICT": result}, "summary": summary, "panel": _panel(result)}
