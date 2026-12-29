"""Фрагмент главы на подготовленных дневных поправках"""

from decimal import Decimal


def usd(value):
    return "UNKNOWN" if value is None else format(Decimal(value) / 1_000_000, ",.6f").translate(
        str.maketrans({",": " ", ".": ","}))


def chapter(facts, issues):
    lines = [
        "## Какая часть поправки к цене исполнения уменьшает кассу", "",
        "На сохраненных записях США можно отделить дополнительную оплату покупок от снижения "
        "чистой выручки по продажам. На каждой дате считаем накопленную поправку к покупкам B, "
        "поправку к уже рассчитанным продажам G и остаток поправки к продажам к расчету P. "
        "Неблагоприятная добавка к записанной цене округляется вверх до целого цента. "
        "Для количества q и добавки d в USD расход равен |q|d(1 + 0,0003 × sign(q)). "
        "Поправка по покупке включает рост комиссии, поправка по продаже учитывает ее уменьшение", "",
        "Уменьшение кассы равно B + G, уменьшение NAV равно B + G + P. "
        "При закрытии с первым подтвержденным нулевым остатком поправка переходит из P в G. "
        "Эта переклассификация сдвигает поправку к кассе на ту же сумму, сохраняя поправку к NAV. "
        "Погашение продажи переносит уже учтенную выручку в кассу. Дивидендные права "
        "сохраняют архивную стоимость", "",
    ]
    if facts["cash_day_rows"]:
        lines.extend((
            f"Переход сверился по {facts['traced_sales']} партиям с записанными продажами. "
            f"Еще {facts['packets_without_recorded_sales']} партий проходят без записанной продажи. "
            f"Вычитание всей поправки из кассы преждевременно на {facts['premature_book_days']} датах книг, "
            f"или в {facts['premature_day_rate_rows']} строках с учетом ставок. "
            f"Из них {facts['premature_before_obstacle_rows']} "
            f"на {facts['premature_before_obstacle_book_days']} датах книг предшествуют первому препятствию", "",
        ))
    a, b = facts["peaks"]["all"], facts["peaks"]["before_obstacle"]
    coverage = facts.get("comparison_coverage")
    partial_days = coverage and coverage["daily_status"] == "UNKNOWN"
    all_scope = "Среди подтвержденных строк механической сетки" if partial_days else "На всей механической сетке"
    early_scope = ("Среди подтвержденных строк до первой остановки своей книги"
                   if partial_days else "До первой остановки своей книги")
    for row, end, label in ((a, facts["peaks"]["all_clearance_close"], all_scope),
                            (b, facts["peaks"]["before_clearance_close"], early_scope)):
        if row is None:
            continue
        lines.extend((
            f"{label} максимум ошибки равен {usd(row['pending_loss_micro'])} USD. "
            f"Это книга {row['model']} на {row['date']} при {row['bp']} б.п. "
            f"Поправка к кассе тогда составляет {usd(row['cash_loss_micro'])} USD, "
            f"к NAV {usd(row['nav_loss_micro'])} USD. На закрытии {end['date']} сумма "
            f"{usd(end['day_transfer_to_cash_micro'])} USD переходит в поправку к кассе. "
            f"Поправка к NAV на этом закрытии составляет {usd(end['nav_loss_micro'])} USD", "",
        ))
    if coverage is not None:
        lines.extend((
            f"Статус UNKNOWN сохраняется для {coverage['unknown_day_rate_rows']} дневных строк "
            f"и {coverage['unknown_signal_rate_rows']} строк сигналов со ставкой. "
            "Числа относятся к строкам с установленной поправкой или подтвержденным сравнением", "",
        ))
    if facts["signal_rows"]:
        lines.extend((
            "### Две ошибки на сигнале", "",
            "Запас равен кассе сигнала за вычетом поправки по прежним покупкам, недополученной "
            "погашенной выручки и полного лимитного резерва. Когда исключаем поправку к продажам, "
            "добавляем к запасу недополученную погашенную выручку. Когда разрешаем тратить открытые "
            "дивидендные права, добавляем отдельно их стоимость. Нулевой запас достаточен", "",
            "| Ошибка | Дефицит ошибочно исчезает | На первом препятствии | После первого препятствия | "
            "Первая граница отодвигается, книг со ставкой |",
            "| --- | ---: | ---: | ---: | ---: |",
        ))
        for name, description in (("ignore_sales", "Игнорировать недополученную выручку"),
                                  ("spend_rights", "Включать открытые права в кассу")):
            r = facts["false_pass"][name]
            lines.append(f"| {description} | {r['total']} | {r['at']} | {r['after']} | {r['delayed_first_obstacles']} |")
        lines.extend((
            "",
            f"Обе ошибки скрывают один и тот же дефицит в {facts['both_errors_false_pass']} строках. "
            "Перенос границы в таблице относится к умышленно ошибочной проверке на тех же записях. "
            "Цена и лимиты в этом сравнении сохраняют свои первоначальные статусы", "",
        ))
    for name, label in (("both_errors", "Обе ошибки скрывают дефицит"),
                        ("ignore_sales_only", "Дефицит скрывает только игнорирование продаж"),
                        ("spend_rights_only", "Дефицит скрывает только расходование прав")):
        r = facts["signal_witnesses"][name]
        if r is None:
            continue
        lines.extend((
            f"- {label}. Книга {r['model']}, сигнал {r['signal']}, {r['bp']} б.п. "
            f"Запас {usd(r['slack_micro'])} USD, без поправки к продажам "
            f"{usd(r['ignore_sales_micro'])} USD, с включением прав {usd(r['spend_rights_micro'])} USD. "
            f"Недополученная прежняя выручка {usd(r['prior_cleared_loss_micro'])} USD, "
            f"открытые права {usd(r['rights_micro'])} USD",
        ))
    if facts["submitted_orders"]:
        lines.extend(("", f"У {facts['unknown_execution_orders']} из {facts['submitted_orders']} подач "
                      "количество и цена исполнения остаются UNKNOWN. "
                      "Лимитный резерв включает все покупки исходных пакетов"))
    lines.extend((
        "",
        "Результат относится к архивным количествам трех самостоятельных годовых стартов. "
        "Строки с даты первого FAIL или UNKNOWN описывают механическую поправку к старым данным. "
        "Дата переноса определяется по наблюдаемому закрытию, внутридневный срок, фактическое "
        "зачисление, расходуемость кассы и результаты измененной стратегии остаются UNKNOWN", "",
        "[Дневное разложение](cash_days.csv)", "",
        "[Запасы и статусы по сигналам](signals.csv)", "",
    ))
    if facts["book_rate_rows"]:
        lines.extend(("[Таблица максимумов и ранних препятствий](by_rate.csv)", "",
                      "[Первое подтвержденное закрытие по каждой партии](settlements.csv)", ""))
    if issues:
        lines.extend(("### Открытые проверки", "",
                      *(f"- {i['status']} - {i['reason']}" for i in issues), ""))
    return "\n".join(lines)
