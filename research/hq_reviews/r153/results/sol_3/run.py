"""Кассовая проверка на сигнальных полях и счетчики покрытия"""

from collections import Counter
import csv
from fractions import Fraction as Q
import json
from math import fsum, isclose
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import ARMS, EPS, FEE, LEVELS, funding, payments


TARGETS = (50, 90, 100)
FIELDS = ("day", "end", "ready", "c", "e", "w", "points")
STOP_REASONS = {"BALANCE", "CALENDAR", "COVERAGE", "OPENING_CASH", "ORDER_TOTALS"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def close(x, y):
    return isclose(x, y, rel_tol=0.0, abs_tol=float(EPS))


def check_balance(row, pending):
    for arm in ARMS:
        point, weights = row["points"][arm], row["w"][arm]
        cap = point["A"]
        changes = tuple(cap * w - c for w, c in zip(weights, row["c"], strict=True))
        buys = fsum(x for x in changes if x > 0)
        sales = fsum((row["e"], *(-x for x in changes if x < 0)))
        reserve = cap * (1 - fsum(weights))
        pack = pending[arm]
        require(
            cap > 0 and close(buys, point["buys"]) and close(sales, point["sales"])
            and close(point["commission"], float(FEE) * (buys + sales))
            and close(point["slippage"], 0) and close(cap, 1 - point["commission"])
            and close(pack.opening + pack.net_sales - pack.required, reserve),
            "BALANCE",
        )


def record(slot, v, e, changed):
    slot["cases"] += 1
    slot["V"] += v
    slot["E"] += e
    slot["both"] += v and e
    slot["only_V"] += v and not e
    slot["only_E"] += e and not v
    slot["neither"] += not v and not e
    slot["changed_both"] += v and e and changed


def coverage_targets(tiers, grid):
    """Проверить порядковые пороги и вернуть только заранее заданные ячейки сетки"""
    active = len(tiers)
    ordered = sorted(x for x in tiers if x is not None)
    for pct in LEVELS:
        require(sum(x <= Q(pct, 100) for x in ordered) == grid[pct], "COVERAGE")
    table = []
    for pct in TARGETS:
        rank = (pct * active + 99) // 100
        cutoff = None
        if not active:
            status = "UNKNOWN"
        elif rank > len(ordered):
            status = "STOP"
        else:
            cutoff = next(k for k in LEVELS if ordered[rank - 1] <= Q(k, 100))
            require(cutoff == next(k for k in LEVELS if grid[k] >= rank), "COVERAGE")
            status = "OK"
        lower = LEVELS[LEVELS.index(cutoff) - 1] if cutoff else cutoff
        table.append(dict(target_pct=pct, active_months=active, required_pairs=rank, status=status,
                          lower_pct=lower, upper_pct=cutoff))
    return table


def summarize(rows, window, active_count):
    data = tuple({key: row[key] for key in FIELDS} for row in rows)
    require(tuple((r["day"], r["end"]) for r in data) == tuple(zip(window[:-1], window[1:], strict=True))
            and len({r["day"] for r in data}) == len(data), "CALENDAR")
    ready = sum(bool(row["ready"]) for row in data)
    require(ready == active_count, "CALENDAR")

    interface = funding(data)
    tables = {(scope, pct): Counter() for scope in ("all", "active") for pct in LEVELS}
    tiers = []
    changes = 0
    for row in data:
        terms = payments(row)
        check_balance(row, terms)
        weights = row["w"]
        changed = row["ready"] and any(abs(v - e) > float(EPS) for v, e in zip(weights["V"], weights["E"], strict=True))
        first = [terms[k].threshold() for k in ARMS]
        cutoff = max(first) if all(t is not None for t in first) else None
        if row["ready"]:
            tiers.append(cutoff)
            changes += changed
        for pct in LEVELS:
            rho = Q(pct, 100)
            v, e = (terms[k].permits(rho) for k in ARMS)
            require((v and e) == (cutoff is not None and rho >= cutoff), "COVERAGE")
            record(tables["all", pct], v, e, changed)
            if row["ready"]:
                record(tables["active", pct], v, e, changed)

    coverage = []
    keys = ("cases", "V", "E", "both", "only_V", "only_E", "neither", "changed_both")
    for scope in ("all", "active"):
        for pct in LEVELS:
            k = tables[scope, pct]
            require(k["cases"] == sum(k[name] for name in ("both", "only_V", "only_E", "neither"))
                    and k["V"] == k["both"] + k["only_V"] and k["E"] == k["both"] + k["only_E"], "COVERAGE")
            if scope == "all":
                n = interface[str(pct)]
                require(all(n[name] == k[name] for name in ("V", "E", "both"))
                        and n["active_both"] == tables["active", pct]["both"], "COVERAGE")
            coverage.append(dict(scope=scope, available_pct=pct, **{name: int(k[name]) for name in keys},
                                 V_minus_E=k["V"] - k["E"]))

    reach = coverage_targets(tiers, {pct: tables["active", pct]["both"] for pct in LEVELS})
    return dict(status="OK", actual_settlement="UNKNOWN", actual_execution="UNKNOWN",
                scope=dict(months=len(data), active=ready, changed_active=changes),
                funding=interface, coverage=coverage, coverage_targets=reach)


def bracket(row):
    if row["status"] != "OK":
        return row["status"]
    low, high = row["lower_pct"], row["upper_pct"]
    if low == high:
        return f"{high}%"
    return f"выше {low}% и не выше {high}%"


def section(result):
    n, active = result["scope"]["months"], result["scope"]["active"]
    lines = [
        "# Сколько выручки нужно для сопоставления V и E",
        "",
        f"На {n} месячных переходах США сравнили готовые пакеты V и E с одного исходного состояния M. "
        "На активных датах оба пакета держат 80% капитала в акциях после расходов. "
        "На сделку применяется комиссия 10 б.п. на сторону. Входящее состояние сформировано при 3 б.п.",
        "",
        "| Срез | Доступность выручки | V | E | Оба | Только V | Только E | Ни один | V минус E |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in result["coverage"]:
        label = "Активные" if row["scope"] == "active" else "Календарь"
        cells = [row[k] for k in ("V", "E", "both", "only_V", "only_E", "neither", "V_minus_E")]
        lines.append(f"| {label} | {row['available_pct']}% | " + " | ".join(map(str, cells)) + " |")

    active_rows = {r["available_pct"]: r for r in result["coverage"] if r["scope"] == "active"}
    zero, half, high = (active_rows[k] for k in (0, 50, 75))
    changed = result["scope"]["changed_active"]
    lines += [
        "",
        f"На {changed} из {active} активных дат структуры различались по весу хотя бы одной бумаги "
        f"более чем на 10⁻¹⁰. При 0% выручки обе структуры с таким различием можно оплатить на "
        f"{zero['changed_both']} датах, при 50% - на {half['changed_both']}. При половине выручки "
        f"число допусков только V равно {half['only_V']}, только E - {half['only_E']}. "
        f"При 75% число общих допусков равно {high['both']}. Пустые денежные месяцы входят только "
        "в календарный срез",
        "",
        "| Покрытие активных дат | Нужно общих допусков | Интервал минимальной доступности |",
        "| --- | ---: | --- |",
    ]
    for row in result["coverage_targets"]:
        lines.append(f"| Не менее {row['target_pct']}% | {row['required_pairs']} из {row['active_months']} "
                     f"| {bracket(row)} |")
    lines += [
        "",
        "Если F = 1 − Σc − e означает деньги до покупок, P - покупки, L - продажи "
        "с обязательными выходами, условие оплаты имеет вид F + ρ(1 − f)L ≥ (1 + f)P. "
        "При положительной нехватке минимальная доля чистой выручки равна "
        "[(1 + f)P − F]/[(1 − f)L]. Если кассы хватает, доля равна нулю даже без продаж. "
        "Если нехватку не покрывает полная чистая выручка, порог недостижим. "
        "Численный допуск 10⁻¹⁰ вычитается из нехватки до расчета доли",
        "",
        "Порог пары равен большему из порогов V и E. При произвольной доле ρ покрытие "
        "равно числу пар с порогом не выше ρ. Для покрытия хотя бы q активных дат требуется "
        "q-й наименьший конечный порог. Для целевого процента q округляется вверх. "
        "Таблица дает интервалы этой границы на проверенной "
        "сетке. Между соседними уровнями число общих допусков лежит между их счетчиками",
        "",
        "Вымышленный пример. Касса 5000 USD, покупки на 5000 USD, продажи на 25 000 USD, "
        "в том числе обязательные выходы на 10 000 USD. Без комиссии покупка касалась границы. "
        "При комиссии 10 б.п. требуется 5005 USD, чистые продажи составляют 24 975 USD. "
        "До покупки не хватает 5 USD. Доступность ровно 1/4995 чистой выручки возвращает "
        "нулевой остаток и допуск",
        "",
        "Допуск V и E одновременно позволяет сравнить их из того же состояния и при той же кассе. "
        "Отбор только этих дат меняет календарь сравнения. Проверка роста на полном календаре "
        "относится к модели доступной выручки. "
        "Фактическое зачисление, расходуемость денег и исполнение остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    for key in ("coverage", "coverage_targets"):
        rows = result[key]
        with (out / f"{key}.csv").open("w", newline="", encoding="utf-8") as file:
            table = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            table.writeheader()
            table.writerows(rows)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r153 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            require(len(feed.DAYS) == 271 and feed.FEE_BP == 10 and feed.EPS == float(EPS), "CALENDAR")
            rows = tuple(feed.walk(data))
            result = summarize(rows, feed.DAYS, 205)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in STOP_REASONS else type(error).__name__
            stop = dict(status="STOP", reason=reason, actual_settlement="UNKNOWN", actual_execution="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(f"# STOP\n\nПричина остановки {reason}. Результат UNKNOWN\n", encoding="utf-8")
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
