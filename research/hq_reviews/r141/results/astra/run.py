"""Собственные и общие хвосты на фиксированных годовых окнах США"""

import csv
import json
import sys
from math import fsum, isclose
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r141 import feed
from r141.results.astra.api import compare
from r141.results.astra.report import disclosure, section, sign, weighted

METRICS = ("own", "paired", "reverse")


def sorted_es(loss):
    # Независимый подсчет по полным окнам и дробному остатку массы
    n = len(loss)
    whole, residual = divmod(n, 20)
    order = sorted(loss, reverse=True)
    return (20 * fsum(order[:whole]) + residual * order[whole]) / n


def checked(x, y):
    result = compare(x, y)
    qx, wx = feed.tail(x)
    qy, wy = feed.tail(y)
    # Центрирование на пороге дает суммы неотрицательных вкладов
    gain_x = fsum((u - v) * (a - qx) for u, v, a in zip(wx, wy, x, strict=True))
    gain_y = fsum((v - u) * (b - qy) for u, v, b in zip(wx, wy, y, strict=True))
    estimates = (sorted_es(x) - sorted_es(y),
                 result["paired"] + gain_x, result["reverse"] - gain_y)
    if min(gain_x, gain_y) < 0 or not all(
        isclose(result["own"], alt, rel_tol=0, abs_tol=1e-14) for alt in estimates
    ):
        raise ValueError("Разложение ES или вес граничного окна")
    return result, wx, wy


def phase_counts(pair, phases, overall):
    counts = dict(pair=pair, phases=len(phases))
    for name in METRICS:
        values = [p[name] for p in phases]
        counts[name + "_calendar"] = values[0]
        counts[name + "_negative"] = values.count(-1)
        counts[name + "_zero"] = values.count(0)
        counts[name + "_positive"] = values.count(1)
        counts[name + "_switch"] = int(-1 in values and 1 in values)
        counts[name + "_same_as_main"] = values.count(sign(overall[name]))
    for name in ("paired", "reverse"):
        counts[name + "_opposite_own"] = sum(p[name] * p["own"] < 0 for p in phases)
    return counts


def analyze(panel) -> dict:
    books = panel["books"]
    # Собственные ES могут быть опубликованы штабом независимо от нашей таблицы
    public = []
    for name in feed.BOOKS:
        loss = books[name]["loss"]
        public.append(weighted(loss, feed.tail(loss)[1]))
    rows, phases, stability = [], [], []
    for candidate, control in feed.PAIRS:
        pair = candidate + "-" + control
        x, y = books[candidate]["loss"], books[control]["loss"]
        overall, wx, wy = checked(x, y)
        rows.append(disclosure(pair, x, y, wx, wy, overall, public))
        parts = []
        for j in range(feed.YEAR):
            xx, yy = x[j::feed.YEAR], y[j::feed.YEAR]
            contrast, _, _ = checked(xx, yy)
            parts.append(dict(pair=pair, phase=j, windows=len(xx),
                              **{key: sign(contrast[key]) for key in METRICS}))
        phases.extend(parts)
        stability.append(phase_counts(pair, parts, overall))
    return dict(scope=panel["scope"], status="PASS", future_risk="UNKNOWN",
                comparisons=rows, phases=phases, stability=stability)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    if repo.resolve() != Path(__file__).resolve().parents[5] or repo.resolve() in out.resolve().parents:
        raise ValueError("Ожидается корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    summary = analyze(feed.panel(data))
    for table in ("comparisons", "phases", "stability"):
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
