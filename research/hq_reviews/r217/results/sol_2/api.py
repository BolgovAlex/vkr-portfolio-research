"""Открытые счетчики годового риска по полному семейству календарей."""

import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r217 import feed


SIGNS = ("negative", "zero", "positive")
LEADERS = (*feed.BOOKS, "tie")
TAIL_DEN = 11
BITS = tuple(1 << index for index in range(feed.WINDOWS))


@dataclass(frozen=True)
class _Book:
    losses: tuple[int, ...]
    drawdowns: tuple[int, ...]
    hidden: int
    loss_zero: int
    dd_zero: int
    loss_equal: int
    dd_equal: int


def _read_book(row):
    losses, drawdowns = row["loss"], row["dd"]
    if losses is None or drawdowns is None:
        raise KeyError("ряд годового риска")
    feed.require(len(losses) == len(drawdowns) == feed.WINDOWS, "размер годового ряда")
    feed.require(
        all(type(loss) is int and loss <= feed.UNIT for loss in losses)
        and all(type(dd) is int and 0 <= dd <= feed.UNIT for dd in drawdowns),
        "единицы годового риска",
    )
    loss_signs = [feed.sign(value - feed.LIMIT) for value in losses]
    dd_signs = [feed.sign(value - feed.LIMIT) for value in drawdowns]
    return _Book(
        tuple(losses),
        tuple(drawdowns),
        sum(bit for bit, loss, dd in zip(BITS, loss_signs, dd_signs) if loss <= 0 < dd),
        sum(bit for bit, sign in zip(BITS, loss_signs) if sign == 0),
        sum(bit for bit, sign in zip(BITS, dd_signs) if sign == 0),
        sum(bit for bit, value in zip(BITS, losses) if value == feed.LIMIT),
        sum(bit for bit, value in zip(BITS, drawdowns) if value == feed.LIMIT),
    )


def _counter():
    return {
        "var25": dict.fromkeys(SIGNS, 0),
        "es25": dict.fromkeys(SIGNS, 0),
        "any_loss25": 0,
        "any_dd25": 0,
        "hidden": 0,
        "hidden_windows": {"all": Counter(), "without_any_loss": Counter()},
        "near_window25": {"loss": 0, "dd": 0},
        "exact_equal25": {"var": 0, "es": 0, "loss_window": 0, "dd_window": 0},
    }


def _risk_values(book, selection):
    highest, second, *_ = sorted((book.losses[i] for i in selection), reverse=True)
    worst_dd = max(book.drawdowns[i] for i in selection)
    return highest, second, 10 * highest + second, worst_dd


def _count_book(out, book, mask, highest, second, es_numer, worst_dd):
    var_gap = second - feed.LIMIT
    es_gap = es_numer - TAIL_DEN * feed.LIMIT
    out["var25"][SIGNS[feed.sign(var_gap) + 1]] += 1
    out["es25"][SIGNS[feed.sign(es_gap, TAIL_DEN) + 1]] += 1

    loss_excess = feed.sign(highest - feed.LIMIT) > 0
    dd_excess = feed.sign(worst_dd - feed.LIMIT) > 0
    hidden_count = (mask & book.hidden).bit_count()
    out["any_loss25"] += loss_excess
    out["any_dd25"] += dd_excess
    out["hidden_windows"]["all"][hidden_count] += 1
    if not loss_excess:
        out["hidden"] += dd_excess
        out["hidden_windows"]["without_any_loss"][hidden_count] += 1

    out["near_window25"]["loss"] += bool(mask & book.loss_zero)
    out["near_window25"]["dd"] += bool(mask & book.dd_zero)
    out["exact_equal25"]["var"] += var_gap == 0
    out["exact_equal25"]["es"] += es_gap == 0
    out["exact_equal25"]["loss_window"] += bool(mask & book.loss_equal)
    out["exact_equal25"]["dd_window"] += bool(mask & book.dd_equal)


def _leader(values, denominator):
    name = min(values, key=values.__getitem__)
    lowest = values[name]
    if any(other != name and feed.sign(value - lowest, denominator) == 0 for other, value in values.items()):
        return "tie"
    return name


def _aggregate(prepared, selections, expected_n):
    books = {name: _counter() for name in feed.BOOKS}
    cross = {name: dict.fromkeys(LEADERS, 0) for name in LEADERS}
    es_leaders = dict.fromkeys(LEADERS, 0)
    dd_leaders = dict.fromkeys(LEADERS, 0)
    hmb_strict = count = 0

    for selection in selections:
        feed.require(
            len(selection) == feed.SIZE
            and 0 <= selection[0] <= selection[-1] < feed.WINDOWS
            and all(b - a >= feed.WIDTH for a, b in zip(selection, selection[1:])),
            "пересечение годовых окон",
        )
        mask = sum(BITS[i] for i in selection)
        es_scores, dd_scores = {}, {}
        for name, book in prepared.items():
            highest, second, es, worst_dd = _risk_values(book, selection)
            _count_book(books[name], book, mask, highest, second, es, worst_dd)
            es_scores[name] = es
            dd_scores[name] = worst_dd

        if (
            feed.sign(es_scores["M"] - es_scores["H"], TAIL_DEN) > 0
            and feed.sign(es_scores["B"] - es_scores["M"], TAIL_DEN) > 0
        ):
            hmb_strict += 1
        es_name = _leader(es_scores, TAIL_DEN)
        dd_name = _leader(dd_scores, 1)
        es_leaders[es_name] += 1
        dd_leaders[dd_name] += 1
        cross[es_name][dd_name] += 1
        count += 1

    feed.require(count == expected_n, "число наборов")
    for result in books.values():
        result["hidden_windows"] = {
            key: {str(windows): count for windows, count in sorted(hist.items())}
            for key, hist in result["hidden_windows"].items()
        }
    return {
        "status": "OK",
        "n": count,
        "books": books,
        "hmb_strict": hmb_strict,
        "leaders": {
            "es": es_leaders,
            "worst_dd": dd_leaders,
            "cross": cross,
            "different_strict": sum(cross[a][b] for a in feed.BOOKS for b in feed.BOOKS if a != b),
        },
    }


def risk(c):
    """Рассчитать только счетчики, без вывода значений отдельных календарей."""
    try:
        prepared = {name: _read_book(c["books"][name]) for name in feed.BOOKS}
        return _aggregate(prepared, feed.selections(), feed.N)
    except KeyError:
        return {"status": "UNKNOWN", "reason": "нет части годовых рядов", "n": 0}
    except (ValueError, TypeError, ArithmeticError):
        return {"status": "STOP", "reason": "противоречие ряда или календаря", "n": 0}


def _integer(value):
    return f"{value:,}".replace(",", " ")


def _panel(result):
    status = result["status"]
    if status == "OK":
        n = _integer(result["n"])
        hmb = _integer(result["hmb_strict"])
        answer = f"Строгий порядок ES95 H, M, B от меньшего к большему выполнен в {hmb} из {n} наборов"
        rows = [
            [
                name,
                _integer(book["var25"]["positive"]),
                _integer(book["es25"]["positive"]),
                _integer(book["any_loss25"]),
                _integer(book["any_dd25"]),
                _integer(book["hidden"]),
            ]
            for name, book in result["books"].items()
        ]
    else:
        answer = f"Оценка годового риска - {status}"
        rows = [[name, *([status] * 5)] for name in feed.BOOKS]
    return {
        "title": "Годовые потери и просадки выше порога 25%",
        "answer": answer,
        "columns": [
            "Книга", "VaR95 выше 25%, наборов", "ES95 выше 25%, наборов",
            "Есть потеря выше 25%, наборов", "Есть просадка выше 25%, наборов",
            "Просадка выше при всех потерях в пределах, наборов",
        ],
        "rows": rows,
        "note": (
            "В каждом наборе 22 непересекающихся года. Счетчики превышений идут за полосой близости. "
            "Один и тот же месячный переход может входить в разные наборы"
        ),
    }


def study():
    inputs = feed.cases()
    feed.require(len(inputs) == 1, "число окон разработки")
    result = risk(inputs[0])
    summary = {"status": result["status"], "n": result["n"]}
    if result["status"] == "OK":
        summary.update(
            hmb_strict=result["hmb_strict"],
            different_strict_leaders=result["leaders"]["different_strict"],
            note="Частоты по перекрывающимся наборам описывают сохраненную историю",
        )
    else:
        summary["reason"] = result["reason"]
    return {"cases": {"STRICT": result}, "summary": summary, "panel": _panel(result)}
