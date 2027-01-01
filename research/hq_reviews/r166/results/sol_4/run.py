"""Открытая сводка проверки R166"""

import argparse
import json
from pathlib import Path
import sys


def _line(*cells):
    return "| " + " | ".join(map(str, cells)) + " |"


def _triple(cell, keys):
    return " / ".join(str(cell[key]) for key in keys)


def section(report):
    if report["status"] != "OK":
        return f"# R166. Проверка заявок\n\n{report['status']} - срез остановок недоступен для расчета\n"

    result, checks = report["result"], report["comparison"]
    levels = {"0": "0", "10": "0,1", "100": "1", "500": "5", "1000": "10"}
    lines = [
        "# R166. Как переоценка влияет на допустимость заявки",
        "",
        "На прежних остановках R165 проверили только сделки по бумагам с известной ценой. "
        "Цены и количества замороженных позиций остались неизвестными. В знаменатель включены "
        "пустые пакеты и отказы. Успех требует допущенной покупки или продажи по известной бумаге. "
        "В пределах книги одному такому состоянию соответствует одна дата",
        "",
        "## Отказы при независимой переоценке на ±1%",
        "",
        "Заявка рассчитана под переоценку на 1%. При том же пакете отделяем отказы на исходных "
        "отметках от потери допуска при расширении диапазона. Надбавка к цене второй покупки "
        "равна 10 б.п. (0,1%), комиссия каждой стороны также равна 10 б.п. Диапазон замороженных "
        "оценок в этой таблице равен ±100 б.п. (±1%)",
        "",
        _line("Книга", "Режим", "Состояния", "Допуск", "Действия", "Покупки",
              "Отказ уже при 0%", "Потеря допуска при ±1%"),
        _line(*(["---"] * 8)),
    ]
    for book, modes in result.items():
        for mode, grid in modes.items():
            one = grid["100"]
            lines.append(_line(
                book, mode, one["n"], one["passed"], one["actions"], one["buys"],
                one["n"] - grid["0"]["passed"], one["lost"],
            ))

    increases = {
        book: result[book]["LIMIT"]["100"]["actions"] - result[book]["TARGET"]["100"]["actions"]
        for book in ("H", "B", "M")
    }
    conclusion = (
        "Совместная гипотеза по H и M подтверждена"
        if increases["H"] > 0 and increases["M"] > 0
        else "Совместная гипотеза по H и M не подтверждена"
    )
    h_limit = result["H"]["LIMIT"]
    m_limit = result["M"]["LIMIT"]
    lines += [
        "",
        "При переходе от TARGET к LIMIT число допустимых действий изменилось на "
        f'{increases["H"]} в H, {increases["B"]} в B и {increases["M"]} в M. '
        f"{conclusion}. LIMIT разрешает оставить замороженные бумаги в пределах обязательных "
        "лимитов. Такой допуск означает частичное управление с возможным отступлением от цели",
        "",
        "По LIMIT при ±1% в H отказы на исходных отметках составляют "
        f'{h_limit["0"]["n"] - h_limit["0"]["passed"]} из '
        f'{h_limit["100"]["n"] - h_limit["100"]["passed"]}, в M - '
        f'{m_limit["0"]["n"] - m_limit["0"]["passed"]} из '
        f'{m_limit["100"]["n"] - m_limit["100"]["passed"]}. Число отказов из-за расширения '
        f'диапазона составило {h_limit["100"]["lost"]} в H и {m_limit["100"]["lost"]} в M',
        "",
        "## Неизменная заявка и пересчет масштаба",
        "",
        "В каждой строке обоим пакетам задан один диапазон переоценки. Порядок чисел в тройках "
        "- допущенные пакеты, пакеты со сделкой, пакеты с покупкой. Порядок чисел в парах "
        "- получено при пересчете, потеряно при пересчете",
        "",
        _line("Книга", "Режим", "Сдвиг, %", "Фиксировано, допуск / сделка / покупка",
              "Пересчет, допуск / сделка / покупка", "Допуск, получен / потерян",
              "Сделка, получена / потеряна", "Сменились количества"),
        _line(*(["---"] * 8)),
    ]
    for book, modes in result.items():
        for mode, grid in modes.items():
            for bp, cell in grid.items():
                comp = checks[book][mode][bp]
                lines.append(_line(
                    book, mode, levels[bp], _triple(cell, ("passed", "actions", "buys")),
                    f'{comp["rebuilt_passed"]} / {cell["rebuilt"]} / {comp["rebuilt_buys"]}',
                    _triple(comp, ("pass_gained", "pass_dropped")),
                    _triple(cell, ("gained", "dropped")), comp["lots_changed"],
                ))

    gains = [result[book]["LIMIT"]["500"]["gained"] for book in ("H", "B", "M")]
    dropped = max(cell["dropped"] for modes in result.values() for grid in modes.values()
                  for cell in grid.values())
    lines += [
        "",
        f"При ±5% число вновь допущенных действий по LIMIT составило {gains[0]} в H, "
        f"{gains[1]} в B и {gains[2]} в M. Максимальное число потерянных действий "
        f"в одной книге, режиме и на одном уровне сдвига составило {dropped}",
        "",
        "Пересчет масштаба меняет целое количество только при пересечении границы округления. "
        "После этого меняются покупки, продажи, комиссия и распределение расходов по этапам. "
        "Перенос заявки на другую область оценок требует заново проверить деньги и веса, "
        "даже если округление сохранило прежние количества",
        "",
        "## Ошибка общего направления",
        "",
        "Во всех проверках исходный номинал каждой замороженной позиции меняется от нуля "
        "до ее верхней границы. Фиксированный пакет проверяем тремя способами. Точный допуск "
        "разрешает отдельный сдвиг каждой позиции. Проверка роста допускает пакет при общем +h. "
        "Проверка двух направлений требует допуска при +h и -h. Ложный допуск означает, что "
        "упрощенная проверка прошла, а точная отклонила пакет",
        "",
        _line("Книга", "Режим", "Сдвиг, %", "Точный допуск", "Допуск при росте",
              "Ложный при росте", "Допуск в обе стороны", "Ложный после двух проверок"),
        _line(*(["---"] * 8)),
    ]
    for book, modes in result.items():
        for mode, grid in modes.items():
            for bp, cell in grid.items():
                comp = checks[book][mode][bp]
                lines.append(_line(
                    book, mode, levels[bp], cell["passed"], comp["up_passed"],
                    comp["up_false"], comp["both_passed"], comp["both_false"],
                ))

    up_false = [checks[book]["LIMIT"]["1000"]["up_false"] for book in ("H", "B", "M")]
    both_false = max(cell["both_false"] for modes in checks.values() for grid in modes.values()
                     for cell in grid.values())
    lines += [
        "",
        "При проверке только роста на 10% число ложных допусков по LIMIT равно "
        f"{up_false[0]} в H, {up_false[1]} в B и {up_false[2]} в M. При проверке двух общих "
        f"направлений максимальное число ложных допусков в отдельной строке таблицы равно {both_false}",
        "",
        "При общем сдвиге r худший капитал для известного выпуска равен "
        "B₀ + min(r, 0) × U. Общий вес акций проверяем по "
        "K + [1 + (1 - 0,8) × r] × U ≤ 0,8 × B₀. Для замороженного выпуска j "
        "с пределом веса a худшее требование к a × B₀ равно "
        "cⱼ × [1 + (1 - a) × r] - min(a × r, 0) × (U - cⱼ). "
        "При независимых сдвигах тот же выпуск дорожает на h, а остальные дешевеют на h. "
        "Его числитель растет, а падение соседних оценок уменьшает знаменатель",
        "",
        "На вымышленном счете куплена одна известная акция на 0,02 начального капитала. "
        "После комиссии капитал по исходным отметкам равен 0,99998. Две замороженные позиции "
        "берем по их верхним номиналам 0,09905 и 0,08. При одинаковой исходной кассе 0,82095 "
        "и сдвиге +1% обеих позиций первая стоит 0,1000405 при лимите 0,10017705. "
        "При росте первой на 1% и падении второй на 1% первая стоит те же 0,1000405 "
        "при лимите 0,10001705. Проверка обоих общих направлений проходит на всем "
        "диапазоне исходных номиналов, однако смешанный сдвиг нарушает лимит",
        "",
        "Результат относится к условным границам стоимости в остановках разработки и "
        "к проверке конкретных целых пакетов. Отказ пакета оставляет открытым вопрос о других "
        "сделках. Возможность исполнить заявки, получить выручку и подтвердить стоимость "
        "замороженных бумаг на реальном счете остается неизвестной",
    ]
    return "\n".join(lines) + "\n"


def main(root, out, data):
    sys.path[:0] = [str(root / "research/hq_reviews"), str(Path(__file__).resolve().parent)]
    from r166 import feed
    from api import _measure

    out.mkdir(parents=True, exist_ok=False)
    try:
        rows = feed.panel(data)
    except (OSError, ValueError, StopIteration, KeyError):
        report = {"status": "STOP", "result": None, "comparison": None}
    else:
        if rows:
            result, comparison = _measure(rows)
            report = {"status": "OK", "result": result, "comparison": comparison}
        else:
            report = {"status": "UNKNOWN", "result": None, "comparison": None}
    (out / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(report), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    main(args.root.resolve(), args.out, args.data)
