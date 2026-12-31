"""Счетчики по трем счетам без передачи исходов в проверку решений"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r145 import feed
from r145.feed import require
from r145.results.astra.api import _balance, certificate
from r145.results.astra.report import section


def _check_point(signal, plan):
    scale = plan["scale"]
    actual = _balance(signal, scale)
    require(all(actual[k] == plan[k] for k in actual), "Нарушена кассовая проводка")
    return (plan["cash"] - signal["D"], plan["name_slack"], plan["stock_slack"])


def inspect(signal, raw, guard):
    cert = certificate(signal)
    status = cert["status"]
    require(status == guard["status"] and raw["scale"] == 1, "Статус или исходный масштаб")
    old = sum(signal["c"], signal["e"])
    history = signal["history"]
    v = history[-1]
    # Независимая проверка каждого старта в денежных единицах
    proceeds = v * (1 - old) + v * old * Q(9997, 10000)
    floors = [Q(3, 4) * start for start in history]
    reason = ("CAPITAL" if any(v < f for f in floors) else
              "EXIT_COST" if any(proceeds < f for f in floors) else None)
    require(reason == cert["reason"] and proceeds == cert["liquidation"] * v,
            "Причина отказа или чистая выручка")
    margins = {"RAW": _check_point(signal, raw)}
    require((min(margins["RAW"]) >= 0) == (status == "FULL"), "Условие полного допуска")
    plan = guard["plan"]
    if status == "STOP":
        require(plan is None and reason is not None, "При отказе плана быть не должно")
        return cert, margins, None
    require(plan is not None and reason is None, "Нет защищенного плана")
    scale = plan["scale"]
    margins[status] = _check_point(signal, plan)
    cash, name, stock = margins[status]
    require(min(cash, name) >= 0 and stock > 0, "Денежный порог или потолок")
    money = plan["cash"] * v
    require(all(money >= f for f in floors), "Старт без защиты")
    if status == "FULL":
        require(scale == 1, "Сокращение при полном допуске")
        return cert, margins, None
    require(0 <= scale < 1 and min(cash, name) == 0, "Нет активного ограничения при CUT")
    require((scale == 0) == (proceeds == max(floors)), "Условие полного выхода")
    active = "+".join(k for k, s in (("CASH", cash), ("NAME", name)) if s == 0)
    contacts = dict(at_zero=int(scale == 0),
                    past_peak=int(cash == 0 and max(history) > v),
                    current_peak=int(cash == 0 and max(history) == v),
                    starts=sum(money == f for f in floors),
                    names=sum(10 * scale * x == plan["A"] for x in signal["x"]))
    return cert, margins, (active, contacts)


def analyze(rows) -> dict:
    scope = feed.scope(rows)
    require(len(rows) == 270 * len(feed.BOOKS), "Неполная панель")
    admissions = []
    constraints = []
    bindings = []
    stop_days = Counter()
    for book in feed.BOOKS:
        part = [r for r in rows if r["book"] == book]
        require(tuple(r["day"] for r in part) == tuple(feed.DAYS[:-1]), "Календарь счета")
        totals = Counter()
        margins = Counter()
        active = {k: Counter() for k in ("CASH", "NAME", "CASH+NAME")}
        for i, row in enumerate(part):
            signal = {k: row[k] for k in ("history", "D", "x", "c", "e")}
            require(len(signal["history"]) == min(i + 1, 12), "Число стартов")
            cert, signs, binding = inspect(signal, row["raw"], row["guard"])
            totals[cert["status"]] += 1
            if cert["reason"] is not None:
                totals[cert["reason"]] += 1
                stop_days[row["day"]] += 1
            totals["liquidation_touch"] += int(cert["liquidation"] == cert["reserve"])
            totals["full_empty"] += int(cert["status"] == "FULL" and not any(signal["x"]))
            for stage, slacks in signs.items():
                for kind, s in zip(("CASH", "NAME", "STOCK"), slacks, strict=True):
                    sign = "violation" if s < 0 else "touch" if s == 0 else "strict"
                    margins[stage, kind, sign] += 1
            if binding:
                kind, contacts = binding
                active[kind].update(contacts)
                active[kind]["plans"] += 1
        require(all(totals[k] == n for k, n in scope[book].items()), "Итоги допуска")
        require(totals["STOP"] == totals["CAPITAL"] + totals["EXIT_COST"]
                and totals["CUT"] == sum(c["plans"] for c in active.values()), "Классы")
        admissions.append(dict(book=book, months=len(part), ready=sum(bool(r["ready"]) for r in part),
                               **scope[book], **{k: totals[k] for k in
                               ("CAPITAL", "EXIT_COST", "liquidation_touch", "full_empty")}))
        for stage in ("RAW", "FULL", "CUT"):
            for kind in ("CASH", "NAME", "STOCK"):
                counts = {s: margins[stage, kind, s] for s in ("strict", "touch", "violation")}
                n = len(part) if stage == "RAW" else totals[stage]
                require(sum(counts.values()) == n, "Знаменатель проверки")
                constraints.append(dict(book=book, stage=stage, limit=kind, plans=n, **counts))
        for kind, c in active.items():
            bindings.append(dict(book=book, active=kind, **{k: c[k] for k in
                                 ("plans", "at_zero", "past_peak", "current_peak", "starts", "names")}))
    return dict(scope=scope, admissions=admissions, constraints=constraints, bindings=bindings,
                calendar=dict(months=270, any_stop=len(stop_days),
                              all_stop=sum(n == len(feed.BOOKS) for n in stop_days.values())),
                status="PASS", annual_var="UNKNOWN", execution="UNKNOWN")


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    fields = ("book", "day", "ready", "history", "D", "x", "c", "e", "raw", "guard")
    rows = tuple({k: r[k] for k in fields} for r in feed.walk(data))
    result = analyze(rows)
    for table in ("admissions", "constraints", "bindings"):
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
