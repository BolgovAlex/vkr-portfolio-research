"""Воспроизводимый фрагмент рукописи по условному ценовому сдвигу"""

from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction

from stress import MICRO_PER_USD, PAIRS


def formatted(value, digits=2):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 64
        number = Decimal(value.numerator) / Decimal(value.denominator)
        number = number.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
        return format(number, ",f").replace(",", " ").replace(".", ",")


def usd(micro, digits=2):
    return formatted(Fraction(micro, MICRO_PER_USD), digits)


def render_section(result):
    summary = result["summary"]
    rows = result["rows"]
    cap = summary["uniform_limit_bp"]
    order_summary = summary["order_limits"]
    limits = order_summary["by_side"]
    buy = limits["BUY"]
    sell = limits["SELL"]
    at_cap = {
        row["pair"]: row["fixed_gap_micro"]
        for row in rows["uniform_gaps.csv"]
        if row["shift_bp"] == cap
    }
    at_max = {
        row["pair"]: row for row in rows["keywise_bounds.csv"] if row["radius_bp"] == 100
    }

    comparison = []
    for left, right in PAIRS:
        pair = f"{left}-{right}"
        frontier = summary["frontiers"][pair]
        minimum = usd(at_max[pair]["min_gap_micro"])
        maximum = usd(at_max[pair]["max_gap_micro"])
        base = usd(frontier["initial_gap_micro"])
        at_uniform = usd(at_cap[pair])
        touch = formatted(frontier["touch_bp"], 4)
        whole = frontier["first_whole_radius_cross_bp"]
        comparison.append(
            f"| {pair} | {base} | {at_uniform} | {minimum}…{maximum} | {touch} | {whole} |"
        )
    comparison_table = "\n".join(comparison)

    cost_table = "\n".join(
        f"| {row['model']} | {usd(row['price_cost_micro'])} | {usd(row['fee_delta_micro'])} | "
        f"{usd(row['net_cost_micro'])} | {formatted(row['net_cost_pct_initial'], 3)} |"
        for row in rows["uniform_costs.csv"]
        if row["shift_bp"] == 50
    )

    bm_witness = next(row for row in rows["frontier_witnesses.csv"]
                      if row["pair"] == "B-M" and row["witness"] == "FIRST_WHOLE_RADIUS_CROSS")
    largest_month = max(
        (row for row in rows["frontier_months.csv"]
         if row["pair"] == bm_witness["pair"] and row["witness"] == bm_witness["witness"]),
        key=lambda row: row["reduction_of_initial_advantage_micro"],
    )
    cap_label = formatted(cap, 4)
    buy_share = formatted(Fraction(buy["headroom_le_100bp_nominal_share"]) * 100, 4)
    sell_share = formatted(Fraction(sell["headroom_le_100bp_nominal_share"]) * 100, 4)
    low_orders = buy["headroom_le_100bp_orders"] + sell["headroom_le_100bp_orders"]
    buy_nominal = usd(buy["headroom_le_100bp_nominal_micro"])
    sell_nominal = usd(sell["headroom_le_100bp_nominal_micro"])
    return f"""# Чувствительность годового сравнения к цене исполнения

Использованы 12 сохраненных пакетов каждой из трех политик H, B и M за
31.12.2019-30.12.2020. Капитал в начале составлял 100 000 USD на счет. Сдвиг
применяется к назначенной цене сделки при фиксированных отметках портфеля,
количествах и правах. Положительный сдвиг повышает цену покупки и понижает
цену продажи

## Запас заявки и расходы

Для назначенного закрытия `P` и лимита `L` запас покупки равен `(L − P)/P`,
запас продажи равен `(P − L)/P`. В базисных пунктах обе величины умножаются на
10 000. Отрицательный запас означает выход цены за лимит. При равенстве с
лимитом цена допустима. Все {order_summary['refused']} прежних отказа
({buy['refused']} покупок и {sell['refused']} продажи) сохраняются

Из {order_summary['total_rows']} подач исполнены {buy['filled']} покупка и
{sell['filled']} продаж. В пределах 100 б.п. к лимиту находятся {low_orders}
исполнений. У четырех покупок номинал {buy_nominal} USD, или {buy_share}% от
всего исполненного номинала покупок. У трех продаж {sell_nominal} USD, или
{sell_share}% от номинала продаж. До 50 б.п. ни одно условие цены не нарушено

Первый общий предел {cap_label} б.п. точно равен `{cap}` б.п.
Он относится к покупкам CUSIP.580135101 от 02.03.2020 во всех трех счетах
при закрытии 202,55 USD и лимите 203,87 USD. Первый целый сдвиг за этим пределом
равен 66 б.п. Дальше следуют три продажи того же выпуска 01.04.2020
на границе `1080000/15817` б.п. и одна покупка B выпуска CUSIP.760759100
02.03.2020 на границе `14375/196` б.п. При общем сдвиге 1% нарушены ценовые
условия всех семи исполнений

Одинаковые 50 б.п. 02.03 прибавляют 1,01275 USD к каждой акции
CUSIP.580135101 с ценой 202,55 USD и 0,4704 USD к каждой акции
CUSIP.760759100 с ценой 94,08 USD. Оба сдвига укладываются в соответствующие
лимиты. Для номинала `N` в USD и сдвига `x` б.п. прямой расход равен
`N × x/10 000`. Изменение комиссии по ставке 3 б.п. равно 0,0003 от прямого
расхода со знаком плюс на покупке и минус на продаже. Итоговый расход уменьшает
конечную стоимость при неизменных количествах

| Политика | Расход от цены при 50 б.п., USD | Изменение комиссии, USD | Всего, USD | % начального капитала |
| --- | ---: | ---: | ---: | ---: |
{cost_table}

## Общие сдвиги по выпускам и смена знака

Пусть `xₖ` - сдвиг в б.п. для ключа «дата исполнения, выпуск, сторона»,
одинаковый во всех счетах, использующих этот ключ. Пусть `cₖ` - самый строгий
запас цены среди его исполнений, а `aᵢₖ` - расход счета `i` на один б.п.
по этому ключу с учетом комиссии. Для пары счетов `i, j` конечная разность
равна `D₀ − Σₖ (aᵢₖ − aⱼₖ)xₖ`. При общем сдвиге всех ключей его допустимость
ограничена наименьшим `cₖ`

При разных сдвигах с общим потолком `r` каждый ключ независимо ограничен
отрезком от нуля до `min(r, cₖ)`. Для минимума разности выбираем верхнюю
границу у ключей с положительным `aᵢₖ − aⱼₖ` и ноль у остальных. Для
максимума меняем знак условия. Эти назначения достигают границ и используют
одну цену для всех книг на каждом ключе. По мере роста `r` наклон меняется
только при исчерпании запаса ключа. Поэтому первый ноль получен решением
линейного равенства на соответствующем отрезке

| Разность | Исходно, USD | Общий сдвиг {cap_label} б.п., USD | Диапазон при разных сдвигах до 100 б.п., USD | Первое равенство, б.п. | Первый целый потолок строгой смены знака, б.п. |
| --- | ---: | ---: | ---: | ---: | ---: |
{comparison_table}

При общем сдвиге знак каждой пары сохраняется на всем допустимом участке.
При раздельных сдвигах по ключам каждая пара допускает смену знака. Величины
в таблице рассчитаны по отдельному вектору для каждой пары. На точной границе
потери преимущества достигается равенство. Для строгой смены знака нужен
потолок строго выше этой границы. Например, при 67 б.п. есть общий ценовой
вектор на {bm_witness['shifted_keys']} ключах, при котором разность B-M
равна {usd(bm_witness['signed_gap_after_micro'])} USD. Наибольший месячный вклад в снижение
разности приходится на {largest_month['month']} и составляет
{usd(largest_month['reduction_of_initial_advantage_micro'])} USD с учетом комиссии. Назначения, соблюдение лимитов и вклады приведены в
[разложении по ключам](frontier_keys.csv) и [по месяцам](frontier_months.csv)

Для фактического проскальзывания нужны наблюдения цены и доступного объема
по уровням стакана в момент подачи и исполнения, правила приоритета и запись
исполнения заявки. Здесь проверены ценовые условия и расходы при сохраненных
объемах. Возможность оплатить сдвинутые пакеты, фактическое исполнение и путь
счета после изменения пакета остаются UNKNOWN. Год относится к данным
разработки, поэтому эти границы описывают чувствительность конечной разности
в указанной модели
"""
