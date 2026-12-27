"""Фрагмент рукописи по заявкам и обороту на отдельных стартах"""

from fractions import Fraction


def number(value, digits=2, signed=False):
    if value is None:
        return "UNKNOWN"
    sign = "+" if signed else ""
    return format(Fraction(value), f"{sign}_.{digits}f").replace("_", " ").replace(".", ",")


def table(header, rows):
    return "\n".join("| " + " | ".join(row) + " |" for row in [header, ["---"] * len(header), *rows])


def section(receipt, output):
    title = "# Заявки и оборот на трех отдельных годовых стартах США"
    if receipt["status"] != "OK":
        issue = receipt["issues"][0]
        return f'{title}\n\n{receipt["status"]} по ключу {issue["key"]}. {issue["reason"]}\n'

    legacy = [r for r in output["pairs"] if r["version"] == "ARCHIVE"]
    main = [r for r in legacy if r["pair"] == "B-M"]
    b2020 = next(r for r in output["annual"] if (r["version"], r["year"], r["model"]) == ("ARCHIVE", "2020", "B"))
    example = next(r for r in output["turnover"]
                   if (r["version"], r["model"], r["execution"]) == ("ARCHIVE", "B", "2020-02-03"))
    opening = next(r for r in output["turnover"]
                   if (r["version"], r["model"], r["execution"]) == ("ARCHIVE", "B", "2020-01-02"))
    definition_table = table(
        ["Год", "Пара", "От старта", "От средней NAV со стартом", "От средней NAV без старта",
         "От NAV после партии + комиссия", "Строгий S01"],
        [[r["year"], r["pair"], *(number(r[f"{k}_gap_pp"], signed=True)
                                 for k in ("initial", "mean_with_start", "mean_without_start", "pre_proxy")),
          r["pre_proved_check"]] for r in legacy]
    )
    component_rows = []
    for row in main:
        months = [r for r in output["pair_batches"]
                  if (r["version"], r["year"], r["pair"]) == ("ARCHIVE", row["year"], "B-M")]
        peak = max(months, key=lambda r: r["pre_proxy_gap_pp"])
        component_rows.append(
            [row["year"], *(number(row[f"{kind}_pre_proxy_gap_pp"], signed=True)
                             for kind in ("entry", "increase", "reduce", "exit")),
             f'{peak["execution"]} ({number(peak["pre_proxy_gap_pp"], signed=True)})']
        )
    components = table(
        ["Год", "Вход", "Увеличение", "Уменьшение", "Закрытие", "Партия с наибольшим разрывом"], component_rows
    )
    versions = table(
        ["Книга", "Номинал R68 минус архив, USD", "NAV R68 минус архив на 30.12, USD",
         "Архив от условного знаменателя, %", "R68 от подтвержденного знаменателя, %"],
        [[r["model"], number(r["gross_delta_usd"], signed=True), number(r["last_nav_gap_usd"], 6, signed=True),
          number(100*r["archive_common_pre_proxy_ratio"]), number(100*r["r68_common_pre_proved_ratio"])]
         for r in output["versions"]]
    )
    bm = next(row for row in output["version_pairs"] if row["pair"] == "B-M")
    bm_archive = next(row for row in main if row["year"] == "2020")
    bm_r68 = next(row for row in output["pairs"] if (row["version"], row["pair"]) == ("R68", "B-M"))
    return f"""{title}

У Келли с бустингом (B) на всех трех архивных стартах превышение оборота над календарным Марковицем (M) больше допуска +25 п.п. при обеих базах с постоянным знаменателем и при условном восстановлении капитала до партии. Знак результата сохраняется при всех доступных определениях. Строгий годовой оборот S01 старой программы остается UNKNOWN из-за неполных свидетельств о переоценке в момент исполнения. Каждый год начат отдельно со 100 000 USD и заканчивается своим закрытием 31 декабря

## От локального пакета к исполнению

Во всех {receipt['archive_batch_count']} архивных пакетах совпали направления и количества в {receipt['archive_checked_orders']} строках full_local_orders и сохраненной подачи. Сверка ключей, сторон, лимитов и размера пакета сохранена в orders.csv и turnover.csv. Найдено {receipt['archive_fills']} строк исполнений и {receipt['archive_no_fill_rows']} подач без строки исполнения. У последних отсутствует подтвержденная причина, поэтому оборот строится только по сохраненным исполнениям

Для покупки прежний нулевой остаток означает вход, положительный - увеличение. Для продажи новый положительный остаток означает уменьшение, нулевой - закрытие. Количество положительных позиций сверено со счетчиками на сигнале и после исполнения, количества после партии - с очередным сигналом, где он есть. По всем архивным исполнениям класс определен в сохраненных целых единицах. Обязательность выхода требует отдельного признака. Годовые итоги по каждому классу в USD и его доля номинала даны в annual.csv

## Три знаменателя и граница доказательства

Для партии $i$ используем $Q_i=\\sum_j|q_{{ij}}|p_{{ij}}$, сумму номиналов обеих сторон до комиссии. При постоянном знаменателе $D$ оборот равен $\\sum_i Q_i/D$. Средний дневной NAV воспроизводит все {receipt['archived_mean_with_start_matches']} архивных значений при округлении до 12 десятичных знаков только при включении начальной оценки. Например, у B в 2020 номинал {number(b2020['gross_usd'])} USD соответствует {number(100*b2020['mean_with_start_ratio'], 6)}% при средней со стартом и {number(100*b2020['mean_without_start_ratio'], 6)}% без старта

В S01 $T=\\sum_i Q_i/V_i^-$, где $V_i^-$ - капитал до партии по ценам ее исполнения. При переоценке в тот же момент перенос стоимости между акциями, кассой и выручкой к расчету сохраняет NAV до комиссии. Для совпадения $V_i^-=V_i^+ + C_i$ нужен нулевой вклад разницы между отметкой и ценой исполнения, $\\sum_j q_{{ij}}(p^{{mark}}_{{ij}}-p^{{exec}}_{{ij}})=0$. Одинаковые цены дают это равенство. Для проверки равенства цен нужны отметки отдельных исполненных выпусков. Архив содержит общую стоимость акций после партии

На первом закрытии B {opening['execution']} в архиве 2020 входящий счет состоит из {number(opening['pre_proved_usd'])} USD денег. Стоимость купленных акций равна {number(opening['gross_usd'])} USD, а NAV закрытия {number(opening['nav_after_usd'], 6)} USD плюс {number(opening['fees_usd'], 6)} USD комиссии точно восстанавливает входящую сумму. Такой денежный контроль есть у первых партий всех девяти книг. Для остальных партий сохранена условная оценка. Например, архивный пакет B {example['execution']} имеет номинал {number(example['gross_usd'])} USD и условный знаменатель {number(example['pre_proxy_usd'], 6)} USD, что дает {number(100*example['pre_proxy_ratio'])}% оборота партии. Для строгого годового статуса нужно подтвердить знаменатели всех двенадцати партий

Все разности в таблице выражены в п.п. При доступных базах B-M и B-H превышают +25 п.п. во все три года. Для H-M разность отрицательна во все три года. Замена знаменателя меняет размер разрыва, прохождение числового порога по доступным оценкам сохраняется

{definition_table}

Условная годовая разность B-M по классам, п.п. На всех трех стартах наибольшие положительные вклады дают входы и закрытия. USD и числа акций хранятся раздельно, а удельный вклад каждой партии вычисляется от собственного капитала книги

{components}

## Две реализации 2020 на общем календаре

Общий календарь содержит 253 оценки с 2019-12-31 по 2020-12-30. Начальный NAV у каждой пары реализаций совпадает. Полный итог старой программы сохраняет 31 декабря в отдельном ряду. У R68 равенство знаменателей подтверждено для всех {receipt['current_proved_pre_nav_batches']} партий внутри модели. NAV предыдущей сессии плюс переоценка входящих позиций и новые начисления равен NAV закрытия плюс комиссия

{versions}

Для B-M старая формула на полном 2020 дает {number(bm_archive['mean_with_start_gap_pp'], signed=True)} п.п. Ограничение общими датами сдвигает ее на {number(bm['archive_calendar_effect_pp'], 3, signed=True)} п.п., переход к условному капиталу до партии в старых строках еще на {number(bm['archive_definition_effect_pp'], 3, signed=True)} п.п. При той же форме показателя разность R68 выше архивной на {number(bm['common_version_effect_pp'], 3, signed=True)} п.п. и составляет {number(bm_r68['pre_proved_gap_pp'], signed=True)} п.п. Если держать архивные условные знаменатели, вклад разницы номиналов равен {number(bm['nominal_effect_pp'], 3, signed=True)} п.п. Вклад различий знаменателей R68 при новых номиналах составляет {number(bm['nav_effect_pp'], 3, signed=True)} п.п. Эта арифметика разделяет выбор формулы, длину календаря и различие уже сохраненных счетов

Все результаты получены на разработке при 3 б.п. на сторону и условном исполнении. Старые 2019 и 2021 остаются самостоятельными опытами. Исходы новой программы для этих лет и рыночное исполнение UNKNOWN. Бюджет новых решений STOP, допуск E и C NOT_GRANTED
"""
