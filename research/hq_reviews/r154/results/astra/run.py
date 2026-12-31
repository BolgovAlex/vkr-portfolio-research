"""Сигналы R154, два источника сценариев, три заданных действия"""

import csv
import json
import sys
from collections import Counter
from math import fsum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r154 import feed
from r154.results.astra.api import _panel, _summarize
from r154.results.astra.disclosure import safe_panel
from r154.results.astra.example import example
from r154.results.astra.report import section


def certificate(row, law):
    """Проверка значения линейной формы через верхнюю границу при пороговой оценке"""
    d, budget = row["caps"], row["budget"]
    p, g = row["p"][law], row["scores"][law]
    feed.require(abs(fsum(p) - budget) <= feed.EPS
                 and all(0 <= v <= cap for v, cap in zip(p, d, strict=True)), "Область покупок")
    threshold = min((score for score, v in zip(g, p, strict=True) if v > 0),
                    default=max(g, default=0.))
    upper = threshold * budget + fsum(
        cap * max(score - threshold, 0.) for cap, score in zip(d, g, strict=True))
    feed.require(abs(upper - feed.change(p, g)) <= feed.EPS, "Нарушена линейная граница")


def choice(diff):
    return "B" if diff > feed.EPS else "H" if diff < -feed.EPS else "tie"


def different(p, i, j):
    return max((abs(a - b) for a, b in zip(p[i], p[j], strict=True)), default=0) > feed.EPS


def counts_for(rows, panel, own) -> tuple[dict, list[dict]]:
    table = Counter()
    n = len(rows)
    active = sum(int(row["ready"]) for row in rows)
    counts: dict = dict(calendar=n, active=active, cash=n - active,
                        different_B_H=sum(different(row["p"], "B", "H") for row in rows))
    for entry in panel:
        table[tuple(choice(entry[law]["B"]["exact"] - entry[law]["H"]["exact"])
                    for law in feed.LAWS)] += 1
    counts.update(opposite=table["H", "B"] + table["B", "H"],
                  both_strict=sum(table[h, b] for h in feed.LAWS for b in feed.LAWS),
                  one_tie=sum(v for (h, b), v in table.items() if (h == "tie") != (b == "tie")),
                  both_tie=table["tie", "tie"])
    feed.require(counts["both_strict"] + counts["one_tie"] + counts["both_tie"] == n,
                 "Разбиение предпочтений")
    for law in feed.LAWS:
        other = "B" if law == "H" else "H"
        own_steps = [e[law][law] for e in panel]
        feed.require(all(e[law][law]["linear"] >= max(0., e[law][other]["linear"]) - feed.EPS
                         for e in panel), "Линейное сравнение с U и другим шагом")
        direct = [e[law][law]["level"] - e[law]["U"]["level"] for e in panel]
        feed.require(abs(fsum(direct) / n - own[law]["exact"]) <= 1e-13
                     and sum(x < -feed.EPS for x in direct) == own[law]["negative"],
                     "Сверка по прямой разности логарифмов")
        counts[law] = dict(
            changed=sum(different(r["p"], law, "U") for r in rows),
            negative=own[law]["negative"],
            positive=sum(s["exact"] > feed.EPS for s in own_steps),
            reversal=sum(s["linear"] > feed.EPS and s["exact"] < -feed.EPS for s in own_steps),
            other_better=sum(e[law][other]["exact"] - e[law][law]["exact"] > feed.EPS
                             for e in panel))
    labels = (*feed.LAWS, "tie")
    votes = [dict(under_H=h, under_B=b, months=table[h, b]) for h in labels for b in labels]
    return counts, votes


def aggregate(rows) -> dict:
    for row, day, end in zip(rows, feed.DAYS[:-1], feed.DAYS[1:], strict=True):
        feed.require((row["day"], row["end"]) == (day, end)
                     and row["rho_pct"] == row["slip_bp"] == 0
                     and not {"actual", "net", "y"}.intersection(row), "Вход без закрытия")
        for law in feed.LAWS:
            certificate(row, law)
    panel = _panel(rows)
    own = _summarize(panel)
    counts, votes = counts_for(rows, panel, own)
    feed.require(counts["calendar"] == 270 and counts["active"] == 205, "Охват")
    result = dict(counts=counts, votes=votes, realized_advantage="UNKNOWN",
                  execution="UNKNOWN", annual_risk="UNKNOWN")
    if not safe_panel(panel):
        return dict(**result, status="SUPPRESSED")

    estimates = []
    for law in feed.LAWS:
        for action in feed.RULES:
            entries = [e[law][action] for e in panel]
            estimates.append(dict(
                law=law, action=action,
                **{k + "_bp": 1e4 * (fsum(r[k] for r in entries) / len(panel))
                   for k in ("level", "linear", "penalty", "exact")},
                above_U=sum(r["exact"] > feed.EPS for r in entries),
                below_U=sum(r["exact"] < -feed.EPS for r in entries)))
    return dict(**result, estimates=estimates, status="PASS")


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    rows = tuple(feed.walk(Path(data), with_close=False, rho_pct=0, slip_bp=0))
    result = aggregate(rows)
    for name in ("estimates", "votes", "synthetic"):
        records = [example()] if name == "synthetic" else result.get(name)
        if records:
            with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=list(records[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(records)
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
