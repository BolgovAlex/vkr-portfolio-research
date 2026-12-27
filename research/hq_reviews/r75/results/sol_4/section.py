"""Фрагмент рукописи по результатам проверок R75"""

from decimal import Decimal, localcontext
from fractions import Fraction


NAMES = {
    "EQUAL_VS_IDENTITY": "Общий масштаб против единичного",
    "NONUNIT_EQUAL_VS_IDENTITY": "Общий неединичный против единичного",
    "DIFFERENT_VS_IDENTITY": "Два масштаба против единичного",
    "DIFFERENT_VS_COMMON_SIGNAL_SCALE": "Два масштаба против общего масштаба сигнала",
}
SIDES = {"BUY": "Покупка", "SELL": "Продажа"}
WITNESSES = (
    "EQUAL_ACCEPT_TO_REFUSE", "EQUAL_REFUSE_TO_ACCEPT", "CLOSE_SCALES_INSIDE",
    "CLOSE_SCALES_TOUCH", "CLOSE_SCALES_OUTSIDE",
)


def decimal(value, places):
    ratio = Fraction(value)
    with localcontext(prec=50):
        exact = Decimal(ratio.numerator) / Decimal(ratio.denominator)
        return f"{exact:.{places}f}".replace(".", ",")


def comparison_table(rows):
    lines = [
        "| Сравнение | Сторона | Строк | Проход -> отказ | Отказ -> проход | Доля смен, % | Два прохода |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(f"| {NAMES[row['comparison']]} | {SIDES[row['side']]} | {row['cases']} | "
                     f"{row['accept_to_refuse']} | {row['refuse_to_accept']} | "
                     f"{decimal(row['switch_share_pct'], 2)} | {row['comparable_fills']} |")
    return "\n".join(lines)


def witness_table(rows):
    lines = [
        "| Сторона | $m$, $p$ | $a$, $b$ | Лимит до -> после | Цена после | До -> после |",
        "|---|---|---|---|---:|---|",
    ]
    statuses = {True: "проход", False: "отказ"}
    for row in rows:
        if row["example"] not in WITNESSES:
            continue
        lines.append(f"| {SIDES[row['side']]} | {row['nominal_signal_cents']}, {row['nominal_execution_cents']} | "
                     f"{row['signal_scale']}, {row['execution_scale']} | "
                     f"{row['nominal_limit_cents']} -> {row['scenario_limit_cents']} | "
                     f"{row['scenario_execution_cents']} | {statuses[row['nominal_accepts']]} -> "
                     f"{statuses[row['scenario_accepts']]} |")
    return "\n".join(lines)


def render(handoff, grid):
    summary = grid["summary"]
    table_rows = summary["comparisons"]
    grid_rows = grid["rows"]["limit_grid.csv"]
    exact_cost = next(row for row in grid_rows if (
        row["side"], row["nominal_signal_cents"], row["nominal_execution_cents"],
        row["signal_scale"], row["execution_scale"],
    ) == ("BUY", 20_000, 20_999, "1", "4/5"))
    source_table = "\n".join(
        f"| {row['case']} | {row['map_status']} | {row['r58_status']} | {row['reason'] or '-'} |"
        for row in handoff
    )
    equal = [row for row in table_rows if row["comparison"] == "EQUAL_VS_IDENTITY"]
    split = [row for row in table_rows if row["comparison"] == "DIFFERENT_VS_COMMON_SIGNAL_SCALE"]
    equals_changed = sum(row["switches"] for row in equal)
    equals_total = sum(row["cases"] for row in equal)
    split_changed = sum(row["switches"] for row in split)
    split_total = sum(row["cases"] for row in split)
    split_rounded_flips = sum(row["continuous_to_rounded_switches"] for row in split)
    capital = f"{summary['capital_usd']:,}".replace(",", " ")
    return f"""# Связь исходной и производной цены при проверке лимита

В изолированном вымышленном закрытии R59 принимает номинальную цену, R74 вычисляет производную, а R58 сначала повторяет свою штатную проверку номинала. Затем обработчик сопоставляет ключ назначения, SHA-256 исходной записи и номинал с `quote_map`. Назначения `closes` и `execution` имеют собственные ключи и собственные записи. При общей известной цене обе версии согласованы

| Случай | quote_map | R58 | Причина остановки R58 |
|---|---|---|---|
{source_table}

В первом случае 10 000 центов превращаются в 10 500 и для переоценки, и для исполнения при лимите покупки 10 500. Условно проходят 2 акции, комиссия 0,063 USD. При пропуске цены исполнения сохраняется известная переоценка, а R58 возвращает UNKNOWN по исполнению. При масштабе 100001/100000 производная цена округляется обратно до 10 000 центов. Замена строки `100.00` на `100.0` в записи исполнения сохраняет тот же штатно проверенный номинал, но меняет SHA-256 и останавливает прием. Раздельные чтения и контрольные отпечатки доступны в [журнале](reads.csv)

## Точная граница

Пусть $m$ и $p$ - исходные цены сигнала и исполнения в центах, $a$ и $b$ - положительные масштабы этих цен. Обозначим округление до ближайшего цента через $T$, при половине цента выбирается четный. Тогда $m'=T(am)$ и $p'=T(bp)$. При нулевом результате округления вымышленная проекция не проходит допуск. Для положительных $m'$ и $p'$ код R58 использует целые пределы $U'=\\lfloor21m'/20\\rfloor$ для покупки и $D'=\\lceil19m'/20\\rceil$ для продажи. Проверяются соответственно $p'\\le U'$ и $p'\\ge D'$. Ровно на лимите обе стороны проходят

Отсюда покупка проходит при $bp<U'+1/2$ или при равенстве с четным $U'$. Продажа проходит при $bp>D'-1/2$ или при равенстве с четным $D'$. При равенстве цена попадает в один из двух соседних центов, и четность определяет, окажется ли она внутри лимита. Это необходимые и достаточные условия с шагом в один цент

| Сторона | Условие смены при сравнении исходной и пересчитанной цены |
|---|---|
| Покупка | Истинно ровно одно из условий $p\\le\\lfloor21m/20\\rfloor$ и $T(bp)\\le\\lfloor21T(am)/20\\rfloor$ |
| Продажа | Истинно ровно одно из условий $p\\ge\\lceil19m/20\\rceil$ и $T(bp)\\ge\\lceil19T(am)/20\\rceil$ |

При сравнении с общим масштабом вместо исходной проверки берется тот же предикат с $b=a$. Без округления отношение цен при общем масштабе остается $p/m$. При двух масштабах отношение равно $(b/a)(p/m)$, а непрерывные границы для $b/a$ равны $21m/(20p)$ у покупки и $19m/(20p)$ у продажи. На сетке даже общий масштаб меняет допуск у границы. Например, покупка по 213 при сигнале 203 проходит с лимитом 213. При масштабе 3/2 цены 304,5 и 319,5 округляются соответственно до 304 и 320, поэтому верхний лимит 319 уже нарушен. Для продажи по 193 при том же сигнале масштаб 1/2 дает 102 и 96 при нижнем лимите 97

Для покупки непрерывный запас в двадцатых долях цента равен $21am-20bp$, для продажи $20bp-19am$. Если $e_m=m'-am$ и $e_p=p'-bp$, округление меняет первый запас на $21e_m-20e_p$, а второй на $20e_p-19e_m$. Так как обе ошибки по модулю не превышают половины цента, смена допуска из-за округления возможна только при модуле непрерывного запаса не выше $41/2$ для покупки и $39/2$ для продажи. Обе границы изменения запаса достигаются в примерах 203/213 и 203/193 выше

{witness_table(grid['rows']['limit_grid_examples.csv'])}

Последние шесть строк используют близкие раздельные масштабы как отдельные примеры. В пределах одной стороны они охватывают цену в один цент внутри лимита, касание и один цент снаружи

## Расчет на объявленной сетке

Сетки сформированы одинаково для двух сторон. Сигнальные цены составляют {', '.join(map(str, summary['marks_cents']))} центов. Цена исполнения задана отступом от исходного лимита от -5 до +5 центов с шагом 1. Для двух дат независимо перебраны масштабы {', '.join(summary['scales'])}. Всего {summary['grid_cases']} комбинаций

{comparison_table(table_rows)}

Округление при общем масштабе изменило допуск в {equals_changed} из {equals_total} строк относительно единичного масштаба. Здесь все такие изменения лежат не дальше одного цента от исходного лимита. При раздельных масштабах относительно общего масштаба сигнала результат изменился у {split_changed} из {split_total} строк. В раздельной сетке округление самой пары цен сменило решение относительно ее непрерывного варианта в {split_rounded_flips} из {split_total} случаев. Эти доли описывают только заданную сетку, ячейки которой перебраны по одному разу

Для стоимости берется заявка на {summary['quantity']} акций и условный начальный капитал {capital} USD. Обозначим сторону через $d$, равную 1 при покупке и -1 при продаже. Для прошедшего лимит неблагоприятное ценовое отклонение равно $10\\,000d(p'-m')/m'$ б.п. от сигнальной отметки. Знаковая стоимость в USD равна $d\\cdot {summary['quantity']}(p'-m')/100$ плюс комиссия {summary['fee_bp']} б.п. от оборота. Доля капитала в процентах равна стоимости в USD, деленной на капитал и умноженной на 100. В строках отказа нет оборота и комиссии, стоимость исполнения оставлена пустой. Разность стоимости между шкалами вычисляется только при двух проходах

Например, покупка при $m=20000$, $p=20999$ проходит и с общей шкалой 1, и со шкалами 1 и 4/5. В последнем случае цена {exact_cost['scenario_execution_cents']} центов. Отклонение от отметки меняется с {decimal(exact_cost['common_quote_adverse_bp'], 1)} до {decimal(exact_cost['scenario_quote_adverse_bp'], 1)} б.п., разность {decimal(exact_cost['vs_common_quote_delta_bp'], 1)} б.п. Стоимость с комиссией меняется с {decimal(exact_cost['common_net_cost_usd'], 5)} до {decimal(exact_cost['scenario_net_cost_usd'], 5)} USD. Разность {decimal(exact_cost['vs_common_net_cost_delta_usd'], 5)} USD составляет {decimal(exact_cost['vs_common_net_cost_delta_pct_capital'], 6)}% начального капитала. Отрицательная знаковая стоимость означает выгодное отклонение от сигнальной отметки после комиссии

Сетка показывает, как источники цены, относительный масштаб и дискретный лимит могут изменить условную траекторию. Дальнейший учет позиции и годовой риск здесь не рассчитаны. Историческая частота отказа, глубина стакана, наблюдаемое проскальзывание и фактическое исполнение остаются UNKNOWN. Строгий допуск STOP, годовые слоты NOT_GRANTED

[Все строки сетки](limit_grid.csv) | [Сводка](limit_grid_summary.csv) | [Граничные примеры](limit_grid_examples.csv) | [Одно закрытие](handoff.csv)
"""
