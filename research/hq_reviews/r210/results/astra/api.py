"""R210. Общая гарантия знака и обеспеченности подач на архивном счете"""

from fractions import Fraction
from heapq import merge
from itertools import groupby
from operator import itemgetter
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r210 import feed


def _events(g, charges):
    for tick in range(1, g["cap"] + 1):
        yield Fraction(10_000 * tick, g["p"]), charges


def _cash_limit(c, buffer):
    """Первая ставка со строго отрицательным остатком хотя бы на одном сигнале"""
    slack = {}
    for book in (c["left"], c["right"]):
        for row in c["signals"][book]:
            key = row["signal"], book
            feed.require(key not in slack, "повтор сигнала")
            if row["slack"] is None:
                raise ValueError("UNKNOWN остаток")
            slack[key] = row["slack"] + buffer
    if any(not c["signals"][book] for book in (c["left"], c["right"])):
        raise ValueError("UNKNOWN сигналы")
    if min(slack.values()) < 0:
        return Fraction(0), min(key for key, x in slack.items() if x < 0)

    streams = []
    for g in c["groups"].values():
        due = feed.prev.due(g)
        if due is None or g["p"] is None or g["cap"] is None:
            raise ValueError("UNKNOWN срок или цена")
        feed.require(g["date"] <= due and g["p"] > 0 and g["cap"] >= 0, "срок или цена")
        # Влияние одной ступени только на те подачи, где деньги уже изменились
        unit = feed.prev.unit(g)
        charges = [((date, book), unit * g["qty"][book]) for date, book in slack
                   if due <= date and book in g["qty"]]
        if charges and g["cap"]:
            streams.append(_events(g, charges))

    events = merge(*streams, key=itemgetter(0))
    for bp, batch in groupby(events, key=itemgetter(0)):
        for _, changes in batch:
            for key, amount in changes:
                slack[key] -= amount
        if min(slack.values()) < 0:
            return bp, min(key for key, x in slack.items() if x < 0)
    return None, None


def _rate(bp):
    return str(bp) if bp is not None else None


def joint(c, buffer_bp) -> dict:
    """Первое нарушение хотя бы одной из двух универсальных гарантий"""
    feed.require(type(buffer_bp) is int and buffer_bp in feed.BUFFERS, "запас")
    if not c["delta"] or c["threshold"] == "UNKNOWN":
        raise ValueError("UNKNOWN исходный знак или порог")
    sign = None if c["threshold"] is None else Fraction(c["threshold"])
    cash, first = _cash_limit(c, buffer_bp * feed.START // 10_000)
    threshold = min((b for b in (sign, cash) if b is not None), default=None)
    if threshold is None:
        binding = "NONE"
    elif sign == cash:
        binding = "BOTH"
    else:
        binding = "CASH" if cash == threshold else "SIGN"

    levels = {}
    for bp in feed.LEVELS:
        preserved = sign is None or bp < sign
        funded = cash is None or bp < cash
        levels[str(bp)] = dict(sign=preserved, funded=funded, both=preserved and funded)
    signal, book = first if first is not None and threshold == cash else (None, None)
    return dict(threshold_bp=_rate(threshold), sign_bp=_rate(sign), cash_bp=_rate(cash),
                binding=binding, first_book=book, first_signal=signal, levels=levels)


def _needed(c, bp):
    row = c["levels"][bp]
    return max(0, -int(row["left_slack"]), -int(row["right_slack"]))


def _panel(cases, summary):
    def price_rate(text):
        if text is None:
            return "Нет порога"
        return format(Fraction(text), ".3f").replace(".", ",")

    rows = []
    for b in feed.BUFFERS:
        usd = format(Fraction(feed.START * b, 10_000 * feed.USD), ".2f").replace(".", ",")
        limits = [price_rate(cases[f"{pair}/{b}"]["threshold_bp"]) for pair in feed.PAIRS]
        rows.append([usd, *limits])

    def cents(pair):
        amount = summary[pair]["required_at_10"]
        return format(Fraction(-(-amount // feed.CENT), 100), ".2f").replace(".", ",")

    needs = ", ".join(f"для {pair} {cents(pair)} USD" for pair in feed.PAIRS)
    cash_count = sum(r["binding"] == "CASH" for r in cases.values())
    return dict(
        title="Когда впервые не хватает кассы или теряется преимущество?",
        answer=f"В 2020 году при 10 б.п. с округлением вверх до цента нужно {needs}",
        columns=["Запас, USD", *(f"{pair}, б.п." for pair in feed.PAIRS)],
        rows=rows,
        note=(f"Нехватка денег определяет {cash_count} из {len(cases)} порогов. "
              "Порог в б.п. от цены сделки округлен до тысячных. Запас один на все подачи, "
              "количества фиксированы. С 12 июня расчет сценарный"),
    )


def study() -> dict:
    cases, summary = {}, {}
    for pair in feed.PAIRS:
        c: dict = feed.comparison(pair)
        need = _needed(c, 10)
        summary[pair] = dict(required_at_10=need,
                             required_bp=str(Fraction(10_000 * need, feed.START)))
        for b in feed.BUFFERS:
            result = joint(c, b)
            for bp, prior in c["levels"].items():
                level = result["levels"][str(bp)]
                feed.require(level["sign"] == (prior["sign"] == "PASS")
                             and level["funded"] == (_needed(c, bp) * 10_000 <= b * feed.START),
                             "сверка совместного предела")
            cases[f"{pair}/{b}"] = result
    return dict(cases=cases, summary=summary, panel=_panel(cases, summary))
