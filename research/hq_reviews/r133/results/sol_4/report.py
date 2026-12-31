"""Раздел ВКР из открытых счетчиков и агрегатов"""

MONEY_COLUMNS = (
    "missing_price", "below_one_share", "positive_rounding", "nominal_transferred", "nominal_unverified",
)
MONEY_LABELS = {
    "missing_price": "без цены", "below_one_share": "меньше акции", "positive_rounding": "округление",
    "nominal_transferred": "перенос подтвержден", "nominal_unverified": "перенос неизвестен или цензурирован",
}


def decimal(value, digits=2):
    if value is None:
        return "UNKNOWN"
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def date(value):
    if value is None:
        return "UNKNOWN"
    year, month, day = value.split("-")
    return f"{day}.{month}.{year}"


def row(*values):
    return "| " + " | ".join(str(value) for value in values) + " |"


def table(headers, rows):
    return "\n".join((row(*headers), row(*(["---"] * len(headers))), *(row(*values) for values in rows)))


def coverage_table(books, overall, checks):
    keys = ("any_purchase", "priced_all", "all_whole", "transfer_all", "price_and_transfer", "all_three")
    rows = [
        [book, values["counts"]["accepted"], *(values["counts"][key] for key in keys)]
        for book, values in books.items()
    ]
    rows.append(["Всего", checks["r131_exact_cuts"], *(overall[key] for key in keys)])
    return table(
        ("Политика", "Срезы", "Хотя бы 1 покупка", "Все цены", "Все цели ≥ 1 акции",
         "Все известные лоты переносимы", "Все цены и перенос", "Все три условия"),
        rows,
    )


def money_table(books):
    rows = []
    merged = []
    for book, values in books.items():
        money = values["money"]
        if money is None:
            rows.append([book, *(["UNKNOWN"] * 8)])
            continue
        groups = money["target_budget_pct"]
        rows.append([
            book,
            *(decimal(groups[key], 4) if key in groups else "в совокупности" for key in MONEY_COLUMNS),
            decimal(money["mean_assigned_usd"]), decimal(money["mean_buy_fee_usd"]),
            decimal(money["mean_cash_reserve_usd"]),
        ])
        if money["merged_categories"]:
            labels = ", ".join(MONEY_LABELS[key] for key in money["merged_categories"])
            merged.append(f"{book}, {labels} вместе составляют {decimal(groups['merged'], 4)}% назначений")
    body = table(
        ("Политика", "Без цены, %", "Меньше акции, %", "Округление лотов, %",
         "Номинал с переносом, %", "Номинал с открытым переносом, %",
         "Средние назначения, USD", "Средняя комиссия, USD", "Средний остаток, USD"),
        rows,
    )
    if merged:
        body += "\n\n" + "\n".join(f"- {item}" for item in merged)
    return body


def cases_table(examples):
    return table(
        ("Сигнал", "Книга", "Первая сессия", "Общая сессия", "Цели", "Целые покупки", "Без цены",
         "Меньше акции", "Перенос", "Срок прошел", "Ожидают", "Права неизвестны"),
        ([date(item["day"]), item["book"], date(item["entry_session"]), date(item["common_session"]),
          *(item[key] for key in ("targets", "positive", "missing", "zero", "transferred", "elapsed", "pending", "unknown"))]
         for item in examples),
    )


def slippage_table(slippage):
    rows = [
        [book, values["1"]["reduced"], decimal(values["1"]["pct_of_assigned_budget_affected"]),
         values["100"]["reduced"], decimal(values["100"]["pct_of_assigned_budget_affected"]),
         values["100"]["no_longer_positive"]]
        for book, values in slippage.items()
    ]
    return table(
        ("Политика", "Сокращения при 1 б.п.", "Бюджет затронутых целей, %",
         "Сокращения при 100 б.п.", "Бюджет затронутых целей, %", "Полностью исчезли при 100 б.п."),
        rows,
    )


def section(summary):
    books, overall, checks = summary["by_book"], summary["totals"], summary["checks"]
    examples = summary["examples"]
    earliest = summary["first_barrier"]
    known = sum(values["counts"]["strict"] for values in books.values())
    flat = sum(values["counts"]["flat"] for values in books.values())
    first, middle, best = examples
    transfer_failures = {}
    for book in books.values():
        for item in book["first_reasons"]:
            if item["stage"] == "transfer":
                reason, n = item["reason"], item["positions"]
                transfer_failures[reason] = transfer_failures.get(reason, 0) + n
    if checks["status"] == "OK":
        examples_reading = (
            f"У H на {date(first['day'])} цена входа отсутствует для {first['missing']} целей, "
            f"бюджета на одну акцию не хватает по {first['zero']} целям. Проверка переноса охватывает "
            f"{first['transferred']} известных положительных лотов\n\n"
            f"У H на {date(middle['day'])} все {middle['positive']} количеств рассчитаны и переносимы. "
            f"Для {middle['unknown']} денежных прав исходные сведения неполны. Число прав с известным "
            f"сроком после закрытия равно {middle['pending']}. Для денежного учета нужны сведения о правах и поступлении\n\n"
            f"У M на {date(best['day'])} получены количества и перенос по всем {best['positive']} целям. "
            f"На закрытии {best['pending']} прав ожидают срока, по {best['elapsed']} срок прошел. "
            "Этот пример выбран заранее по доступности записей. Дата по документу задает срок, "
            "состояние фактического зачисления остается UNKNOWN"
        )
    else:
        examples_reading = "Даты с отказом и недоступные проверки приведены в таблице остановок [stops.csv](stops.csv)"
    return f"""# Целые покупки и перенос позиции на следующую сессию

На {summary['scope']['dates']} месячных сигналах с {date(summary['scope']['first'])} по {date(summary['scope']['last'])} проверены {checks['r131_exact_cuts']} из {checks['expected_cuts']} срезов по четырем политикам. Все входные цены есть в {overall['priced_all']} срезах. В {overall['all_three']} срезах одновременно известны все цены, каждая положительная цель дает хотя бы одну акцию и перенос всех лотов подтвержден. Входящий капитал в {known} срезах относится к расчету STRICT, в {flat} зависит от подстановок FLAT. Каждый срез начинает с пустого набора позиций, используя входящий капитал своей политики

На сигнале фиксируются капитал $K$ и положительная целевая доля $x_i$. После получения условной отметки первой торговой сессии $P_i$ можно вычислить $q_i=\\lfloor x_iK/P_i\\rfloor$. Это первая сессия, к которой относится расчет количества. Время поступления записи и рыночное исполнение имеют статус UNKNOWN. При известной цене и бюджете ниже $P_i$ количество равно нулю. При отсутствии цены количество неизвестно и бюджет остается неиспользованным. Для проверки переноса используются дневные отметки старого держателя и первая общая сессия двух ценовых баз. Согласие цены и целой единицы требуется на обеих сторонах переноса

{coverage_table(books, overall, checks)}

Столбец переноса относится к срезам, где каждый уже рассчитанный положительный лот переносим и есть хотя бы один такой лот. Цена может отсутствовать у других целей в том же срезе. Из {overall['targets']} положительных целей {overall['missing']} имеют неизвестное количество, {overall['zero']} дают ноль и {overall['positive']} дают положительное количество. Для {overall['transferred']} положительных лотов подтвержден перенос. На последнем сигнале у {overall['censored']} лотов общей сессии еще нет. Для {overall['transfer_unknown']} лотов перенос не установлен внутри доступного календаря. Среди первых причин конфликт двух отметок встречается {transfer_failures.get('PRICE_CONFLICT', 0)} раза, неясное основание множителя {transfer_failures.get('PATH_BASIS_UNKNOWN', 0)} раз, отсутствие ряда на общей сессии {transfer_failures.get('NO_NEXT_EDGE_PATH', 0)} раз и неизвестная старая отметка {transfer_failures.get('OLD_MARK_UNKNOWN', 0)} раза. [Счетчики R131](../../../../r131/acceptance/output/positions.csv)

## Куда относится бюджет цели

Проценты используют сумму $x_iK$ всех положительных целей по срезам каждой политики. Если цена известна, бюджет разделяется на номинал $q_iP_i$ и остаток округления. Для нулевого количества весь бюджет попадает в графу «Меньше акции». Графа «Округление лотов» включает только остаток при положительном количестве. Номинал уже рассчитанного лота учитывается один раз по статусу переноса. Денежная графа с открытым переносом объединяет неизвестную единицу или отметку и правый край. Суммы в этой графе измеряют масштаб условных назначений с открытым вопросом, потери стоимости остаются неизвестными

{money_table(books)}

Комиссия 0,03% начисляется только на известный положительный номинал и берется из свободной доли и округления. Средние суммы даны на проверенный срез политики. Остаток после комиссии исключает бюджеты без цены. Это расчетная свободная сумма среза. Для расходуемой кассы в непрерывном счете нужны подтвержденные сделки, продажи, сроки расчета и поступления прав

## Три проверки доступности

{cases_table(examples)}

{examples_reading}

## Связь со сдвигом цены

При том же назначении цена покупки со сдвигом $s$ равна $P_i(1+s)$. Если без сдвига рассчитано $q_i>0$, исходное количество сокращается строго после $s=x_iK/(q_iP_i)-1$. Равенство сохраняет возможность заплатить за то же целое количество. Отдельная комиссия 0,03% проверяется по кассе. В принятой проверке R132 использованы те же покупки с нуля и условные отметки. По каждому столбцу бюджета числитель объединяет исходные цели, у которых уменьшилось количество, знаменатель включает все исходные положительные цели. Этот процент измеряет охват изменений количества

{slippage_table(summary['slippage_r132'])}

1 б.п. означает сдвиг 0,01% от цены, 100 б.п. означают 1%. При увеличении сдвига меняется число лотов и база комиссии. Оценка проскальзывания на рынке требует исполнений и доступных цен в соответствующей фазе. [Таблица R132](../../../../r132/results/sol_4/output/metrics.csv)

## Граница непрерывного счета

Первый сигнал на {date(earliest['first_signal'])} уже допущен по календарю R131 у {', '.join(earliest['ready_books'])}. Контроль E при допуске назначает положительные доли, поэтому для первой покупки нужны номинальные цены и единицы на {date(earliest['first_session'])}. Доступная номинальная часть начинается с сигнала {date(earliest['first_nominal_signal'])}. Число более ранних сигналов вне номинальной поставки равно {earliest['signals_before_nominal_coverage']}. Первая остановка непрерывного счета возникает до расчета количества, на отсутствии входной номинальной поставки. Критерий подтвержденного непрерывного счета на широком рынке США остается 0 из 25 лет. Исполнение и зачисления UNKNOWN, новые торговые расчеты STOP. [Календарь R131](../../../../r131/acceptance/output/calendar.csv)

## Вопрос комиссии

**Чего недостает для подтверждения непрерывного счета в целых акциях при 25 годах условных оценок по долям?**

В примере Марковица проверен перенос всех {best['transferred']} условных лотов. Фактическое поступление по {best['pending']} ожидающим правам неизвестно. Вся серия содержит {overall['all_three']} срезов из {checks['expected_cuts']} с полными ценами, положительными количествами по каждой цели и проверенным переносом. Первый нужный номинальный вход на {date(earliest['first_session'])} отсутствует в поставке. Повтор программы подтверждает арифметику на тех же входах. Проверка непрерывного счета требует последовательных номинальных данных, точного календаря прав и учета реально доступной кассы. Результат остается 0 из 25 лет по этому критерию
"""
