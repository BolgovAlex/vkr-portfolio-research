"""Однократная проверка двух сроков на планах из общего входа"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r146 import feed
from r146.feed import require
from r146.results.astra.api import certificate
from r146.results.astra.report import section


SIGNAL = ("book", "day", "ready", "history", "x", "c", "e", "due", "remaining",
          "status", "cap", "guard", "wipe")
Z = feed.sale_cost(10, 0)
CLASSES = ("due_only", "remaining_only", "both", "neither")


def inspect(row):
    cert = certificate(row)
    history = row["history"]
    v = history[-1]
    near = Q(3, 4) * history[0] if len(history) == 12 else Q(0)
    later = [Q(3, 4) * start for start in history[-11:]]
    require(near == row["due"] * v and max(later) == row["remaining"] * v, "Сроки")
    worst = max(near, max(later))
    exit_value = (1 - Z * (row["e"] + sum(row["c"], Q(0)))) * v
    stop = cert["status"] == "STOP"
    require((exit_value < worst) == stop == (row["wipe"] is None), "Возможность выхода")
    if stop:
        return dict(status="STOP", wipe="STOP")

    guard, cap, wipe = row["guard"], row["cap"], row["wipe"]
    full = guard["scale"] == cap["scale"]
    require(full == (cert["status"] == "FULL")
            and 0 <= wipe["scale"] <= guard["scale"] <= cap["scale"] <= 1, "Масштабы")
    # При полной потере обе границы должны свестись к одной проверке денег
    wipe_full = wipe["scale"] == cap["scale"]
    zero_loss_margin = min(feed.slacks(row, wipe, 1, feed.ONE, Z)[:2])
    require(zero_loss_margin * v == wipe["cash"] * v - worst >= 0
            and (wipe_full or zero_loss_margin == 0), "Предел полной потери")

    slacks = feed.slacks(row, guard, 1, feed.SHOCK, Z)
    d, r = cert["due_slack"], cert["remaining_slack"]
    require((d, r) == slacks[:2] and min(slacks) >= 0, "Запасы плана")
    require(full or min(d, r) == 0, "Сокращение без касания")
    # Независимая сверка в деньгах по срокам каждого старта
    shares = sorted((guard["scale"] * x * v for x in row["x"]), reverse=True)
    residual = sum(shares[1:], Q(0)) * Q(3, 4)
    money = guard["cash"] * v
    close = money + residual
    sale = money + Q(999, 1000) * residual
    require(close >= near and all(sale >= level for level in later)
            and sale >= Q(3, 4) * close, "Продолжение или новый старт")
    require((d == 0) == (close == near) and (r == 0) == (sale == max(later)), "Касание")
    require(cert["early_reject"] == (sale < near) == (0 <= d * v < Z * residual),
            "Неверная очередность")
    category = ("both" if r == 0 else "due_only") if d == 0 else (
        "remaining_only" if r == 0 else "neither")
    return dict(status=cert["status"], wipe="FULL" if wipe_full else "CUT",
                category=category, early=cert["early_reject"], early_touch=sale == near,
                has_due=len(history) == 12, no_residual=residual == 0)


def analyze(rows) -> dict:
    scope = feed.scope(rows)
    require(len(rows) == 270 * len(feed.BOOKS), "Неполная панель")
    plans, timing = [], []
    days = Counter()
    for book in feed.BOOKS:
        part = [r for r in rows if r["book"] == book]
        require(tuple(r["day"] for r in part) == tuple(feed.DAYS[:-1]), "Календарь счета")
        results = []
        for i, row in enumerate(part):
            require(len(row["history"]) == min(i + 1, 12), "Число стартов")
            checked = inspect(row)
            if checked.get("early"):
                days[row["day"]] += 1
            results.append((row["ready"], checked))

        for sample in ("ALL", "ACTIVE"):
            selected = [rec for ready, rec in results if sample == "ALL" or ready]
            counts = Counter(rec["status"] for rec in selected)
            wipe = Counter(rec["wipe"] for rec in selected)
            if sample == "ALL":
                require(all(counts[k] == n for k, n in scope[book].items()), "Итоги допуска")
            valid = [rec for rec in selected if rec["status"] != "STOP"]
            plans.append(dict(book=book, sample=sample, signals=len(selected), full=counts["FULL"],
                              cut=counts["CUT"], stop=counts["STOP"], protected=len(valid),
                              with_due=sum(rec["has_due"] for rec in valid),
                              no_residual=sum(rec["no_residual"] for rec in valid),
                              early_reject=sum(rec["early"] for rec in valid),
                              wipe_full=wipe["FULL"], wipe_cut=wipe["CUT"], wipe_stop=wipe["STOP"]))
            for stage in ("FULL", "CUT"):
                group = [rec for rec in valid if rec["status"] == stage]
                total = Counter(rec["category"] for rec in group)
                early = Counter(rec["category"] for rec in group if rec["early"])
                require(stage != "CUT" or total["neither"] == 0, "Нет активного срока")
                timing.append(dict(book=book, sample=sample, status=stage, plans=len(group),
                                   **{k: total[k] for k in CLASSES},
                                   early_reject=sum(early.values()),
                                   **{"early_" + k: early[k] for k in CLASSES},
                                   early_touch=sum(rec["early_touch"] for rec in group)))
    return dict(scope=scope, plans=plans, timing=timing,
                calendar=dict(signals=len(feed.DAYS) - 1, any_early=len(days),
                              all_early=sum(n == len(feed.BOOKS) for n in days.values())),
                status="PASS", annual_var="UNKNOWN", execution="UNKNOWN")


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    rows = tuple({k: r[k] for k in SIGNAL} for r in feed.walk(data))
    result = analyze(rows)
    for table in ("plans", "timing"):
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
