"""Публичные счетчики Sol 4 и демонстрация отказа R165"""

import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys


def _toy_step(feed):
    value = 10_000
    marks = (feed.Q("332.96") / value, feed.Q(100, value))
    m = (0, 94)
    provisional = feed.account(m, marks, (feed.ISSUE, feed.ZERO))
    candidate = feed.order(provisional, (3, 0))
    weight = feed.amount(marks, (3, 0)) / candidate["B"]
    r = feed.account(m, marks, (weight, feed.ZERO))
    return value, r, feed.descend(r)


def _decimal(value, digits):
    return f"{Decimal(value.numerator) / Decimal(value.denominator):.{digits}f}".replace(".", ",")


def _toy_section(feed):
    from r165.results.sol_4.api import _bounds, _second_order

    value, r, p = _toy_step(feed)
    credit = (1 - feed.F) * p["sold"]
    states = []
    for label, full, settled, quote in (
        ("Касание 10 б.п.", True, True, 10),
        ("Котировка 11 б.п.", True, True, 11),
        ("Цена неизвестна", True, True, None),
        ("Подтверждена продажа 93 акций из 94", False, False, 10),
        ("Расчет задержан", True, False, 10),
    ):
        decision = _second_order(
            r, p, sales_complete=full, credit_received=credit if settled else feed.ZERO,
            quote_bp=quote,
        )
        before = (p["before"] if full else r["cash"]) + (credit if settled else 0)
        after = before - decision["debit"]
        states.append(
            f"| {label} | {sum(decision['quantity'])} | {_decimal(value * decision['debit'], 6)} | "
            f"{_decimal(value * after, 6)} | {decision['status']} |"
        )
    table = "\n".join(states)
    limits = _bounds(r, p)
    cash = _decimal(limits["cash"], 3)
    issue = _decimal(limits["issue"], 3)
    stocks = _decimal(limits["stocks"], 3)
    return f"""Вымышленный счет на 10 000 USD содержит 94 акции «Север» по 100 USD. Входящая касса 600 USD. Цель STEP - продать «Север» и купить три акции «Клен» по отметке 332,96 USD. Одну акцию покупают из кассы, две после зачисления продажи. Целевая доля «Клена» выбрана для точного касания при 10 б.п.

Предел по кассе около {cash} б.п., по лимиту выпуска около {issue} б.п., по доле всех акций около {stocks} б.п. Предел по целевой доле равен ровно 10 б.п. При 11 б.п. касса покрывает дебет, а полная оплата привела бы к превышению целевой доли «Клена»

| Событие | Акций во второй покупке | Списание второй, USD | Касса после решения, USD | Статус |
| --- | ---: | ---: | ---: | --- |
{table}

При частичной продаже первая покупка тоже заблокирована. Непроданная акция остается в портфеле, выручка по подтвержденной части остается к расчету. При задержке расчета первая акция уже куплена, вторая заявка еще не подается"""


def section(summary):
    status = summary["status"]
    if status != "OK":
        reason = {
            "STOP": "Нарушена согласованность входа или допуск исходного STEP",
            "UNKNOWN": "Для проверки нужен разрешенный вход",
        }[status]
        return f"# Предел цены второй целой покупки\n\n**{status}**. {reason}\n"

    from r165 import feed

    result = summary["result"]
    lines = []
    for book, states in result.items():
        for label, sizes in states.items():
            for size, counts in sizes.items():
                cells = " | ".join(str(counts[key]) for key in
                                   ("n", "pending", "cash", "direction", "issue", "stocks", "within25"))
                lines.append(f"| {book} | {label} | {size} | {cells} |")
    table = "\n".join(lines)
    h, m = (result[k]["FULL"]["V"] for k in "HM")
    covered = h["pending"] + m["pending"]
    if covered:
        intro = (
            f"В полных состояниях при исходном размере счета надбавка 11 б.п. нарушила бы целевую "
            f"долю у H в {h['direction']} из {h['pending']} пакетов со второй покупкой, у M - "
            f"в {m['direction']} из {m['pending']}. Все расчетные условия при 25 б.п. проходят "
            f"{h['within25']} из {h['pending']} у H и {m['within25']} из {m['pending']} у M"
        )
    else:
        intro = "В полных состояниях H и M с исходным размером счета остаток второй покупки отсутствует"

    return f"""# Предел цены второй целой покупки

{intro}

## Точная граница для фиксированной заявки

Пусть B₁₀ и C₁₀ - капитал по отметкам и касса после полного STEP при плановой надбавке 10 б.п. Обе величины выражены в долях входящей стоимости. Если P₂ - номинал целых акций второй покупки по отметке, то каждый дополнительный б.п. цены уменьшает кассу и капитал на k = P₂(1 + F)/10 000. Комиссия F начисляется на сумму с надбавкой, количества и отметки сохраняются

При k > 0 четыре потолка надбавки в б.п. имеют вид

- Касса - 10 + C₁₀/k
- Направление - 10 + (B₁₀ - max(qᵢpᵢ/wᵢ))/k, максимум по положительным целевым весам
- Выпуск - 10 + (B₁₀ - 10 max(qᵢpᵢ))/k
- Акции - 10 + (B₁₀ - Σqᵢpᵢ/0,8)/k

Здесь pᵢ - отметка акции в долях входящей стоимости, qᵢ - итоговое целое число акций, wᵢ - целевая доля. При нулевой цели итоговая позиция нулевая. Финансовая граница - минимум четырех значений. Касание допустимо точно, без допуска округления. Для сетки целых б.п. берем целую часть минимума. Пустая вторая покупка не имеет ценового предела

Согласованный предел подачи равен 10 б.п. даже при большем расчетном запасе. Касса проверяет возможность списания, доли - допустимую стоимость позиций после списания. Если дополнительная комиссия и цена уменьшают капитал, неизменная позиция может превысить долю при положительной кассе

## Условное полное исполнение выше предела

| Книга | Статус | Размер счета | Строк | С остатком STEP | Касса, 11 б.п. | Направление, 11 б.п. | Выпуск, 11 б.п. | Акции, 11 б.п. | Все условия при 25 б.п. |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{table}

Учитываются только строки FULL и PARTIAL, без сопоставления позиций между сигналами. Нарушения могут пересекаться. Последний столбец проверяет финансовые условия контрфактически. Вторую покупку по 25 б.п. запрещает согласованный ценовой предел

В дробном R164 надбавка всего на 1 б.п. сверх предела нарушила направление во всех пробах с остатком у H и M. Целое округление может оставить запас, если целочисленная позиция ниже расчетной цели. R164 покрывает 270 переходов каждой из четырех книг, R165 - 106 сигналов каждой из трех книг до отбора известных цен. Частоты двух опытов относятся к выборкам с разным покрытием

## Вымышленный счет

{_toy_section(feed)}

## Границы

Это расчет до текущего исхода на условных сигнальных ценах. Результат относится к заданным целым количествам и полному зачислению чистой выручки. Реальные цены подачи, сроки расчетов и исполнение остаются UNKNOWN
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve() / "research/hq_reviews"))
    from r165 import feed
    from r165.results.sol_4.api import execution

    args.out.mkdir(parents=True, exist_ok=False)
    summary = {"status": "UNKNOWN", "result": {}}
    try:
        summary = {"status": "OK", "result": execution(feed.panel(args.data))}
    except (FileNotFoundError, PermissionError):
        pass
    except ValueError:
        summary["status"] = "STOP"
    except RuntimeError as err:
        if not isinstance(err.__cause__, StopIteration):
            raise
        summary["status"] = "STOP"

    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (args.out / "section.md").write_text(section(summary), encoding="utf-8")
    return {"OK": 0, "UNKNOWN": 1, "STOP": 2}[summary["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
