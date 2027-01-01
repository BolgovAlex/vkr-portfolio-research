"""Выпуск статусов оплаты по панели R163"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import MODES, evaluate, feed


def _values(flags):
    allowed = [f"{u}%" for u, ok in zip(feed.GRID, flags, strict=True) if ok]
    return ", ".join(allowed)


def section(payload):
    heading = "# R163. Покупки до поступления выручки"
    if payload["status"] == "STOP":
        return heading + (
            "\n\nSTOP - проверка полного календаря или денежного баланса не пройдена\n\n"
            "Статусы финансирования и сравнение просадок UNKNOWN\n"
        )

    result = payload["result"]
    main = result["10"]
    half = feed.GRID.index(50)
    refusals = {
        b: [name for name in MODES if not main[b]["0"][name][half]]
        for b in "HM"
    }
    lines = [
        heading,
        "",
        "У каждого владельца 100 000 USD на старте и свой счет. Доля u идет в прежний "
        "портфель с фиксированными дробными долями, остаток хранится в деньгах. "
        "Проверка охватывает 270 месячных переходов США, включая денежные. "
        "Основная комиссия 10 б.п. на сторону, дополнительная 3 б.п. "
        "Общий календарь выбран в R162 по минимуму исходного отношения H/M, "
        "с ухудшением цен на 0,10% не более чем в 27 месяцах",
        "",
    ]
    if any(refusals.values()):
        lines.append(
            "При вложении половины капитала и нулевом немедленном зачете хотя бы "
            "один из этих допустимых календарей приводит к отказу у H или M. "
            "Такого остатка денег недостаточно для гарантии оплаты обеих книг "
            "на всех календарях BOX"
        )
    else:
        lines.append(
            "При вложении половины капитала и нулевом немедленном зачете обе книги "
            "H и M оплатили все пакеты на двух проверенных календарях. Для гарантии "
            "по BOX нужна проверка всего класса цен и календарей"
        )
    lines.extend(["", "| Книга, комиссия 10 б.п. | Исходный путь | Общий путь |",
                  "| --- | --- | --- |"])
    for book in "HM":
        fields = ["STOP" if name in refusals[book] else "Оплачен" for name in MODES]
        lines.append(f"| {book}, u = 50%, зачет 0% | " + " | ".join(fields) + " |")
    lines.extend([
        "",
        "## Какие доли прошли без немедленного зачета",
        "",
        "| Комиссия, б.п. | Книга | Исходный путь | Общий путь |",
        "| ---: | --- | --- | --- |",
    ])
    for fee, books in result.items():
        for book, levels in books.items():
            lines.append(f"| {fee} | {book} | {_values(levels['0']['base'])} "
                         f"| {_values(levels['0']['low'])} |")
    lines.extend([
        "",
        "Полная сетка вложения и зачета 0%, 25%, 50%, 75%, 100% приведена в "
        "summary.json. Статус STOP в сравнении H/M означает, что хотя бы одна "
        "книга остановилась до сделки и сравнить полные пути нельзя",
        "",
        "## Как проходят деньги",
        "",
        "До покупки доступны деньги вложенной книги и доля ρ чистой выручки. "
        "Временное изъятие из отдельного остатка равно положительной части "
        "оплаты за вычетом этих двух источников. Если Q, C и L заданы в долях "
        "входящей стоимости вложенной книги, сумма в USD равна ее стоимости, "
        "умноженной на [Q − C − ρL]₊. При недостатке счет останавливается до сделки "
        "и до использования доходности месяца",
        "",
        "После оплаты в капитале остаются акции, доступные деньги и требование "
        "на незачтенную выручку. При ее поступлении требование погашается, "
        "временно использованные деньги возвращаются, остаток выручки идет в кассу "
        "вложенной книги. Возврат полностью завершен до следующего сигнала, "
        "в том числе на последнем переходе",
        "",
        "## Стоимость владельца и просадка",
        "",
        "На каждом оплаченном переходе стоимость владельца в единицах начального "
        "капитала сверена с 1 − u + uV, где V - стоимость вложенной части "
        "на единицу ее начального капитала. При вложении доли u падение от пика "
        "вложенной книги p до отметки v равно u(p − v)/(1 − u + up) для владельца. "
        "Пик включает начальную оценку, а наибольшее падение находится по всем отметкам",
        "",
    ])
    counts = payload["counts"]
    lines.append(
        f"Из {counts['paid'] + counts['stopped']} проверок по сетке "
        f"{counts['paid']} закончились оплатой всего пути. Из "
        f"{counts['paid_below_full']} оплаченных проверок при u < 100% "
        f"в {counts['reduced_drawdown']} просадка владельца была строго ниже "
        "просадки вложенной книги. Это счетчики сочетаний книги, тарифа, зачета, "
        "доли и пути"
    )
    risk = payload["drawdown_5pp"]["10"]["0"]
    labels = {"PASS": "допуск соблюден", "FAIL": "допуск превышен", "STOP": "STOP"}
    lines.extend([
        "",
        "При комиссии 10 б.п., вложении 50% и зачете 0% проверка того, что "
        "просадка H превышает просадку M максимум на 5 п.п., дала "
        f"для исходного пути - {labels[risk['base'][half]]}, "
        f"для общего пути - {labels[risk['low'][half]]}",
    ])
    quarter = feed.GRID.index(25)
    if all(risk[name][quarter] == "PASS" for name in MODES):
        lines.extend([
            "",
            "При вложении 25% с тем же тарифом и зачетом обе книги завершили 270 "
            "переходов на обоих путях. На каждом из этих путей соблюден допуск 5 п.п.",
        ])
    lines.extend([
        "",
        "В искусственном примере после покупки из отдельного остатка использовано "
        "40 000 USD, а незачтенная выручка 60 000 USD учтена одним требованием. "
        "После погашения 40 000 USD возвращены, 20 000 USD остались во вложенной книге. "
        "Сохраненное состояние дает следующий пакет с точным касанием и альтернативу "
        "с отказом. [Исполняемый пример](../demo.py)",
        "",
        "Вывод относится к модели обычного срока зачисления и месячным отметкам "
        "на двух путях разработки. Фактическое зачисление, исполнение целых "
        "лотов и годовой VaR остаются UNKNOWN",
    ])
    return "\n".join(lines) + "\n"


def calculate(data):
    try:
        rows = feed.panel(Path(data))
        result, risk, counts = evaluate(rows)
    except (ArithmeticError, KeyError, OSError, StopIteration, TypeError, ValueError):
        return {"result": None, "status": "STOP", "reason": "Проверка входа или баланса"}
    return {
        "result": result,
        "status": "OK",
        "months": len(rows),
        "grid": list(feed.GRID),
        "drawdown_5pp": risk,
        "counts": counts,
    }


def main(root, out, data):
    if Path(root).resolve() != Path(__file__).resolve().parents[5]:
        raise SystemExit("STOP - корень копии не совпадает с путем программы")
    output = Path(out)
    output.mkdir(parents=True, exist_ok=False)
    payload = calculate(data)
    (output / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (output / "section.md").write_text(section(payload), encoding="utf-8")
    return 2 if payload["status"] == "STOP" else 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
