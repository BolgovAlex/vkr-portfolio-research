"""Неустранимые препятствия при заданных границах заморозки R166"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r166 import feed


FIELDS = ("n", "passed", "actions", "buys", "impossible", "frozen", "stocks")
DETAIL = ("candidate_only", "money", "known", "impossible_frozen", "impossible_stocks")
RELAX = ("limit_only", "actions", "buys", "one", "one_action", "one_buy", "zero_target", "one_zero_target")


def _bad_frozen(row, B, mode, h):
    """Точные нарушения по отдельным замороженным позициям"""
    U = row["U"]
    bad = []
    for c, goal in row["frozen"]:
        alpha = goal if mode == "TARGET" else feed.ISSUE
        if c + h * ((1 - alpha) * c + alpha * (U - c)) > alpha * B:
            bad.append(goal)
    return bad


def _over_stocks(row, B, K, h):
    return K + (1 + (1 - feed.STOCK) * h) * row["U"] > feed.STOCK * B


def _summaries(rows, *, detail=False):
    overall = {
        book: {mode: {str(bp): dict.fromkeys(FIELDS, 0) for bp in feed.BPS} for mode in feed.MODES}
        for book in feed.BOOKS
    }
    diagnostics = {}
    relaxed = {}
    if detail:
        diagnostics = {
            book: {mode: {str(bp): dict.fromkeys(DETAIL, 0) for bp in feed.BPS}
                   for mode in feed.MODES} for book in feed.BOOKS
        }
        relaxed = {book: {str(bp): dict.fromkeys(RELAX, 0) for bp in feed.BPS} for book in feed.BOOKS}

    for row in rows:
        book = row["book"]
        p = row["plans"][feed.PRIMARY]
        feed.require(p["K"] >= 0 and 0 < p["B"] <= 1, "Капитал или известные акции")
        for bp in feed.BPS:
            key, h = str(bp), feed.Q(bp, 10000)
            failures = {mode: feed.failures(row, p, mode, bp) for mode in feed.MODES}
            feed.require(failures["LIMIT"] <= failures["TARGET"], "Вложение правил")
            bad_goals = _bad_frozen(row, p["B"], "TARGET", h)
            for mode in feed.MODES:
                cols = overall[book][mode][key]
                fail = failures[mode]
                impossible_frozen = bool(_bad_frozen(row, feed.ONE, mode, h))
                impossible_stocks = _over_stocks(row, feed.ONE, feed.ZERO, h)
                impossible = impossible_frozen or impossible_stocks
                feed.require(
                    (not impossible_frozen or "frozen" in fail)
                    and (not impossible_stocks or "stocks" in fail)
                    and (mode != "TARGET" or bool(bad_goals) == ("frozen" in fail)),
                    "Проверка структурного отказа",
                )
                passed = not fail
                cols["n"] += 1
                cols["passed"] += passed
                cols["actions"] += passed and p["action"]
                cols["buys"] += passed and p["P"] > 0
                cols["impossible"] += impossible
                cols["frozen"] += "frozen" in fail
                cols["stocks"] += "stocks" in fail
                if detail:
                    extra = diagnostics[book][mode][key]
                    extra["candidate_only"] += bool(fail) and not impossible
                    extra["money"] += "money" in fail
                    extra["known"] += "known" in fail
                    extra["impossible_frozen"] += impossible_frozen
                    extra["impossible_stocks"] += impossible_stocks
            if detail and not failures["LIMIT"] and failures["TARGET"]:
                feed.require(failures["TARGET"] == {"frozen"} and bad_goals, "Причина отступления")
                cols = relaxed[book][key]
                action, buy = p["action"], p["P"] > 0
                one = len(bad_goals) == 1
                zero = any(goal == 0 for goal in bad_goals)
                cols["limit_only"] += 1
                cols["actions"] += action
                cols["buys"] += buy
                cols["one"] += one
                cols["one_action"] += one and action
                cols["one_buy"] += one and buy
                cols["zero_target"] += zero
                cols["one_zero_target"] += one and zero
    return overall, diagnostics, relaxed


def obstacles(rows):
    """Сосчитать допуски, действия и доказанные препятствия на фиксированном пакете"""
    return _summaries(rows)[0]
