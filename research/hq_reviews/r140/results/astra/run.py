"""Один проход по готовым пакетам, отдельные счетчики для двух окон"""

import csv
import json
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r140 import feed
from r140.feed import ALL, ONE, SELL, V, check, total
from r140.results.astra.api import extreme
from r140.results.astra.report import section

MARGINS = ("cash", "total", "single", "goal")
STAGES = ("now", "done", "greedy_strict", "greedy_risk")
KINDS = ("STOP", "EMPTY", "BUY", "SELL", "MIXED")


def verify(t, remaining):
    """Сравнение прямого расчета с формулой штаба на одном векторе"""
    s = t["state"]
    direct = extreme(t, remaining, "strict")
    r = tuple(p * q for p, q in zip(t["unit"], remaining, strict=True))
    bought = total(s["prices"][i] * s["delta"][i] / V for i in t["buy"])
    positions = [s["m"]] + [s["prices"][i] * s["target"][i] / V for i in s["known"]]
    expected = dict(
        cash=s["C"] - (1 + feed.previous.BUY) * bought,
        total=(1 - ALL * SELL) * (t["basket"] - total(r)),
        single=min(ONE * t["A"] - max(positions),
                   *((1 - ONE * SELL) * (u - x)
                     for u, x in zip(t["individual"], r, strict=True))),
        goal=min(u - x for u, x in zip(t["goals"], r, strict=True)),
    )
    check(all(direct[k] == expected[k] for k in MARGINS), "Расхождение худших запасов")
    direct["strict"] = direct["passed"]
    direct["risk"] = min(direct[k] for k in ("cash", "total", "single")) >= 0
    for mode in feed.MODES:
        check(direct[mode] == feed.permit(t, remaining, mode), "Расхождение допуска")
    return direct


def flags(point):
    counts = dict(n=1, strict_pass=point["strict"], risk_pass=point["risk"])
    for k in MARGINS:
        counts[k + "_negative"] = point[k] < 0
        counts[k + "_touch"] = point[k] == 0
    return counts


def classify(t):
    # Кеш только для повторяющихся вариантов одного и того же пакета
    @lru_cache(maxsize=None)
    def trial(r):
        return verify(t, r)

    amounts = t["amounts"]
    zero = (0,) * len(amounts)
    done, now = trial(zero), trial(amounts)
    check(done["strict"], "Отказ после полного подтверждения")
    units = [trial(zero[:i] + (1,) + zero[i + 1:]) for i in range(len(amounts))]
    stages = {"now": flags(now), "done": flags(done)}
    result = dict(n=1)
    phases = {}
    for mode in feed.MODES:
        phase = ("now" if now[mode] else
                 "partial" if any(u[mode] for u in units) else "full")
        phases[mode] = phase
        for label in ("now", "partial", "full"):
            result[mode + "_" + label] = phase == label

        rem = feed.greedy(t, mode)
        point = trial(rem)
        check(point[mode] and (any(rem) == (phase != "full")), "Свидетель допуска")
        counters = flags(point)
        extra = []
        for i, qty in enumerate(rem):
            if qty < amounts[i]:
                following = trial(rem[:i] + (qty + 1,) + rem[i + 1:])
                check(not following[mode], "Можно оставить еще акцию")
                extra.append(following)
        counters["can_test_extra"] = bool(extra)
        for k in MARGINS:
            counters[k + "_blocks_extra"] = any(x[k] < 0 for x in extra)
        stages["greedy_" + mode] = counters

    # Минимальное нарушение w по одной строке, все другие продажи подтверждены
    changes = False
    for j, (limit, price) in enumerate(zip(t["goals"], t["unit"], strict=True)):
        first = limit // price + 1
        if first <= amounts[j]:
            point = trial(zero[:j] + (first,) + zero[j + 1:])
            changes |= point["risk"] and not point["strict"]
    result["goal_changes_any"] = changes
    result["goal_changes_phase"] = phases["strict"] != phases["risk"]
    result["goal_alone_wait"] = now["risk"] and not now["strict"]
    check(not result["goal_changes_phase"] or changes, "Вклад ограничения цели")
    return result, stages


def analyze(data) -> dict:
    kinds = {name: Counter() for name in ("strict", "late")}
    phases = {name: Counter() for name in kinds}
    limits = {(name, stage): Counter() for name in kinds for stage in STAGES}
    seen = set()
    for package in feed.walk(data):
        t: dict = package
        state = t["state"]
        check(state["day"] not in seen, "Повтор сигнала")
        seen.add(state["day"])
        window = "strict" if state["end"] <= feed.STRICT_END else "late"
        kinds[window][t["kind"]] += 1
        if t["kind"] == "MIXED":
            result, stages = classify(t)
            phases[window].update(result)
            for stage, counts in stages.items():
                limits[window, stage].update(counts)

    scope = dict(signals=len(seen), strict_signals=kinds["strict"].total(),
                 strict_mixed=kinds["strict"]["MIXED"], late_mixed=kinds["late"]["MIXED"])
    check(scope["signals"] == 137 and scope["strict_signals"] == 107, "Охват")
    for window, row in phases.items():
        check(row["n"] == kinds[window]["MIXED"] and all(
            row[m + "_now"] + row[m + "_partial"] + row[m + "_full"] == row["n"]
            for m in feed.MODES), "Разделение смешанных пакетов")
    return dict(
        scope=scope,
        status="PASS",
        kinds=[dict(window=w, n=r.total(), **{k: r[k] for k in KINDS})
               for w, r in kinds.items()],
        phases=[dict(window=w, **r) for w, r in phases.items()],
        limits=[dict(window=w, stage=stage, **row) for (w, stage), row in limits.items()],
    )


def main():
    repo, out, data = map(Path, sys.argv[1:])
    check(repo.resolve() == Path(__file__).resolve().parents[5], "Корень проекта")
    out.mkdir(parents=True, exist_ok=False)
    summary = analyze(data)
    for name in ("kinds", "phases", "limits"):
        rows = summary[name]
        fields = list(dict.fromkeys(k for row in rows for k in row))
        with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
