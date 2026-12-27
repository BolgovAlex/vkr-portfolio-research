"""Воспроизводимый раздел о границе сохранения пакетов"""

from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction


def formatted(value, digits=2):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 64
        number = Decimal(value.numerator) / Decimal(value.denominator)
        number = number.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
        return format(number, ",f").replace(",", " ").replace(".", ",")


def usd(micro, digits=2):
    return formatted(Fraction(micro, 1_000_000), digits)


def render_section(result, checked):
    summary = result["summary"]
    rows = result["rows"]
    boundary = summary["uniform_joint_cap_bp"]
    price_cap = summary["uniform_price_cap_bp"]
    example = summary["uniform_counterexample_bp"]
    frontier = rows["cash_frontier.csv"]
    witnesses = rows["cash_witnesses.csv"]
    failed = next(row for row in witnesses if row["scenario"] == "UNIFORM_COUNTEREXAMPLE"
                  and row["anchor"] == "FIRST_FAILED_RESERVE")
    prior = next(row for row in witnesses if row["scenario"] == failed["scenario"]
                 and row["model"] == failed["model"]
                 and row["anchor"] == "LAST_ELIGIBLE_RESERVE_BEFORE_FAILURE")
    decisive = next(row for row in frontier if (row["model"], row["signal"]) == (failed["model"], failed["signal"]))
    sales = [row for row in rows["cash_witness_orders.csv"] if row["scenario"] == failed["scenario"]
             and row["anchor"] == failed["anchor"] and row["model"] == failed["model"] and row["side"] == "SELL"]
    main_sale = max(sales, key=lambda row: row["net_cost_micro"])
    failures_at_price_edge = sum(row["uniform_slack_at_full_period_price_cap_micro"] < 0 for row in frontier)
    envelope = rows["cash_worst_envelope.csv"]
    slice_counts = ", ".join(str(row["closes"]) for row in checked if row["path"] == "nominal")

    body = []
    for book in ("B", "H", "M"):
        candidates = [row for row in frontier if row["model"] == book and row["uniform_cash_cap_bp"] is not None]
        first = min(candidates, key=lambda row: row["uniform_cash_cap_bp"])
        body.append(
            f"| {book} | {first['signal']} | {usd(first['base_slack_micro'])} | "
            f"{formatted(first['uniform_cash_cap_bp'], 6)} | {formatted(first['keywise_deficit_infimum_bp'], 6)} |"
        )
    table = "\n".join(body)
    return f"""# Граница кассы и цены для сохраненных пакетов

На срезе разработки 31.12.2019-30.12.2020 проверены {summary['signal_reserves']}
резервов H, B и M при фиксированных подачах, исполненных количествах и
лимитах. Использованы назначенные цены исполнения, без изменения отметок
капитала. Сохраненные изменения кассы сверены в {summary['validated_cash_transitions']}
переходах. Цена при сдвиге задана точной дробью цента, комиссия составляет
3 б.п. от номинала сделки

## Расчет запаса

Пусть `Cₛ` - свободная касса на закрытии сигнала, `Rₛ` - резерв на все
поданные покупки по лимитам с комиссией, `xₖ` - неблагоприятный сдвиг в б.п.
для ключа «дата исполнения, выпуск, сторона». При номинале `Nⱼ` в USD
сдвиг увеличивает расход покупки на `Nⱼ × (1 + 0,0003) × xₖ / 10 000`.
Для продажи он уменьшает чистую выручку на `Nⱼ × (1 − 0,0003) × xₖ / 10 000`,
поскольку комиссия с меньшей выручки также уменьшается. Покупку учитываем
с исполнения, продажу - только с даты доступности выручки. Резерв `Rₛ`
определяют исходные лимиты, поэтому сдвиг цены исполнения меняет сумму
доступных денег. Сохраненные выплаты входят в исходную кассу. На всех 36
сигналах выручка прежних продаж уже доступна по сохраненным срокам

Запас после резерва равен `Cₛ − Rₛ − Σ aⱼxₖ`, где сумма включает только
уже доступные на сигнале эффекты. При равенстве нулю резерв допустим.
Для общего сдвига `x` положительная сумма ставок `Aₛ = Σ aⱼ` дает кассовую
границу `(Cₛ − Rₛ)/Aₛ`. Ценовое условие каждого исполнения проверено
отдельно, при равенстве с лимитом заявка еще допустима

## Граница на сохраненном годе

| Счет | Первый ограничивающий сигнал | Исходный запас, USD | Порог общего сдвига, б.п. | Порог сдвигов по ключам, б.п. |
| --- | --- | ---: | ---: | ---: |
{table}

Для трех счетов вместе последняя допустимая точка точно равна
`{boundary}` б.п., или {formatted(boundary / 100, 8)}%.
Она определяется резервом B от {failed['signal']} перед пакетом
{failed['execution']}. Исходная касса составляет {usd(failed['source_cash_micro'], 6)} USD,
резерв {usd(failed['reserve_micro'], 6)} USD. Каждый базисный пункт сокращает
свободную кассу этого сигнала на {usd(decisive['net_cost_micro_per_bp'], 8)} USD,
поэтому на границе остаток равен нулю

При {formatted(example, 0)} б.п. прямой расход накопленных сделок составляет
{usd(failed['gross_cost_micro'], 6)} USD, чистая добавка к комиссии
{usd(failed['fee_delta_micro'], 8)} USD. Резерв B от {failed['signal']} дает
дефицит {usd(-failed['remaining_slack_micro'], 6)} USD. На предыдущем сигнале
B от {prior['signal']} при том же назначении оставалось
{usd(prior['remaining_slack_micro'], 6)} USD. Например, продажа
{abs(main_sale['quantity_signed'])} акций {main_sale['security_id']}
от {main_sale['trade_execution']} уменьшает доступную кассу на
{usd(main_sale['net_cost_micro'], 6)} USD с {main_sale['available_from']}.
Вклад каждой сделки и дата доступности указаны в [таблице сделок](cash_witness_orders.csv)

Первый предел цены равен {formatted(price_cap, 6)} б.п., или
{formatted(price_cap / 100, 8)}%, для покупок CUSIP.580135101 от 02.03.2020. К этому сдвигу
{failures_at_price_edge} из {summary['signal_reserves']} резервов уже имеют
отрицательный расчетный запас, хотя цены прежних исполнений еще допустимы

## Разные сдвиги по ключам

Для каждого ключа берем наименьший запас среди исполнений всех счетов
`cₖ`. При общем потолке `r` допускаются значения `0 ≤ xₖ ≤ min(r, cₖ)`.
Все коэффициенты кассовой потери неотрицательны, поэтому один вектор
`xₖ = min(r, cₖ)` одновременно дает наименьший запас каждого резерва.
Функция запаса кусочно-линейна, ее наклон меняется при достижении лимита
ключа. Точный порог дефицита найден из линейного уравнения на активном
отрезке. Общий и поключевой пороги совпадают, так как на кассовой границе
еще не достигнут ценовой лимит ни одного ключа

Для каждого из 36 сигналов рассчитаны порог и запас при наихудшем векторе.
На каждом радиусе до 1% нижняя огибающая дает минимум по всем сигналам.
При потолке 1% он равен {usd(envelope[-1]['min_slack_at_hi_micro'])} USD
у {envelope[-1]['model']} на сигнале {envelope[-1]['signal']}. [Пороги
по сигналам](cash_frontier.csv), [нижняя огибающая](cash_worst_envelope.csv)
и [достигающие назначения](cash_witness_keys.csv)

## Область применимости

Для будущего сравнения E и C сверены три датированных ценовых среза
({slice_counts} строк) в nominal и zero, без состояния счета. Изменения
строк и проверка их обработки испытаны на вымышленном источнике. Допуск
E и C остается NOT_GRANTED

На материале H, B и M доказана граница кассы и цены при заданных количествах,
резерве и сроках. Для оценки фактического исполнения нужны данные стакана
и журнал заявок. При смене пакета потребуются новые решения и остатки.
Фактическое исполнение и путь после смены пакета остаются UNKNOWN
"""
