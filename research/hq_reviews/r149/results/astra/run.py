"""R149. Проверка готовых планов только по сигналу, публикация счетчиков"""

import csv
import json
import sys
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r149 import feed
from r149.feed import require
from r149.results.astra.api import certificate
from r149.results.astra.report import section

FEE = Q(1, 1000)
EPS = Q(1, 10**10)
SIGNAL = ("day", "book", "ready", "a", "c", "e", "due", "remaining", "plans")
FLAGS = ("cut", "headroom_gain", "strict_gain", "material_gain", "same_buys",
         "saved_sales", "fewer_buys", "fewer_sales", "lower_cost", "same_vector",
         "tie_different", "earlier_ceiling", "dry_without_buys")


def check_plan(row, plan, pct):
    """Проверить движения через стоимость сохраненной части прежних акций"""
    q, c = plan["q"], row["c"]
    require(all(0 <= x <= a for x, a in zip(q, row["a"], strict=True)), "Диапазон")
    held = sum((min(x, z) for x, z in zip(q, c, strict=True)), Q(0))
    y, h = sum(q, Q(0)), max(q, default=Q(0))
    old = sum(c, row["e"])
    p, l = y - held, old - held
    cost = FEE * (p + l)
    cash = 1 - cost - y
    free = cash - (1 - Q(pct, 100)) * (1 - FEE) * l
    left = Q(3, 4) * (y - h)
    margins = (cash + left - row["due"], cash + (1 - FEE) * left - row["remaining"],
               (1 - cost) / 10 - h, (1 - cost) * 4 / 5 - y)
    expected = dict(stock=y, high=h, buys=p, sells=l, cost=cost, cash=cash,
                    free=free, margins=margins)
    require(all(plan[key] == value for key, value in expected.items()), "Учет")
    require(min(free, *margins) >= 0, "Недопустимый план")


def inspect(row, pct) -> dict:
    pair, full = row["plans"][pct], row["plans"][100]
    old = sum(row["c"], row["e"])
    require((pair is None) == (full is None) ==
            (1 - FEE * old < max(row["due"], row["remaining"])), "Условие STOP")
    if pair is None:
        return dict(status="STOP")
    j, k, star = pair["best"], pair["simple"], full["best"]
    check_plan(row, j, pct)
    check_plan(row, k, pct)
    a, c, h = row["a"], row["c"], star["high"]
    require(star["q"] == tuple(min(x, h) for x in a), "Полная цель")
    require(2 * FEE * sum(x > 0 for x in a) < Q(3, 4) * (1 - FEE), "Число целей")
    m = max((min(x, z) for x, z in zip(a, c, strict=True)), default=Q(0))

    # Кассовая граница внутри покоординатных пределов полной цели
    r = Q(pct, 100) * (1 - FEE)
    available = 1 - old + r * star["sells"]
    needed = (1 + FEE) * star["buys"]
    cut = available < needed
    require(k["factor"] == (available / needed if cut else 1), "Множитель K")
    require(all(y == min(z, x) + k["factor"] * max(x - z, 0)
                for x, y, z in zip(star["q"], k["q"], c, strict=True)), "Состав K")
    require(k["sells"] == star["sells"] and
            k["stock"] == old - star["sells"] + min(needed, available) / (1 + FEE),
            "Максимум K")
    require(all(t >= s for t, s in zip(k["margins"], star["margins"], strict=True)),
            "Ухудшение запаса у K")
    if cut:
        require(j["free"] == k["free"] == 0, "Касса не исчерпана")
    else:
        require(j["q"] == k["q"] == star["q"], "Доступная полная цель")

    dy = j["stock"] - k["stock"]
    dl, dp = k["sells"] - j["sells"], k["buys"] - j["buys"]
    require(dy >= 0, "Опровержение максимума J")
    require((dy > 0) == (cut and m > h), "Условие строгого выигрыша")
    require((1 + FEE) * dp == r * dl and dy == dl - dp and dl >= 0, "Баланс")
    require(k["cost"] - j["cost"] == FEE * (dl + dp), "Экономия комиссии")
    earlier = j["high"] < h
    require(earlier == (cut and m < h), "Начало плато")
    if earlier:
        require(j["high"] >= m and
                (j["high"] == m or j["stock"] == sum(min(x, j["high"]) for x in a)),
                "Не первый потолок")
    if pct == 0:
        require(certificate(row) == dict(status="OK", same_buys=True, saved_sales=True),
                "Равенства основного режима")

    return dict(status="OK", cut=cut, headroom_gain=cut and m > h, strict_gain=dy > 0,
                material_gain=dy > EPS, same_buys=dp == 0, saved_sales=dy == dl,
                fewer_buys=dp > 0, fewer_sales=dl > 0, lower_cost=k["cost"] > j["cost"],
                same_vector=j["q"] == k["q"], tie_different=dy == 0 and j["q"] != k["q"],
                earlier_ceiling=earlier, dry_without_buys=k["free"] == k["buys"] == 0)


def analyze(rows) -> dict:
    require(len(rows) == 270 * len(feed.BOOKS), "Размер панели")
    scope = feed.scope(rows)
    counts = []
    for book in feed.BOOKS:
        part = [r for r in rows if r["book"] == book]
        require(tuple(r["day"] for r in part) == tuple(feed.DAYS[:-1]), "Сигналы")
        require(sum(r["ready"] for r in part) == 205, "Даты выбора")
        for pct in feed.LEVELS:
            cases = [(r["ready"], inspect(r, pct)) for r in part]
            for sample in ("ALL", "ACTIVE"):
                selected = [rec for ready, rec in cases if sample == "ALL" or ready]
                ok = [rec for rec in selected if rec["status"] == "OK"]
                if sample == "ALL":
                    require(len(ok) == scope[book][str(pct)], "Охват")
                totals = {key: sum(rec[key] for rec in ok) for key in FLAGS}
                require(totals["same_vector"] + totals["tie_different"]
                        + totals["strict_gain"] == len(ok), "Разбиение")
                counts.append(dict(book=book, pct=pct, sample=sample, signals=len(selected),
                                   ok=len(ok), stop=len(selected) - len(ok), **totals))
    return dict(scope=scope, counts=counts, status="PASS", amounts="SUPPRESSED",
                annual_var="UNKNOWN", execution="UNKNOWN", independent_return="UNKNOWN")


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    rows = tuple({key: r[key] for key in SIGNAL} for r in feed.walk(data))
    result = analyze(rows)
    with (out / "counts.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(result["counts"][0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(result["counts"])
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
