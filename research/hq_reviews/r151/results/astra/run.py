"""Сверка шести запасов и подсчет случаев без выгрузки отдельных решений"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction as Q
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r151 import feed
from r151.feed import require
from r151.results.astra.api import _lines, radius
from r151.results.astra.report import section

BANDS = ("fail_zero", "below_10", "from_10_to_100_open", "at_100")
SOURCES = ("UNKNOWN", "FULL", "PARTIAL")


def band(edge):
    if edge is None:
        return BANDS[0]
    if edge < feed.PRIMARY:
        return BANDS[1]
    return BANDS[2] if edge < 1 else BANDS[3]


def check_known(row, n, base):
    """Пять запасов R150 при C = 0 через стоимость фактических остатков"""
    f = feed.F
    known = [(m, t, z) for m, t, z in zip(row["m"], n, row["z"], strict=True)
             if z is not None]
    paid = sum((max(0, t - m) * z for m, t, z in known), Q(0))
    turnover = row["e"] + sum((abs(m - t) * z for m, t, z in known), Q(0))
    net = 1 - f * turnover
    free = 1 - row["e"] - sum((m * z for m, _, z in known), Q(0)) - (1 + f) * paid
    held = [((t + (m > t)) * z, z if m > t else Q(0)) for m, t, z in known]
    stock = sum((x for x, _ in held), Q(0))
    after = net + f * sum((missed for _, missed in held), Q(0))
    rest = feed.KEEP * (stock - max((x for x, _ in held), default=Q(0)))
    issuer = min(((net + f * missed) / 10 - x for x, missed in held), default=net / 10)
    expected = (free, after - stock + rest - row["due"],
                after - stock + (1 - f) * rest - row["remaining"], issuer,
                after * 4 / 5 - stock)
    require(expected == (base["free"], base["due"], min(base["past"], base["current"]),
                         base["issuer"], base["stocks"]), "Пять запасов R150")


def inspect(row, arm):
    plan = row["plans"][arm]
    n = plan["n"]
    edge = radius(row, arm)
    lines = _lines(row, n)
    require(edge is None or (type(edge) is Q and 0 <= edge <= 1), "Радиус")
    require(all(s >= 0 for group in lines.values() for _, s in group), "Наклон")
    probes = set(feed.RADII)
    if edge is not None:
        probes.add(edge)
    primary_ok = False
    for d in sorted(probes):
        scores = feed.scores(row, n, d, short=True)
        require(scores == {k: min(a - s * d for a, s in group)
                           for k, group in lines.items()}, "Шесть запасов")
        ok = min(scores.values()) >= 0
        require(ok == (edge is not None and d <= edge), "Условие допуска")
        if d == feed.PRIMARY:
            primary_ok = ok
        if d == 0 and not row["C"]:
            check_known(row, n, scores)
        if edge == d and d < 1:
            require(any(s > 0 and a == s * d for group in lines.values() for a, s in group),
                    "Нет убывающего запаса с точным касанием")

    action = any(x is not None and x != 0 for x in feed.signed(row, n))
    return band(edge), action, primary_ok


def analyze(stream) -> dict:
    histogram, direct = Counter(), Counter()
    for (day, book), row in zip(product(feed.DAYS, feed.BOOKS), stream, strict=True):
        require((day, book) == (row["day"], row["book"]), "Порядок сигналов")
        for arm in feed.ARMS:
            source = row["plans"][arm]["status"]
            require(source in SOURCES and (source == "UNKNOWN") == (row["C"] > 0),
                    "Покрытие R150")
            label, action, ok = inspect(row, arm)
            for name in (book, "ALL"):
                for scope in (("ALL", "NONZERO") if action else ("ALL",)):
                    key = (name, arm, source, scope)
                    histogram[key, label] += 1
                    direct[key] += int(ok)

    counts = []
    for key in product(("ALL", *feed.BOOKS), feed.ARMS, SOURCES, ("ALL", "NONZERO")):
        name, arm, source, scope = key
        values = {label: histogram[key, label] for label in BANDS}
        require(values[BANDS[2]] + values[BANDS[3]] == direct[key], "Допуск при 10%")
        counts.append(dict(book=name, arm=arm, source=source, scope=scope,
                           total=sum(values.values()), **values))
    return dict(status="PASS", counts=counts, actual_quotes="UNKNOWN",
                execution="UNKNOWN", annual_var="UNKNOWN")


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    result = analyze(feed.walk(data))
    with (out / "counts.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(result["counts"][0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(result["counts"])
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
