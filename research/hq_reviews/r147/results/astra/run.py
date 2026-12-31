"""Сертификаты на входах R147 и открытые счетчики по трем счетам"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction as Q
from math import ceil
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r147 import feed
from r147.feed import require
from r147.results.astra.api import _bound, certificate
from r147.results.astra.report import section


SIGNAL = ("book", "day", "ready", "status", "a", "c", "e", "due", "remaining", "clip", "ray")
U, V = feed.rates(0)


def limit(slip_bp):
    u, v = feed.rates(slip_bp)
    transfer = 1 + feed.KEEP * (1 - v) // (u + v)
    position = ceil(10 / max(u, v)) - 1
    n = min(transfer, position)
    require(_bound(n, u, v) >= 0 and n * max(u, v) < 10, "Последний допустимый размер")
    require(_bound(n + 1, u, v) < 0 or (n + 1) * max(u, v) >= 10, "Граница размера")
    return dict(slip_bp=slip_bp, max_names=n)


def capital(row, q):
    # При совпадающих ставках оборот равен сумме абсолютных изменений и выходов
    volume = sum((abs(x - c) for x, c in zip(q, row["c"], strict=True)), row["e"])
    return 1 - feed.FEE * volume


def inspect(row) -> dict:
    cert = certificate(row)
    a, p, ray = row["a"], row["clip"], row["ray"]
    total, largest = sum(a, Q(0)), max(a, default=Q(0))
    before = capital(row, a)
    require(all(x >= 0 for x in a) and 10 * largest <= before and 5 * total <= 4 * before,
            "Исходная цель вне лимитов")
    exit_value = 1 - V * sum(row["c"], row["e"])
    stop = cert["status"] == "STOP"
    require(stop == (exit_value < max(row["due"], row["remaining"])), "Условие выхода")
    if stop:
        require(p is None and ray is None, "План при отказе")
        return cert

    n = cert["n"]
    require(cert["bound"] > 0 and n * max(U, V) < 10, "Нет строгого сертификата")
    q = p["q"]
    y, h = sum(q, Q(0)), max(q, default=Q(0))
    require(q == tuple(min(x, h) for x in a), "План не задан одним потолком")
    require(y == p["stock"] and h == p["high"], "Номинал")
    net = capital(row, q)
    require(net == 1 - p["cost"] == p["cash"] + y, "Расходы")
    # Вторая запись обоих запасов через потери на первой оценке
    first = net - (y + 3 * h) / 4 - row["due"]
    second = net - (1003 * y + 2997 * h) / 4000 - row["remaining"]
    require((first, second) == (cert["due_slack"], cert["remaining_slack"])
            == p["margins"][:2], "Сроки")
    require(min(first, second, net - 10 * h, 4 * net - 5 * y) >= 0, "Нарушение защиты")
    full = cert["status"] == "FULL"
    require(full == (q == a) and (full or min(first, second) == 0), "Нет касания при CUT")

    # При строгом сертификате совпадение номиналов требует совпадения векторов
    same = full or y == 0 or len({x for x in a if x > 0}) == 1
    require(all(b * total == x * ray["stock"] for x, b in zip(a, ray["q"], strict=True)),
            "Непропорциональный контроль")
    require(ray["stock"] <= y and (ray["stock"] == y) == same == (ray["q"] == q),
            "Нарушение критерия равенства")
    if full:
        form = "empty" if not n else "unchanged"
    elif y == 0:
        form = "exit"
    elif all(x > h for x in a if x > 0):
        form = "all_reduced"
    else:
        form = "some_reduced"
    binding = {(True, False): "due_only", (False, True): "remaining_only",
               (True, True): "both", (False, False): "neither"}[first == 0, second == 0]
    return dict(cert, form=form, binding=binding, same=same)


def analyze(rows) -> dict:
    require(len(rows) == 270 * len(feed.BOOKS), "Неполная панель")
    scope = feed.scope(rows)
    summary, names, timing = [], [], []
    for book in feed.BOOKS:
        part = [r for r in rows if r["book"] == book]
        require(tuple(r["day"] for r in part) == tuple(feed.DAYS[:-1]), "Календарь счета")
        checked = [(row["ready"], inspect(row)) for row in part]
        histogram = Counter(c["n"] for _, c in checked if c["status"] != "STOP")
        names.extend(dict(book=book, n=n, signals=count) for n, count in sorted(histogram.items()))
        for sample in ("ALL", "ACTIVE"):
            selected = [c for ready, c in checked if sample == "ALL" or ready]
            counts = Counter(c["status"] for c in selected)
            if sample == "ALL":
                require(all(counts[k] == size for k, size in scope[book].items()), "Итоги допуска")
            valid = [c for c in selected if c["status"] != "STOP"]
            forms = Counter(c["form"] for c in valid)
            summary.append(dict(book=book, sample=sample, signals=len(selected), stop=counts["STOP"],
                                certified=len(valid), full=counts["FULL"], cut=counts["CUT"],
                                **{k: forms[k] for k in ("empty", "unchanged", "exit",
                                                         "all_reduced", "some_reduced")},
                                equal_ray=sum(c["same"] for c in valid),
                                strict_gain=sum(not c["same"] for c in valid)))
            for stage in ("FULL", "CUT"):
                group = [c for c in valid if c["status"] == stage]
                binding = Counter(c["binding"] for c in group)
                timing.append(dict(book=book, sample=sample, status=stage, plans=len(group),
                                   **{k: binding[k] for k in ("due_only", "remaining_only",
                                                              "both", "neither")}))
    return dict(scope=scope, certificates=summary, names=names, timing=timing,
                model_limits=[limit(0), limit(100)], status="PASS",
                annual_var="UNKNOWN", execution="UNKNOWN")


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    rows = tuple({k: r[k] for k in SIGNAL} for r in feed.walk(data))
    result = analyze(rows)
    for table in ("certificates", "names", "timing"):
        records = result[table]
        with (out / (table + ".csv")).open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
