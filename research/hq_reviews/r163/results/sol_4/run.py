"""Сводка Sol 4 по асимметрии продаж и покупок R163"""

import argparse
import json
from math import fsum
from pathlib import Path
import sys

TOY_C = (0.099865, 0.0)
TOY_EXIT = 0.85
TOY_W = (0.10, 0.10)
TOY_V = 20.02


def _toy_points(feed):
    return {
        price: feed.buy_only(TOY_C, TOY_EXIT, TOY_W, 10)
        if price == feed.BUY else feed.old.point(TOY_C, TOY_EXIT, TOY_W, 10, price)
        for price in feed.BOX
    }


def _toy_table(feed, points):
    cash = 1 - fsum(TOY_C) - TOY_EXIT
    lines = []
    for price, point in points.items():
        name = {feed.BASE: "BASE", feed.HOT: "HOT", feed.BUY: "BUY"}[price]
        direction = "покупка" if point["A"] * TOY_W[0] > TOY_C[0] else "продажа"
        need = TOY_V * max(0, point["payment"] - cash)
        pct = f"{50 * need:.4f}".replace(".", ",")
        status = "проходит" if feed.funded(need, 50) else "отказ"
        lines.append(f"| {name} | {direction} | {pct} | {status} |")
    return "\n".join(lines)


def section(summary):
    status = summary["status"]
    if status != "OK":
        reason = {
            "STOP": "Вход или платежный расчет противоречат контракту",
            "UNKNOWN": "Для проверки нужен разрешенный вход по всему календарю",
        }[status]
        return f"# Асимметрия цен и оплата до расчетов\n\n**{status}**. {reason}\n"

    from r163 import feed

    result = summary["result"]
    principal = summary["half_guarantee"]["10"]
    higher_h = result["10"]["H"]["0"]["higher"]
    higher_m = result["10"]["M"]["0"]["higher"]
    funding_words = {True: "есть", False: "нет"}
    failed = [book for book in "HM" if not principal[book]["BOX"]]
    if failed:
        half_statement = f"Половины капитала недостаточно для гарантии BOX у {' и '.join(failed)}"
    else:
        half_statement = "При размещении половины капитала оплата в BOX гарантирована для H и M"
    losses = sum(sum(books.values()) for books in summary["guarantee_losses"].values())
    grid_statement = (
        "Статусы оплаты в SYM и BOX совпали на всей заданной сетке"
        if losses == 0 else f"BOX снимает гарантию SYM в {losses} сочетаниях книги, комиссии, u и ρ"
    )

    counts, financing = [], []
    for fee, books in result.items():
        for book, cases in books.items():
            hs = " | ".join(str(cases[str(rho)]["higher"]) for rho in feed.GRID)
            extra_half = cases["0"]["extra"][feed.GRID.index(50)]
            counts.append(f"| {fee} | {book} | {hs} | {extra_half} |")
            passes = summary["half_guarantee"][fee][book]
            sym, box = (funding_words[passes[name]] for name in ("SYM", "BOX"))
            changes = summary["guarantee_losses"][fee][book]
            financing.append(f"| {fee} | {book} | {sym} | {box} | {changes} |")
    higher_table = "\n".join(counts)
    financing_table = "\n".join(financing)
    toy_points = _toy_points(feed)
    toy = _toy_table(feed, toy_points)
    hot, buy = toy_points[feed.HOT], toy_points[feed.BUY]
    toy_payment = f"{100 * (buy['payment'] - hot['payment']):+.4f}".replace(".", ",")
    toy_proceeds = f"{100 * (buy['proceeds'] - hot['proceeds']):+.4f}".replace(".", ",")
    return f"""# Асимметрия цен и оплата до расчетов

При комиссии 10 б.п. (0,10%) и нулевом зачете выручки асимметричная цена BUY повышает локальную потребность сверх обеих цен SYM на {higher_h} из 270 дат у H и на {higher_m} у M. {half_statement}. {grid_statement}

## Почему лучшие цены продаж могут ухудшить кассу

Пусть Q - дебет покупок с комиссией, L - выручка после комиссии, C - исходная касса книги, ρ - немедленно доступная доля выручки. Знаковая потребность равна d = Q - C - ρL, а для оплаты важна ее положительная часть. При заданных конечных долях более выгодная продажа сохраняет больший капитал A после сделки. Это может увеличить номинал покупок даже при одинаковом удорожании цены покупок. Одновременно меняется выручка, доступная в размере ρL

Левая часть уравнения A + затраты(A) = 1 строго возрастает по A. На каждом участке с неизменными сторонами заявок его наклон не меньше 1 - Wb, где b - наибольшая доля расходов на единицу продажи. В принятом диапазоне эта нижняя граница положительна, в точках смены стороны уравнение непрерывно. Поэтому ухудшение цены, увеличивающее затраты при фиксированном A, уменьшает или сохраняет выбранный A

Для практической проверки сначала ставим все цены покупок на верхнюю границу ухудшения. При фиксированных ценах продаж это уменьшает или сохраняет A. Объем продаж тогда растет или сохраняется, поэтому из d = (1 - ρ)L - A(1 - W) следует, что потребность растет или сохраняется. Затем меняем цены продаж. При фиксированных ценах покупок Q выпукла по A как сумма положительных частей разностей целевых и прежних позиций. Выражение d = (1 - ρ)(Q - C) - ρA(1 - W) тоже выпукло. Допустимые A лежат между случаями HOT и BUY, поэтому достаточно проверить обе вершины и BASE для обычного месяца. Смена стороны отдельной заявки меняет наклон кусочно-линейной зависимости и сохраняет выпуклость

## Локальная потребность и гарантия

| Комиссия, б.п. | Книга | Выше при ρ=0% | При 25% | При 50% | При 75% | При 100% | Дополнительные отказы при u=50%, ρ=0% |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
{higher_table}

Первые пять счетчиков сравнивают положительные части d в долях входящей книги. В правой колонке требуется, чтобы на обычном входящем V обе цены SYM проходили оплату, а BUY давала отказ. Полная сетка u приведена в сводке. При ρ=100% баланс дает d = -A(1 - W), поэтому потребность во временном использовании остатка владельца равна нулю

| Комиссия, б.п. | Книга | Гарантия SYM при u=50%, ρ=0% | Гарантия BOX при u=50%, ρ=0% | Узлов сетки, где BOX снимает гарантию SYM |
| ---: | --- | --- | --- | ---: |
{financing_table}

Критерий оплаты uV[d]₊ ≤ 1 - u проверяется с допуском в долях начального капитала владельца. Худшая потребность на одной дате достигается при исходных предшествующих ценах, которые сохраняют наибольшее V. При гарантии SYM любой дополнительный локальный отказ дает контрпример для BOX на календаре с одной дорогой датой. Локальные счетчики используют обычный вход отдельно для каждой даты. На одном календаре допускается до 27 дорогих месяцев, ранние сдвиги меняют V следующих пакетов. При последовательной проверке на одном пути возможен максимум один фактический отказ, поскольку счет останавливается до неоплаченной сделки

## Вымышленная корзина

Две целевые доли по 10%, до сделки первая бумага занимает 9,9865% входящей книги, вторая отсутствует, обязательный выход составляет 85%. Искусственный входящий масштаб V равен 20,02. Комиссия 0,10%, максимальное ухудшение цены 0,10%, u=50%, ρ=0%

| Цена | Сторона сделки по первой бумаге | Нужно, % начального капитала владельца | Оплата |
| --- | --- | ---: | --- |
{toy}

На этой вымышленной корзине при переходе от HOT к BUY поправка к дебету составляет {toy_payment} п.п., к чистой выручке - {toy_proceeds} п.п. входящего капитала книги. Для поправки к знаковой потребности из изменения дебета вычитается ρ, умноженная на изменение выручки

Независимая сверка перебирает 243 сочетания цен для покупок, продаж и обязательного выхода. На этой сетке при всех пяти долях зачета максимум положительной потребности совпадает с максимумом трех вершин. Ценовой сдвиг считается от отметки, комиссия - от фактического номинала сделки, а требование к остаточным деньгам в таблице - от начального капитала владельца

## Границы

Это проверка оплаты прежних дробных пакетов США на 270 переходах разработки при обычном сроке поступления выручки. Фактический срок зачисления, возможность исполнения в стакане и результат после отказа остаются UNKNOWN
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve() / "research/hq_reviews"))
    from r163 import feed
    from r163.results.sol_4.api import _analysis

    args.out.mkdir(parents=True, exist_ok=False)
    summary = {"status": "UNKNOWN", "result": {}}
    try:
        rows = feed.panel(args.data)
        result, half, changes = _analysis(rows)
        summary = {
            "status": "OK",
            "result": result,
            "half_guarantee": half,
            "guarantee_losses": changes,
        }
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
