"""Один проход по готовым весам годовых окон и коэффициентам месяцев"""

import csv
import json
import sys
from math import fsum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r142 import feed
from r142.results.astra.api import bridge
from r142.results.astra.report import publish, section


def evaluate(case):
    values = bridge(case)
    x, y = case["x"], case["y"]
    wx, wy, w = case["wx"], case["wy"], case["w"]
    rows = list(zip(x, y, wx, wy, w, strict=True))
    lower = tuple(v * (a - b) for a, b, _, v, _ in rows)
    upper = tuple(u * (a - b) for a, b, u, _, _ in rows)
    linked = tuple(z * (a - b) for a, b, _, _, z in rows)
    mid = tuple((u + v) / 2 * (a - b) for a, b, u, v, _ in rows)
    # Ошибка полусуммы относительно разности ES без вычитания близких итогов
    error = tuple((v - u) * (a + b) / 2 for a, b, u, v, _ in rows)
    width = tuple((u - v) * (a - b) / 2 for a, b, u, v, _ in rows)
    monthly = tuple(k * (m["gy"] - m["gx"])
                    for k, m in zip(case["k"], case["months"], strict=True))

    gap = values["gap"]
    lo, hi = fsum(lower), fsum(upper)
    feed.require(lo - feed.CHECK <= gap <= hi + feed.CHECK, "Границы R141")
    feed.require(abs(fsum(error)) <= fsum(width) + feed.CHECK, "Предел ошибки")
    for computed in (values["linked"], fsum(monthly), values["midpoint"] - fsum(error)):
        feed.require(abs(computed - gap) <= feed.CHECK, "Разложение разности ES")
    feed.require(abs(values["midpoint"] - (lo + hi) / 2) <= feed.CHECK, "Полусумма")

    # При обращении отрезка w не меняется, это также проверено на точных примерах
    reverse = bridge(dict(x=y, y=x, wx=wy, wy=wx, w=w))
    feed.require(reverse["interior"] == values["interior"] and all(
        reverse[k] == -values[k] for k in ("gap", "linked", "midpoint")
    ), "Перестановка сторон")
    endpoints = set(i for i, (u, v) in enumerate(zip(wx, wy, strict=True)) if u or v)
    visited = set(i for i, z in enumerate(w) if z > 0)
    feed.require(len(visited - endpoints) == values["interior"], "Покрытие окон")
    counts = dict(windows=len(w), candidate=sum(u > 0 for u in wx),
                  control=sum(v > 0 for v in wy), union=len(endpoints),
                  integrated=len(visited), interior=values["interior"],
                  endpoints_only=len(endpoints - visited), covered=not values["interior"],
                  months_positive_k=sum(k > 0 for k in case["k"]),
                  monthly_support=sum(a != 0 for a in monthly))
    direct = tuple(u * a - v * b if u != v else u * (a - b)
                   for a, b, u, v, _ in rows)
    terms = dict(direct=direct, linked=linked, lower=lower, upper=upper, mid=mid,
                 error=error, half_width=width)
    return dict(counts=counts, values=values, terms=terms, same=wx == wy)


def analyze(panel):
    cases = {name: evaluate(case) for name, case in panel["cases"].items()}
    return publish(panel["scope"], cases)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    if repo.resolve() != Path(__file__).resolve().parents[5] or repo.resolve() in out.resolve().parents:
        raise ValueError("Ожидается корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    summary = analyze(feed.panel(data))
    for table in ("coverage", "comparisons"):
        rows = summary[table]
        with (out / (table + ".csv")).open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8")
    (out / "section.md").write_text(section(summary).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
