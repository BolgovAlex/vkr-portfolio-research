"""Сертификаты и пересечения ограничений на готовых планах R148"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r148 import feed
from r148.feed import require
from r148.results.astra.api import certificate
from r148.results.astra.report import section


U_BUY, V_SELL = feed.rates(0)
SIGNAL = ("day", "book", "ready", "a", "c", "e", "due", "remaining", "plans", "clip")
LIMITS = ("D1", "D2", "NAME", "STOCK", "CASH")


def inspect(row, pct) -> dict:
    cert = certificate(row, pct)
    a, c = row["a"], row["c"]
    old = sum(c, row["e"])
    n = sum(x > 0 for x in a)
    require((U_BUY + V_SELL) * n < feed.KEEP * (1 - V_SELL), "Область доказательства")
    stop = cert["status"] == "STOP"
    require(stop == (1 - V_SELL * old < max(row["due"], row["remaining"])), "Условие выхода")
    if stop:
        return cert

    pair = row["plans"][pct]
    plan = pair["best"]
    q, h = plan["q"], plan["high"]
    total, kept, y = cert["capacity"], cert["retained"], cert["spendable"]
    upper = tuple(min(x, h) for x in a)
    held = tuple(min(x, z) for x, z in zip(upper, c, strict=True))
    require(kept <= y <= total and max(q, default=0) == h, "Потолок")
    require(all(d <= x <= limit for d, x, limit in zip(held, q, upper, strict=True)),
            "Удержания или исходные цели")
    require(y == plan["stock"] == sum(q, Q(0)), "Сумма по сертификату")

    # Независимая сверка по отдельным приращениям и поступающим позднее деньгам
    changes = [x - z for x, z in zip(q, c, strict=True)]
    buy = sum((x for x in changes if x > 0), Q(0))
    sell = row["e"] - sum((x for x in changes if x < 0), Q(0))
    require(buy == y - kept == plan["buys"] and sell == old - kept == plan["sells"],
            "Минимум покупок и продаж")
    net = 1 - U_BUY * buy - V_SELL * sell
    free = net - y - Q(100 - pct, 100) * (1 - V_SELL) * sell
    require(1 - net == plan["cost"] and net - y == plan["cash"] and free == plan["free"],
            "Проводка")
    residue = feed.KEEP * (y - h)
    margins = (net - y + residue - row["due"],
               net - y + (1 - V_SELL) * residue - row["remaining"],
               net / 10 - h, net * 4 / 5 - y)
    require(margins == plan["margins"] and min(*margins, free) >= 0, "Нарушение условий")
    require(y == total or free == 0, "Не достигнута граница G")
    top = max(a, default=Q(0))
    held_top = max((min(x, z) for x, z in zip(a, c, strict=True)), default=Q(0))
    require(h <= held_top or y == total, "Выбран не первый потолок")
    plateau = h < top and h >= held_top and free == 0
    require(h == top or plateau or min(margins[:3]) == 0, "Не доказан максимум")
    require(y >= max(pair["clip"]["stock"], pair["ray"]["stock"]), "Проигрыш контролю")
    if pct == 100:
        require(q == row["clip"]["q"], "Возврат к единому потолку R147")
    binding = [k for k, s in zip(LIMITS, (*margins, free), strict=True) if s == 0]
    return dict(status="OK", binding="+".join(binding) or "NONE",
                branch="BOTH" if y == total and free == 0 else "A" if y == total else "CASH",
                full=h == top and y == total, plateau=plateau,
                feasible_flat=plateau and min(margins[:3]) > 0,
                free_zero=free == 0, spent=free == 0 and buy > 0,
                dry_hold=free == 0 and buy == 0 and y > 0,
                dry_exit=free == 0 and y == 0, no_stock=y == 0,
                risk_cash=free == 0 and min(margins[:2]) == 0,
                cash_only=binding == ["CASH"], risk_only=free > 0 and min(margins[:2]) == 0)


def analyze(rows) -> dict:
    scope = feed.scope(rows)
    require(len(rows) == 270 * len(feed.BOOKS), "Неполная панель")
    counts, contacts = [], []
    for book in feed.BOOKS:
        part = [r for r in rows if r["book"] == book]
        require(tuple(r["day"] for r in part) == tuple(feed.DAYS[:-1]), "Календарь счета")
        for pct in feed.LEVELS:
            cases = [(r["ready"], inspect(r, pct)) for r in part]
            for sample in ("ALL", "ACTIVE"):
                selected = [rec for ready, rec in cases if sample == "ALL" or ready]
                ok = [rec for rec in selected if rec["status"] == "OK"]
                if sample == "ALL":
                    require(len(ok) == scope[book][str(pct)], "Число допустимых планов")
                flags = ("full", "plateau", "feasible_flat", "free_zero", "spent", "dry_hold",
                         "dry_exit", "no_stock", "cash_only", "risk_cash", "risk_only")
                stats = {k: sum(rec[k] for rec in ok) for k in flags}
                require(stats["free_zero"] == stats["spent"] + stats["dry_hold"]
                        + stats["dry_exit"], "Разбиение нулевой кассы")
                key = dict(book=book, pct=pct, sample=sample)
                counts.append(dict(**key, signals=len(selected), ok=len(ok),
                                   stop=len(selected) - len(ok), **stats))
                groups = Counter((rec["binding"], rec["branch"]) for rec in ok)
                for (binding, branch), number in sorted(groups.items()):
                    contacts.append(dict(**key, binding=binding, branch=branch, plans=number))
    return dict(scope=scope, counts=counts, contacts=contacts, status="PASS",
                annual_var="UNKNOWN", execution="UNKNOWN")


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    rows = tuple({k: r[k] for k in SIGNAL} for r in feed.walk(data))
    result = analyze(rows)
    for table in ("counts", "contacts"):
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
