"""Воспроизводимый раздел о цене, комиссии и допуске по кассе"""

from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction


MICRO_PER_USD = 1_000_000


def formatted(value, digits=2):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 64
        number = Decimal(value.numerator) / Decimal(value.denominator)
        number = number.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
        return format(number, ",f").replace(",", " ").replace(".", ",")


def usd(micro, digits=2):
    return formatted(Fraction(micro, MICRO_PER_USD), digits)


def render_section(legacy, bounds, agreement):
    checks = legacy["summary"]
    values = bounds["summary"]
    limits = {(row["mark_cents"], row["side"], row["bp"]): row for row in bounds["rows"]["price_boundaries.csv"]}
    table = []
    for mark in sorted({key[0] for key in limits}):
        buy3, sell3 = limits[mark, "BUY", 3], limits[mark, "SELL", 3]
        buy10, sell10 = limits[mark, "BUY", 10], limits[mark, "SELL", 10]
        table.append(
            f"| {formatted(buy3['mark_usd'])} | {formatted(buy3['limit_usd'])} / "
            f"{formatted(sell3['limit_usd'])} | {formatted(buy3['adverse_move_bp_of_mark'], 4)} | "
            f"{formatted(buy3['all_in_adverse_pct_of_mark'], 6)} / "
            f"{formatted(sell3['all_in_adverse_pct_of_mark'], 6)} | "
            f"{formatted(buy10['all_in_adverse_pct_of_mark'], 6)} / "
            f"{formatted(sell10['all_in_adverse_pct_of_mark'], 6)} |"
        )
    price_table = "\n".join(table)

    audits = {(row["bp"], row["case"]): row for row in legacy["rows"]["fills.csv"]}
    reserve_table = "\n".join(
        f"| {bp} | {usd(values['reserve_by_bp_micro'][str(bp)], 6)} | "
        f"{usd(values['baseline_margin_by_bp_micro'][str(bp)], 6)} | "
        f"{usd(values['available_margin_by_bp_micro'][str(bp)], 6)} |"
        for bp in (3, 10)
    )
    witnesses = {(row["bp"], row["cash_case"], row["price_case"]): row
                 for row in bounds["rows"]["reserve_frontier.csv"]}
    sample = witnesses[10, "COMMON_RESERVE_BELOW", "ABOVE_LIMIT_ONE_TICK"]
    capped = witnesses[10, "OPEN_RIGHT", "AT_SIGNAL_MARK"]["cash_capped_shares"]
    mixed = {(row["side"], row["bp"]): row for row in bounds["rows"]["fee_in_limit_counterexamples.csv"]}
    buy_mixed = mixed["BUY", 10]
    sell_mixed = mixed["SELL", 10]
    mark_usd = Fraction(values["mark_cents"], 100)
    limit_usd = Fraction(values["buy_limit_cents"], 100)
    return f"""# Денежный резерв, лимит цены и комиссия

Проверка использует вымышленные условия и отдельные копии одного модуля
R58 для 3 и 10 б.п. Ставка применяется к исполненному номиналу. Если
цена покупки не выше лимита или цена продажи не ниже лимита, условно
исполняется весь переданный объем. Равенство допустимо. Непройденный
лимит и отсутствие подачи дают нулевое исполнение и нулевую комиссию.
Для цены `p` в центах, исполненного количества `q` и ставки `b`
номинал равен `10 000 × |q|p`, комиссия `|q|pb`. Обе суммы заданы в
миллионных долях USD

Выполнено {checks['legacy_checks']} изолированных проверок. Во всех
{checks['compared_fills']} случаях передачи результата совпали условный
объем, номинал и комиссия. Зафиксированы {checks['legacy_stop_checks']}
ответов STOP и {checks['legacy_unknown_checks']} UNKNOWN при отсутствии
цены исполнения. Продажа без остатка останавливается в проверке ресурсов.
При обязательном выходе цена 94,99 USD при лимите 95,00 USD дает нулевое
исполнение. Отложенной выручки не возникает, выход остается невыполненным.
[Проверки](fills.csv), [обязательный выход](mandatory_exit.csv)

## Полная потеря от сигнальной отметки

При сигнальной цене `m` в центах лимиты равны
`floor(1,05m)` для покупки и `ceil(0,95m)` для продажи. Пусть `d` -
неблагоприятное движение от сигнальной отметки в б.п., `b` - комиссия
в тех же единицах. Полная потеря относительно сигнала равна
`d + b + db/10 000` при покупке и `d + b − db/10 000` при продаже.
Причина в том, что комиссию начисляют от цены исполнения, которая выше
сигнала при неблагоприятной покупке и ниже при продаже. Простое сложение
занижает потерю покупки и завышает потерю продажи на `db/10 000` б.п.
Сверены все {agreement['price_boundaries_compared']} сочетаний цены, стороны
и тарифа из таблицы. [Точные границы](price_boundaries.csv)

| Отметка, USD | Лимит покупки / продажи, USD | Движение до лимита, б.п. | Потеря при 3 б.п., покупка / продажа, % | Потеря при 10 б.п., покупка / продажа, % |
| --- | ---: | ---: | ---: | ---: |
{price_table}

В вымышленных примерах с отметками 2, 20 и 200 USD одно движение 5%
соответствует 10, 100 и 1 000 центов. При 10 б.п. это дает полную
потерю 5,105% для покупок и 5,095% для продаж. Перекрестный член
равен по модулю 0,5 б.п. На отметках 2,03 и 19,97 USD сам ценовой шаг
сужает полосу до 10 и 99 центов соответственно

## Какая граница наступает первой

Для вымышленного пакета из {values['requested_shares']} акций с отметкой
{formatted(mark_usd)} USD, лимитом {formatted(limit_usd)} USD и свободными
{usd(values['opening_cash_micro'])} USD сначала проверяется обеспечение
по лимиту. Резерв `10 × L × (10 000 + b)` выражен в миллионных
долях USD, где `L` - лимит в центах. Выплата {usd(values['right_micro'])} USD увеличивает доступную
кассу только после перехода в AVAILABLE. Если отдельно ограничить размер
пакета имеющимися деньгами, до перехода выплаты при 10 б.п. доступен
резерв на {capped} из {values['requested_shares']} акций

| Ставка, б.п. | Требуемый резерв, USD | Запас до выплаты, USD | Запас после доступности выплаты, USD |
| --- | ---: | ---: | ---: |
{reserve_table}

При доступной выплате и закрытии {formatted(mark_usd)} USD условное
исполнение при обеих ставках составляет 10 акций. Комиссии при одинаковом
исполненном номинале составляют
{usd(audits[3, 'RIGHT_AVAILABLE']['fee_micro'])} и
{usd(audits[10, 'RIGHT_AVAILABLE']['fee_micro'])} USD соответственно

Общая граница резерва для двух тарифов равна
{usd(values['common_reserve_micro'], 6)} USD, или
{formatted(Fraction(values['common_reserve_micro'] * 100, values['initial_capital_micro']), 6)}%
от условного начального капитала 100 000 USD. При равенстве обе ставки
допускают прежнее количество. При кассе на один микродоллар ниже,
{usd(sample['available_cash_micro'], 6)} USD, и закрытии
{formatted(Fraction(sample['execution_price_cents'], 100))} USD при
3 б.п. первым срабатывает лимит цены, при 10 б.п. - денежный резерв.
Эти причины подтверждены изолированным вызовом. Всего проверено
{agreement['funding_cases_compared']} пересечений кассовой арифметики
с закрепленной функцией. [Кассовые границы](reserve_frontier.csv)

Перенос комиссии в саму проверяемую цену меняет результат ошибочно.
Например, покупка по номинальному лимиту {formatted(limit_usd)} USD
проходит при 10 б.п., хотя расход на акцию вместе с комиссией равен
{formatted(buy_mixed['effective_price_usd_per_share'], 3)} USD. Аналогично
продажа на своем номинальном лимите проходит, а чистая выручка при
10 б.п. равна {formatted(sell_mixed['effective_price_usd_per_share'], 3)}
USD на акцию. Цена нужна для условия лимита, комиссия - для резерва
и денежных сумм. [Контрпримеры](fee_in_limit_counterexamples.csv)

Это условные ценовые и кассовые границы на вымышленных входах.
Фактическое исполнение и проскальзывание остаются UNKNOWN. Для
проскальзывания требуется наблюдение сделки и соответствующей лучшей
котировки на выбранный момент. Годовой расчет с новыми решениями
имеет статус NOT_GRANTED
"""
