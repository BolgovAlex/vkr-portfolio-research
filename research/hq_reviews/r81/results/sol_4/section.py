"""Фрагмент главы об условном исполнении и сроке доступности выручки"""

from decimal import Decimal


YEARS = ("2019", "2020", "2021")


def usd(micro):
    value = Decimal(micro) / 1_000_000
    return format(value, "f").replace(".", ",")


def number(value):
    return f"{value:,}".replace(",", " ")


def calendar_table(years):
    lines = [
        "| Старт | Закрытий | Цены активных, условные / UNKNOWN | Доступность внутри / OUTSIDE, дат | Дней до доступности | Сессий до доступности | Позже третьей сессии, дат |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for year in YEARS:
        row = years[year]
        lines.append(f"| {year} | {row['transitions']} | {number(row['conditional_prices'])} / {row['unknown_prices']} | "
                     f"{row['release_in_start_dates']} / {row['release_outside_dates']} | "
                     f"{row['min_known_wait_days']}-{row['max_known_wait_days']} | "
                     f"{row['min_known_wait_sessions']}-{row['max_known_wait_sessions']} | "
                     f"{row['release_vs_third_trading_different_dates']} |")
    return "\n".join(lines)


def render(summary, examples, probes):
    static = summary["static"]
    years = static["by_year"]
    witness, weekend, outside = (static["witnesses"]["2020"][name] for name in ("settlement_difference", "weekend", "outside"))
    delayed = sum(years[year]["release_vs_third_trading_different_dates"] for year in YEARS)
    censored = sum(years[year]["release_outside_keys"] for year in YEARS)
    censored_priced = sum(years[year]["conditional_outside_keys"] for year in YEARS)
    unknown = sum(years[year]["unknown_prices"] for year in YEARS)
    sample = next(row for row in examples if row["case"] == 2 and row["model"] == "B")
    buy, sell = sample["response"]["fills"]
    purchase = next(order for order in sample["request"]["orders"] if order["change"] > 0)
    reserved_one = 10003 * purchase["limit_cents"]
    sale_net = 10_000 * abs(sell["filled"]) * sell["price_cents"] - sell["fee_micro"]
    refused = probes["mandatory_exit_refusal"]["response"]["fills"][1]
    return f"""# Условное исполнение и доступность выручки по трем календарям

На трех независимых стартах США 2019-2021 проверялись только датированные цены активных выпусков и календарные условия расчета. Статический расчет охватывает {number(sum(row['active_keys'] for row in years.values()))} дневных ключей. На каждом ключе рассматривается одна акция, без выбора количества или движения счета. У {unknown} ключей отсутствует допустимая цена, поэтому условная выручка остается UNKNOWN. Календарное условие на той же дате можно проверить отдельно

## Расчетный день и следующее открытие

Для продажи на закрытии $d$ обозначим через $S$ даты календаря расчетов, через $T$ торговые сессии. Плановая дата $s_2$ - вторая дата из $S$ строго после $d$. Доступность начинается на первом открытии с датой $r=\\min\\{{t\\in T:t>s_2\\}}$. День продажи в два расчетных дня не входит. Условные календарные дни измеряются от $d$ до $r$, торговые сессии считаются после $d$ и по $r$ включительно

При цене $C$ в центах комиссия за одну акцию равна $3C$ миллионных USD. Чистая условная выручка равна $9\\,997C$ миллионных USD. Для длины ожидания $L$ в календарных днях произведение $9\\,997CL/10^6$ измеряется в USD-днях на одну акцию. Оно показывает номинал с учетом длительности ожидания, без ставки дисконтирования

{calendar_table(years)}

При продаже {weekend['date']} дата расчета {weekend['settlement_date']}, первое доступное открытие {weekend['release']}. Из-за выходных проходят {weekend['elapsed_days']} календарных дней при {weekend['elapsed_sessions']} торговых сессиях. Расчетные и торговые календари расходятся на двух датах в каждом старте. В сумме у {delayed} дат продажи правило расчета добавляет одну торговую сессию к отсчету третьего торгового дня после сделки. Разница по календарю составляет один или три дня

Для `{witness['security_id']}` на {witness['date']} Close равен {witness['close_cents']} центам. Комиссия составляет {usd(witness['fee_micro'])} USD, нетто {usd(witness['net_micro'])} USD на акцию. На 11.11.2020 приходится торговая сессия без расчетов. T+2 приходится на {witness['settlement_date']}, поэтому выручка доступна с открытия {witness['release']}, через {witness['elapsed_days']} календарных дней и {witness['elapsed_sessions']} торговые сессии. Отсчет по торговым дням дал бы {witness['naive_third_trading_release']}. Условно связанный номинал составляет {usd(witness['usd_days_micro'])} USD-дней вместо {usd(witness['net_micro'] * witness['naive_elapsed_days'])} при таком календарном приближении

Для {censored} ключей дата доступности выходит за пределы старта и обозначена OUTSIDE. У {censored_priced} из них цена позволяет посчитать нижнюю границу USD-дней. Если не хватает $m$ расчетных дней до T+2, к сроку до конца известного календаря прибавляются как минимум $m$ дней до расчета и еще один день до открытия. По торговым сессиям требуется как минимум одно открытие сверх всех оставшихся в данном старте. У `{outside['security_id']}` на {outside['date']} сам расчет известен {outside['settlement_date']}, доступность OUTSIDE, нижняя граница {outside['lower_bound_days']} календарных дня, или {usd(outside['outside_usd_days_lower_bound_micro'])} USD-дней на акцию. Точная дата за границей не задана. [Календарные сроки](settlement_dates.csv), [одна акция 2019](one_share_2019.csv), [2020](one_share_2020.csv) и [2021](one_share_2021.csv)

## Вымышленный пакет на первом закрытии

Адаптер сначала сверяет одно предыдущее торговое закрытие своей книги, состав остатков, NAV и резерв покупок из свободной кассы. Условный Close используется для всех исходных позиций и заявок. Цена покупки на лимите проходит, цена продажи на лимите также проходит. Следующий неблагоприятный цент дает отказ по соответствующей стороне. Отказ по известной цене сохраняет запись с нулевым исполнением и нулевой комиссией, пропуск цены дает UNKNOWN без частичного пакета. Продажа сверх остатка дает STOP

На вымышленном закрытии {sample['request']['date']} у B на сигнале 100 USD. Лимит покупки {purchase['limit_cents']} центов, резерв за 10 акций равен {usd(10 * reserved_one)} USD. Резерв за 9 акций составляет {usd(9 * reserved_one)} USD. Условно исполняются {buy['filled']} акций по {buy['price_cents']} центов с комиссией {usd(buy['fee_micro'])} USD. Обязательная продажа {abs(sell['filled'])} старых акций дает {usd(sale_net)} USD чистой выручки, доступность {sell['release']}. Покупка оплачивается из кассы сигнала. Встречная выручка появляется в очереди только после исполнения

На соседнем неблагоприятном тике обязательная продажа дает `{refused['filled']}` исполненных акций, комиссию `{refused['fee_micro']}` и пустой срок доступности. Этот результат отделен от сценария с неизвестной ценой. В отдельной пограничной пробе с вымышленным сигналом расчет продажи 28.12.2020 происходит 30.12.2020, а `release` возвращает OUTSIDE. Оба исходных примера для H, B и M совпали с R58 по ценам, исполненным количествам, комиссиям и датам доступности. [Запросы и ответы](examples.json) и [контрольные пробы](probes.json)

Фактические сделки, проскальзывание и реальная расходуемость денег остаются UNKNOWN. Программа подготовлена для синтетической проверки стыковки, допуск к новым торговым решениям закрыт
"""
