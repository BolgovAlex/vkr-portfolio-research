"""Фрагмент рукописи из проверенной статической оценки"""

from fractions import Fraction as F


CATEGORY_NAMES = {
    "entry": "Вход", "increase": "Увеличение", "reduce": "Сокращение",
    "full_exit": "Полный добровольный выход", "required_exit": "Обязательный выход",
}


def number(value, digits=2, signed=False):
    sign = "+" if signed else ""
    return format(F(value), f"{sign}_.{digits}f").replace("_", " ").replace(".", ",")


def usd(micro, digits=2, signed=False):
    return number(F(micro, 1_000_000), digits, signed)


def table(header, rows):
    return "\n".join("| " + " | ".join(row) + " |" for row in [header, ["---"] * len(header), *rows])


def section(receipt, tables):
    title = "# Годовой оборот, просадка и доли на условной траектории США"
    if receipt["status"] != "OK":
        issue = receipt["issues"][0]
        return f'{title}\n\n{receipt["status"]} по ключу {issue["key"]}. {issue["reason"]}\n'

    batch = next(row for row in tables["batches"] if row["model"] == "B" and row["execution"] == "2020-02-03")
    example_values = " + ".join(usd(batch[name], 6) for name in (
        "incoming_stock_mark_micro", "incoming_cash_micro", "incoming_pending_micro",
        "incoming_rights_micro", "earned_before_trade_micro"
    ))
    main = tables["limits"][0]
    gap = number(receipt["r67_log_gap_bp"]["B-M"])
    book_table = table(
        ["Книга", "Номинал, USD", "Комиссия, USD", "Оборот S01, %", "От сигнала, %", "От старта, %", "Просадка, %"],
        [[row["model"], usd(row["turnover_micro"]), usd(row["fee_micro"], 6), number(100 * row["turnover_s01"]),
          number(100 * row["turnover_from_signal"]), number(100 * row["turnover_from_initial"]),
          number(100 * row["max_drawdown"])] for row in tables["books"]]
    )
    limit_table = table(
        ["Пара", "Разность оборота, п.п.", "Запас до +25 п.п.", "Разность просадок, п.п.", "Запас до +5 п.п."],
        [[row["pair"], number(row["turnover_gap_pp"], signed=True),
          f'{number(row["turnover_margin_pp"], signed=True)} / {row["turnover_status"]}',
          number(row["drawdown_gap_pp"], signed=True),
          f'{number(row["drawdown_margin_pp"], signed=True)} / {row["drawdown_status"]}'] for row in tables["limits"]]
    )
    crossing_table = table(
        ["Пара", "Все пересечения вверх", "Возвращения к +25 п.п. или ниже"],
        [[row["pair"], row["upward_crossings"] or "Нет", row["returns_within_cumulative_limit"] or "Нет"]
         for row in tables["limits"]]
    )
    path = [row for row in tables["turnover_path"] if row["pair"] == "B-M"]
    first = next(row for row in path if row["event"] == "CROSS_UP")
    largest = max(path, key=lambda row: row["increment_pp"])
    classes = {(row["model"], row["category"]): row for row in tables["turnover_classes"]}
    class_table = table(
        ["Вид оборота", "B, USD", "M, USD", "Разность B-M по S01, п.п."],
        [[name, usd(classes["B", kind]["gross_micro"]), usd(classes["M", kind]["gross_micro"]),
          number(100 * (classes["B", kind]["turnover_s01"] - classes["M", kind]["turnover_s01"]), signed=True)]
         for kind, name in CATEGORY_NAMES.items()]
    )
    count_index = {(row["model"], row["phase"]): row for row in tables["concentration"]}
    phases = ("ALL_TRANSITIONS", "EXECUTION", "BETWEEN")

    def counts(model, kind):
        return [
            f'{row[f"{kind}_exceeded_closes"]}/{row["closes"]}'
            for row in (count_index[model, phase] for phase in phases)
        ]

    concentration_table = table(
        ["Книга", "Акции >80% (все / первые / между)", "Хотя бы один выпуск >10% (все / первые / между)",
         "Эпизоды (акции / любой выпуск)", "Макс. сессий (акции / любой выпуск)"],
        [[row["model"], " / ".join(counts(row["model"], "stock")), " / ".join(counts(row["model"], "any_issue")),
          f'{row["stock_episodes"]} / {row["any_issue_episodes"]}', f'{row["stock_longest"]} / {row["any_issue_longest"]}']
         for row in tables["durations"]]
    )
    m_run = max((row for row in tables["breach_episodes"] if row["model"] == "M" and row["metric"] == "ANY_ISSUE_10"),
                key=lambda row: row["sessions"])
    boundary = receipt["scenario_boundary"]
    dependence_table = table(
        ["Возникновение", "Книга", "Выпуск", "Акции", "Условная цена, USD", "Право, USD", "Плановая дата"],
        [[row["date"], row["model"], row["security_id"], str(row["quantity"]), number(F(row["price_cents"], 100)),
          usd(row["claim_micro"]), row["scheduled"]] for row in boundary["uses"]]
    )
    return f"""{title}

На участке {receipt['start']} - {receipt['common_end']} Келли с бустингом (B) получил на {gap} б.п. больше накопленного логарифмического роста, чем календарный Марковиц (M). При комиссии 3 б.п. на сторону разность просадок проходит допуск S01, разность оборотов превышает его на {number(-main['turnover_margin_pp'])} п.п. Тот же критерий оборота превышен в паре B-H, где H использует исторические сценарии Келли

## Оборот от капитала непосредственно перед исполнением

Для партии $i$ складываем абсолютный номинал покупок и продаж $Q_i$ и делим на капитал перед исполнением при тех же ценах $V_i^-$, затем суммируем $T=\\sum_{{i=1}}^{{12}} Q_i/V_i^-$. Одно годовое окно включает начальную покупку. Последняя оценка сохраняет остатки. Знаменатель восстанавливается как NAV после партии плюс комиссия и отдельно как стоимость входящих акций по ценам исполнения плюс свободные деньги, выручка к расчету, остаток прав и новые начисления. Продажа переводит стоимость акций в выручку к расчету, ее зачисление переводит выручку в кассу, выплата переводит право в деньги. Эти переносы сохраняют капитал до комиссии

У B в партии {batch['execution']} обе оценки дают {usd(batch['nav_before_from_after_micro'], 6)} USD. Первая равна {usd(batch['nav_after_micro'], 6)} + {usd(batch['fee_micro'], 6)} USD. Вторая по порядку компонентов выше равна {example_values} USD. Номинал {usd(batch['turnover_micro'])} USD соответствует {number(100 * batch['turnover_s01'])}% капитала перед партией. Все {receipt['two_way_nav_checks']} пар знаменателей совпали точно. Из {receipt['raw_orders']} подач {receipt['filled_orders']} исполнены, {receipt['refusals']} отказов дают нулевой оборот. Номиналы сторон и комиссия совпали с R67

{book_table}

Знаменатель на сигнале дает разность B-M {number(main['turnover_gap_from_signal_pp'], signed=True)} п.п., начальные 100 000 USD дают {number(main['turnover_gap_from_initial_pp'], signed=True)} п.п. Все три базы здесь сохраняют вывод о размере разрыва относительно порога. Допуск S01 применяется к разности оборотов от капитала перед исполнением

## Два годовых допуска и вклад отдельных партий

Запас равен порогу минус разность кандидата и контроля. Просадка равна максимуму по закрытиям величины $1-V_t/\\max_{{s\\le t}}V_s$, от начальной оценки. Минимум после предшествующего пика у трех книг пришелся на 23.03.2020. Пик B был 14.02.2020, пики H и M - 28.01.2020

{limit_table}

Даты ниже характеризуют движение накопленной разности. Решение о годовом допуске относится к полной сумме 12 партий

{crossing_table}

В B-M партия {first['execution']} добавила {number(first['increment_pp'], signed=True)} п.п. и вывела накопленную разность на {number(first['cumulative_s01_pp'], signed=True)} п.п. Наибольший прирост дала партия {largest['execution']}, {number(largest['increment_pp'], signed=True)} п.п. По всем датам вклады и накопленные значения сохранены в turnover_path.csv

{class_table}

Вход открывает нулевую позицию, увеличение добавляет акции к положительному остатку. Для продаж признак обязательного выхода проверяется первым, затем различаются полный добровольный выход и сокращение положительного остатка. Самый большой положительный вклад B-M дали полные добровольные выходы и входы. Меньший оборот обязательных выходов B частично компенсировал этот разрыв

При неизменных знаменателях и обороте M величина $T_B$ должна быть не выше {number(main['turnover_right_pp'] + main['turnover_threshold_pp'])}%, то есть снизиться минимум на {number(main['minimum_reduction_pp'])} п.п. В пересчете на номинал самый дешевый по долларам способ снизить сумму отношений - сначала исчерпать номиналы партий с наименьшим $V_i^-$. Та же сумма USD при большем $V_i^-$ уменьшает оборот слабее. Непрерывная нижняя граница достигается частичным уменьшением последней партии в таком порядке. При денежном шаге в цент необходимо снять минимум {number(F(main['minimum_reduction_nominal_cents'], 100))} USD. Оценка допускает делимость номиналов и фиксирует знаменатели, поэтому выполнимость пакета из целых заявок и сохранение роста остаются неизвестными

## Закрытия с превышением долей

Доли считаем от полного NAV закрытия с учетом денег, выручки к расчету и прав. Ровно 80% по акциям или 10% по выпуску допустимы в этом измерении. Из 252 закрытий 12 приходятся на первые закрытия с партиями, 240 - на переоценку между ними. Эпизод состоит из последовательных сессий с превышением и может пересекать дату исполнения

{concentration_table}

Самый длинный эпизод M по выпускам охватывает {m_run['start']} - {m_run['end']} ({m_run['sessions']} сессия). На конце окна превышение сохранялось. Отдельные выпуски и длительности сохранены в issue_limits.csv и breach_episodes.csv. Превышение после исполнения измерено по ценам и капиталу закрытия. Оно может возникнуть при переоценке уже выбранных позиций. В межсигнальные даты превышение описывает вес прежнего пакета. Для годовых VaR и ES адаптивной политики потребуется распределение ее результатов на отдельных сценарных путях

## Границы сравнения

Это один путь разработки PLAN_CLOSE_3. До {boundary['last_without_extra_terms']} включительно он обходится без дополнительных условий этого сценария. Первая зависимость у B возникла {boundary['first_dependency']}. Таблица показывает положительные права трех условных событий. У двух прав от 14.12 плановая дата за концом окна

{dependence_table}

Фактические цены и платежи этих строк остаются UNKNOWN, допуск строгого перехода по ним STOP. Результат при заново выбранных пакетах и основной ставке S01 10 б.п. на сторону, годовые VaR/ES и перенос результата на другие годы остаются UNKNOWN
"""
