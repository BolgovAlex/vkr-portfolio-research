"""Сверка границ и подсчет случаев без сохранения индивидуальных решений"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction as Q
from math import ceil
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r150 import feed
from r150.feed import require
from r150.results.astra.api import frontier
from r150.results.astra.report import section

STATUSES = ("FULL", "PARTIAL", "UNKNOWN", "INACTIVE", "STOP")
FIELDS = ("book", "day", "m", "z", "e", "due", "remaining", "plans")


def feasible(row, n, short=True):
    return min(feed.scores(row, n, short=short).values()) >= 0


def inspect(row, arm) -> dict:
    item = row["plans"][arm]
    value = frontier(row, arm)
    status = item["status"]
    require(status in STATUSES, "Статус входа")
    if status not in feed.USABLE:
        require(value is None, "Вход без допуска")
        return dict(source=status)

    if value is None:
        raise ValueError("Нет границы")
    m, target = row["m"], item["n"]
    sale = any(a > b for a, b in zip(m, target, strict=True))
    buy = tuple(max(0, b - a) for a, b in zip(m, target, strict=True))
    largest = max(buy, default=0)

    # Контроль счетчиков без поиска по t. Проверяем крайние и первый ненулевой пакеты
    full = feasible(row, target, short=False)
    initial = feasible(row, target)
    zero = tuple(min(a, b) for a, b in zip(m, target, strict=True))
    can_save = feasible(row, zero)
    first = tuple(a + int(0 < b == largest) for a, b in zip(zero, buy, strict=True))
    can_buy = bool(largest) and feasible(row, first)
    outcome = "KEEP" if initial else "TRIM" if can_save else "STOP"
    require(value["status"] == outcome and (not initial or full), "Крайние пакеты")

    if outcome == "STOP":
        require(all(value[k] is None for k in ("n", "lo", "hi", "closed")), "Отказ")
    else:
        n, lo, hi = value["n"], value["lo"], value["hi"]
        require(type(lo) is type(hi) is Q and 0 <= lo <= hi <= 1, "Интервал")
        require(n == feed.scale(row, target, lo) and feasible(row, n), "Левый край")
        require(any(k > a for k, a in zip(n, m, strict=True)) == can_buy, "Первая покупка")
        require(value["closed"] is initial, "Включение границы")
        if initial:
            require(n == target and hi == 1 and lo == int(bool(largest)), "Весь пакет")
        else:
            require(lo < hi and not feasible(row, feed.scale(row, target, hi)), "Следующий скачок")
            # Значения непосредственно слева от hi вычисляются через ceil без допуска
            before = tuple(a + (ceil(hi * b) - 1 if b else 0)
                           for a, b in zip(zero, buy, strict=True))
            require(before == n, "Пропущена ступень")
            require(lo == 0 or any(b and (lo * b).denominator == 1 for b in buy),
                    "Левый край не является скачком")
    return dict(source=status, sale=sale, full=full, initial=initial, can_save=can_save,
                can_buy=can_buy, outcome=outcome)


def cases(book, arm, sample, items):
    counts = Counter(item["outcome"] for item in items)
    trimmed = [x for x in items if x["outcome"] == "TRIM"]
    with_buy = sum(x["can_buy"] for x in trimmed)
    require(len(trimmed) == sum(x["can_save"] for x in items) - counts["KEEP"],
            "Счетчик восстановления")
    return dict(book=book, arm=arm, sample=sample, total=len(items),
                full_fill=sum(x["full"] for x in items), keep=counts["KEEP"],
                trim=len(trimmed), trim_buy=with_buy, trim_no_buy=len(trimmed) - with_buy,
                trim_after_short=sum(x["full"] for x in trimmed),
                stop=counts["STOP"], admitted=sum(x["can_save"] for x in items))


def paired(book, sample, items, key):
    groups = Counter((r["K"][key], r["J"][key]) for r in items)
    return dict(book=book, sample=sample, stage="original" if key == "initial" else "after",
                total=len(items), both=groups[True, True], only_K=groups[True, False],
                only_J=groups[False, True], neither=groups[False, False])


def analyze(stream) -> dict:
    by_book = {book: [] for book in feed.BOOKS}
    for raw in stream:
        row = {key: raw[key] for key in FIELDS}
        part = by_book[row["book"]]
        require(row["day"] == feed.DAYS[len(part)], "Порядок сигналов")
        part.append({arm: inspect(row, arm) for arm in feed.ARMS})
    require(all(len(part) == len(feed.DAYS) == 106 for part in by_book.values()), "Календарь")

    coverage, counts, pairs = [], [], []
    for book, part in [("ALL", sum(by_book.values(), [])), *by_book.items()]:
        common = [r for r in part if all(r[a]["source"] == "FULL" for a in feed.ARMS)]
        primary = [r for r in common if any(r[a]["sale"] for a in feed.ARMS)]
        for label, rows in (("PRIMARY", primary), ("FULL_PAIR", common)):
            for key in ("initial", "can_save"):
                pairs.append(paired(book, label, rows, key))
        for arm in feed.ARMS:
            status = Counter(r[arm]["source"] for r in part)
            coverage.append(dict(book=book, arm=arm, total=len(part),
                                 **{s: status[s] for s in STATUSES}))
            full = [r[arm] for r in part if r[arm]["source"] == "FULL"]
            samples = dict(PRIMARY=[r[arm] for r in primary],
                           FULL_PAIR=[r[arm] for r in common],
                           FULL=full, OWN_SALE=[x for x in full if x["sale"]],
                           PARTIAL=[r[arm] for r in part if r[arm]["source"] == "PARTIAL"])
            counts.extend(cases(book, arm, label, items) for label, items in samples.items())
    main = next(r for r in pairs if r["book"] == "ALL" and r["sample"] == "PRIMARY"
                and r["stage"] == "original")
    comparison = ("UNKNOWN" if not main["total"] else
                  "K_MORE" if main["only_K"] > main["only_J"] else "K_MORE_REJECTED")
    return dict(coverage=coverage, counts=counts, pairs=pairs, status="PASS",
                primary=comparison, execution="UNKNOWN", annual_var="UNKNOWN")


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    result = analyze(feed.walk(data))
    for name in ("coverage", "counts", "pairs"):
        records = result[name]
        with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
