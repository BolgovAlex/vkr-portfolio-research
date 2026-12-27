"""Материалы главы и защиты из точных денежных таблиц"""

from decimal import Decimal

from chart import write_chart

LABELS = {
    "H": "Исторический Келли",
    "B": "Келли с бустингом",
    "M": "Календарный Марковиц",
}
RUSSIAN_NUMBER = str.maketrans({",": " ", ".": ","})


def amount(micro, *, signed=False):
    spec = "+,.2f" if signed and micro else ",.2f"
    return f"{Decimal(micro).scaleb(-6):{spec}}".translate(RUSSIAN_NUMBER)


def percentage(numerator, denominator):
    return f"{Decimal(100 * numerator) / Decimal(denominator):.2f}".translate(RUSSIAN_NUMBER)


def primary_row(rows, key, value):
    return next(row for row in rows if row["fee_bp"] == 10 and row[key] == value)


def write_materials(output, tables):
    model_rows = {
        model: primary_row(tables["timing.csv"], "model", model)
        for model in LABELS
    }
    boost, markowitz = model_rows["B"], model_rows["M"]
    total_price = boost["price_micro"] - markowitz["price_micro"]
    total_gap = boost["end_micro"] - markowitz["end_micro"]
    rights_gap = boost["grants_micro"] - markowitz["grants_micro"]
    fee_effect = markowitz["fees_micro"] - boost["fees_micro"]
    signal_move = markowitz["movement_micro"] - boost["movement_micro"]

    pair = primary_row(tables["pair_timing.csv"], "pair", "B-M")
    witness = {
        row["scenario"]: row for row in tables["reference_pair_witnesses.csv"] if row["pair"] == "B-M"
    }
    high = witness["B_M_MIN_MOVEMENT"]
    low = witness["B_M_MAX_MOVEMENT"]
    minimum, maximum = -low["movement_micro"], -high["movement_micro"]
    syy = next(
        row for row in tables["pair_issues.csv"]
        if row["fee_bp"] == 10 and row["pair"] == "B-M" and row["symbol"] == "SYY"
    )
    sides = {
        (row["model"], row["execution"], row["side"]): row["timing_price_micro"]
        for row in tables["timing_by_date_side.csv"] if row["fee_bp"] == 10
    }

    table = []
    for model, label in LABELS.items():
        values = (
            sides[model, "2020-01-02", "BUY"], sides[model, "2020-02-03", "BUY"],
            sides[model, "2020-02-03", "SELL"], model_rows[model]["timing_price_micro"],
        )
        table.append("| " + label + " | " + " | ".join(amount(x, signed=True) for x in values) + " |")
    table = "\n".join(table)

    section = f"""## Движение от сигнала до закрытия

На двух сохраненных решениях по акциям США при комиссии 10 б.п. за сторону Келли с бустингом потерял на {amount(total_gap)} USD меньше календарного Марковица. Разница ценового результата составила {amount(total_price)} USD. Если ориентиром для всех сделок служит сигнальная отметка, {amount(signal_move)} USD этой разницы приходится на движение до условного закрытия, или {percentage(signal_move, total_price)}% ценового разрыва

Мы использовали неизменные количества на участке с 31 декабря 2019 года по 28 февраля 2020 года. Условные цены двух пакетов относятся к закрытиям 2 января и 3 февраля. Выше сигнальной отметки покупка ухудшает результат, а продажа его улучшает. Для каждой сделки оценено изменение стоимости количества со знаком сделки между двумя отметками. Затем из ценовой части выделен его вклад с обратным знаком. Движение уже учтено в цене условной сделки и входит в итог один раз. В таблице положительные числа улучшают ценовой результат. На 2 января в книгах были только покупки

| Стратегия | Покупки 02.01, USD | Покупки 03.02, USD | Продажи 03.02, USD | Весь вклад, USD |
| --- | ---: | ---: | ---: | ---: |
{table}

Разность на одинаковом количестве одного выпуска в одну дату равна нулю, поскольку обе книги используют одни и те же отметки. Для Келли с бустингом и календарного Марковица вклады по выпускам в сторону общего разрыва достигают {amount(pair["same_direction_issue_abs_micro"])} USD, встречные погашают {amount(pair["opposing_issue_abs_micro"])} USD. Вклад {pair["cover_symbols"]} равен {amount(pair["cover_abs_micro"])} USD и сам по модулю покрывает окончательную разницу движения. Внутри выпуска вклады также могут взаимно погашаться. У SYY вклад 2 января составил {amount(-syy["positive_dates_micro"], signed=True)} USD, а 3 февраля {amount(-syy["negative_dates_micro"], signed=True)} USD. За две даты остается {amount(-syy["movement_micro"], signed=True)} USD

Для каждого выпуска и даты можно выбрать один общий для трех книг ориентир из двух уже известных цен. Если выбрать отметку закрытия, соответствующая сделка дает нулевой вклад в движение до закрытия. При смешанном выборе вклад в разрыв между Келли с бустингом и календарным Марковицем лежит от {amount(minimum, signed=True)} до {amount(maximum, signed=True)} USD. Это от {percentage(minimum, total_price)}% до {percentage(maximum, total_price)}% ценовой разницы. Остальная ценовая часть меняется в обратном направлении. Сумма остается равной {amount(total_price)} USD. Достигающие выборы служат границами разложения

![Вклад движения до закрытия и остальная ценовая часть при четырех общих ориентирах для Келли с бустингом и календарного Марковица](figure.svg)

При ставке 10 б.п. разница начисленных прав уменьшает ценовое преимущество на {amount(-rights_gap)} USD, разница комиссий еще на {amount(-fee_effect)} USD. Сравнение поэтому показывает меньшую потерю Келли с бустингом на сохраненных позициях. Выделенная доля движения характеризует выбранный способ учета. Для измерения проскальзывания нужны цена при подаче заявки, ее исполнение и доступные объемы по ценам. Расчет использует сохраненные условные цены, поэтому величина {amount(signal_move)} USD описывает разницу между отметками и лишь условно объясняет полученный разрыв капитала
"""
    defense = f"""## Тезис для выступления

На сохраненных позициях Келли с бустингом закончил двухмесячный участок с преимуществом {amount(total_gap)} USD перед календарным Марковицем. Из ценовой разницы {amount(total_price)} USD сигнальный ориентир относит {amount(signal_move)} USD к движению между сигналом и закрытием

**Сколько движения пришлось на второй пакет?**

Разница вкладов покупок 3 февраля составляет {amount(sides['B', '2020-02-03', 'BUY'] - sides['M', '2020-02-03', 'BUY'], signed=True)} USD, продаж {amount(sides['B', '2020-02-03', 'SELL'] - sides['M', '2020-02-03', 'SELL'], signed=True)} USD. На покупках 2 января разница была {amount(sides['B', '2020-01-02', 'BUY'] - sides['M', '2020-01-02', 'BUY'], signed=True)} USD. Это изменение между двумя условными отметками. Для проскальзывания по заявке нужны цена при подаче, наблюдаемое исполнение и ликвидность

**Насколько результат зависит от выбора ориентира?**

Один общий ориентир по каждой дате и выпуску дает вклад движения от {amount(minimum, signed=True)} до {amount(maximum, signed=True)} USD. При выборе всех цен закрытия вклад равен нулю. Сумма ценовых вкладов при любом выборе составляет {amount(total_price)} USD, разница конечного капитала при 10 б.п. составляет {amount(total_gap)} USD
"""
    (output / "section.md").write_text(section, encoding="utf-8")
    (output / "defense.md").write_text(defense, encoding="utf-8")
    write_chart(output / "figure.svg", [
        ("Максимальный вклад", maximum, high["reference_micro"]),
        ("Все сигнальные отметки", signal_move, total_price - signal_move),
        ("Все цены закрытия", 0, total_price),
        ("Минимальный вклад", minimum, low["reference_micro"]),
    ], total_price)
