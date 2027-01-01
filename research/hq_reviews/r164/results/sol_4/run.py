"""Публичная сводка Sol 4 по сигнальным пакетам R164"""

import argparse
import json
from pathlib import Path
import sys


def section(summary):
    status = summary["status"]
    if status != "OK":
        reason = {
            "STOP": "Нарушена согласованность входа или выполнимость по предельной цене",
            "UNKNOWN": "Для проверки нужен разрешенный вход по всему календарю",
        }[status]
        return f"# Предел цены второй покупки\n\n**{status}**. {reason}\n"

    from r164.results.sol_4 import demo

    result = summary["result"]
    principal = {book: result[book]["10"] for book in "HM"}
    lines = []
    for book, levels in result.items():
        for bp, counts in levels.items():
            cells = " | ".join(str(counts[key]) for key in
                               ("delayed", "pending", "cash", "direction", "issue", "total"))
            lines.append(f"| {book} | {bp} | {int(bp) + 1} | {cells} |")
    table = "\n".join(lines)
    h, m = principal["H"], principal["M"]
    sales = demo.plan().sales
    filled = demo.simulate(sales, True, 10)
    refused = demo.simulate(sales, True, 11)
    first_usd = f"{filled['first_paid']:.2f}".replace(".", ",")
    second_usd = f"{filled['second_paid']:.4f}".replace(".", ",")
    cash_usd = f"{refused['cash']:.2f}".replace(".", ",")

    return f"""# Предел цены второй покупки

При пределе 10 б.п. (0,10% цены) вторая покупка предусмотрена на {h['pending']} датах у H и на {m['pending']} у M. Если принудительно оплатить ее по 11 б.п. (0,11%), заданное направление долей нарушается на {h['direction']} и {m['direction']} датах соответственно. Нехваток кассы при этом {h['cash']} у H и {m['cash']} у M

## Почему наличия денег недостаточно

После подтверждения продаж первая покупка оплачивается из свободной кассы. Вторая подается после поступления всей чистой выручки и только при цене в пределах согласованной надбавки. Количества обеих частей заданы при планировании. Все суммы выражены в долях входящего счета. Если s - предельная надбавка в б.п., z - фактическая надбавка, D - оплата второй части с комиссией по отметке, а A - капитал при предельной цене, то фактический капитал B = A + (s - z)D/10 000. Комиссия от изменившейся суммы второй покупки уже учтена в списании (1 + z/10 000)D

Касса после второй покупки равна C - first + L - (1 + z/10 000)D, где C - исходная касса, first - дебет первой покупки, L - зачисленная чистая выручка. Акции остаются в заданных количествах и оцениваются по исходным отметкам. При z ≤ s капитал B не ниже планового A, поэтому целевая верхняя граница каждого выпуска сохраняется. При z = s + 1 B снижается на D/10 000, а номиналы акций остаются прежними. Касса может оставаться положительной при превышении заданных долей. При D = 0 надбавка не меняет ни капитал, ни оплату

## Диагностика принудительной оплаты

| Книга | Предел, б.п. цены | Проверка, б.п. цены | Отложено в FULL | Вторая покупка SPLIT | Нехватка кассы | Направление | Лимит 10% | Лимит 80% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{table}

Знаменатель каждого счетчика - 270 месячных переходов. Четыре правых столбца относятся только к датам со второй покупкой. События могут пересекаться. В столбце «Направление» сравниваются номиналы всех акций и B W, в двух последних - номинал крупнейшей позиции и общий номинал с 0,1 B и 0,8 B соответственно. Превышение считается при разности свыше 10⁻¹⁰ входящего капитала. В самом порядке подачи цена выше предела останавливает вторую покупку до списания денег

## Вымышленная демонстрация

В вымышленном портфеле «Клен», «Маяк» и «Север» торгуются дробными единицами. При 10 б.п. первая и вторая покупки оплачиваются на {first_usd} и {second_usd} USD соответственно, доли двух купленных бумаг достигают 10% каждая. Частичная продажа оставляет подтвержденный объем и выручку к расчету, обе покупки заблокированы. При задержке зачисления первая часть сохраняется, вторая ждет. При котировке 11 б.п. в кассу зачислено {cash_usd} USD. Ценовой фильтр останавливает вторую часть до оплаты. Отсутствие котировки дает UNKNOWN

~~~sh
"$PY" -I -B research/hq_reviews/r164/results/sol_4/demo.py
~~~

## Границы

Это диагностика известных дробных пакетов на прежних состояниях книг США с комиссией 10 б.п. на сторону. Условия оплаты и долей относятся к оценке по исходным отметкам. Фактические цены исполнения, срок расчетов и результат после остановки остаются UNKNOWN
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve() / "research/hq_reviews"))
    from r164 import feed
    from r164.results.sol_4.api import execution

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
