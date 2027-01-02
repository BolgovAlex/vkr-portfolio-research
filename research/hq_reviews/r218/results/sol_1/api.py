"""Рост и оборот при равной кратности годовых окон R218"""

from collections import Counter
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r218 import feed


SIGNS = ("negative", "zero", "positive")


def _book_sums(c, sets, copies):
    books = c.get("books") or {}
    sums = {}
    for book in feed.BOOKS:
        source = books.get(book) or {}
        logs, turns = (source.get(k) for k in ("log", "turn"))
        if logs is None or turns is None:
            continue
        feed.require(len(logs) == len(turns) == feed.WINDOWS, "число окон")
        if any(v is None for v in logs) or any(v is None for v in turns):
            continue
        feed.require(all(type(v) is int for v in logs), "масштаб роста")
        feed.require(all(type(v) is int and v >= 0 for v in turns), "масштаб оборота")
        year_totals = [(sum(logs[i] for i in row), sum(turns[i] for i in row)) for row in sets]
        feed.require(sum(g for g, _ in year_totals) == copies * sum(logs), "средний рост")
        feed.require(sum(t for _, t in year_totals) == copies * sum(turns), "средний оборот")
        sums[book] = year_totals
    return sums


def _distribution(counts):
    return {label: counts[i] for i, label in enumerate(SIGNS, -1)}


def _pair(left, right, n):
    size = feed.SIZE
    net, growth, turn = Counter(), Counter(), Counter()
    joint = boundary = 0
    net_total = turn_total = 0
    for (lg, lt), (rg, rt) in zip(left, right, strict=True):
        delta, turnover = lg - rg, lt - rt
        growth_sign = feed.sign(delta - size * feed.DELTA, size)
        turn_sign = feed.sign(turnover - size * feed.LIMIT, size)
        net[feed.sign(delta, size)] += 1
        growth[growth_sign] += 1
        turn[turn_sign] += 1
        if growth_sign > 0 and turn_sign < 0:
            joint += 1
        elif growth_sign >= 0 and turn_sign <= 0:
            boundary += 1
        net_total += delta
        turn_total += turnover
    den = size * n
    return dict(
        status="OK", net=_distribution(net), growth=_distribution(growth),
        turn=_distribution(turn), joint=joint, boundary=boundary,
        mean_sign=feed.sign(net_total, den),
        mean_threshold_sign=feed.sign(net_total - den * feed.DELTA, den),
        mean_turn_threshold_sign=feed.sign(turn_total - den * feed.LIMIT, den),
    )


def growth(c):
    """Знаки по наборам и отдельно знаки средних по симметричному охвату"""
    name = c.get("id")
    feed.require(name in feed.SCHEMES, "схема")
    n, copies = feed.SCHEMES[name]
    sets = c.get("sets")
    pairs = {}
    if sets is None or c.get("n") is None or c.get("copies") is None:
        for pair in feed.PAIRS:
            pairs[pair] = dict(status="UNKNOWN", reason="MISSING_CALENDAR")
        return dict(status="UNKNOWN", reason="MISSING_CALENDAR", n=n, pairs=pairs)
    feed.require((c["n"], c["copies"]) == (n, copies), "наборы и кратность")
    feed.validate(name, sets)
    feed.require(feed.SIZE * n == feed.WINDOWS * copies, "знаменатели")
    sums = _book_sums(c, sets, copies)
    for pair in feed.PAIRS:
        l, r = pair.split("-")
        if l not in sums or r not in sums:
            pairs[pair] = dict(status="UNKNOWN", reason="MISSING_ANNUAL_SERIES")
        else:
            pairs[pair] = _pair(sums[l], sums[r], n)
    result = dict(status="OK", n=n, pairs=pairs)
    if any(row["status"] == "UNKNOWN" for row in pairs.values()):
        result.update(status="UNKNOWN", reason="MISSING_ANNUAL_SERIES")
    return result


def _summary(cases):
    primary = {}
    for pair in ("B-M", "H-M"):
        primary[pair] = {}
        for name, result in cases.items():
            row = result["pairs"][pair]
            if row["status"] == "UNKNOWN":
                primary[pair][name] = dict(status="UNKNOWN", reason=row["reason"])
            else:
                primary[pair][name] = {
                    k: row[k] for k in ("net", "mean_sign", "mean_threshold_sign", "joint", "boundary")
                }
    return dict(
        primary=primary,
        scope="Обе схемы охватывают все 259 окон сохраненного пути. Наборы перекрываются между собой",
    )


def _panel(cases):
    rows = []
    for name, result in cases.items():
        for pair, row in result["pairs"].items():
            if row["status"] != "OK":
                rows.append([f"{name} {pair}"] + ["UNKNOWN"] * 5)
            else:
                rows.append([
                    f"{name} {pair}", str(row["net"]["positive"]), str(row["growth"]["positive"]),
                    str(row["turn"]["negative"]), str(row["joint"]), str(row["mean_threshold_sign"]),
                ])
    answer = "Рост и оборот после выравнивания охвата годовых окон"
    if all(cases[name]["pairs"]["B-M"]["status"] == "OK" for name in feed.SCHEMES):
        even, run = (cases[name]["pairs"]["B-M"]["net"]["negative"] for name in feed.SCHEMES)
        answer = f"B уступает M по росту в {even} из 37 наборов EVEN и в {run} из 259 наборов RUN"
    return dict(
        title="Рост и оборот на наборах из 21 года",
        answer=answer,
        columns=[
            "Схема и пара", "Рост выше нуля, наборов", "Рост выше порога, наборов",
            "Оборот ниже предела, наборов", "Оба строгих условия, наборов", "Знак среднего к порогу",
        ],
        rows=rows,
        note=(
            "Левый счет минус правый. EVEN содержит 37 наборов, RUN 259. "
            "Порог роста 0,5% в год, предел дополнительного оборота 25 п.п. "
            "Последний столбец сравнивает средний рост с порогом. "
            "Каждое из 259 окон имеет одинаковую кратность в пределах своей схемы"
        ),
    )


def study():
    cases = {c["id"]: growth(c) for c in feed.cases()}
    for pair in feed.PAIRS:
        even, run = (cases[name]["pairs"][pair] for name in feed.SCHEMES)
        if even["status"] == run["status"] == "OK":
            for key in ("mean_sign", "mean_threshold_sign", "mean_turn_threshold_sign"):
                feed.require(even[key] == run[key], "средние по схемам")
    return dict(cases=cases, summary=_summary(cases), panel=_panel(cases))
