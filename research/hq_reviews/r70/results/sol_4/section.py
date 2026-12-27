"""Готовый раздел ВКР об условных исполнениях и ценовых пределах"""

from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction


def formatted(value, digits=2):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 64
        number = Decimal(value.numerator) / Decimal(value.denominator)
        number = number.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
        return format(number, ",f").replace(",", " ").replace(".", ",")


def fee_table(rows):
    by_key = {(row["year"], row["model"], row["side"]): row for row in rows}
    pairs = sorted({(row["year"], row["model"]) for row in rows})
    table = []
    for year, model in pairs:
        buy = by_key[year, model, "BUY"]
        sell = by_key[year, model, "SELL"]
        table.append(
            f"| {year} | {model} | {formatted(buy['recorded_fee_usd'], 6)} | "
            f"{formatted(buy['recorded_fee_pct_initial'], 6)} | {formatted(sell['recorded_fee_usd'], 6)} | "
            f"{formatted(sell['recorded_fee_pct_initial'], 6)} |"
        )
    return "\n".join(table)


def render_section(limits, comparison):
    years = limits["summary"]
    rows = limits["rows"]
    near = {(str(row["year"]), row["model"]): row for row in rows["headroom.csv"]
            if row["threshold_bp"] == 100 and row["side"] == "ALL"}
    bindings = rows["year_limits.csv"]
    boundary = min(row["first_common_boundary_bp"] for row in bindings)
    binding = next(row for row in bindings
                   if row["first_common_boundary_bp"] == boundary and row["model"] == "B")
    years_table = "\n".join(
        f"| {year} | {item['first_date']} - {item['last_date']} | {item['submitted_orders']} | "
        f"{item['recorded_fills']} | {item['no_fill_row']} | "
        f"{formatted(item['first_common_boundary_bp'], 6)} | "
        f"{formatted(near[year, 'ALL']['near_share_of_filled_nominal'] * 100, 4)} |"
        for year, item in years.items()
    )
    fees = fee_table(rows["commissions.csv"])
    model_b = near["2020", "B"]
    model_m = near["2020", "M"]
    weighting = next(row for row in rows["year_weights.csv"]
                     if (row["model"], row["side"], row["threshold_bp"]) == ("ALL", "ALL", 100))

    versions = comparison["summary"]
    paired = versions["overall"]
    refusal = next(row for row in comparison["rows"]["versions.csv"]
                   if row["model"] == "B" and row["execution"] == "2020-03-02"
                   and row["security_id"] == "CUSIP.00206R102" and row["side"] == "BUY")
    altered_volume = next(row for row in comparison["rows"]["versions.csv"]
                          if row["filled_comparison"] == "CHANGED"
                          and row["model_price_usd_comparison"] == "SAME")
    changed_side = "покупки" if altered_volume["side"] == "BUY" else "продажи"
    no_fill = sum(item["no_fill_row"] for item in years.values())
    context = sum(item["unmatched_with_other_book_context"] for item in years.values())
    return f"""# Исполнения и ценовой запас в трех годовых стартах США

Для 2019, 2020 и 2021 использованы три отдельные архивные траектории прежней
программы. У каждой политики H, B и M на каждом старте собственный начальный
капитал 100 000 USD. Сигнал связан с ближайшей следующей сессией в своем
календаре. Цена `P` - назначенная цена записанного модельного исполнения.
Относительный запас равен `(L − P)/P` для покупки и `(P − L)/P` для
продажи, где `L` - лимит. При умножении на 10 000 запас выражен в б.п.
Поле статуса книг в архиве 2020 имеет отметку ABSENT. Календарь и строки
исполнений проверены по выданной описи

| Старт | Период с начальной оценкой | Подачи | Записанные исполнения | Нет строки исполнения | Первый предел цены, б.п. | Доля номинала в пределах 100 б.п., % |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{years_table}

Доля в каждой полосе - абсолютный номинал исполнений с запасом не выше
заданного порога, деленный на весь известный исполненный номинал в той же
группе. Минимумы, медианы по заявкам и полосы 1, 10 и 100 б.п. рассчитаны
раздельно по годам, книгам и сторонам. По {no_fill} заявкам нет архивной
строки исполнения. У {context} из них сохранилась цена исполнения в другом
счете на ту же дату и выпуск. Для этих заявок цена
исполнения, исход и причина отсутствия записи остаются UNKNOWN. [Расстояния и
доли](headroom.csv), [строки заявок](execution.csv)

## Касание лимита и влияние весов

При общем неблагоприятном сдвиге `x` б.п. цену покупки умножаем на
`1 + x/10 000`, цену продажи на `1 − x/10 000`. Первый допустимый предел
по всем записанным исполнениям года - минимум индивидуальных запасов.
При равенстве цена допустима. При большем сдвиге хотя бы одна исходная
заявка выходит за лимит. Например, у B на {binding['execution']} покупка
{binding['filled']} акций {binding['security_id']} с ценой
{formatted(binding['model_price_usd'])} USD и лимитом
{formatted(binding['limit_usd'])} USD достигает лимита при точном сдвиге
`{boundary}` б.п. Цена при подстановке равна
{formatted(binding['price_at_boundary_usd'])} USD. Этот же ключ ограничивает
H и M в 2020. [Достигающие строки по каждому году](year_limits.csv)

В пределах 100 б.п. есть семь исполнений, все в 2020. При равном весе
годовых стартов общая описательная доля составляет
{formatted(weighting['equal_start_near_nominal_share'] * 100, 4)}%, а при
весах исполненного номинала каждого старта
{formatted(weighting['pooled_near_nominal_share'] * 100, 4)}%. У B в 2020
доля составляет {formatted(model_b['near_share_of_filled_nominal'] * 100, 4)}%.
На покупку из примера приходится {formatted(model_b['largest_near_trade_nominal_usd'])}
USD, или {formatted(model_b['largest_share_of_near_nominal'] * 100, 2)}%
близкого к лимиту номинала B. При исключении этой строки из числителя и
знаменателя доля B составляет
{formatted(model_b['near_nominal_share_without_largest_near_trade'] * 100, 4)}%.
Доля M на том же старте равна
{formatted(model_m['near_share_of_filled_nominal'] * 100, 4)}%. Это
чувствительность статистики заявок. [Веса стартов](year_weights.csv)

## Комиссия по сторонам

Комиссия по каждой записанной сделке равна 3 б.п. от абсолютного номинала.
Денежная доля ниже использует начальные 100 000 USD своей книги

| Старт | Книга | Покупки, USD | Покупки, % капитала | Продажи, USD | Продажи, % капитала |
| --- | --- | ---: | ---: | ---: | ---: |
{fees}

## Различия старой и новой версий на общем окне 2020

Сопоставление проведено на {versions['common_date_count']} общих датах
с {versions['first_common_date']} по {versions['last_common_date']}.
Конечная дата прежнего старта {versions['archive_end']} учтена в его
отдельном годовом результате. Ключ сравнения - счет, дата исполнения,
выпуск и сторона. Из {paired['old_keys']} прежних и {paired['new_keys']}
новых ключей совпали {paired['common_keys']}, исчезли
{paired['old_only_keys']}, добавился {paired['new_only_keys']}. На общих
ключах объем подачи изменился в {paired['sent_changed_keys']} строках,
объем исполнения - в {paired['filled_changed_keys']} из
{paired['filled_comparable_keys']} сопоставимых. Все
{paired['limit_usd_comparable_keys']} сравнимых лимитов и все
{paired['model_price_usd_comparable_keys']} сравнимых цен совпали. Например,
у {altered_volume['model']} по {altered_volume['security_id']} от
{altered_volume['execution']} объем {changed_side} изменился с
{abs(altered_volume['old_filled'])} до {abs(altered_volume['new_filled'])}
акций при одной модельной цене
{formatted(altered_volume['old_model_price_usd'])} USD

Статус исполнения совпал на всех {paired['outcome_comparable_keys']}
сопоставимых ключах. У
{paired['old_unknown_new_refused_keys']} общих ключей исход в архиве UNKNOWN,
а в новой версии указан модельный отказ. Так, покупка B
{refusal['security_id']} от {refusal['execution']} на
{refusal['new_sent']} акций с лимитом {formatted(refusal['new_limit_usd'])}
USD в новой версии получила отказ по цене
{formatted(refusal['new_model_price_usd'])} USD на сессии исполнения. [Различия по ключам](versions.csv)

Результаты описывают условные записи разработки и чувствительность к
цене при сохраненных количествах. Для фактического исполнения нужны
данные о цене, глубине и доступном объеме на момент заявки, приоритете
в очереди и подтвержденном исполнении. Фактическое исполнение и путь
после пересечения лимита остаются UNKNOWN. Новая версия на 2019 и 2021
имеет статус NOT_GRANTED
"""
