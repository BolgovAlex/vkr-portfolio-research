"""Материал о статическом ценовом условии выхода и искусственной проверке учета"""

from decimal import Decimal
from fractions import Fraction
from html import escape


def display(value, places=2):
    ratio = Fraction(value)
    decimal = Decimal(ratio.numerator) / Decimal(ratio.denominator)
    return f"{decimal:,.{places}f}".replace(",", " ").replace(".", ",")


def usd(micro, places=2):
    return display(Fraction(micro) / 1_000_000, places)


def crossing_episodes(exits):
    return sorted(exits["summary"]["date_changes"], key=lambda row: Fraction(row["baseline_outcome_preserved_up_to_pct"]))


def exit_figure(exits):
    episodes = crossing_episodes(exits)

    def label(at, y, text, css, anchor="start"):
        return f'<text class="{css}" x="{at:.2f}" y="{y}" text-anchor="{anchor}">{escape(text)}</text>'

    def x(pct):
        return 279 + 602 * float(pct)

    parts = ['''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 420" role="img" aria-labelledby="title desc">
<title id="title">Когда ухудшение цены переносит выход</title>
<desc id="desc">Три условные продажи переносятся с апреля на май после трех точных порогов</desc>
<style>
text { font-family: system-ui, Arial, sans-serif; fill: #18303a; }
.title { font-size: 30px; font-weight: 720; }
.sub { font-size: 17px; }
.label { font-size: 17px; font-weight: 620; }
.tick { font-size: 15px; fill: #435d69; }
.rule { stroke: #ccd7db; }
</style>
<rect width="960" height="420" fill="#ffffff"/>''',
        label(39, 54, "Когда ухудшение цены переносит условный выход", "title"),
        label(39, 88, "Положительный остаток на сигнале и исходный лимит продажи", "sub"),
        '<rect x="39" y="115" width="15" height="11" rx="3" fill="#137d73"/>',
        label(63, 126, "Первая допустимая цена 01.04", "tick"),
        '<rect x="356" y="115" width="15" height="11" rx="3" fill="#a6511f"/>',
        label(380, 126, "Первая допустимая цена 01.05", "tick")]
    for tick in (Fraction(0), Fraction(1, 4), Fraction(1, 2), Fraction(3, 4), Fraction(1)):
        position = x(tick)
        parts.append(f'<line class="rule" x1="{position:.2f}" y1="170" x2="{position:.2f}" y2="330"/>')
        parts.append(label(position, 351, display(tick) + "%", "tick", "middle"))
    for y, row in zip((192, 248, 304), episodes):
        limit = Fraction(row["baseline_outcome_preserved_up_to_pct"])
        position = x(limit)
        parts.append(label(39, y + 6, row["security_id"], "label"))
        parts.append(f'<line x1="{x(0):.2f}" y1="{y}" x2="{position:.2f}" y2="{y}" stroke="#137d73" stroke-width="8"/>')
        parts.append(f'<line x1="{position:.2f}" y1="{y}" x2="{x(1):.2f}" y2="{y}" stroke="#a6511f" stroke-width="8"/>')
        parts.append(f'<circle cx="{position:.2f}" cy="{y}" r="6" fill="#137d73" stroke="#ffffff" stroke-width="1.5"/>')
        parts.append(label(position - 4, y - 13, display(limit, 5) + "%", "label", "end"))
    parts.extend([label(x(1), 375, "Ухудшение относительно исходной цены закрытия", "tick", "end"),
                  label(39, 402, "На точной границе лимита проходит апрельская цена", "tick"), "</svg>"])
    return "\n".join(parts) + "\n"


def chapter(coverage, exits, exercise):
    scope = coverage["summary"]
    exit_scope = exits["summary"]
    pfe, = exit_scope["pfe"]
    changes = crossing_episodes(exits)
    limits = "\n".join(
        f'| {row["security_id"]} | {display(row["baseline_outcome_preserved_up_to_pct"], 5)}% | '
        f'{row["base_first_date"]} | {row["one_pct_first_date"]} | {row["base_first_open"]} → {row["one_pct_first_open"]} |'
        for row in changes
    )
    granted = [row for row in exercise["rows"]["synthetic_events.csv"] if row["case"] == "BOTH_HELD"]
    synthetic = "\n".join(
        f'| {row["date"]} | {display(Fraction(row["used_close_cents"], 100))} | {usd(row["earned_micro"])} | {row["scheduled"]} |'
        for row in granted
    )
    sale, _, payout, release = exercise["rows"]["synthetic_settlement.csv"]
    return f"""## Как цена определяет срок обязательного выхода

Статическая сетка США содержит {scope['sessions']} сессии, {display(scope['close_keys'], 0)} ключей закрытия и {scope['execution_keys']} ключей первой сессии окна. Допущены {display(scope['known'], 0)} закрытий. Из {scope['missing']} пропусков {scope['active_missing']} относятся к активным выпускам и {scope['old_missing']} к прежним. Пропущенная цена исполнения важна при поданной заявке, дневное закрытие в середине окна важно для акции с сохраненным остатком. По одному календарному составу факт такого остатка не устанавливается. Для денежного счета без позиций и заявок эти зависимости отсутствуют

При отметке M целочисленный лимит продажи равен 95% M с округлением вверх. Пусть P - цена следующего назначенного закрытия. При неблагоприятной доле s от P цена равна P(1 - s). Сохранение ценового условия равносильно s ≤ 1 - L/P, где L - исходный лимит. Равенство допустимо, промежуточную цену в стрессе считаем без округления. Проверяются только первые сессии окон пребывания вне активного состава. Возврат выпуска в состав завершает эпизод обязательного выхода

Во всех {exit_scope['episodes']} эпизодах выбытия при ухудшении до 1% находится первая допустимая цена. В трех из них она переносится с 01.04 на 01.05 строго после соответствующего порога. Например, у CUSIP.94106L109 апрельское закрытие 8 843 цента при лимите 8 794. Запас равен 49 центам, или 49/8843 от исходной цены. Ухудшение на 0,56% снижает цену до 8 793,4792 цента и откладывает ценовой проход до мая

| Выпуск | Последний допустимый сдвиг на первой дате | Первая дата при 0% | Первая дата при 1% | Первое открытие расчетных денег |
| --- | ---: | --- | --- | --- |
{limits}

[Рисунок по трем порогам](figure.svg)

В пределах 1% ни один такой перенос не создает новой зависимости от неизвестной цены. Для CUSIP.717081103 при наличии старой позиции самая ранняя допустимая продажа - {pfe['base_first_date']}. Лишь строго выше {pfe['unknown_dependency_threshold_pct']}% (приблизительно {display(pfe['unknown_dependency_threshold_pct'], 6)}%) все предыдущие известные условия продажи могут не пройти. Тогда первая необходимая неизвестная цена относится к переоценке {pfe['first_potential_unknown_date']}, раньше пропущенной отметки 30.11 и исполнения 01.12. Эта граница выведена из известных лимитов вне стресс-диапазона. Условие относится к гипотетически сохранившейся позиции

## Что проверяет совместное событие на вымышленных ценах

При десяти акциях до события одновременно требуются допустимая отметка и подтвержденное право. Поправка только цены оставляет блокировку прав. Поправка только права оставляет неизвестной обязательную переоценку. При обеих поправках количество сохраняется, право начисляется и увеличивает стоимость, а касса остается прежней. При нулевом количестве исходные строки сохранены, денежных и ценовых зависимостей по выпуску нет

| Дата события | Цена одной акции, USD | Начисление на 10 акций, USD | Плановая выплата |
| --- | ---: | ---: | --- |
{synthetic}

Отдельная вымышленная продажа {sale['date']} оставляет {usd(sale['pending_after_micro'], 6)} USD чистой выручки в очереди. Выплата {payout['date']} увеличивает кассу на {usd(payout['paid_micro'])} USD, сохраняя выручку в очереди до открытия {release['date']}. Последняя декабрьская выплата в таблице выходит за границу года. Расчетные даты определяют момент модельной доступности денег при условии продажи. Объем реального исполнения, глубина стакана и фактическое банковское зачисление остаются неизвестными
"""
