"""Границы кассы на подготовленных кандидатах R139"""

from collections import Counter
import csv
from dataclasses import dataclass
from fractions import Fraction
import json
from itertools import combinations
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r139.results.sol_3.api import BUY, SELL, V, ZERO, ledger


GROUPS = ("complete", "new", "old")
FIELDS = ("opening_low", "paid", "free_low", "free_high", "pending", "nav")


@dataclass(frozen=True)
class Case:
    group: str
    ready: bool
    candidate_active: bool
    admitted: bool
    active: bool
    amounts: dict
    known_stock: Fraction
    forced_pending: Fraction


def observe(s, decide):
    amounts = ledger(s)
    marked = tuple(s["prices"][i] * s["target"][i] / V for i in s["known"])
    known_stock = sum(marked, ZERO)
    frozen_bound = sum((s["c"][i] for i in s["held"]), ZERO)
    old_stock = sum((s["k"][i] for i in s["known"]), ZERO)
    opening_check = 1 - s["e"] - old_stock - frozen_bound
    buy_check = sum((max(ZERO, v - s["k"][i]) for i, v in zip(s["known"], marked, strict=True)), ZERO)
    sale_check = s["e"] + buy_check + old_stock - known_stock
    low, high, pending, nav = (amounts[key] for key in ("free_low", "free_high", "pending", "nav"))
    if (opening_check != amounts["opening_low"] or (1 + BUY) * buy_check != amounts["paid"]
            or (1 - SELL) * sale_check != pending or high + pending + known_stock != nav
            or low + pending + known_stock + frozen_bound != nav):
        raise ValueError("LEDGER_IDENTITY")
    optimistic = high > max(ZERO, low)
    reference = frozen_bound > 0 and opening_check + frozen_bound > (1 + BUY) * buy_check
    if optimistic != reference:
        raise ValueError("OPTIMISTIC_COUNT")
    order = decide(s, "lock")
    if order is not None and low < 0:
        raise ValueError("ADMITTED_CASH")
    return Case(s["group"], bool(s["ready"]), any(s["delta"]), order is not None,
                order is not None and any(order), amounts, known_stock, (1 - SELL) * s["e"])


def _optimistic(case):
    return case.amounts["free_high"] > max(ZERO, case.amounts["free_low"])


def counts(group, cases):
    admitted = [c for c in cases if c.admitted]
    active = sum(c.active for c in admitted)
    return dict(
        group=group, candidates=len(cases), ready=sum(c.ready for c in cases),
        candidate_active=sum(c.candidate_active for c in cases),
        interval_nonzero=sum(c.amounts["free_high"] > c.amounts["free_low"] for c in cases),
        high_not_guaranteed=sum(_optimistic(c) for c in cases),
        lower_negative=sum(c.amounts["free_low"] < 0 for c in cases),
        higher_bound_only_funding=sum(c.amounts["free_low"] < 0 <= c.amounts["free_high"] for c in cases),
        lock_admitted=len(admitted), lock_active=active,
        lock_empty=len(admitted) - active, lock_stop=len(cases) - len(admitted),
        lock_interval_nonzero=sum(c.amounts["free_high"] > c.amounts["free_low"] for c in admitted),
        lock_high_not_guaranteed=sum(_optimistic(c) for c in admitted),
        lock_lower_zero=sum(c.amounts["free_low"] == 0 for c in admitted),
        lock_pending_positive=sum(c.amounts["pending"] > 0 for c in admitted),
        lock_forced_pending=sum(c.forced_pending > 0 for c in admitted),
    )


def projection(case):
    z = case.amounts
    x = z["free_high"] - z["free_low"]
    return dict(
        z, width=x, opening_high=z["opening_low"] + x, expense=1 - z["nav"],
        known_stock=case.known_stock, upper_stock=case.known_stock + x,
        forced_pending=case.forced_pending, linked_pending=z["pending"] - case.forced_pending,
        gross_buy=z["paid"] / (1 + BUY), gross_sale=z["pending"] / (1 - SELL),
        post_clear_low=z["free_low"] + z["pending"],
        post_clear_high=z["free_high"] + z["pending"],
    )


def rare(values):
    """Малая поддержка после вычитания нуля или постоянного уровня"""
    frequencies = Counter(values)
    n = len(values)
    return 0 < n - frequencies[0] < 5 or 0 < n - max(frequencies.values(), default=0) < 5


def _safe_block(columns):
    rows = tuple(columns.values())
    return not any(rare(v) for v in rows) and not any(
        rare([x - y for x, y in zip(a, b, strict=True)]) for a, b in combinations(rows, 2)
    )


def _columns(records):
    rows = [projection(c) for c in records]
    return {key: [z[key] for z in rows] for key in rows[0]} if rows else {}


def _usd_mean(values):
    frequencies = Counter(values)
    n = len(values)
    if n - frequencies[0] < 5 or n - max(frequencies.values(), default=0) < 5:
        return None
    cents = round(sum(values, ZERO) * V * 100 / n)
    sign = "-" if cents < 0 else ""
    dollar, cent = divmod(abs(cents), 100)
    return f"{sign}{dollar}.{cent:02d}"


def lock_cash(cases):
    admit = [c for c in cases if c.admitted]
    added = [c for c in admit if c.group != "complete"]
    removed = [c for c in cases if c.group == "complete" and not c.admitted]
    full, addon, cut = map(_columns, (admit, added, removed))
    # Разность с опубликованной группой R138 может выделить добавление или исключение
    safe_block = all(_safe_block(cols) for cols in (full, addon, cut))
    amounts = {}
    for key in FIELDS:
        complements_safe = not rare(addon.get(key, ())) and not rare(cut.get(key, ()))
        show = complements_safe and (safe_block or key == "free_low")
        amounts[f"mean_{key}_usd"] = _usd_mean(full.get(key, ())) if show else None
    published = sum(value is not None for value in amounts.values())
    status = "UNKNOWN"
    if admit:
        status = "OK" if published == len(FIELDS) else ("PARTIAL" if published else "SUPPRESSED")
    return dict(group="lock_admitted", dates=len(admit), status=status, **amounts)


def window(cases):
    return [counts(group, cases if group == "all" else [c for c in cases if c.group == group])
            for group in ("all", *GROUPS)]


def collect(rows, strict_end, decide, scope, splits):
    seen = set()
    for s in rows:
        day = s["day"]
        if day in seen:
            raise ValueError("DUPLICATE_SIGNAL")
        seen.add(day)
        strict = s["end"] <= strict_end
        scope["signals"] += 1
        scope["ready"] += int(bool(s["ready"]))
        scope["strict_signals"] += int(strict)
        scope["strict_ready"] += int(strict and bool(s["ready"]))
        splits["strict" if strict else "later"].append(observe(s, decide))


def number(value):
    if value is None:
        return "-"
    sign = "-" if value.startswith("-") else ""
    left, right = value.lstrip("-").split(".")
    return sign + f"{int(left):,}".replace(",", " ") + "," + right


def section(result):
    base = result["strict"][0]
    old = next(row for row in result["strict"] if row["group"] == "old")
    money = result["lock_cash"]
    lines = [
        "# Сколько денег свободно при неизвестной стоимости округления",
        "",
        f"На {base['candidates']} строгих датах с подготовленным кандидатом верхняя касса "
        f"превышала гарантированно доступную сумму на {base['high_not_guaranteed']} датах. "
        f"У всех этих случаев есть старая позиция без цены. В этой группе {old['candidates']} дат, "
        f"из них lock допустил {old['lock_admitted']} пакетов, включая {old['lock_active']} с целыми заявками. "
        f"По всем группам lock допустил {base['lock_admitted']} пакетов, в том числе "
        f"{base['lock_empty']} пустых действий. Среди допущенных верхняя касса превосходит "
        f"гарантированную на {base['lock_high_not_guaranteed']} датах. Число кандидатов с отрицательной "
        f"нижней кассой равно {base['lower_negative']}",
        "",
        "| Цены | Кандидаты | Верхняя касса выше гарантированной | Допуск lock | Допущено с заявкой |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in result["strict"][1:]:
        lines.append(
            f"| {row['group']} | {row['candidates']} | {row['high_not_guaranteed']} | "
            f"{row['lock_admitted']} | {row['lock_active']} |"
        )
    lines += [
        "",
        f"| Среднее по {money['dates']} допущенным lock, включая пустые действия | USD на 100 000 |",
        "| --- | ---: |",
    ]
    for field, title in (
        ("opening_low", "Исходная касса, нижняя граница"), ("paid", "Платеж за покупки"),
        ("free_low", "Свободная касса, нижняя граница"), ("free_high", "Свободная касса, верхняя граница"),
        ("pending", "Чистая выручка к расчету"), ("nav", "Капитал после расходов"),
    ):
        lines.append(f"| {title} | {number(money[f'mean_{field}_usd'])} |")
    lines += [
        "",
        "В таблице касса после покупки приведена отдельно от чистой выручки к расчету. "
        "Счетчики по кандидатам включают отказы до выдачи. Пустое действие учитывается в знаменателе "
        "допущенной группы и отдельно от сделок",
        "",
        "Пусть X - верхняя стоимость конкретных замороженных позиций, x - одна ее реализация, "
        "Y - чистая выручка от продаж с обязательным выходом, W - акции с ценой после сделки. "
        "Доступный остаток лежит от L до L + X, где L - исходная нижняя касса за вычетом оплаты покупок. "
        "При реализации x свободно L + X − x. Если сложить это с W, x и Y, неизвестное x сокращается. "
        "Итоговый капитал равен входящему счету за вычетом затрат. "
        "Выручка от продаж входит в капитал как требование и остается вне денег, доступных до покупки",
        "",
        "Учебный счет 100 000 USD. При нижней исходной кассе 2 000 USD, верхней стоимости "
        "замороженной позиции 8 000 USD и обязательном выходе на 30 000 USD чистая выручка "
        "к расчету равна 29 940,03 USD. При расходах 0,2001% от отметки допустимая покупка "
        "по отметкам ограничена величиной 2 000 / 1,002001 USD. При цене акции 1 USD проходят "
        "1 996 штук и остается 0,006004 USD гарантированной кассы. "
        "Покупка 1 997 штук дает нехватку 0,995997 USD при верхней оценке замороженной позиции. "
        "Прибавление требования к доступной кассе ошибочно пропустило бы эту покупку. "
        "Изменение оценки замороженной позиции от нуля до 8 000 USD сдвигает свободные деньги "
        "на 8 000 USD в обратном направлении. Капитал при покупке 1 996 акций в обоих случаях 99 936,036004 USD",
        "",
        "Границы относятся к отдельному кандидату на условной цене после сигнала и заданной оболочке "
        "округления. Фактическое зачисление, расходуемость денег и количество акций без цены UNKNOWN",
    ]
    if result["status"] == "STOP":
        lines.extend(("", f"Статус STOP. Причина {result['reason']}. Счетчики относятся к обработанной части"))
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8",
    )
    tables = {
        "counts": [dict(window=key, **row) for key in ("strict", "later") for row in result[key]],
        "lock_cash": [dict(window="strict", **result["lock_cash"])],
    }
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            csv_writer = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            csv_writer.writeheader()
            csv_writer.writerows(rows)
    (out / "section.md").write_text(section(result), encoding="utf-8")


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r139 import feed
    from threadpoolctl import threadpool_limits

    scope = dict.fromkeys(("signals", "ready", "strict_signals", "strict_ready"), 0)
    splits = {"strict": [], "later": []}
    status, reason = "OK", None
    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            if (feed.V, feed.BUY, feed.SELL) != (V, BUY, SELL):
                raise ValueError("FEED_CONTRACT")
            collect(feed.walk(data), feed.STRICT_END, feed.decide, scope, splits)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            status = "STOP"
            reason = str(error) if str(error) in {
                "LEDGER_IDENTITY", "OPTIMISTIC_COUNT", "ADMITTED_CASH", "DUPLICATE_SIGNAL", "FEED_CONTRACT",
            } else type(error).__name__

    money = (lock_cash(splits["strict"]) if status == "OK" else
             dict(group="lock_admitted", dates=sum(c.admitted for c in splits["strict"]),
                  status="UNKNOWN", **{f"mean_{key}_usd": None for key in FIELDS}))
    result = dict(status=status, reason=reason, actual_settlement="UNKNOWN", scope=scope,
                  strict=window(splits["strict"]), later=window(splits["later"]), lock_cash=money)
    write(out, result)
    if status == "STOP":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
