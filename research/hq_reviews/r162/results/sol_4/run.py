"""Публичный результат Sol 4 по сохраненным долям R162"""

import argparse
import json
from math import expm1
from pathlib import Path
import sys


def _number(value, digits, *, signed=False):
    fmt = f"+.{digits}f" if signed else f".{digits}f"
    return format(value, fmt).replace(".", ",")


def section(summary):
    status = summary["status"]
    if status != "OK":
        reason = {
            "STOP": "Нарушена полнота или согласованность входного календаря",
            "UNKNOWN": "Для проверки нужен разрешенный вход по всему календарю",
        }[status]
        return f"# Концентрация ценовых издержек\n\n**{status}**. {reason}\n"

    signs = summary["signs"]
    result = summary["result"]
    main = result["3/10"]["HM"]
    headline = ""
    if main["exact_low"] is not None:
        low = main["exact_low"]
        headline = (
            f"Для H/M при комиссии 3 б.п. и смещении 10 б.п. на 27 датах минимум D равен "
            f"{_number(10_000 * low, 2, signed=True)} логарифмического б.п. "
            f"Годовой эквивалент отношения капиталов равен {_number(100 * expm1(12 * low / 270), 3, signed=True)}%"
        )

    def point(rate, pair, mode):
        value = result[rate][pair][mode]
        if value is not None:
            return _number(value * 10_000, 2, signed=True)
        return {1: "скрыто (+)", 0: "скрыто (0)", -1: "скрыто (-)"}[signs[rate][pair][mode]]

    lines = []
    switch = {"произвольные даты": [], "отрезок": []}
    for rate, pairs in signs.items():
        for pair, modes in pairs.items():
            label = f"{rate} {pair[0]}/{pair[1]}"
            a, b, c, d, u = (point(rate, pair, key) for key in
                             ("exact_low", "exact_high", "block_low", "block_high", "uniform"))
            lines.append(f"| {rate} | {pair[0]}/{pair[1]} | {a} | {b} | {c} | {d} | {u} |")
            for title, keys in (
                ("произвольные даты", ("exact_low", "exact_high")),
                ("отрезок", ("block_low", "block_high")),
            ):
                if any(modes[k] != modes["uniform"] for k in keys):
                    marker = {1: "+", 0: "0", -1: "-"}
                    ends = " и ".join(marker[modes[k]] for k in keys)
                    switch[title].append(f"{label}, равномерно {marker[modes['uniform']]}, границы {ends}")
    grid = "\n".join(lines)
    changed = [
        f"- {title.capitalize()} - {', '.join(entries)}"
        for title, entries in switch.items() if entries
    ]
    switches = (
        "Знак при равномерном сдвиге отличается хотя бы от одной границы в следующих сравнениях\n\n"
        + "\n".join(changed)
        if changed
        else "На этой сетке равномерный сдвиг и обе пары границ дают одинаковый знак для каждой пары книг"
    )

    expenses = []
    for mode, books in summary["expenses"].items():
        name = "Худшие 27 дат H/M" if mode == "exact_low" else "Равномерно"
        for book, costs in books.items():
            amounts = [
                "скрыто" if costs[key] is None else _number(costs[key], 2)
                for key in ("fee_usd", "slip_usd")
            ]
            weighted = costs["weighted_bp"]
            pct = "скрыто" if weighted is None else _number(weighted / 100, 5)
            expenses.append(f"| {name} | {book} | {amounts[0]} | {amounts[1]} | {pct} |")
    expenses_table = "\n".join(expenses)
    by_mode = summary["expenses"]
    expense_note = ""
    if all(
        by_mode[mode][book][key] is not None
        for mode in ("exact_low", "uniform") for book in "HM" for key in ("fee_usd", "slip_usd")
    ) and all(
        by_mode["exact_low"][book]["slip_usd"] > by_mode["uniform"][book]["slip_usd"]
        and by_mode["exact_low"][book]["fee_usd"] < by_mode["uniform"][book]["fee_usd"]
        for book in "HM"
    ):
        expense_note = ". При концентрации ценовые потери обеих книг выросли, а комиссии в долларах уменьшились"
    return f"""# Концентрация ценовых издержек

{headline}

На одном календаре из 270 месячных переходов сравниваются неизменные дробные доли четырех книг. Сдвиг общий для всех книг на каждой выбранной дате. В основном режиме 27 месяцев с 0,10% неблагоприятного сдвига дают ту же сумму ценовых отклонений, что 0,01% в каждом из 270 месяцев. Покупки исполняются дороже, продажи дешевле на указанный процент цены

## Три календаря при одной сумме сдвигов

D - натуральный логарифм отношения конечных капиталов первой и второй книги. Для каждой даты известен парный вклад от применения сдвига вместо исходной цены при той же комиссии. Сумма 27 наименьших или наибольших вкладов дает пределы для произвольных дат. Для отрезка сравниваются все последовательности длиной 27, включая последнюю. Равномерный вариант берет одну десятую сдвига в каждом месяце

| Комиссия / сдвиг, б.п. | Пара | 27 дат, минимум | 27 дат, максимум | 27 подряд, минимум | 27 подряд, максимум | Равномерно |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{grid}

Значения D указаны в накопленных логарифмических б.п. Знак определен при допуске 10⁻⁸ в исходном логарифме. Числа скрыты при опоре менее пяти месяцев у оценки или у восстанавливаемой разности. В таких ячейках показан знак D

{switches}

В R132 постоянный сдвиг 0,10% на всем том же горизонте сохранял лидерство H над M, при 1% на всем горизонте M выходил вперед. Эти постоянные ставки задают другие суммы ценовых отклонений за календарь. [Сводка R132](../../../../r132/acceptance/CHAPTER.md)

## Прямые расходы H и M в основном режиме

| Календарь | Книга | Комиссия, USD | Ценовая потеря, USD | Сдвиг на доллар оборота, % цены |
| --- | --- | ---: | ---: | ---: |
{expenses_table}

Каждая сумма в USD считается от собственного входящего капитала соответствующего пути. При номиналах покупок P и продаж S и сдвиге s ценовая потеря равна s(P + S), а комиссия начисляется на (1 + s)P + (1 - s)S. Эти номиналы пересчитываются под фиксированные доли после затрат{expense_note}

Сдвиг на доллар оборота равен сумме ценовых потерь, деленной на сумму покупок и продаж по отметкам на всем календаре. В концентрированном варианте ставка 0,10% умножается на долю оборота, пришедшегося на 27 выбранных дат. Эта доля может отличаться от доли месяцев 27/270. В равномерном варианте на каждый доллар оборота приходится 0,01% цены. Разность конечных капиталов дополнительно отражает последующий рост или падение капитала после каждого списания

## Границы

Это условный стресс на участке разработки США с декабря 1996 по июнь 2019, с заданными дробными долями и зачетом всей выручки в пределах сессии. Крайние календари определены ретроспективно для своих пар. Фактическое исполнение, календарь будущих издержек и годовой риск остаются UNKNOWN
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve() / "research/hq_reviews"))
    from r162 import feed
    from r162.results.sol_4.publish import report

    args.out.mkdir(parents=True, exist_ok=False)
    summary = {"status": "UNKNOWN", "result": {}}
    try:
        summary = report(feed.panel(args.data))
    except (FileNotFoundError, PermissionError):
        pass
    except ValueError:
        summary["status"] = "STOP"
    except RuntimeError as err:
        if not isinstance(err.__cause__, StopIteration):
            raise
        summary["status"] = "STOP"

    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (args.out / "section.md").write_text(section(summary), encoding="utf-8")
    return {"OK": 0, "UNKNOWN": 1, "STOP": 2}[summary["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
