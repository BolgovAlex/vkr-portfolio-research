"""Условные множители R169 по заранее заданным ступеням"""

from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r169 import feed


def verified_trade(book, arm):
    """Проверить допуск и независимо восстановить кассу в момент заявки"""
    plan = feed.trade(book, book["k"][arm])
    target = tuple(plan["alpha"] * x for x in book["x"])
    rebuilt = tuple(x + d for x, d in zip(book["c"], plan["d"], strict=True))
    buy = sum((d for d in plan["d"] if d > 0), feed.ZERO)
    sell = book["e"] + sum((-d for d in plan["d"] if d < 0), feed.ZERO)
    initial = feed.ONE - book["e"] - sum(book["c"], feed.ZERO)
    cash = initial + (1 - feed.F) * sell - (1 + feed.F) * buy
    feed.require(
        initial >= 0
        and rebuilt == target
        and (buy, sell) == (plan["buys"], plan["sales"])
        and cash == plan["cash"]
        and cash + sum(target, feed.ZERO) == plan["cap"]
        and plan["fee"] == feed.F * (buy + sell)
        and feed.fits(plan, book["risk"][arm]),
        "Баланс или допуск сигнала",
    )
    return plan


def multipliers(book, plan, actual):
    """Сверить множитель с оценкой акций и кассы на закрытии"""
    feed.require(type(actual) in (int, Fraction), "Неизвестный или неточный исход")
    alpha = plan["alpha"]
    gross = feed.ONE - alpha * actual
    net = gross - plan["fee"]
    stock = alpha * (sum(book["x"], feed.ZERO) - actual)
    feed.require(
        stock >= 0 and net > 0 and net == plan["cash"] + stock,
        "Оценка на закрытии",
    )
    return net, gross


def _counts():
    cell = dict.fromkeys(("active", "gap", "cut", "mix_cut", "better", "same", "worse",
                         "fee_flip"), 0)
    cell["hits"] = dict.fromkeys(feed.ARMS, 0)
    return cell


def outcomes(rows):
    result = {key: _counts() for key in feed.BOOKS}
    last_end = None
    for row in rows:
        day, end = row["day"], row["end"]
        feed.require(day < end and (last_end is None or day == last_end), "Календарь")
        last_end = end
        if not row["ready"]:
            continue
        pending = {}
        for key in feed.BOOKS:
            entry = row["books"][key]
            book = {name: entry[name] for name in ("x", "c", "e", "risk", "k")}
            plans = {a: verified_trade(book, a) for a in feed.ARMS}
            feed.require(
                book["risk"]["ROBUST"] >= max(book["risk"]["MAX"], book["risk"]["MIX"])
                and book["k"]["ROBUST"] <= min(book["k"]["MAX"], book["k"]["MIX"]),
                "Вложенность",
            )
            pending[key] = book, plans

        for key, (book, plans) in pending.items():
            actual = row["books"][key]["actual_loss"]
            marks = {arm: multipliers(book, plan, actual) for arm, plan in plans.items()}
            out = result[key]
            out["active"] += 1
            out["gap"] += book["risk"]["ROBUST"] > book["risk"]["MAX"]
            out["cut"] += book["k"]["ROBUST"] < book["k"]["MAX"]
            out["mix_cut"] += book["k"]["ROBUST"] < book["k"]["MIX"]
            for arm, (net, _) in marks.items():
                out["hits"][arm] += net <= feed.ONE - feed.BUDGET
            rn, rg = marks["ROBUST"]
            mn, mg = marks["MAX"]
            if rn == mn:
                out["same"] += 1
            elif rn > mn:
                out["better"] += 1
            else:
                out["worse"] += 1
            out["fee_flip"] += (rn - mn) * (rg - mg) < 0

    feed.require(result["H"]["active"] > 0, "Нет активных сигналов")
    return result
