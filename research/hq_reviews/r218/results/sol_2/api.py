"""Открытые счетчики годового риска по схемам EVEN и RUN."""

import sys
from heapq import nlargest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r218 import feed


SIGNS = ("negative", "zero", "positive")
FOCUS = ("B-M", "H-M")
ES_DEN = 21
BOOK_FIELDS = ("any_loss25", "any_dd25", "hidden", "var25", "es25")


def _book(row):
    losses, drawdowns = row["loss"], row["dd"]
    if losses is None or drawdowns is None:
        raise KeyError("годовой ряд")
    feed.require(len(losses) == len(drawdowns) == feed.WINDOWS, "размер годового ряда")
    feed.require(
        all(type(loss) is int and loss <= feed.UNIT for loss in losses)
        and all(type(dd) is int and 0 <= dd <= feed.UNIT for dd in drawdowns),
        "единицы годового риска",
    )
    feed.require(
        all(feed.sign(loss - dd) <= 0 for loss, dd in zip(losses, drawdowns)),
        "годовая потеря выше внутригодовой просадки",
    )
    return losses, drawdowns


def _metrics(book, selection):
    losses, drawdowns = book
    highest, second = nlargest(2, (losses[i] for i in selection))
    return highest, second, 20 * highest + second, max(drawdowns[i] for i in selection)


def _events(highest, var, es_numer, worst_dd):
    var_above = feed.sign(var - feed.LIMIT) > 0
    es_above = feed.sign(es_numer - ES_DEN * feed.LIMIT, ES_DEN) > 0
    loss_above = feed.sign(highest - feed.LIMIT) > 0
    dd_above = feed.sign(worst_dd - feed.LIMIT) > 0
    feed.require(var_above <= es_above <= loss_above <= dd_above, "включения превышений")
    return {
        "any_loss25": loss_above,
        "any_dd25": dd_above,
        "hidden": dd_above and not loss_above,
        "var25": var_above,
        "es25": es_above,
    }


def _pair_counter():
    return {"own": dict.fromkeys(SIGNS, 0), "dd": dict.fromkeys(SIGNS, 0), "opposite": 0}


def _aggregate(prepared, selections):
    books = {name: dict.fromkeys(BOOK_FIELDS, 0) for name in feed.BOOKS}
    pairs = {pair: _pair_counter() for pair in feed.PAIRS}
    hmb_strict = 0

    for selection in selections:
        es_scores, dd_scores = {}, {}
        for name, book in prepared.items():
            highest, var, es, worst_dd = _metrics(book, selection)
            for key, occurred in _events(highest, var, es, worst_dd).items():
                books[name][key] += occurred
            es_scores[name] = es
            dd_scores[name] = worst_dd

        if (
            feed.sign(es_scores["M"] - es_scores["H"], ES_DEN) > 0
            and feed.sign(es_scores["B"] - es_scores["M"], ES_DEN) > 0
        ):
            hmb_strict += 1
        for pair, result in pairs.items():
            left, right = pair.split("-")
            own_sign = feed.sign(es_scores[left] - es_scores[right], ES_DEN)
            dd_sign = feed.sign(dd_scores[left] - dd_scores[right])
            result["own"][SIGNS[own_sign + 1]] += 1
            result["dd"][SIGNS[dd_sign + 1]] += 1
            result["opposite"] += own_sign * dd_sign == -1

    return {"status": "OK", "n": len(selections), "books": books, "pairs": pairs, "hmb_strict": hmb_strict}


def risk(c):
    """Сравнить пороговые события и направление двух мер по одному календарю."""
    try:
        name = c["id"]
        feed.require(name in feed.SCHEMES and feed.SCHEMES[name] == (c["n"], c["copies"]), "схема и кратность")
        selections = c["sets"]
        feed.validate(name, selections)
        prepared = {name: _book(c["books"][name]) for name in feed.BOOKS}
        return _aggregate(prepared, selections)
    except KeyError:
        return {"status": "UNKNOWN", "reason": "нет части календаря или годовых рядов", "n": 0}
    except (ValueError, TypeError, ArithmeticError):
        return {"status": "STOP", "reason": "противоречие ряда, календаря или пороговых событий", "n": 0}


def _panel(cases):
    answer_parts = []
    rows = []
    for name in feed.SCHEMES:
        case = cases[name]
        for pair in FOCUS:
            if case["status"] == "OK":
                record = case["pairs"][pair]
                cells = [str(case["n"]), str(record["own"]["negative"]), str(record["dd"]["negative"]),
                         str(record["opposite"])]
                if pair == "B-M":
                    answer_parts.append(f'{name} - {record["opposite"]} из {case["n"]}')
            else:
                cells = [case["status"]] * 4
                if pair == "B-M":
                    answer_parts.append(f'{name} - {case["status"]}')
            rows.append([f"{name}, {pair}", *cells])
    return {
        "title": "Сколько раз ES95 и просадка меняют порядок счетов",
        "answer": "Строгие расхождения для B-M. " + ", ".join(answer_parts),
        "columns": [
            "Схема и пара", "Всего наборов", "ES95 слева ниже, наборов",
            "Худшая просадка слева ниже, наборов", "Противоположный порядок, наборов",
        ],
        "rows": rows,
        "note": (
            "В каждом наборе 21 непересекающийся год. Строгое расхождение требует двух "
            "противоположных знаков за полосой близости. Схемы показаны по отдельности"
        ),
    }


def study():
    inputs = feed.cases()
    feed.require(len(inputs) == len(feed.SCHEMES) and {c["id"] for c in inputs} == feed.SCHEMES.keys(),
                 "набор схем")
    cases = {c["id"]: risk(c) for c in inputs}
    summary = {}
    for name, case in cases.items():
        row = {"status": case["status"], "n": case["n"]}
        if case["status"] == "OK":
            row.update(
                hmb_strict=case["hmb_strict"],
                opposite={pair: case["pairs"][pair]["opposite"] for pair in FOCUS},
            )
        else:
            row["reason"] = case["reason"]
        summary[name] = row
    summary["note"] = "Обе схемы описывают один путь разработки, наборы между собой перекрываются"
    return {"cases": cases, "summary": summary, "panel": _panel(cases)}
