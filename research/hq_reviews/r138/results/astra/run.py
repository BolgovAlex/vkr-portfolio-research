"""Один проход по сигналам, без использования месячных изменений цен"""

import csv
import json
import sys
from math import fsum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r138 import feed
from r138.results.astra.api import certificate
from r138.results.astra.report import publish, section

EPS = feed.TOL


def observe(s, name):
    cuts = certificate(s, name)
    plans = s["plans"][name]
    simple, retain = plans["simple"], plans["retain"]
    gap = retain["F"] - simple["F"]
    w = s["targets"][name]
    # Независимая сверка разности через покупки и продажи
    balance = fsum((retain["B"], -simple["B"], simple["S"], -retain["S"]))
    feed.check(abs(gap - balance) <= EPS, "Разность вложений по обороту")
    feed.check(fsum(w) <= 0.8 + EPS, "Область оценки для целей R138")
    feed.check(-EPS <= gap <= cuts["refined"] + EPS, "Граница потери")
    feed.check(
        0 <= cuts["refined"] <= cuts["bound"] <= 0.8 * feed.BUY * fsum(w) + EPS,
        "Порядок оценок",
    )
    # Проверка обоих уровней через вычитание избытка над потолком
    cash = (1 - simple["Q"]) / (1 + feed.BUY)
    overlap = tuple(map(min, s["c"], w))
    for plan, capital in ((simple, simple["A0"]), (retain, retain["A"])):
        def clipped(xs):
            return fsum(xs) - fsum(max(0.0, x - 0.1 * capital) for x in xs)

        limit = min(0.8 * capital, clipped(w), clipped(overlap) + cash)
        feed.check(abs(limit - plan["F"]) <= EPS, "Достижение вложения при данном капитале")
    return dict(gap=gap, **cuts)


def on_signal(s):
    return {name: observe(s, name) for name in feed.RULES}


def analyze(root: Path) -> dict:
    groups = {"strict": [], "late": []}
    ready = {"strict": 0, "late": 0}
    seen = set()
    for signal, prepared, _ in feed.walk(root, on_signal):
        s: dict = signal
        feed.check(s["day"] not in seen, "Повтор сигнала")
        seen.add(s["day"])
        window = "strict" if s["end"] <= feed.STRICT_END else "late"
        groups[window].append(prepared)
        ready[window] += int(s["ready"])
    scope = dict(signals=len(seen), ready=sum(ready.values()),
                 strict_signals=len(groups["strict"]), strict_ready=ready["strict"])
    feed.check(scope["signals"] == 300 and scope["strict_signals"] == 270, "Горизонт")
    return publish(scope, groups)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    feed.check(repo.resolve() == Path(__file__).resolve().parents[5], "Корень проекта")
    out.mkdir(parents=True, exist_ok=False)
    summary = analyze(data)
    rows = summary["comparisons"]
    with (out / "comparison.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (out / "section.md").write_text(section(summary).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
