"""Фрагмент ВКР из открытых агрегатов"""

from r136.results.sol_4.calc import CONTROLS


def decimal(value, digits=4):
    return "UNKNOWN" if value is None else f"{value:.{digits}f}".replace(".", ",")


def table(headers, rows):
    def line(items):
        return "| " + " | ".join(map(str, items)) + " |"

    return "\n".join((line(headers), line(["---"] * len(headers)), *(line(row) for row in rows)))


def tariff_table(rows):
    return table(
        ("Комиссия, б.п.", "Пересчет λ", "Малые изменения λ", "Смена режима", "Общая опора для знаков",
         "Смена знака H, %", "Смена знака B, %", "Цель F, % капитала", "Уменьшение масштаба, % цели",
         "Необязательный оборот, % капитала", "Проведено robust, % капитала"),
        ([r["rate_bp"], r["lambda_changed"], r["lambda_small_change"], r["regime_changed"], r["sign_comparable_dates"],
          *(decimal(r[field]) for field in ("dh_sign_change_pct", "db_sign_change_pct", "mean_target_pct_of_nav",
                                            "mean_rescale_pct_of_target", "mean_optional_available_pct_of_nav",
                                            "mean_optional_used_pct_of_nav"))]
         for r in rows),
    )


def growth_table(rows):
    return table(
        ("Комиссия, б.п.", "Известные пары full / half / history", "robust минус full",
         "robust минус half", "robust минус history"),
        ([r["rate_bp"], " / ".join(str(r[f"growth_{name}_known"]) for name in CONTROLS),
          *(decimal(r[f"mean_growth_vs_{name}_log_bp"]) for name in CONTROLS)] for r in rows),
    )


def stress_table(rows):
    return table(
        ("Сдвиг, б.п.", "Пакет", "Касса", "Доля акций 80%", "Лимит выпуска 10%", "Два лимита",
         "Касса и лимиты", "После обнуления малого запаса", "Прошли среди месяцев со сделками"),
        ([r["shift_bp"], r["rule"], r["cash_passes"], r["total_passes"], r["issue_passes"],
          r["exposure_passes"], r["joint_passes"], r["joint_zero_band_passes"],
          f"{r['joint_passes_with_trades']} / {r['trade_dates']}"]
         for r in rows if r["period"] == "strict" and r["rule"] in ("full", "robust")),
    )


def expense_table(rows):
    labels = {"robust_pass": "robust проходит", "both_pass": "Оба пакета проходят"}
    return table(
        ("Условие при сдвиге 10 б.п.", "Месяцы", "Доплата robust", "Экономия комиссии по отметке",
         "Доплата full", "Совокупная экономия robust при общем сдвиге"),
        ([labels[r["sample"]], r["dates"],
          *(decimal(r[key]) for key in ("mean_robust_extra_bp_of_nav", "mean_mark_fee_saved_bp_of_nav",
                                        "mean_full_extra_bp_of_nav", "mean_both_cost_saving_bp_of_nav"))]
         for r in rows),
    )


def late_table(rows):
    return table(
        ("Комиссия, б.п.", "Даты", "Пересчет λ", "Смена режима", "Смена знака H", "Смена знака B",
         "Известные пары full / half / history", "Знаки robust против full / half / history"),
        ([r["rate_bp"], r["dates"], r["lambda_changed"], r["regime_changed"], r["dh_sign_changed"],
          r["db_sign_changed"], " / ".join(str(r[f"growth_{name}_known"]) for name in CONTROLS),
          " / ".join(r[f"growth_vs_{name}_sign"] for name in CONTROLS)]
         for r in rows),
    )


def section(s):
    scope, tariffs, stress = s["scope"], s["strict_tariffs"], s["stress_counts"]
    primary = next(r for r in tariffs if r["rate_bp"] == s["baseline_rate_bp"])
    key = {r["rule"]: r for r in stress if r["period"] == "strict" and r["shift_bp"] == 10}
    small = {r["rule"]: r for r in stress if r["period"] == "strict" and r["shift_bp"] == 1}
    lowest, highest = tariffs[0], tariffs[-1]
    pair = next(r for r in s["paired_pass_counts"] if r["period"] == "strict" and r["shift_bp"] == 10)
    cost_pair = next(r for r in s["feasible_costs"] if r["sample"] == "both_pass")
    costs_note = ""
    if (
        cost_pair["dates"] and cost_pair["mean_robust_extra_bp_of_nav_nonzero_dates"] == cost_pair["dates"]
        and cost_pair["mean_mark_fee_saved_bp_of_nav_nonzero_dates"] == 0
    ):
        costs_note = (
            f"\n\nПри общем допуске пакетов со сделками число месяцев равно {cost_pair['dates']}. "
            "В каждом из них дополнительная стоимость сдвига robust превышает экономию комиссии по отметке. "
            "Денежные средние этой малой группы закрыты"
        )
    notes = "\n\nРабочий статус STOP, доступная поддержка указана отдельно. [Сводка](summary.json)" if s["stops"] else ""
    return f"""# Тариф текущей сделки и допустимое проскальзывание

При комиссии 10 б.п. на сторону и неблагоприятном сдвиге 0,10% полный пакет проходит кассу и оба лимита в {key['full']['joint_passes']} из {scope['strict_signals']} строгих месяцев, robust в {key['robust']['joint_passes']}. Пакет robust проходит при отказе full в {pair['only_robust']} месяцах. Исходное состояние исторического Келли и целевая стоимость акций $F$ внутри каждой пары одинаковы

На пяти тарифах доли и прогнозные выигрыши пересчитаны по общей формуле. Каждый из {scope['signals']} сигналов начинает пробу с прежнего состояния H. Тариф меняет цену текущего пакета и допустимый масштаб цели. Следующая дата снова использует сохраненное состояние. Строгая оценка включает {scope['strict_ready']} допущенных дат, остальные даты этого окна тоже входят в знаменатель оборота и известного парного роста

## Чувствительность к комиссии

{tariff_table(tariffs)}

Изменения доли перехода λ и знаков считаются относительно 10 б.п. на датах с положительным необязательным оборотом при обоих тарифах. Смена режима различает нулевую, частичную и полную долю перехода. Малые изменения λ не превосходят 1e-10. Трехзначный знак выигрыша $D_H$ или $D_B$ включает ноль. Стоимость акций $F$ и соразмерное уменьшение цели усреднены только по допущенным сигналам. Оборот усреднен по всему строгому календарю. Его необязательная часть равна разности оборота full и floor при общем $F$

{growth_table(tariffs)}

Рост показан как средняя парная разность натуральных логарифмов в б.п. за одну пробу. Пропущенный исход положительной позиции исключает пару из этой средней. При базовом тарифе robust сокращает оборот относительно full на {decimal(primary['mean_optional_saved_pct_of_nav'])}% входящего капитала в среднем на месяц. Расчетная экономия комиссии составляет {decimal(primary['mean_fee_saved_bp_of_nav'])} б.п. входящего капитала. Тарифы описывают чувствительность при заранее заданных ставках

Между ставками {lowest['rate_bp']} и {highest['rate_bp']} б.п. необязательная часть, которую исполняет robust, меняется с {decimal(lowest['mean_optional_used_pct_of_nav'])}% до {decimal(highest['mean_optional_used_pct_of_nav'])}% капитала. Средняя стоимость цели $F$ среди допущенных дат меняется с {decimal(lowest['mean_target_pct_of_nav'])}% до {decimal(highest['mean_target_pct_of_nav'])}%. Изменение масштаба цели и решение о переходе измеряются отдельно

## Когда касса и лимиты перестают выполняться

Пусть $U$ и $V$ - валовые покупки и продажи в долях входящего счета, включая продажи без связи в $V$. При относительном сдвиге $s$ покупка стоит $U(1+s)$, от продажи поступает $V(1-s)$, а комиссия равна $t[U(1+s)+V(1-s)]$. Стоимость акций остается $F$ по отметкам. Капитал после сделки $A(s)=A_0-Ls$, где $A_0=1-t(U+V)$ и $L=(1+t)U+(1-t)V$. Касса после сделки равна $A(s)-F$

Пороги в долях цены получаются делением каждого запаса на скорость его уменьшения. Для кассы это $(A_0-F)/L$, для общей доли акций $(0,8A_0-F)/(0,8L)$, для выпуска $i$ величина $(0,1A_0-w_i)/(0,1L)$. Совместный предел - минимальный порог с ограничением сверху единицей. При нулевом обороте допустимый исходный пакет не чувствителен к сдвигу. Малый отрицательный запас считается нулем, если находится в пределах допуска 1e-10 доли входящего счета

{stress_table(stress)}

Сдвиги 1, 10 и 50 б.п. равны 0,01%, 0,10% и 0,50% от цены. В столбцах показано число месяцев, прошедших каждую проверку. Строгий знаменатель равен {scope['strict_signals']}. В последнем столбце знаменатель включает только месяцы со сделками. Вариант обнуления также приравнивает положительный запас до 1e-10 к нулю. При одинаковом $F$ общий лимит зависит от расхода на комиссию и чувствительности $L$, а лимит выпуска также от максимальной доли. Касса и долевые ограничения при 10 б.п. проверены прямым расчетом покупок, продаж и комиссии по ценам со сдвигом. [Все правила и пороги](stress_counts.csv)

При сдвиге 10 б.п. касса проходит в {key['full']['cash_passes']} месяцах для full и в {key['robust']['cash_passes']} для robust. Долевые ограничения дают {key['full']['cash_pass_joint_fail']} отказов full и {key['robust']['cash_pass_joint_fail']} отказов robust при достаточной кассе. Малый положительный совместный порог превращается в нулевой на {small['full']['small_positive_joint_zeroed']} датах full и {small['robust']['small_positive_joint_zeroed']} датах robust

## Доплата за сдвиг и экономия комиссии

{expense_table(s['feasible_costs'])}

В таблице средние выражены в б.п. входящего счета. Сравнение доступно для месяцев с ненулевым исходным оборотом full и прошедшим стресс пакетом robust. Для сравнения двух пакетов при сдвиге требуется также прохождение full. Экономия комиссии по отметке равна $t(T_{{full}}-T_{{robust}})$, дополнительный расход robust равен $sL_{{robust}}$ и включает изменение базы комиссии. При отказе ограничения такой пакет не считается исполненным. UNKNOWN в денежных агрегатах означает отсутствующую или нераскрываемую поддержку{costs_note}

## Поздняя часть

{late_table(s['late_tariff_counts'])}

Поздней части соответствуют только счетчики и знаки. На строгом участке показаны разовые результаты на данных разработки. Результат при новом последовательном счете, фактическое исполнение и глубина стакана остаются UNKNOWN. Новый торговый расчет STOP{notes}
"""
